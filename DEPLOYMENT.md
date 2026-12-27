# LoadLens production runbook

Run commands from the root of the backend repository at the reviewed release commit. Use a separate staging project first. All domains and role URLs below are templates. Never put a real password, token, project secret, private key or generated environment file in Git, screenshots, tickets, shell history or CI output.

## Approval and hosting choices

**Do not apply either Blueprint until the owner approves the Render and Supabase estimates.** Applying a Blueprint can create and bill resources immediately. Check the plan, region, data residency, build minutes, network transfer, email provider, storage, retention and backup costs in the target workspace before confirmation.

- [render.yaml](render.yaml) requests one paid Docker web instance in Singapore, 0.5 CPU and 512 MB, with one Uvicorn worker. This is a starting size. Check peak memory during large analytics requests before accepting traffic. Render Free sleeps after 15 idle minutes and has a workspace allowance of 750 hours per month. [Free service limits](https://render.com/docs/free) and [pricing](https://render.com/pricing).
- [render.jobs.yaml](render.jobs.yaml) is a separate opt-in Blueprint. Three paid cron jobs have a combined **minimum of USD 3/month** before additional usage or other services. Render charges for runtime with a USD 1 monthly minimum per cron service. Each service runs one instance at a time, delays overlapping scheduled starts and stops runs at 12 hours. Manually triggering during a run cancels it. No persistent disk or always-on worker is required. [Render cron jobs](https://render.com/docs/cronjobs).
- Budget for a dedicated Supabase project with monitored backups. Free projects can pause after a week of inactivity. Pro includes seven days of daily backup history. Verify the price and availability of optional point-in-time recovery (PITR) before selecting it. [Supabase plans](https://supabase.com/pricing) and [backups](https://supabase.com/docs/guides/platform/backups).
- If the jobs Blueprint is omitted, use an approved external scheduler with the same image, commands, variables and schedules below. Without one, background processing and physical purging are incomplete. HTTP traffic does not drive the scheduler.

## 1. Supabase

1. Select a project close to Render, subject to the institution's data-residency approval. Record its reference and project URL. Use the standard Supabase project domain for the issuer in these instructions.
2. In Authentication enable email confirmation, configure Site URL and explicit frontend redirect URLs for verification and password recovery, and configure [custom SMTP](https://supabase.com/docs/guides/auth/auth-smtp) before inviting users. In JWT signing keys use an active asymmetric ES256 or RS256 key. For an existing HS256 project follow [Supabase's rotation procedure](https://supabase.com/docs/guides/auth/signing-keys) first. Verify that the JWKS endpoint lists the active key. The API obtains public keys itself. No JWT signing secret, service role key or Auth admin key belongs in the web service.
3. In Database settings enable [SSL enforcement](https://supabase.com/docs/guides/platform/ssl-enforcement) and download the CA certificate. Use a trusted PEM bundle for the selected endpoint, including public CA roots if the pooler certificate needs them. Restrict database access to trusted operator hosts and the outbound addresses of the approved Render services. Keep loadlens and loadlens_identity out of the Data API exposed schemas.
4. In Connect copy the actual direct hostname or shared **session** pooler hostname. Use direct port 5432 for operator access where IPv6 is available. For IPv4 use session mode on 5432 and append .PROJECT_REF to each login. Do not infer the pooler host from the region. Transaction mode on 6543 is rejected. Session mode supports prepared statements and session connections. [Supabase connection methods](https://supabase.com/docs/guides/database/connecting-to-postgres).
5. On a fresh project only, use psql as the provisioning administrator. Replace the host, certificate path and user first. Check the returned project before executing the provisioning scripts. If objects already exist, review grants and ownership instead of repeating bootstrap. Keep distinct random passwords in the secret manager.

```bash
export PGHOST=db.PROJECT_REF.supabase.co PGPORT=5432 PGDATABASE=postgres PGUSER=postgres
# For the session pooler set PGHOST to the Connect hostname and PGUSER=postgres.PROJECT_REF
export PGSSLMODE=verify-full PGSSLROOTCERT=/absolute/path/supabase-ca.crt
psql -X -W -v ON_ERROR_STOP=1 -c '\conninfo'
psql -X -W -v ON_ERROR_STOP=1 -f scripts/bootstrap.sql
psql -X -W -v ON_ERROR_STOP=1 -f scripts/auth_grants.sql
psql -X -W -v ON_ERROR_STOP=1 -c '\password loadlens_runtime'
psql -X -W -v ON_ERROR_STOP=1 -c '\password loadlens_migrator'
unset PGHOST PGPORT PGDATABASE PGUSER PGSSLMODE PGSSLROOTCERT
```

Never apply tests/auth_schema.sql or the demo SQL scripts on Supabase. The identity helper requires a privileged owner that can read auth.users and auth.sessions. Stop on any grant error and resolve it with the project administrator. Never make runtime a schema owner or grant it BYPASSRLS. Treat the database credential as sensitive because the API binds the verified actor in a transaction-local setting. See [Auth provisioning](AUTH.md) for the separate administrator and deletion procedures.

## 2. Release and migrations

Protect the default branch and require the Backend checks / check job. CI uses disposable credentials and an empty PostgreSQL service. It verifies the committed uv.lock, compatibility, Ruff, mypy, Alembic round trip, Pytest, package build and Docker startup with an unavailable database. Preserve the lockfile in reviews. Only refresh with an intentional dependency update. The image installs the locked Python 3.12 production dependencies using uv 0.10.12.

Before each migration, record the release SHA, previous known-good SHA, current revision, backup time and restore contact. Rehearse with masked data. Prefer additive changes compatible with old web and job releases. Backfill separately and defer destructive cleanup until rollback compatibility is no longer needed. Pause jobs and writes for incompatible changes.

On a trusted, clean release runner without a local .env, use a masked operator URL from the secret manager with the runner's absolute CA path. Example direct URL format is `postgresql+psycopg://loadlens_migrator:ENCODED_PASSWORD@db.PROJECT_REF.supabase.co:5432/postgres?sslmode=verify-full&sslrootcert=/absolute/path/supabase-ca.crt`. Percent-encode credentials. For a session pooler use the username and hostname convention below. The following Bash subshell avoids putting the URL into the command line.

```bash
(
  set -eu
  set +x
  uv sync --locked --no-dev --python 3.12
  export APP_ENV=production
  read -rsp 'Migration URL: ' MIGRATION_DATABASE_URL
  echo
  export MIGRATION_DATABASE_URL
  .venv/bin/alembic heads
  .venv/bin/alembic current
  .venv/bin/alembic upgrade head
  .venv/bin/alembic current --check-heads
  .venv/bin/alembic check
)
```

Require a single reviewed head, successful execution and no unexpected model differences. Alembic verifies the effective role, uses NullPool, takes a transaction advisory lock and limits lock waits to five seconds. Investigate contention before retrying. The web server never runs DDL. Keep migrations separate from the Render pre-deploy environment to isolate credentials. Run production commands only after the migration gate succeeds. Never use CI's downgrade-to-base procedure on a populated environment.

## 3. Render settings

Create the following named environment groups in the same Render workspace before syncing. Restrict access to trusted operators. Use separate groups per environment. Do not link production groups to previews, forks or pull requests. [Render environment groups](https://render.com/docs/configure-environment-variables) and [Docker secret files](https://render.com/docs/docker-secrets).

| Group | Content | Access |
| --- | --- | --- |
| loadlens-production-runtime | Runtime variables below and secret file supabase-ca.crt | Web, schedule, deliver |
| loadlens-production-operator | MIGRATION_DATABASE_URL and secret file operator-ca.crt (copy of trusted CA bundle) | Schedule, deliver, retention |
| loadlens-production-push | Secret file loadlens-fcm.json with restricted Firebase messaging credentials | Deliver only |

Create the two operator groups only if enabling cron. The separate CA filenames avoid collisions. Render mounts files at /etc/secrets/. No environment group should redefine APP_ENV, PORT, DB_POOL_SIZE or FCM_CREDENTIALS_FILE. The Blueprint supplies job-specific settings.

Runtime group example for the shared session pooler, replacing every placeholder. Use the actual deployed frontend origin with no trailing slash or path. Enter the JSON array literally in Render.

```dotenv
DATABASE_URL=postgresql+psycopg://loadlens_runtime.PROJECT_REF:ENCODED_PASSWORD@POOLER_HOST:5432/postgres?sslmode=verify-full&sslrootcert=/etc/secrets/supabase-ca.crt
SUPABASE_ISSUER=https://PROJECT_REF.supabase.co/auth/v1
SUPABASE_AUDIENCE=authenticated
TEAM_FRONTEND_ORIGIN=https://app.example.org
CORS_ORIGINS=["https://app.example.org"]
MAX_REQUEST_BYTES=2097152
REQUESTS_PER_MINUTE=240
HEAT_POLICIES={}
```

Operator group value, using the independent operator password.

```dotenv
MIGRATION_DATABASE_URL=postgresql+psycopg://loadlens_migrator.PROJECT_REF:ENCODED_PASSWORD@POOLER_HOST:5432/postgres?sslmode=verify-full&sslrootcert=/etc/secrets/operator-ca.crt
```

For direct access remove the .PROJECT_REF suffix from each login and use db.PROJECT_REF.supabase.co. Check both endpoints with verify-full before release. Never disable certificate verification. Keep SUPABASE_DELETION_SECRET on an isolated offline machine only. The API rejects privileged job settings at startup. The operator role has broad data privileges. Protect scheduled job code and credentials as carefully as the migration runner. Rotate each credential independently and restart affected services.

The web pool allows three connections per instance with no overflow. Schedule and deliver each use one scoped and one operator connection, and retention uses one operator connection. Budget up to eight concurrent application connections with one web replica, plus three more during overlapping web deployments. Add headroom for migrations, Auth, other services and administrative access. Check project database and pooler limits before scaling. The API pre-pings pooled connections, recycles after 600 seconds, waits three seconds for a pool slot and sets UTC and a five-second statement timeout per transaction.

## 4. Render release

1. After explicit cost approval and a passing migration gate, open Render Dashboard → New → Blueprint, select the backend Git repository and reviewed branch, and set the Blueprint path to `render.yaml`. The repository root must contain Dockerfile, app and uv.lock. Review the service plan, existing environment group, region, commit and bill before applying. Disable automatic Blueprint syncing for controlled releases. Each service has auto-deploy off. Do not enable PR previews with production data. [Blueprint configuration](https://render.com/docs/blueprint-spec).
2. Docker starts `python -m app.production web` as UID 10001 with APP_ENV=production. Render supplies PORT (normally 10000). The process listens on 0.0.0.0 and emits JSON to stdout. Leave the Docker command and pre-deploy command empty on web. Render terminates public TLS. Use HTTPS for public requests. [Port binding](https://render.com/docs/web-services).
3. Check the actual Render hostname and run section 5. The web health check is /api/v1/ready. A broken connection, missing database objects or unsafe runtime role returns 503. /api/v1/health tests the process only. A database outage can cause Render to remove or restart instances. Check database status before restarting services. Readiness does not check JWKS, SMTP, FCM, weather or the exact revision. [Render health checks](https://render.com/docs/health-checks).
4. Once the API passes and the additional costs are approved, create a second Blueprint from the same repo and commit with path `render.jobs.yaml`. Verify all three Docker command overrides and their group assignments before applying. For future releases deploy the exact checked commit manually for web, smoke test, then update each job to that commit. Review Blueprint changes separately. [Render deploy controls](https://render.com/docs/deploys).

| Service | UTC cron | Command | Responsibility |
| --- | --- | --- | --- |
| loadlens-schedule | `*/15 * * * *` | `python -m app.production schedule` | Local-time reminders, red flags, nightly analytics and readiness, weekly reports |
| loadlens-deliver | `*/2 * * * *` | `python -m app.production deliver` | Up to 100 due deliveries per invocation |
| loadlens-retention | `17 20 * * *` | `python -m app.production retention` | Purge expired reports and old injury access records daily |

PostgreSQL stores job receipts, notifications and retry state. Triggered retries recheck authorization. The scheduler reevaluates current slots after downtime. Review missed historical periods separately. Avoid a second analytics cron. Delivery is at least once because a crash after provider acceptance can precede commit. The purge is repeatable. Never manually trigger an active Render job. See [notification operations](NOTIFICATIONS.md) and [privacy policy](INJURIES.md).

## 5. Read-only smoke checks

Use the actual URL shown by Render and the allowed frontend origin without trailing slashes. Use a dedicated confirmed account that has already completed onboarding for the authenticated check. Enter a short-lived Supabase access token at the hidden terminal prompt only. No response bodies containing profiles are printed.

```bash
export API_ORIGIN=https://YOUR-SERVICE.onrender.com
export FRONTEND_ORIGIN=https://app.example.org
curl -fsS "$API_ORIGIN/api/v1/health"
curl -fsS "$API_ORIGIN/api/v1/ready"
uv run --locked --no-dev --python 3.12 python scripts/smoke.py "$API_ORIGIN" "$FRONTEND_ORIGIN"
uv run --locked --no-dev --python 3.12 python scripts/smoke.py "$API_ORIGIN" "$FRONTEND_ORIGIN" --authenticated
```

Expect ok and ready, allowed preflight 200, unlisted preflight 400 without an origin grant, anonymous GET /api/v1/auth/me 401 with no-store and request ID, and authenticated GET 200 with a profile ID. Confirm a logged-out session is rejected. In staging check email verification, token refresh, consent and cross-team isolation, then observe a synthetic notification retry and a scheduled summary before production rollout.

For repeatable post-deploy checks, create a GitHub environment named production with variables API_ORIGIN and FRONTEND_ORIGIN. Limit it to the protected default branch and configure reviewers where supported. From Actions run Production smoke on that branch. It does not authenticate or deploy. Do not add database credentials or bearer tokens to this workflow.

## 6. Monitoring and incident response

- In Render configure workspace and service [failure notifications](https://render.com/docs/notifications) to the on-call recipient for unhealthy services, build/deploy failures, Blueprint sync failures and all cron failures. Test the route using a deliberate staging job configuration error. Never send real athlete data in a test alert.
- Use Render Metrics and Logs. Track memory, CPU, deploy restarts, request latency and status codes. Configure external probes for both endpoints at one-minute intervals. Investigate two consecutive failures. Configure your approved log monitor for process_failed, repeated 5xx, unusual 429 rates, and missing job_completed events for 30 minutes (schedule), 10 minutes (deliver) or 26 hours (retention). Tune these starting thresholds from observations.
- Request logs contain route templates, generated request IDs, status, duration and error class. Job errors report the job and exception class. Correlate X-Request-ID with the release SHA and UTC time. Keep raw payloads, URLs, tracebacks, SQL parameters, account IDs, credentials and private text out of alerts and log exports. No external error-reporting service is enabled automatically.
- Monitor Supabase connection counts, storage, query latency and backup freshness. Run the following aggregate query as the restricted offline operator. Investigate sustained overdue delivery or increases in failed totals even if cron exits successfully.

```sql
SELECT count(*) FILTER (WHERE state = 'pending' AND next_at <= now()) AS due,
       count(*) FILTER (WHERE state = 'failed') AS failed,
       now() - min(next_at) FILTER (WHERE state = 'pending' AND next_at <= now()) AS oldest_due
FROM loadlens.notification_delivery;
```

Per-process request budgets apply after JWT verification. Configure shared rate and size limits at the ingress, including pre-authentication traffic, and ensure direct-origin access cannot bypass any required controls. Production readiness rules remain unapproved and report insufficient data. Heat policies default to empty. Keep reviewed guidance disabled until separately authorized.

## 7. Backups, rollback and recovery

1. Assign a recovery owner. Agree maximum tolerable loss (RPO) and downtime (RTO) before launch. Daily backups can lose approximately a day of writes. Select a tighter approved PITR window when required. Under Supabase Database → Backups confirm the latest successful backup, retention and earliest recoverable timestamp daily and before every release. Stop risky releases if the recovery point is inadequate. Store release manifests, configuration, grants and credential references separately in access-controlled storage. Storage API object contents need their own backup. [Supabase backup scope and restoration](https://supabase.com/docs/guides/platform/backups).
2. For a bad application release, suspend affected cron services, stop further deployment and identify the last compatible release. In each affected Render service's Events select the known-good deploy and Rollback, or manually redeploy its reviewed Git SHA. Check environment groups, files, command and secret versions after rollback. Verify the schema remains compatible, repeat smoke checks and restore jobs. A [Render rollback](https://render.com/docs/rollbacks) does not revert PostgreSQL.
3. For a failed migration inspect the transaction outcome, revision and locks. Prefer a tested forward repair. Use a targeted Alembic downgrade only after data-loss review, explicit authorization and rehearsal on a restored copy. Never stamp over a failed migration.
4. For destructive corruption stop writes, suspend cron, preserve available evidence and obtain explicit approval of the recovery timestamp and data loss. Prefer an isolated restore for validation. For approved in-place recovery choose the verified daily snapshot or PITR point in Database → Backups, confirm the target project, then restore. The project is unavailable during restore and later writes can be lost.
5. Reset custom-role passwords after daily backup restoration, rotate affected secret groups and verify grants, RLS, Auth session validity, consent withdrawals and deletion requests. Reapply required privacy deletions before reopening access. Match the app SHA to the recovered revision and verify current heads. Reconcile queued notifications and offline receipts against the outage window before resuming delivery. Run the probes, validate aggregate counts and authenticated access, then resume web traffic and jobs in stages.
6. Rehearse restoration quarterly and before destructive schema work on an approved isolated project with outbound delivery disabled. Restrict access, record measured recovery times, confirm role isolation and backup usability, and securely retire the copy according to retention policy.
