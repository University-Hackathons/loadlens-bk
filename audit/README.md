# LoadLens backend audit

Scope covers the backend working tree based on 92419f2, including the request controls added during review. The comparison uses the supplied *LoadLens – Blind Bandits* proposal, the backend Markdown contracts and generated OpenAPI (97 operations). This is a source review and local integration exercise. It does not certify a deployed system or validate health guidance.

## Evidence

See [run summary](summary.md), [initial run](initial.txt), [full rerun](pytest.txt), [JUnit](pytest.xml), [wellness repetitions](sharing.txt), [coverage with missed lines and branches](coverage.txt), [coverage JSON](coverage.json), [migration log](migrations.txt), [build and checks](quality.txt), [query plan](plan.txt) and [dependency scan](dependencies.json).

## Findings and changes

- **Request size**. Field constraints applied after body decoding. Added MAX_REQUEST_BYTES (default 2 MiB) in app/core/limits.py with early Content-Length rejection and a byte counter on ASGI reads. Both oversized JSON paths have regression tests. This bounds accepted payloads, not peak memory, network reads or parsing time.
- **Rate limiting**. Added REQUESTS_PER_MINUTE (default 240) after signature and claim verification and before profile/database access. A lock protects per-worker windows keyed by UUID. Tests cover renewed tokens, independent accounts, 429 and window expiry. These defaults are operational choices pending load testing.
- **CORS and responses**. Exposed X-Total-Count for browser pagination and Retry-After for backoff alongside the request ID. Preserved the explicit origin list and allowed methods. Documented 413 and 429 in OpenAPI. No paths, database schema, roles or dependency versions changed.
- **Intermittent wellness result**. In the initial suite test_sharing received an empty owner result immediately after an explicit share. The isolated run passed. The view requires active membership, a share timestamp at least as recent as membership, current consent and active profiles. The initial failure provides no evidence identifying which condition failed. Keep all restrictions in place. Capture predicate booleans and transaction ordering on synthetic data if it recurs.

## Proposal and contract trace

Test file names refer to tests/ and tests/integration/. The matrix describes exercised behaviors and boundaries, not exhaustive input coverage.

| Area | Evidence and boundary |
| --- | --- |
| Health and docs | test_health covers liveness, readiness, structured errors, route inventory and CORS. The OpenAPI inspection found no default HTTPValidationError schema on operations. Client rendering and mobile response times remain unmeasured. |
| Supabase and accounts | test_auth and test_accounts exercise signed JWT rejection, protected routes, session matching, duplicate provisioning, approvals and deletion. Verification restricts algorithm and key, issuer, audience, expiry, subject, session and authenticated role. Application roles come from profiles. Local auth tables stand in for Supabase. |
| Teams and dashboards | test_teams checks foreign resources, code lifecycle and concurrent seat and duplicate joins. test_dashboard and test_coach_risk cover personal and owner-scoped views, squad filtering, review and adjustment workflows. Team context stays explicit. |
| Actual logs | test_training_input, test_training_history, test_wellness_scores and test_wellness_history cover duration × RPE, same-day logs, ranges, edit permissions, score direction, midnight and sharing. Private notes are excluded from the coach projection. See intermittent finding above. |
| Analytics | test_analytics and test_analytics_api cover EWMA, rest versus missing, snapshots and changes. Numerical checks include 4096 × (3/4)^6 = 729, ratio 43/36 and week 0…6 with population SD 2, monotony 1.5 and strain 31.5. These verify the selected conventions in ANALYTICS.md. |
| Readiness | test_readiness and test_readiness_api exercise combined flags, evidence gaps, versioning and history. Demo rules are unvalidated. Production has no reviewed release and returns INSUFFICIENT_DATA. ACWR does not independently determine a flag. |
| Weather and planning | test_heat, test_heat_api and test_planner cover missing/stale provider data, overrides, projections, cancellations and separation of actual loads. The planner keeps heat and readiness separate per the later contract. The shade heat index is distinct from WBGT. No reviewed venue policy ships by default. Missing evidence yields UNKNOWN unless closure applies. |
| Pain reports | test_injuries checks private access, sharing, acknowledgement, lifecycle and readiness integration. No return-to-play clearance follows from these records. |
| Offline and language | test_sync checks receipt replay, stale versions, deleted logs, account scope and mixed batches. test_localization exercises preference and templates. Device persistence, real disconnects and native-speaker review remain external. |
| Notifications | test_notifications covers scheduling, opt-out, retries, invalid devices and coalescing. Fake delivery does not verify a browser service worker or actual FCM delivery. |
| Reports and export | test_reporting covers empty ranges, assignment-based compliance, privacy and CSV access. Each due assignment expects a log and each distinct due athlete-day expects one check-in. Two assignments with one linked log and one visible check-in yield 2/3. Private entries are unobservable to coaches. Export audit records are separate from report contents. |
| Admin and demo | test_admin covers restricted views, status changes, limits and concurrent last-admin protection. test_demo uses the dedicated local sandbox for repeat seeding, examples and reset. Normal CI's loadlens_test database only exercises refusal of demo reset. |

