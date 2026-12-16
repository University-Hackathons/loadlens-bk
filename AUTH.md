# Supabase Auth and frontend contract

## Configure a project

Use a dedicated Supabase project for each environment. Enable email confirmation, disable anonymous sign-ins and configure the allowed redirect URLs. Use asymmetric ES256 or RS256 signing keys. The API reads the [project JWKS](https://supabase.com/docs/guides/auth/jwts) from the configured issuer with a five-minute local cache. It rejects symmetric tokens. Configure a rate limit on protected routes at the gateway.

```dotenv
SUPABASE_ISSUER=https://PROJECT_REF.supabase.co/auth/v1
SUPABASE_AUDIENCE=authenticated
```

Use the same project for Auth and the database. Follow [database setup](README.md#supabase) on a fresh deployment. For an existing 0001 installation, configure verified TLS for the administrator's psql session and supply the separate migrator URL. Run the grants script once before upgrading.

```sh
psql -U postgres -W -v ON_ERROR_STOP=1 -f scripts/auth_grants.sql
uv run --locked alembic upgrade head
uv run --locked alembic check
uv run --locked uvicorn app.main:create_app --factory --reload --no-access-log
```

Keep both `loadlens` and `loadlens_identity` out of the Data API. The administrator-owned session function has a fixed search path and returns only confirmation and freshness flags for a matching user and session. The runtime cannot read Auth tables or invoke that helper directly. The migration adds the restricted wrapper and references the [Auth user primary key with cascading deletion](https://supabase.com/docs/guides/auth/managing-user-data). The session check depends on the provider schema in [scripts/auth_grants.sql](scripts/auth_grants.sql). Verify this integration in staging after provider upgrades. Never apply the local test Auth schema to a real project.

## Browser and server integration

Use the Supabase SDK with the project URL and publishable key for sign-up, confirmation, password login, recovery, password updates, session refresh and sign-out. Send only the access token to FastAPI in `Authorization: Bearer <access_token>`. Keep credentials, refresh tokens and private keys out of request bodies and logs. Disable caching. For cookie-based server actions validate origin and CSRF defenses before forwarding writes.

1. After sign-in or confirmation call `GET /api/v1/auth/me`. A 404 starts onboarding. For workspace routes include the query parameter `workspace=athlete`, `workspace=coach` or `workspace=admin` to require matching active membership and consent. Never infer permissions from local storage, user metadata or a form choice.
2. Show the current policy in the chosen language, obtain affirmative consent or student assent and collect an age band. Send `POST /api/v1/auth/bootstrap` once consent is given. The following is an adult coach application.

```json
{"display_name":"Example","language":"en","age_band":"18_plus","apply_for_coaching":true,"accepted_policy":"v1"}
```

3. Use the returned profile for navigation. Only an active profile can access protected application resources. Pending users can retrieve their status or request deletion. Refresh with GET after an operator decision. A repeat POST returns the existing profile unchanged, including when the input requests a different onboarding path.
4. Send a nonempty subset of preferences to `PATCH /api/v1/users/me`, for example `{"language":"si","timezone":"Asia/Colombo"}`. No nulls or extra fields. Display names are trimmed, 1–80 characters without control characters. Supply an IANA timezone.
5. For deletion, obtain explicit confirmation and a fresh Supabase sign-in. Call `DELETE /api/v1/users/me` with header `X-Confirm-Deletion: DELETE` and no body. A session created more than five minutes ago fails even after a token refresh. On 202 clear local data and sign out. Explain that access is blocked immediately and permanent deletion is pending operator processing.

The first three operations return HTTP 200 with the same profile shape. DELETE returns HTTP 202 with an empty body. See [Swagger UI](http://127.0.0.1:8000/docs) and [OpenAPI JSON](http://127.0.0.1:8000/openapi.json) for the live contract.

```ts
type Registration = {
  display_name: string
  language?: "en" | "si" | "ta"
  age_band: "under_18" | "18_plus"
  apply_for_coaching?: boolean
  accepted_policy: "v1"
}
type ProfileView = {
  id: string // Supabase user UUID
  display_name: string
  language: "en" | "si" | "ta"
  timezone: string
  role: "athlete" | "coach" | "admin"
  status: "active" | "pending_coach" | "pending_guardian"
  minor: boolean
}
type Changes = Partial<Pick<ProfileView, "display_name" | "language" | "timezone">>
type ApiError = { code: string, request_id: string }
```

| HTTP | Client handling |
| --- | --- |
| 401 | Missing, invalid, expired or revoked session. Let Supabase refresh once, then require sign-in. |
| 403 | Check confirmation and account eligibility. For deletion check session freshness. Avoid automatic retries. |
| 404 | On GET the verified user needs onboarding. |
| 422 | Correct the payload or deletion confirmation. |
| 500 / 503 | Show a localized temporary error. Retain the request ID for support. |

## Onboarding and operator decisions

Policy v1 is a product default. Review the actual notice, age threshold, guardian verification process and retention rules with the institution before enrolling students. Age bands are self-reported. No birth date is stored or independently verified. If age is uncertain, withhold access for review. Provide an age-appropriate explanation of the data, purpose, sharing, retention, withdrawal and deletion before collecting assent. Do not treat this onboarding consent as permission to collect unrelated sensitive records.

- Adults accepting v1 start as active athletes unless applying to coach. An application creates a pending profile with no coach permissions. Verify adulthood, affiliation and authority independently before approval.
- Under-18 applicants cannot apply to coach. Record assent and keep them pending until an operator verifies guardian identity, relationship and approval separately. Store only an opaque evidence reference. Pending profiles never gain active access through bootstrap or PATCH.
- Admin provisioning requires an independently verified adult with an active account. Record decisions in the restricted operator audit system. On withdrawal or a safety concern, disable the account immediately and arrange the appropriate retention or deletion review.

Run only the applicable command from a trusted operator environment with `MIGRATION_DATABASE_URL`. Never expose this credential to the API. Use the verified Supabase UUID for `USER_ID`.

```sh
uv run --locked python -m app.jobs.accounts guardian "$USER_ID" --evidence "$RECORD_REF"
uv run --locked python -m app.jobs.accounts coach "$USER_ID"
uv run --locked python -m app.jobs.accounts admin "$USER_ID"
uv run --locked python -m app.jobs.accounts disable "$USER_ID"
```

Roles and status are read from PostgreSQL on every request. `RequestSession` requires an active account and current consent. Use `Depends(require_roles("coach", "admin"))` for role restrictions and `require_owner(actor, resource.owner_id)` for owner-only actions. Validate ownership using the persisted resource. Runtime RLS and column grants enforce self-access and prohibit role updates. Keep API checks in place for connections that may bypass RLS.

## Process deletion requests

As the operator, inspect the private queue with the migrator role.

```sql
SELECT id, deletion_requested_at FROM loadlens.profiles
WHERE deletion_requested_at IS NOT NULL ORDER BY deletion_requested_at;
```

Review the exact UUID, applicable retention obligations and provider-owned storage first. Use a dedicated offline process with a direct `db.PROJECT_REF.supabase.co` migrator URL and an independently injected [Supabase secret key](https://supabase.com/docs/guides/api/api-keys) in `SUPABASE_DELETION_SECRET`. Never put it in the API environment, frontend, repository or shell history. The following operation permanently deletes the pending Supabase identity.

```sh
uv run --locked python -m app.jobs.delete_account --confirm-delete "$USER_ID"
```

The command requires a pending row, calls the Supabase Admin API and verifies that the profile disappeared. The foreign keys cascade to consents. If the provider fails, access stays blocked. Reconcile the Auth user and queue before retrying. Confirm the old session gets 401. Backups and independent evidence records follow the institution's retention schedule.

For staging verification use disposable accounts. Check email confirmation, repeat bootstrap, pending approval, blocked role changes, language persistence, sign-out rejection and fresh-session deletion. Use a second identity to verify isolation. The automated tests sign disposable JWTs and use a PostgreSQL fixture for Auth tables and a mock Admin HTTP transport.
