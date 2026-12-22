"""Version all log writes and acknowledge offline mutations atomically."""

from alembic import op

revision = "0015_sync"
down_revision = "0014_notifications"


def upgrade() -> None:
    op.execute("""CREATE FUNCTION loadlens.version_log() RETURNS trigger
        LANGUAGE plpgsql SET search_path=pg_catalog AS $$
        BEGIN
            IF TG_OP='INSERT' THEN
                NEW.version:=1;
            ELSE
                NEW.version:=OLD.version+1;
                NEW.updated_at:=clock_timestamp();
            END IF;
            RETURN NEW;
        END $$""")
    op.execute("REVOKE ALL ON FUNCTION loadlens.version_log() FROM PUBLIC")
    for table in ("training_logs", "wellness_logs"):
        op.execute(f"""ALTER TABLE loadlens.{table}
            ADD version integer NOT NULL DEFAULT 1 CHECK (version>0)""")
        op.execute(f"""CREATE TRIGGER version_log BEFORE INSERT OR UPDATE ON loadlens.{table}
            FOR EACH ROW EXECUTE FUNCTION loadlens.version_log()""")
    op.execute("""CREATE TABLE loadlens.sync_receipts (
        athlete_id uuid REFERENCES loadlens.profiles(id) ON DELETE CASCADE,
        kind varchar CHECK (kind IN ('training','wellness')),
        idempotency_id uuid,
        digest varchar NOT NULL,
        record_id uuid NOT NULL,
        version integer NOT NULL CHECK(version>0),
        client_timestamp timestamptz NOT NULL,
        processed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        PRIMARY KEY(athlete_id,kind,idempotency_id))""")
    op.execute("ALTER TABLE loadlens.sync_receipts ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE loadlens.sync_receipts FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY operator ON loadlens.sync_receipts TO loadlens_migrator
        USING(true) WITH CHECK(true)""")
    op.execute("""CREATE POLICY owner ON loadlens.sync_receipts TO loadlens_runtime
        USING (athlete_id=loadlens.actor_id() AND EXISTS (
          SELECT FROM loadlens.profiles p WHERE p.id=loadlens.actor_id()
            AND p.role='athlete' AND p.status='active' AND p.deletion_requested_at IS NULL))""")
    op.execute("GRANT SELECT,INSERT ON loadlens.sync_receipts TO loadlens_runtime")


def downgrade() -> None:
    op.execute("DROP TABLE loadlens.sync_receipts")
    for table in ("training_logs", "wellness_logs"):
        op.execute(f"DROP TRIGGER version_log ON loadlens.{table}")
        op.execute(f"ALTER TABLE loadlens.{table} DROP COLUMN version")
    op.execute("DROP FUNCTION loadlens.version_log()")
