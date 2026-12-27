# LoadLens backend

See the [Render and Supabase production runbook](DEPLOYMENT.md) for cost approval, secrets, migrations, cron services, smoke checks and recovery.

A Python 3.12 modular monolith with FastAPI, Pydantic v2, SQLAlchemy 2, psycopg 3 and PostgreSQL. See [team and squad management](TEAMS.md) for the team resources, membership rules and invitation flow. See the [Supabase and frontend contract](AUTH.md) for setup, onboarding, approval and deletion.
See [training session logging](TRAINING_LOGS.md) for the athlete and coach API, retry semantics and analytics recalculation.
See [daily wellness](WELLNESS.md) for local dates, scoring, retries and coach sharing.
See [sports-science analytics](ANALYTICS.md) for calculation rules, rest days, snapshots and the nightly job.
See [readiness assessments](READINESS.md) for coaching flags, evidence requirements, configuration and production restrictions.

## Start locally without Docker

Run commands from `loadlens-bk` with [uv](https://docs.astral.sh/uv/) installed. The lockfile pins the environment. A database is optional for liveness, documentation and unit tests.

```sh
uv sync --locked --python 3.12
cp -n .env.example .env
chmod 600 .env
uv run --locked uvicorn app.main:create_app --factory --reload --no-access-log
```

Visit [Swagger UI](http://127.0.0.1:8000/docs) or [OpenAPI JSON](http://127.0.0.1:8000/openapi.json). In a second terminal, check the probes.

```sh
curl -i http://127.0.0.1:8000/api/v1/health
curl -i http://127.0.0.1:8000/api/v1/ready
```

| GET path | Healthy response | Dependency |
| --- | --- | --- |
| `/api/v1/health` | 200 `{"status":"ok"}` | Process only |
| `/api/v1/ready` | 200 `{"status":"ready"}` | Live PostgreSQL transaction, baseline function and runtime security checks |

With the placeholder URL, readiness returns 503. Configure a database below, migrate it, then restart the server. A failed readiness probe should remove the instance from traffic. Use liveness for restarts.

Application errors use a stable code and a server-generated request ID, e.g. `{"code":"service_unavailable","request_id":"…"}`. Match it to `X-Request-ID` and UTC JSON logs. Request bodies, raw paths, query strings, cookies, headers, SQL parameters and exception messages are excluded. Keep access logs off and configure proxies to omit sensitive values too. Clients can localize codes and display UTC timestamps in `Asia/Colombo`.

## Configuration

Process variables override the local `.env`. Never put secrets in Git, frontend variables, image layers or command history.

| Variable | Use |
| --- | --- |
| `APP_ENV` | `development` by default, `test`, or `production`. Explicitly use `production` in deployments. |
| `DATABASE_URL` | Required by the API. Must use the `loadlens_runtime` login. |
| `DB_POOL_SIZE` | Connections per API or scheduler process (1–20, default 5). No overflow. Render uses 3 for web and 1 per job. |
| `MIGRATION_DATABASE_URL` | Required by online Alembic commands. Supply the `loadlens_migrator` login only to isolated migration and offline operator jobs. |
| `CORS_ORIGINS` | JSON array of exact frontend origins, e.g. `["https://app.example.org"]`. Defaults to `[]`. Production requires HTTPS and must include TEAM_FRONTEND_ORIGIN. Paths, wildcards and trailing slashes are rejected. GET, POST, PATCH and DELETE without cookie credentials. |
| `FREE_TEAM_ATHLETE_LIMIT` | New free teams inherit this positive integer (default 25). Existing limits remain unchanged. |
| `TEAM_FRONTEND_ORIGIN` | Public frontend origin for invitation links. Defaults to `http://localhost:3000`. Set an explicit HTTPS origin in production. |
| `SUPABASE_ISSUER`, `SUPABASE_AUDIENCE` | Project Auth URL and audience (default `authenticated`). Required for protected calls. |
| `SUPABASE_DELETION_SECRET` | Offline deletion process only. Never inject into the API or frontend. |
| `TEST_DATABASE_URL`, `TEST_MIGRATION_DATABASE_URL` | Process-only URLs for disposable local PostgreSQL integration tests. |

Both URL settings accept `postgresql://` and `postgresql+psycopg://`. Percent-encode credentials. Remote connections and all production connections require `sslmode=verify-full` and `sslrootcert`.

## Prepare PostgreSQL

### Local development

For an isolated developer database without Supabase, use a fresh local PostgreSQL cluster (tested on 16) with `createdb` and `psql`. The following commands assume a local administrator named `postgres`. Adjust the connection parameters to match the cluster.

```sh
createdb -h 127.0.0.1 -U postgres loadlens
psql -h 127.0.0.1 -U postgres -d loadlens -v ON_ERROR_STOP=1 -f scripts/bootstrap.sql -f tests/auth_schema.sql -f scripts/auth_grants.sql
psql -h 127.0.0.1 -U postgres -d loadlens -c '\password loadlens_runtime'
psql -h 127.0.0.1 -U postgres -d loadlens -c '\password loadlens_migrator'
```

This local setup uses a provider fixture for migration testing. Never run tests/auth_schema.sql in Supabase. For real authentication use a dedicated Supabase project. Choose distinct passwords at the prompts and update both local URLs in `.env`. The one-time administrator script creates cluster-wide logins and a private `loadlens` schema. If the roles already exist, review the existing grants and provision only the schema in the additional database. Never rerun role creation blindly.

### Supabase

1. Use a dedicated project per environment. In **Connect**, select the direct endpoint for this long-running service and migrations. If the network is IPv4-only, use the shared **session** pooler for runtime with the exact dashboard host and `loadlens_runtime.PROJECT_REF` username. This configuration targets direct or session connections on port 5432. See [Supabase connection modes](https://supabase.com/docs/guides/database/connecting-to-postgres).
2. Enable [SSL enforcement](https://supabase.com/docs/guides/platform/ssl-enforcement), restrict network access to deployment and migration hosts, and download the project CA from Database Settings. Mount the appropriate trusted CA bundle read-only. Verify the certificate and hostname for the chosen endpoint. Keep verification enabled even if the server requires encryption.
3. Connect once as the project provisioning administrator. Use the direct host with `psql`, replacing the example values below. Review [scripts/bootstrap.sql](scripts/bootstrap.sql) before running it on a fresh project. Set different randomly generated passwords using the interactive prompts and save them in separate secret-store entries. Keep the private schema out of Supabase Data API exposed schemas.

```sh
export PGHOST=db.PROJECT_REF.supabase.co PGPORT=5432 PGDATABASE=postgres
export PGSSLMODE=verify-full PGSSLROOTCERT=/absolute/path/supabase-ca.crt
psql -U postgres -W -v ON_ERROR_STOP=1 -f scripts/bootstrap.sql
psql -U postgres -W -v ON_ERROR_STOP=1 -f scripts/auth_grants.sql
psql -U postgres -W -c '\password loadlens_runtime'
psql -U postgres -W -c '\password loadlens_migrator'
unset PGHOST PGPORT PGDATABASE PGSSLMODE PGSSLROOTCERT
```

4. Configure these URL **templates** separately. Use each process's actual mount path. The API must never receive the administrator, migration or Supabase service-role credentials. Rotate credentials independently and restart affected pools after rotation.

```dotenv
DATABASE_URL=postgresql+psycopg://loadlens_runtime:ENCODED_RUNTIME_PASSWORD@db.PROJECT_REF.supabase.co:5432/postgres?sslmode=verify-full&sslrootcert=/run/secrets/supabase-ca.crt
MIGRATION_DATABASE_URL=postgresql+psycopg://loadlens_migrator:ENCODED_MIGRATOR_PASSWORD@db.PROJECT_REF.supabase.co:5432/postgres?sslmode=verify-full&sslrootcert=/run/secrets/supabase-ca.crt
```

5. Apply migrations once in a release job, then launch the API and check readiness. Each worker has up to five connections with no overflow. Budget workers and replicas against the project connection limit.

### Migrations

```sh
uv run --locked alembic upgrade head
uv run --locked alembic current
uv run --locked alembic check
```

Alembic uses a separate, unpooled engine. For existing installations run [scripts/auth_grants.sql](scripts/auth_grants.sql) once as the project administrator before applying `0002_accounts`. This revision adds profiles, consents, ownership policies and a live session check. The first revision installs `loadlens.actor_id()` and restricts its execution. Alembic tracks revisions in `loadlens.alembic_version`. Startup never applies DDL. For future changes, import models into `migrations/env.py` and run `uv run --locked alembic revision --autogenerate -m "describe change"`. Review generated SQL and explicitly add grants and policies. Autogeneration is limited to `loadlens` and does not verify policy correctness.

## Authorization and row security

- The migrator owns schema objects. The runtime login starts with schema usage and access to the actor helper. Never grant it membership in other roles, ownership, DDL, `TRUNCATE`, or blanket table access. Review existing `PUBLIC` grants and privileged views or functions separately. [PostgreSQL row security](https://www.postgresql.org/docs/current/ddl-rowsecurity.html) cannot constrain superusers or `BYPASSRLS` roles. Owners ordinarily bypass policies and can change them even with forced RLS.
- Each runtime transaction checks the actual login and effective role, dangerous role flags, memberships, schema creation rights, owned relations, RLS flags on tables with runtime DML grants and residual actor context. This guard cannot prove that a policy enforces the correct permissions. Review and test each policy using the restricted login.
- Protected handlers use `RequestSession` for active, consented profiles. Apply `require_roles` and `require_owner` to restricted operations. See [AUTH.md](AUTH.md).
- After JWT verification, the session binds the verified UUID with parameterized [transaction-local set_config](https://www.postgresql.org/docs/current/functions-admin.html). Missing context gives SQL NULL. The dependency commits or rolls back before responding. Services must not manually commit or change the actor. A database login can set custom settings itself. Treat RLS as defense in depth, protect the runtime secret, parameterize SQL and enforce authorization in the API too.
- In the same migration as each protected table, enable and force RLS, scope grants to necessary operations and add restrictive predicates for reads and writes. Test absent identity, cross-user access, writes and connection reuse. The following example assumes an owner-only table and is illustrative. No such table is deployed.

```sql
ALTER TABLE loadlens.example ENABLE ROW LEVEL SECURITY;
ALTER TABLE loadlens.example FORCE ROW LEVEL SECURITY;
CREATE POLICY owner_access ON loadlens.example TO loadlens_runtime
  USING (owner_id = loadlens.actor_id())
  WITH CHECK (owner_id = loadlens.actor_id());
GRANT SELECT, INSERT ON loadlens.example TO loadlens_runtime;
```

## Checks and test database

```sh
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked mypy
uv run --locked pytest -m 'not integration'
uv build
```

For the full suite use a **disposable, separate PostgreSQL cluster**. Tests temporarily change schema privileges and create and drop a policy probe table. They require a loopback host and a database ending in `_test`. Never run them against shared data. The following example uses PostgreSQL 16 on port 55432. Use the disposable credentials below only for this isolated test environment.

```sh
createdb -h 127.0.0.1 -p 55432 -U postgres loadlens_test
psql -h 127.0.0.1 -p 55432 -U postgres -d loadlens_test -v ON_ERROR_STOP=1 \
  -f scripts/bootstrap.sql -f tests/auth_schema.sql -f scripts/auth_grants.sql \
  -c "ALTER ROLE loadlens_runtime PASSWORD 'ci-runtime'" \
  -c "ALTER ROLE loadlens_migrator PASSWORD 'ci-migrate'"
export TEST_DATABASE_URL=postgresql+psycopg://loadlens_runtime:ci-runtime@127.0.0.1:55432/loadlens_test
export TEST_MIGRATION_DATABASE_URL=postgresql+psycopg://loadlens_migrator:ci-migrate@127.0.0.1:55432/loadlens_test
MIGRATION_DATABASE_URL="$TEST_MIGRATION_DATABASE_URL" uv run --locked alembic upgrade head
uv run --locked pytest
```

Without `TEST_DATABASE_URL`, PostgreSQL tests skip. GitHub Actions provisions its own PostgreSQL service and runs lint, formatting, strict types, migrations, tests and the distribution build.

## Deployment

After injecting production environment variables and applying migrations, start the service from the repository root.

```sh
uv sync --locked --no-dev
uv run --locked --no-dev uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8000 --no-access-log
```

The optional image runs as UID 10001. Pass only runtime variables to the service. These commands assume exported `DATABASE_URL`, `SUPABASE_ISSUER`, `TEAM_FRONTEND_ORIGIN` and `CORS_ORIGINS`, and an absolute host path in `CA_FILE` readable by that UID.

```sh
docker build -t loadlens-backend .
docker run --rm -p 127.0.0.1:8000:8000 -e APP_ENV=production -e DATABASE_URL -e SUPABASE_ISSUER -e TEAM_FRONTEND_ORIGIN -e FREE_TEAM_ATHLETE_LIMIT -e CORS_ORIGINS \
  --mount "type=bind,src=$CA_FILE,dst=/run/secrets/supabase-ca.crt,readonly" loadlens-backend
```

## Layout

- `app/main.py` creates the app, manages lifespan and disposes the pool.
- `app/core/` contains configuration, safe errors and logging.
- `app/api/v1/` registers versioned routers. Shared FastAPI dependencies live in `app/api/dependencies/`.
- `app/db/` provides SQLAlchemy metadata and transactional sessions. `migrations/` holds Alembic revisions.
- `app/modules/`, `app/jobs/` and `app/integrations/` reserve domain, job and adapter boundaries within the same service.
- `tests/` contains httpx API tests, configuration checks and PostgreSQL integration fixtures.

## Athlete dashboard

GET `/api/v1/dashboard/athlete` uses the signed-in athlete's verified identity, active profile and current consent. No athlete or team parameter is needed. The response uses `Cache-Control: no-store`. Use the current migration head and existing environment variables.

| Field | Meaning |
| --- | --- |
| profile, memberships | Profile summary and all active memberships in unarchived teams, sorted by name then team ID |
| readiness | Current [readiness assessment](READINESS.md), including evidence limitations, rule maturity and expiry |
| wellness_today | Athlete-local date and check-in completion. False means no entry for this date |
| recent_training_logs | Up to five sessions, newest first, excluding notes and sync keys |
| weekly_training_load | Rolling seven-day load including today. A missing date gives insufficient_data and a null value |
| analytics, trends | Today's [analytics](ANALYTICS.md) and 14 local dates of acute EWMA, chronic EWMA and wellness scores in ascending order |
| logging_completeness | Training and wellness percentages over seven dates through today |
| upcoming_sessions | Up to five future assigned sessions, earliest first. An empty list means none are scheduled |
| unread_notification_count | Status available with the current visible unread count in value |

The dashboard shares the readiness evidence window with analytics, trends and wellness completion. Readiness uses completed training days through yesterday. Today's dashboard metrics are provisional. Memberships, recent logs and upcoming sessions each use one projected query. No team roster, session notes or wellness notes are loaded for previews.

To verify locally, authorize an athlete in [Swagger UI](http://127.0.0.1:8000/docs), read the dashboard, submit today's wellness check and read again. Confirm that wellness_today.completed changes and readiness matches GET /api/v1/readiness/me. An anonymous request returns 401 and a coach request returns 403.

## Coach squad dashboard

Apply migration `0010_coach_risk` with the existing migration credentials before starting the updated runtime. No new settings are required.

```sh
uv run --locked alembic upgrade head
uv run --locked uvicorn app.main:create_app --factory --reload --no-access-log
```

Use a verified coach bearer token. All paths below are relative to
`/api/v1/teams/{team_id}/dashboard`. Each request checks the active team's owner.
Only active athletes with current consent appear, including in historical queries.

| Method | Path | Result |
| --- | --- | --- |
| GET | base or `/counts` | Counts for all four statuses, pending flags, gaps, average coverage |
| GET | `/athletes` | Summary and priority-ordered readiness page |
| GET | `/compliance` | Check-in and training coverage page without individual scores |
| GET | `/athletes/{athlete_id}` | Readiness, daily analytics, permitted wellness scores or null, 14-day trends and latest 25 coaching events |
| GET | `/athletes/{athlete_id}/history` | Reconstructed readiness for local dates `[start, until)`, default 28 days, maximum 90 |
| POST | `/athletes/{athlete_id}/review` | Mark an AMBER or RED flag reviewed and leave it pending |
| POST | `/athletes/{athlete_id}/acknowledge` | Mark a flag reviewed and acknowledged without changing readiness |
| GET, POST | `/athletes/{athlete_id}/actions` | Page through events newest first or append a training adjustment or follow-up |

The overview, counts, athlete list and compliance accept `status`, case-insensitive literal `name`, `date=YYYY-MM-DD`, `missing_check_in` and `missing_training`. The individual detail also accepts `date`. Omit the date to use each athlete's local today. An explicit date must have begun for all athletes in scope. Pages accept `limit` (1–100, default 25) and `offset` (0–100000). `squad_size` counts active team memberships. Readiness rows and status counts cover athletes who are eligible for review. `total` and aggregate fields reflect filters before pagination. Priority is RED, AMBER, INSUFFICIENT_DATA, GREEN, then pending first within each status, name and UUID.

Coverage uses the readiness engine's previous 28 completed local training days and previous seven wellness days. Shared rest counts as logged. Daily gaps use the selected date, which may still be in progress. An absent or unshared check-in is always `missing_or_private`. Only team-visible training, shared rest and explicitly shared wellness scores enter these calculations. Personal snapshots and athlete notes stay private. An empty squad returns zero counts and null coverage. Demonstration rules remain unvalidated. Production returns insufficient data until reviewed rules are available. GREEN never establishes medical clearance.

For review and acknowledgement send `{"day":"2026-04-03","flag_id":"<flag_id from the athlete row>"}` using the row's readiness day. The server recomputes the flag from team, membership period, rule version and assessment evidence. Repeating the same operation returns the original event. A stale or mismatched identifier returns 409. Refresh before retrying. For actions send, for example, `{"kind":"adjustment","note":"Reduce practice duration","follow_up_date":"2026-04-04"}`. Use `follow_up` for subsequent notes. Notes require 1–1000 trimmed characters. The follow-up date is optional. Keep sensitive observations out of coach notes.

Events are append-only for the runtime role. Forced RLS limits them to the recording owner and current membership period. Leaving hides prior events even after rejoining. Team or linked profile deletion cascades to these records. No endpoint grants coaches correction rights over athlete logs. The event index supports team and athlete timelines, the unique flag key prevents duplicate decisions, and the rest index supports team and date filtering. Observation queries are batched across athletes. Ranking evaluates matching athletes before slicing the page, so CPU cost grows with roster size and uninterrupted training history.

To verify in [Swagger UI](http://127.0.0.1:8000/docs), open an owned team's roster, filter by name and compare the visible athlete count with `/counts` using the same filters. Acknowledge a demonstration flag twice and confirm one action ID and unchanged readiness. Switch to another coach and verify 404. Run the integration suite with the disposable database setup above and `uv run --locked pytest tests/integration/test_coach_risk.py`.

## Venue heat advisor

See [HEAT.md](HEAT.md) for the Open-Meteo integration, forecast and assessment API, reviewed policy settings and verification steps. Apply migration `0011_heat` before starting the updated service.

## Coach training planner

Apply migration `0012_planner` before startup. See [PLANNER.md](PLANNER.md) for the calendar, assignments, hypothetical loads, venue heat, coaching adjustments and verification steps.

## Private pain reports

See [Injury reporting](INJURIES.md) for the consent and sharing contract, current readiness signal, urgent guidance sources and required daily purge.

## Notifications

[Notification contract and deployment](NOTIFICATIONS.md) covers the inbox, push opt-in, Firebase configuration and two independent scheduled worker commands. The scheduler includes nightly analytics and readiness. It supersedes the standalone analytics cron.

## Offline synchronization

See [batch synchronization](SYNC.md) for versioned training and wellness submissions, queue ownership, conflict handling, examples and retry behavior. Migration 0015 requires no new environment variables.

## Localization

See [backend localization](LOCALIZATION.md) for saved language preferences, notification templates, structured explanations, stable errors and the safety translation review checklist.

## Reporting

See [athlete and squad reports](REPORTS.md) for API filters, compliance denominators, pilot measures, audited exports and weekly generation.

## Administration

See [platform administration](ADMIN.md) for restricted provisioning, review queues, limits, audit records and the privacy boundary.

## Synthetic training demo

See [local demo setup and verification](DEMO.md) for the deterministic 22-account generator, sample preview and offline requests, and guarded reset.

## Request limits and audit

The [backend audit](audit/README.md) includes test results, coverage, migration checks and remaining risks.

- MAX_REQUEST_BYTES defaults to 2097152 (2 MiB). Oversized declared bodies or streamed JSON reads return HTTP 413 with code `request_entity_too_large`. Keep sync requests within both the byte limit and the 50-record limit.
- REQUESTS_PER_MINUTE defaults to 240 per verified subject per API worker. A fixed 60-second window starts with the first verified request. Token refresh uses the same budget. On HTTP 429 (`too_many_requests`), honor Retry-After in seconds before retrying. Each worker keeps at most 100,000 current windows and rejects new subjects while full. Restarting a worker clears its counters.
- Set a shared ingress limit across replicas, including unauthenticated requests and JWKS traffic. Bound request headers, body size and read time at the proxy. Do not log bearer tokens, raw URLs or request bodies. CORS exposes X-Request-ID, Retry-After and X-Total-Count to listed origins.
