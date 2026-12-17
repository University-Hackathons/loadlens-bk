"""Allow current team participants to see only their active coach's name."""

from alembic import op

revision = "0004_team_coach"
down_revision = "0003_teams"


def upgrade() -> None:
    op.execute("""
        CREATE FUNCTION loadlens.team_coach_name(tid uuid) RETURNS varchar
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
            SELECT p.display_name
            FROM loadlens.teams t JOIN loadlens.profiles p ON p.id=t.owner_id
            WHERE t.id=tid AND t.archived_at IS NULL
              AND p.role='coach' AND p.status='active' AND p.deletion_requested_at IS NULL
              AND (t.owner_id=loadlens.actor_id() OR EXISTS (
                  SELECT FROM loadlens.team_memberships m
                  WHERE m.team_id=tid AND m.status='active'
                    AND m.athlete_id=loadlens.actor_id()))
        $$
    """)
    op.execute("REVOKE ALL ON FUNCTION loadlens.team_coach_name(uuid) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION loadlens.team_coach_name(uuid) TO loadlens_runtime")


def downgrade() -> None:
    op.execute("DROP FUNCTION loadlens.team_coach_name(uuid)")