The proposal's compliance and usability targets are evaluation goals. Coach actions and documented red-flag adjustments are proxies under REPORTS.md. The tests establish neither pilot adoption nor injury reduction. Prior-season exposure, days lost and SUS need real collected evidence. No synthetic outcome should enter pilot statistics.

## Security and operations review

| Area | Observation | Follow-up |
| --- | --- | --- |
| SQL and object access | SQLAlchemy expressions and bound SQL parameters carry request values in reviewed paths. Dynamic fragments in admin pagination and account and notification jobs come from fixed internal choices. Owner checks, scoped views, consent and membership checks supplement RLS. | Preserve static fragment allowlists. Repeat role and foreign-ID tests whenever adding a projection, mutation or export. No live penetration testing was performed. |
| Database trust | On local PostgreSQL 16.2, 38/38 ordinary application tables had enabled and forced RLS. Both roles lack superuser, BYPASSRLS and role creation. app/db/session.py checks runtime state on transaction begin and sets a transaction-local actor. The migrator has broad operator policies. Definer functions and owner views are privileged boundaries. | Before deployment, compare actual Supabase grants, role memberships, view owners and pooler behavior. Actor context trusts the API. A party holding the database credential can set a session variable. Keep operator credentials out of API processes. |
| Secrets and logging | The tracked environment file is a template. A tracked-file check for private key headers and AWS access-key IDs returned no matches. SQL parameters are hidden. JSON logging selects route templates, request ID, method, status, duration and exception class. test_health exercises private-value exclusion. | This excludes history, deployed secrets, proxy logs and crash telemetry. Verify redaction at those boundaries. Keep Uvicorn access logging disabled. |
| Traffic controls | Per-worker budgets reset on restart, allow window-boundary bursts and run after verification. The application cannot protect upstream JWKS retrieval with that budget. | High priority before public exposure. Enforce shared ingress quotas, pre-auth traffic limits, timeouts and header/body limits. Verify origin configuration per deployment. Measure limits with real sync traffic. |
| Retention | Injury expiry and access control are distinct from physical deletion. app/jobs/injury_retention.py removes expired reports and access events older than 90 days. Profile deletion relies on the Supabase operator process and foreign-key actions. | Confirm daily purge scheduling, operator completion, backup expiry and deletion evidence. Establish approved lifetimes for receipts, audit and notification data. No deployed retention schedule was verified. |
| Jobs | Notification evaluation uses durable records and per-profile transactions. Delivery uses locked rows, eligibility checks, jittered retries and a six-attempt bound. A provider send can succeed before a transaction fails. | Treat delivery as at least once. Monitor queue age, failures, missed schedules and skipped locks. Exercise provider timeout and worker termination during send. Locks span network calls. Check external schedules independently of the web server. |
| Query cost | The squad service batches observations, yet evaluates the eligible roster before paging and can load long training histories for EWMA. Notification evaluation materializes profile IDs. The API pool permits five connections per worker and applies a five-second statement timeout. | Benchmark realistic season histories, large squads, simultaneous exports and job contention. Check query counts and p95 with realistic RLS and pooler configuration before changing indexes. |
| Packages | pip-audit 2.10.1 returned no known findings or skipped entries among 44 pinned packages in [packages.txt](packages.txt). uv checked installed compatibility separately. | Point-in-time advisory coverage excludes the local project, OS, container and system PostgreSQL. Repeat in CI and review base-image updates. |

