"""Narrow platform administration views and transactional commands."""

from alembic import op

revision = "0017_admin"
down_revision = "0016_reports"

TABLES = {
    "institutions": """id uuid PRIMARY KEY, name varchar NOT NULL CHECK(length(name)
        BETWEEN 1 AND 120),
        archived boolean NOT NULL""",
    "institution_teams": """team_id uuid PRIMARY KEY REFERENCES loadlens.teams ON DELETE CASCADE,
        institution_id uuid NOT NULL REFERENCES loadlens.institutions""",
    "institution_access": """institution_id uuid REFERENCES loadlens.institutions,
        profile_id uuid REFERENCES loadlens.profiles ON DELETE CASCADE,
        scope varchar CHECK(scope IN ('directory','teams')), PRIMARY
            KEY(institution_id,profile_id,scope)""",
    "plan_entitlements": """institution_id uuid REFERENCES loadlens.institutions,
        plan varchar, feature varchar, quota integer NOT NULL CHECK(quota>=0),
        PRIMARY KEY(institution_id,plan,feature)""",
    "platform_limits": """singleton boolean PRIMARY KEY CHECK(singleton),
        accounts integer CHECK(accounts>0), teams_per_coach integer CHECK(teams_per_coach>0)""",
    "deletion_reviews": """profile_id uuid PRIMARY KEY REFERENCES loadlens.profiles ON
        DELETE CASCADE,
        reviewed_at timestamptz NOT NULL DEFAULT now()""",
    "admin_events": """id uuid PRIMARY KEY, actor_id uuid, action varchar NOT NULL,
        target_id uuid, recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()""",
}
VIEWS = {
    "users": """SELECT p.id,p.display_name,p.role,p.status,p.deletion_requested_at,d.reviewed_at,
        ARRAY(SELECT kind FROM loadlens.consents WHERE profile_id=p.id AND version='v1'
            ORDER BY kind) AS consents
        FROM loadlens.profiles p LEFT JOIN loadlens.deletion_reviews d ON d.profile_id=p.id""",
    "teams": """SELECT t.id,t.owner_id,t.name,t.athlete_limit,t.archived_at,i.institution_id,
        p.display_name AS owner_name,f.name AS institution_name,
        (SELECT count(*) FROM loadlens.team_memberships m WHERE m.team_id=t.id AND
            m.status='active') members
        FROM loadlens.teams t JOIN loadlens.profiles p ON p.id=t.owner_id
        LEFT JOIN loadlens.institution_teams i ON i.team_id=t.id
        LEFT JOIN loadlens.institutions f ON f.id=i.institution_id""",
    "institutions": "SELECT id,name,archived FROM loadlens.institutions",
    "audit": "SELECT id,actor_id,action,target_id,recorded_at FROM loadlens.admin_events",
    "stats": """SELECT accounts,teams_per_coach,
        (SELECT count(*) FROM loadlens.profiles) users,
        (SELECT count(*) FROM loadlens.profiles WHERE status='active' AND
            deletion_requested_at IS NULL) active_accounts,
        (SELECT count(*) FROM loadlens.profiles WHERE status='pending_coach' AND
            deletion_requested_at IS NULL) pending_coaches,
        (SELECT count(*) FROM loadlens.profiles WHERE deletion_requested_at IS NOT NULL)
            deletion_requests,
        (SELECT count(*) FROM loadlens.teams WHERE archived_at IS NULL) teams,
        (SELECT count(*) FROM loadlens.training_logs WHERE
            session_at>=now()-interval '7 days' AND session_at<=now()) sessions_7d,
        (SELECT count(DISTINCT athlete_id) FROM loadlens.training_logs WHERE
            session_at>=now()-interval '7 days' AND session_at<=now()) logging_athletes_7d
        FROM loadlens.platform_limits""",
}
COMMAND = "admin_command(text,uuid,text,uuid,integer,integer)"


