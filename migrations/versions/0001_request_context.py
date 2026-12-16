"""Provide a transaction-scoped actor ID for future row policies."""

from alembic import op

revision = "0001_request_context"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE FUNCTION loadlens.actor_id() RETURNS uuid
        LANGUAGE sql STABLE SECURITY INVOKER SET search_path = pg_catalog
        AS $$ SELECT NULLIF(current_setting('loadlens.actor_id', true), '')::uuid $$
    """)
    op.execute("REVOKE ALL ON FUNCTION loadlens.actor_id() FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION loadlens.actor_id() TO loadlens_runtime")


def downgrade() -> None:
    op.execute("DROP FUNCTION loadlens.actor_id()")
