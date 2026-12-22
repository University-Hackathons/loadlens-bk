# Training session logging

Run `uv run --locked alembic upgrade head` with the migration role before starting the API as described in [README](README.md). Revisions 0005 and 0006 use existing credentials. Use a Supabase bearer access token for an active, consented account. Request bodies contain private data and must stay out of logs and telemetry.

## Athlete flow

POST `/api/v1/training-logs` with a new client-generated UUID per completed session, even for two sessions at the same instant.

```json
{
  "idempotency_id": "18bb750e-265e-4b96-8d87-056f845254bd",
  "session_at": "2025-04-01T06:00:00+05:30",
  "activity": "practice",
  "duration_minutes": 42,
  "rpe": 7,
  "team_id": null,
  "planned_session_id": null,
  "notes": null
}
```

- Expect 201 with the server UUID, athlete, UTC timestamps and load 294. Session RPE rule v1 uses integer minutes × integer perceived effort in arbitrary units. PostgreSQL generates the value on every write. Input bounds of 1–720 minutes and 0–10 RPE match the entry form. These are validation rules, with no medical interpretation.
- Supply an offset or Z and a time no later than now. Activities are practice, strength, conditioning, competition, recovery and other. Notes allow 1,000 characters. The final three fields are optional. GET `/api/v1/training-logs/planned-sessions` lists up to 100 assigned sessions newest first. Team plans require the matching team ID when linking a log. See [the session planner](PLANNER.md) for assignment and cancellation rules.
- Persist the original payload and key until acknowledged. Identical retries return 200 with the current record, including subsequent edits. The transaction locks the athlete profile before lookup and a unique constraint enforces one log per athlete and key. A changed original payload or retired key returns 409. Resolve conflicts explicitly. Never silently retry with a new key.
- GET `/api/v1/training-logs` returns items, total, offset and limit. Filter by activity, team_id, inclusive start and exclusive until. Use offset 0–100000 and limit 1–100 (default 25). Results sort by session_at then UUID descending. For a local day use consecutive midnights in the display timezone (default Asia/Colombo), URL-encoding any plus signs. Refresh from offset zero after changes.
- GET, PATCH and DELETE `/api/v1/training-logs/{log_id}` address one session. PATCH at least one editable field. Null clears notes, team or plan. After leaving a team, detach it with team_id null or select another active membership when editing. DELETE returns 204 and erases content, retaining only the athlete and submission UUIDs until profile deletion. Profile deletion cascades to logs, plans and retired keys.

## Coach access

Only the owning coach may use the collection and individual GET routes with an explicit team_id. Sharing requires an active team, current membership and an active, consented athlete. A former member who rejoins shares the logs still assigned to that team again. The restricted database view excludes notes, submission keys and plan IDs. Direct runtime table access uses forced row security. Update the view alongside any change to consent version v1. Personal logs remain private. Inaccessible records return 404 and disallowed roles return 403.

## Analytics recalculation

PostgreSQL recomputes session load and invalidates private snapshots in the same transaction as a change. A move affects both dates. The next analytics request rebuilds the affected range from surviving records. Logging a session clears an existing rest confirmation for the destination date. Deleting that session leaves the date unlogged unless another session remains. See [analytics conventions and operations](ANALYTICS.md).

Personal responses now include version. See [offline synchronization](SYNC.md) for conditional edits and deletes and reusing the original submission key during retries.
