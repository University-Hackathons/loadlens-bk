# Synthetic LoadLens dataset

This generator is for a **dedicated local sandbox**. All people, consent records, assignments, check-ins, pain reports and weather observations are fictional. Readiness uses the existing **unvalidated demonstration rules**. No status establishes medical clearance. No network provider, push sender or Auth administration API is called.

## Provision once

Run from the backend root with Python 3.12, uv and PostgreSQL 16. Use an isolated local cluster with no existing LoadLens roles. The example uses port 5432 and a local PostgreSQL administrator via psql. Never point these commands at a live project.

```sh
uv sync --locked
createdb loadlens_demo
psql -X -v ON_ERROR_STOP=1 -d loadlens_demo -f scripts/bootstrap.sql
psql -X -v ON_ERROR_STOP=1 -d loadlens_demo -c '\password loadlens_migrator'
psql -X -v ON_ERROR_STOP=1 -d loadlens_demo -c '\password loadlens_runtime'
```

Choose one identity source before continuing.

- **Standalone database for inspection and automated tests.** Run `psql -X -v ON_ERROR_STOP=1 -d loadlens_demo -f scripts/demo_sandbox.sql`. This creates the repository's test Auth schema with deterministic UUIDs and 22 confirmed identity placeholders. It refuses an existing Auth schema. These placeholders have no passwords or sign-in capability.
- **Interactive application.** Use an isolated local Supabase Auth instance configured against this database with its own Auth schema and HTTPS issuer. Skip demo_sandbox.sql. As a local Auth operator create and confirm fictional adult users `coach01@loadlens.invalid`, `coach02@loadlens.invalid`, and `athlete01@loadlens.invalid` through `athlete20@loadlens.invalid`. Use unique temporary passwords in a password manager. Confirm via the local operator interface because the reserved domain cannot receive mail. Do not bootstrap profiles before seeding. Never insert directly into provider-managed Auth tables. Configure the existing runtime DATABASE_URL, SUPABASE_ISSUER and frontend Auth settings for this local instance as in [Auth](AUTH.md). Set LOADLENS_DEMO=1 on the demo frontend for its banner. The hosted Supabase default database and remote addresses are intentionally rejected by this generator.

Install the local-only access view and manifest. These objects are outside the app migration chain. The view exposes only the expected confirmed account handles and UUIDs to the offline migrator. Use a local secret manager or a private shell for the migrator connection. The following Bash example prompts without putting the password in shell history.

```bash
psql -X -v ON_ERROR_STOP=1 -d loadlens_demo -f scripts/auth_grants.sql -f scripts/demo_access.sql
export APP_ENV=development LOADLENS_DEMO=1
read -rsp 'Local URL-encoded migrator password ' demo_pass
echo
export DEMO_DATABASE_URL="postgresql+psycopg://loadlens_migrator:${demo_pass}@127.0.0.1:5432/loadlens_demo"
unset demo_pass
MIGRATION_DATABASE_URL="$DEMO_DATABASE_URL" uv run --locked alembic upgrade head
uv run --locked python -m app.jobs.demo seed
uv run --locked python -m app.jobs.demo examples
```

Keep migrator variables out of web processes. Use the default readiness thresholds and disable external delivery workers. For a fixed historical run use `seed --as-of 2025-06-10` on an empty sandbox. Without an explicit date the first run anchors to today in Asia/Colombo. Examples and older report dates stay pinned to that anchor. Choose today for live preview and dashboard demonstrations.

## Verify the data

```sh
psql -X -d loadlens_demo -c "SELECT role,count(*) FROM loadlens.profiles GROUP BY role"
psql -X -d loadlens_demo -c "SELECT p.display_name, r.payload->>'status' AS readiness, r.rule_version FROM loadlens.readiness_snapshots r JOIN loadlens.profiles p ON p.id=r.athlete_id WHERE day=(SELECT anchor FROM loadlens_demo.manifest) ORDER BY 1"
psql -X -d loadlens_demo -c "SELECT (SELECT count(*) FROM loadlens.training_logs) logs, (SELECT count(*) FROM loadlens.weekly_reports) summaries, (SELECT count(*) FROM loadlens.notifications) inbox"
```

Expect one Synthetic Demo Academy, two coaches, two squads of ten athletes, 860 actual logs across 63 completed local dates, four upcoming sessions, 88 previous-week summaries and 49 inbox entries before any user actions. Established athletes have 45 training days and 18 confirmed rest days. The short-history athlete has six completed dates. Check-ins include today except the deliberately missing submissions. Weekly reports cover four full Monday–Sunday weeks. Training load, wellness normalization, EWMA, readiness and report totals are calculated with the application code and database.

| Account | Demonstration |
| --- | --- |
| athlete01 | Stable load, no current indicators under default demo rules |
| athlete02 | Recent workload increase |
| athlete03 | Elevated workload plus worsening self-reported recovery |
| athlete04 | New member with insufficient history |
| athlete05 | Missed check-ins including today |
| athlete06 and athlete16 | Fictional active reports. Only athlete06 explicitly shares with coach01. Current pain-derived assessments are recomputed on demand and omitted from persistent snapshots |
| coach01 and coach02 | Cricket and athletics respectively. Open a previous complete week in reports and compare roster and assignment coverage |

- Sign in normally with verified demo accounts. Check GET /api/v1/auth/me and GET /api/v1/readiness/me. The current-day result can change after inputs change or the date rolls over.
- As coach01, POST the **preview** object from the examples command to /api/v1/planned-sessions/preview. It replaces tomorrow's plan in the simulation. Change duration or effort and inspect the first athlete's individual override. Planned loads stay separate from actuals.
- As athlete01, POST the **sync** object to /api/v1/sync/batch twice. The first submission imports yesterday's queued second session. The retry returns duplicate. This example remains unsubmitted until you send it.
- Use GET /api/v1/heat/assessment/history with the preview's team_id and venue_id. Look for Synthetic demo, one simulated provider outage and one illustrative hot hour. Both recommendations remain UNKNOWN without reviewed policy. Live forecast calls still use the normal weather provider.

## Reset and replay

```sh
uv run --locked python -m app.jobs.demo reset --confirm-synthetic-reset
uv run --locked python -m app.jobs.demo seed
```

Repeated seed and reset calls are safe no-ops for an unchanged dataset. A new date requires a reset. Reusing the same anchor and identity mapping reproduces scenario inputs, primary fixture UUIDs, notification IDs and calculated results. Database sequence values, operational audit IDs and insertion timestamps are server metadata.

Reset removes the registered profiles, their teams, dependent activity including interactive edits, and the synthetic institution. It keeps Auth users and the local setup. Stop writers and use fictional accounts exclusively. The job checks the opt-in, nonproduction environment, literal loopback endpoint, server and client addresses, database name, role, manifest, identity mapping, synthetic consent markers and exact profile/team/institution sets. Mixed or changed ownership aborts the transaction. Do not bypass a refusal. Use a fresh disposable cluster when ownership has changed.

For the full automated scenario use an empty standalone database called loadlens_demo_test with the same setup. Set TEST_DATABASE_URL and TEST_MIGRATION_DATABASE_URL to its runtime and migrator URLs, then run `uv run --locked pytest tests/test_demo.py tests/integration/test_demo.py`. Other test databases exercise the refusal path.