def upgrade() -> None:
    for name, columns in TABLES.items():
        op.execute(f"CREATE TABLE loadlens.{name} ({columns})")
        op.execute(f"ALTER TABLE loadlens.{name} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE loadlens.{name} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY operator ON loadlens.{name} TO loadlens_migrator "
            "USING(true) WITH CHECK(true)"
        )
    op.execute("INSERT INTO loadlens.platform_limits(singleton) VALUES(true)")
    op.execute("""CREATE FUNCTION loadlens.is_admin() RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
        SELECT EXISTS(SELECT FROM loadlens.profiles p JOIN loadlens.consents c ON c.profile_id=p.id
            WHERE p.id=loadlens.actor_id() AND role='admin' AND status='active' AND NOT minor
            AND deletion_requested_at IS NULL AND c.kind='self' AND c.version='v1') $$""")
    for name, query in VIEWS.items():
        op.execute(f"""CREATE VIEW loadlens.admin_{name} WITH (security_barrier=true)
            AS {query} WHERE loadlens.is_admin()""")
        op.execute(f"GRANT SELECT ON loadlens.admin_{name} TO loadlens_runtime")
    op.execute("""CREATE FUNCTION loadlens.protect_admin() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        BEGIN
          IF OLD.role='admin' AND OLD.status='active' AND OLD.deletion_requested_at IS NULL
             AND (TG_OP='DELETE' OR NEW.role<>'admin' OR NEW.status<>'active' OR
                 NEW.deletion_requested_at IS NOT NULL) THEN
            PERFORM pg_advisory_xact_lock(17170001);
            IF NOT EXISTS (SELECT FROM loadlens.profiles p JOIN loadlens.consents c ON
                p.id=c.profile_id
              WHERE p.id<>OLD.id AND role='admin' AND status='active' AND
                  deletion_requested_at IS NULL
              AND c.kind='self' AND c.version='v1') THEN
              RAISE check_violation USING CONSTRAINT='last_admin';
            END IF;
          END IF;
          IF TG_OP='DELETE' THEN RETURN OLD; END IF;
          RETURN NEW;
        END $$""")
    op.execute("""CREATE TRIGGER protect_admin BEFORE UPDATE OF
        role,status,deletion_requested_at OR DELETE
        ON loadlens.profiles FOR EACH ROW EXECUTE FUNCTION loadlens.protect_admin()""")
    op.execute("""CREATE FUNCTION loadlens.enforce_limits() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE caps loadlens.platform_limits;
        BEGIN
          SELECT * INTO caps FROM loadlens.platform_limits FOR SHARE;
          IF TG_TABLE_NAME='profiles' THEN
            IF caps.accounts IS NOT NULL THEN
              PERFORM pg_advisory_xact_lock(17170002);
              IF (SELECT count(*) FROM loadlens.profiles)>caps.accounts THEN
                RAISE check_violation USING CONSTRAINT='account_capacity';
              END IF;
            END IF;
          ELSIF caps.teams_per_coach IS NOT NULL THEN
            PERFORM FROM loadlens.profiles WHERE id=NEW.owner_id FOR NO KEY UPDATE;
            IF (SELECT count(*) FROM loadlens.teams WHERE owner_id=NEW.owner_id AND
                archived_at IS NULL)>caps.teams_per_coach THEN
              RAISE check_violation USING CONSTRAINT='coach_capacity';
            END IF;
          END IF;
          RETURN NEW;
        END $$""")
    for table in ("profiles", "teams"):
        op.execute(f"""CREATE TRIGGER enforce_limits AFTER INSERT ON loadlens.{table}
            FOR EACH ROW EXECUTE FUNCTION loadlens.enforce_limits()""")
    op.execute("""CREATE FUNCTION loadlens.admin_command(cmd text, target uuid, label text,
        ref uuid, amount integer, per_coach integer) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE actor uuid := loadlens.actor_id(); p loadlens.profiles;
        BEGIN
          IF NOT loadlens.is_admin() OR target=actor THEN RETURN false; END IF;
          IF cmd IN ('approve','reject','suspend','reactivate','guardian','review_deletion') THEN
            SELECT * INTO p FROM loadlens.profiles WHERE id=target FOR UPDATE;
            IF NOT FOUND THEN RETURN false; END IF;
            IF cmd='review_deletion' AND p.deletion_requested_at IS NOT NULL THEN
              INSERT INTO loadlens.deletion_reviews(profile_id) VALUES(target) ON
                  CONFLICT DO NOTHING;
              IF NOT FOUND THEN RETURN false; END IF;
            ELSIF p.role='admin' OR p.deletion_requested_at IS NOT NULL THEN RETURN false;
            ELSIF cmd IN ('approve','reject') AND p.status='pending_coach' AND p.role='athlete'
                AND NOT p.minor AND EXISTS(SELECT FROM loadlens.consents WHERE
                    profile_id=target AND kind='self' AND version='v1') THEN
              UPDATE loadlens.profiles SET role=CASE WHEN cmd='approve' THEN 'coach' ELSE
                  'athlete' END,
                status='active' WHERE id=target;
            ELSIF cmd='guardian' AND p.status='pending_guardian' AND p.minor AND ref IS NOT NULL
                AND EXISTS(SELECT FROM loadlens.consents WHERE profile_id=target AND
                    kind='assent' AND version='v1') THEN
              INSERT INTO loadlens.consents(profile_id,kind,version,evidence_ref)
                  VALUES(target,'guardian','v1',ref::text);
              UPDATE loadlens.profiles SET status='active' WHERE id=target;
            ELSIF cmd='suspend' AND p.status='active' THEN
              UPDATE loadlens.profiles SET status='disabled' WHERE id=target;
            ELSIF cmd='reactivate' AND p.status='disabled' AND EXISTS(
                SELECT FROM loadlens.consents WHERE profile_id=target AND version='v1'
                AND kind=CASE WHEN p.minor THEN 'guardian' ELSE 'self' END)
                AND (NOT p.minor OR EXISTS(SELECT FROM loadlens.consents WHERE
                    profile_id=target AND version='v1' AND kind='assent')) THEN
              UPDATE loadlens.profiles SET status='active' WHERE id=target;
            ELSE RETURN false; END IF;
          ELSIF cmd='limits' THEN
            IF amount<1 OR per_coach<1 THEN RETURN false; END IF;
            UPDATE loadlens.platform_limits SET accounts=amount, teams_per_coach=per_coach;
          ELSIF cmd='create_institution' THEN
            target:=gen_random_uuid();
            INSERT INTO loadlens.institutions VALUES(target,label,false);
          ELSIF cmd='rename_institution' THEN
            UPDATE loadlens.institutions SET name=label WHERE id=target AND NOT archived;
            IF NOT FOUND THEN RETURN false; END IF;
          ELSIF cmd='archive_institution' THEN
            PERFORM FROM loadlens.institutions WHERE id=target AND NOT archived FOR UPDATE;
            IF NOT FOUND OR EXISTS(SELECT FROM loadlens.institution_teams i JOIN
                loadlens.teams t ON t.id=i.team_id
                WHERE i.institution_id=target AND t.archived_at IS NULL) THEN RETURN false; END IF;
            UPDATE loadlens.institutions SET archived=true WHERE id=target;
          ELSIF cmd IN ('archive_team','team_limit','assign') THEN
            PERFORM FROM loadlens.teams WHERE id=target AND archived_at IS NULL FOR UPDATE;
            IF NOT FOUND THEN RETURN false; END IF;
            IF cmd='archive_team' THEN
              UPDATE loadlens.teams SET archived_at=clock_timestamp() WHERE id=target;
            ELSIF cmd='team_limit' THEN
              IF amount IS NULL OR amount<1 OR amount<(SELECT count(*) FROM
                  loadlens.team_memberships
                WHERE team_id=target AND status='active') THEN RETURN false; END IF;
              UPDATE loadlens.teams SET athlete_limit=amount WHERE id=target;
            ELSIF ref IS NULL THEN
              DELETE FROM loadlens.institution_teams WHERE team_id=target;
            ELSE
              PERFORM FROM loadlens.institutions WHERE id=ref AND NOT archived FOR SHARE;
              IF NOT FOUND THEN RETURN false; END IF;
              INSERT INTO loadlens.institution_teams VALUES(target,ref)
                ON CONFLICT(team_id) DO UPDATE SET institution_id=excluded.institution_id;
            END IF;
          ELSE RETURN false; END IF;
          INSERT INTO loadlens.admin_events
              VALUES(gen_random_uuid(),actor,cmd,target,clock_timestamp());
          RETURN true;
        END $$""")
    for fn in ("protect_admin()", "enforce_limits()", "is_admin()", COMMAND):
        op.execute(f"REVOKE ALL ON FUNCTION loadlens.{fn} FROM PUBLIC")
    for fn in ("is_admin()", COMMAND):
        op.execute(f"GRANT EXECUTE ON FUNCTION loadlens.{fn} TO loadlens_runtime")


def downgrade() -> None:
    for table in ("profiles", "teams"):
        op.execute(f"DROP TRIGGER enforce_limits ON loadlens.{table}")
    op.execute("DROP TRIGGER protect_admin ON loadlens.profiles")
    for name in VIEWS:
        op.execute(f"DROP VIEW loadlens.admin_{name}")
    for fn in (COMMAND, "protect_admin()", "enforce_limits()", "is_admin()"):
        op.execute(f"DROP FUNCTION loadlens.{fn}")
    for name in reversed(TABLES):
        op.execute(f"DROP TABLE loadlens.{name}")
