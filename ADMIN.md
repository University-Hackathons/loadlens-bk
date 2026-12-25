# Platform administration

Apply `uv run --locked alembic upgrade head` with the migration role before starting the API. No new environment variables are required. Follow [Auth operator setup](AUTH.md) to independently verify an adult, then use the restricted offline command on the verified profile.

```sh
uv run --locked python -m app.jobs.accounts admin "$USER_ID"
```

Use a dedicated administrative identity. Maintain a second verified, consented administrator before retiring the first. Admins cannot grant roles, edit themselves or change another administrator's access through this API. A PostgreSQL trigger serializes removal attempts and blocks disabling, demoting, requesting deletion or cascading deletion of the final active administrator. The check counts other active admin profiles with current self-consent and no pending deletion. It cannot establish that another person still has working Supabase credentials. Verify replacement access separately.

## API

Use an authenticated, verified Supabase session, active admin profile and current policy consent. All paths below start with `/api/v1/admin`. Lists return JSON arrays with `X-Total-Count`, offset starting at zero and limit 1–100 (default 25). Search accepts up to 100 characters. Avoid logging query strings at proxies.

| Request | Scope |
| --- | --- |
| GET /stats | Total profiles, active accounts, pending coaches, deletion requests, unarchived teams and configured caps. Sessions and distinct logging athletes count actual training timestamps in the preceding seven days |
| GET /users | Display name, ID, role, status, current v1 consent kinds and deletion timestamps. Filter with queue=active, pending_coach, pending_guardian, disabled or deletion. Use review=pending or reviewed with deletion |
| GET /institutions | Verified institution directory, filter by status=active or archived |
| GET /teams | Name, owner, verified institution link, active membership count, athlete cap and archive time. Same status filter |
| GET /audit | Newest changes first. Filter by action or search by actor UUID, target UUID or event label |
| POST /actions | One validated command in a transaction. Success returns 204. Conflicting state returns 409. Refetch after changes |

The action field selects the command. Use target for a profile, institution or team UUID. Extra fields and arbitrary role changes are rejected. Examples are independent requests.

```json
{"action":"limits","accounts":500,"teams_per_coach":4}
```

```json
{"action":"create_institution","name":"College"}
```

- **approve** and **reject** resolve an adult pending coaching application once. Rejection activates the ordinary athlete account. Approval grants coach access. Independently verify eligibility before approving.
- **suspend** disables an active profile. **reactivate** requires a disabled profile, current consent and no pending deletion. Suspension blocks application access on the next request. Supabase credentials remain provider-managed.
- **guardian** accepts an evidence UUID from an independently verified approval record for a pending minor with student assent. Never send documents or names as evidence. The reference is write-only through administration. On withdrawal suspend access and follow the institution's retention and deletion process.
- **review_deletion** records that an outstanding request was reviewed. The account remains blocked. It cannot be restored through reactivation. The queue is a handoff to the existing [offline deletion process](AUTH.md#process-deletion-requests). Independent operator review remains available. A review never removes a Supabase account.
- **create_institution** takes name only. **rename_institution** takes target and name. **assign** takes a team target and institution_id, or null to unlink. **archive_institution** requires no linked active teams. Free-text coach labels have no authorization effect.
- **team_limit** takes athlete_limit at least as large as current active membership. **archive_team** ends memberships and revokes invitations through the normal team archive trigger.
- **limits** sets both accounts and teams_per_coach. Null removes that cap. Positive integer caps up to 10,000,000 apply to new profiles and active team creation. Existing records remain when limits fall. All provisioned profiles count, including pending and suspended accounts. Bootstrap replay still works. New team membership capacity starts at the existing free-tier setting.

## Privacy and verification

Runtime access uses restricted views and a fixed-search-path database function. Application admin status confers no database operator privileges. Administration exposes no private wellness, pain, consent evidence, credentials or clinical notes. There is no exceptional health-record access path in this phase. A future exception would need a defined justification, separate authorization, bounded scope and an access audit.

Successful commands record event ID, UTC timestamp, actor, action and target in the same transaction. Offline account decisions have a null actor and an operator prefix. Correlate with the restricted operator access log. Application clients cannot edit or delete events. Event UUIDs can outlive profile deletion. Restrict retention and deletion to a reviewed operator policy. Denied calls appear in ordinary request status logs. Institution access scopes and plan quotas are operator-only schema foundations and currently grant no rights. No billing is performed.

For a staging check, sign in as a non-admin and verify the stats request returns 403. With a disposable admin, approve a pending coach, suspend and restore the account, and inspect the audit list. Create an institution, link a disposable team and verify that archiving the institution fails until the team is unlinked or archived. Confirm a guardian reference never appears in the directory or audit log. Verify the operator handoff using a disposable pending deletion.
