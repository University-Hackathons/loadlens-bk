"""Versioned private coaching assessments anchored to invalidatable analytics."""

from alembic import op

revision = "0009_readiness"
down_revision = "0008_analytics"


def upgrade() -> None:
    op.execute("""CREATE TABLE loadlens.readiness_snapshots (
        athlete_id uuid, day date, calculation_version varchar, rule_version varchar,
        assessed_at timestamptz NOT NULL, valid_until timestamptz,
        payload jsonb NOT NULL,
        PRIMARY KEY (athlete_id,day,calculation_version,rule_version),
        FOREIGN KEY (athlete_id,day,calculation_version)
            REFERENCES loadlens.analytics_snapshots ON DELETE CASCADE,
        CHECK (valid_until IS NULL OR valid_until>assessed_at))""")
    op.execute("ALTER TABLE loadlens.readiness_snapshots ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE loadlens.readiness_snapshots FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY operator ON loadlens.readiness_snapshots TO loadlens_migrator
                USING (true) WITH CHECK (true)""")
    op.execute("""CREATE POLICY personal ON loadlens.readiness_snapshots TO loadlens_runtime
        USING (athlete_id=loadlens.actor_id() AND EXISTS (
            SELECT FROM loadlens.profiles p WHERE p.id=loadlens.actor_id()
            AND p.role='athlete' AND p.status='active' AND p.deletion_requested_at IS NULL
            AND (SELECT count(*) FROM loadlens.consents c WHERE c.profile_id=p.id
                AND c.version='v1' AND ((p.minor AND c.kind IN ('guardian','assent'))
                OR (NOT p.minor AND c.kind='self'))) = CASE WHEN p.minor THEN 2 ELSE 1 END))""")
    op.execute("""GRANT SELECT,INSERT,UPDATE(assessed_at,valid_until,payload)
        ON loadlens.readiness_snapshots TO loadlens_runtime""")


def downgrade() -> None:
    op.execute("DROP TABLE loadlens.readiness_snapshots")