## Verification and release gates

1. Follow [local setup](../README.md) with Python 3.12. Use only a new loopback database named loadlens_demo_test for the full demo path. Apply scripts/bootstrap.sql, scripts/demo_sandbox.sql, scripts/auth_grants.sql and scripts/demo_access.sql in order as the local database owner. Configure disposable role passwords and TEST_DATABASE_URL and TEST_MIGRATION_DATABASE_URL per .env.example. Use process environment variables for tests.
2. On this disposable database only, run the following. Coverage 7.18.0 and pip-audit were installed as isolated audit tools. The round trip exercised an empty schema. It does not establish data preservation for an upgrade on populated production tables.

```sh
export APP_ENV=test MIGRATION_DATABASE_URL="$TEST_MIGRATION_DATABASE_URL"
uv run --locked alembic upgrade head
uv run --locked alembic downgrade base
uv run --locked alembic upgrade head
uv run --locked alembic check
uv run --locked --with coverage==7.18.0 coverage run --branch --source=app -m pytest -q --tb=short --show-capture=no --durations=10 --junitxml=audit/pytest.xml
uv run --locked --with coverage==7.18.0 coverage report -m
uv run --locked --with coverage==7.18.0 coverage json -o audit/coverage.json
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked mypy
uv lock --check
uv pip check
uv build
uvx pip-audit==2.10.1 --disable-pip --no-deps -r audit/packages.txt
```

3. On staging, verify Supabase email confirmation, key rotation, revoked sessions, deletion recovery and least-privilege grants with disposable users. Try a shared check-in as owner, unrelated coach and teammate. Withdraw sharing and repeat after rejoining. Test the allowed browser origin with REQUESTS_PER_MINUTE=1 and two authenticated GET /api/v1/auth/me calls in one minute on one worker. Expect 429 and readable Retry-After on the second call.
4. Verify real Open-Meteo degradation, FCM token revocation and retry behavior, external scheduler recovery, offline device replay and export auditing. Require native-language and domain review before enabling safety guidance. Rehearse populated upgrade and restore with masked staging data. No production service was used for this audit.

## Critical gaps in executed paths

The per-file coverage report identifies these priorities for the next tests.

1. Exercise the Auth deletion operator with provider timeouts, rejected requests, success without cascade and recovery. Include the direct-project guard in app/jobs/delete_account.py. Test a real staging JWKS rotation, algorithm/key mismatch handling and a JWKS connection outage.
2. Exercise the shared-pain branch of scheduled red alerts and rollback after a single recipient fails in app/jobs/notifications.py. Verify another recipient still receives exactly one inbox item. Confirm eligibility again after consent withdrawal.
3. Cover Open-Meteo HTTP-date Retry-After, cache eviction and concurrent in-flight calls. Exercise FCM authentication renewal and provider response errors.
4. Run scheduled CLI entry points under their deployed identities. Verify alerting for overdue injury purges, failed nightly calculations, delayed delivery and interrupted weekly summaries.

## Query sample

On a separately seeded local database with 860 synthetic logs, SET ROLE loadlens_runtime with a transaction-local synthetic athlete selected the latest ten records ordered by session_at and id descending. PostgreSQL scanned ix_training_history backward and returned ten rows in 0.160 ms execution time with five shared buffer hits. This single warm query excludes HTTP, authentication and pool time. It supplies no latency guarantee for squad reports.
