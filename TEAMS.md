# Team and squad management

Run the [account setup](AUTH.md) first. With a configured database and the migrator credential available, apply the team migrations once per environment.

```sh
uv sync --locked
uv run --locked alembic upgrade head
uv run --locked alembic check
uv run --locked uvicorn app.main:create_app --factory --reload --no-access-log
```

Set `TEAM_FRONTEND_ORIGIN` to the trusted public web origin without a trailing slash. Use HTTPS in production. The default is `http://localhost:3000`. Each new team gets the current `FREE_TEAM_ATHLETE_LIMIT` (default 25). Only active athletes count toward capacity. Existing teams retain their stored limit on configuration changes. Coaches cannot set the limit or assign another owner.

## API contract

All routes require a Supabase bearer token, active account and current consent. Prefix the paths below with `/api/v1/teams`. Use the UUID returned by creation, join or list calls as the explicit team context. Scope frontend caches to both account and team and clear them on sign-out.

| Method and suffix | Access and result |
| --- | --- |
| GET collection | Owned or actively joined teams, excluding archives |
| POST collection | Coach creates a team, 201 |
| GET /{team_id} | Owner or active member reads the team, including the active coach's display name |
| PATCH /{team_id} | Owner updates a nonempty subset of team fields |
| DELETE /{team_id} | Owner archives, closes active memberships and revokes all codes, 204 |
| GET /{team_id}/members | Owner sees members and latest status. An athlete sees only their own record, including a past membership |
| DELETE /{team_id}/members/{athlete_id} | Owner removes an active athlete, 204 |
| DELETE /{team_id}/members/me | Athlete voluntarily leaves, 204 |
| GET /{team_id}/invitations | Owner sees invitation IDs, expiry and revocation timestamps |
| POST /{team_id}/invitations | Owner creates an invitation, 201. Optional `expires_in_hours` (1–720, default 72) and `replace_active` (default false) |
| DELETE /{team_id}/invitations/{invitation_id} | Owner revokes the invitation, 204 |
| POST /join | Athlete sends exactly one of `code` or `link` and receives the team |
| GET /{team_id}/venues | Owner or active athlete lists training venues |
| POST /{team_id}/venues | Owner creates a venue, 201 |
| PATCH or DELETE /{team_id}/venues/{venue_id} | Owner changes venue fields or deletes it, 200 or 204 |

See [OpenAPI](http://127.0.0.1:8000/openapi.json) for payloads. Successful reads and updates return 200. A 401 requires sign-in, 403 denies the role or action, 404 hides inaccessible teams and invalid, expired or revoked codes, 409 signals a duplicate or full team, and 422 reports invalid input. Preserve the response request ID for support.

## Manual verification

1. In [Swagger](http://127.0.0.1:8000/docs), authorize with an approved coach's access token. Create a team and copy its returned ID.

```json
{"name":"Under 18","sport":"Cricket","institution":"Example College","description":"First squad"}
```

2. POST a venue to that team. Coordinates are decimal degrees and the timezone must be an IANA name. It defaults to Asia/Colombo.

```json
{"name":"Main ground","latitude":6.9271,"longitude":79.8612,"timezone":"Asia/Colombo"}
```

3. POST `{"expires_in_hours":24}` to its invitations endpoint. Share the returned link or code privately. The API returns the secret only on creation and stores its SHA-256 digest. The code contains 192 random bits. Anyone with the code and an eligible athlete account can join until expiry or revocation. Rotate with `{"replace_active":true}` to revoke the current codes atomically.
4. Switch to a verified athlete. Submit `{"code":"<returned code>"}` or `{"link":"<returned link>"}` to POST /join. A link uses `/join#invite=<code>`. The browser should keep the fragment out of request URLs, analytics and logs, and prompt for confirmation before sending the code in a POST body. Never join on a GET.
5. Repeat to verify a 409. Join a second squad and confirm the venues stay separate. Try editing the first team with another coach's token and expect a 404. Verify a revoked link also returns 404.
6. Leave voluntarily and rejoin with a valid invitation. Coach removal blocks self-rejoining even with another code. Archive the team and verify it disappears from lists and its links stop working.

## Database behavior

Revision `0003_teams` creates teams, team memberships, invitations, venues and membership events with forced RLS. Revision `0004_team_coach` limits coach name lookup to team participants. The runtime role cannot directly modify memberships, read code digests or modify membership events. Security-definer functions have a fixed search path and explicit execute grants.

Joins lock the team row, then recheck the invitation, membership and capacity after acquiring the lock. PostgreSQL READ COMMITTED gives the count a fresh snapshot after a competing transaction commits. The same team lock serializes expiry-sensitive joins with revocation, rotation, archive and removal. A composite primary key gives each athlete a single membership per team. A trigger records the transition, actor, athlete, team and UTC time in the same transaction. The latest states are active, left, removed and archived. Leaving frees a place. The owner can still review archived membership statuses by team ID.

Audit rows are private to operators. Deleting an athlete account removes the membership and nulls the corresponding audit identifiers. Hard-deleting the owner's account cascades to the team and related records. Review team retention before final account deletion. Archiving preserves records.

## Automated verification

Run `uv run --locked pytest tests/integration/test_teams.py` in the backend using the disposable test database described in [README.md](README.md#checks-and-test-database). These tests exercise real PostgreSQL transactions with separate sessions for each athlete.

For the optional authenticated browser scenarios, use isolated test identities for an approved coach named Coach Silva and an active athlete named Nimal Athlete. Configure the frontend for the same project and set the backend's `TEAM_FRONTEND_ORIGIN` to `http://127.0.0.1:3100` in development. Inject `TEAM_COACH_EMAIL`, `TEAM_COACH_PASSWORD`, `TEAM_ATHLETE_EMAIL` and `TEAM_ATHLETE_PASSWORD` into the test environment only. From `loadlens-fr` run the following command with Playwright's Chromium installed.

```sh
LOADLENS_TEAM_E2E=1 pnpm exec playwright test teams-live.spec.ts --workers=1
```

The browser test creates disposable squads and exercises team switching, invitation rotation, venue changes, joining, leaving, rejoining, removal, revocation and archival. Avoid using production accounts or a shared project.
