# Daily wellness

Apply migration 0007 using `uv run --locked alembic upgrade head` before starting the API. Use the [existing database and Supabase configuration](README.md). All calls require a verified bearer token, active profile and current consent.

## Athlete check-in

1. GET `/api/v1/wellness-logs/today` returns the server's local calendar date for the athlete's profile timezone (default Asia/Colombo) and a nullable record. Use the returned wellness_date even if the device timezone differs. A null record means **missing**. Render an unanswered form without preselected scores.
2. POST `/api/v1/wellness-logs` with a new UUID for each intentional save. Replace the sample date with today's returned date.

```json
{
  "wellness_date": "2026-12-17",
  "idempotency_id": "980e91dd-1020-4a67-bc0d-694fa722593c",
  "sleep_quality": 5,
  "muscle_soreness": 1,
  "fatigue": 2,
  "stress": 4,
  "mood": 3,
  "notes": null,
  "shared_team_id": null
}
```

3. Expect 201 on first save and 200 on replacement or exact retry. A full replacement clears omitted notes and sharing. Notes allow up to 1,000 characters. The server sets the athlete ID and UTC timestamps. A unique athlete/date constraint prevents duplicate days. The profile lock serializes concurrent writes, with the last distinct save winning.
4. Retry a lost response with the original body and key. A replay returns the latest version of that day, even after midnight. It cannot restore old scores or sharing. Reusing a key with different data returns 409. New submissions outside the current local date return 422. Refresh today after midnight or a profile timezone change. Historical dates stay fixed.

## Scale and normalization v1

All five raw values are required integers. Normalized values appear under `normalized`. Higher normalized scores consistently mean more favorable self-reports.

| Fields | 1 | 5 | Normalized value |
| --- | --- | --- | --- |
| Sleep quality, mood | Very poor | Very good | (raw − 1) × 25 |
| Muscle soreness, fatigue, stress | Least | Most severe | (5 − raw) × 25 |

The example produces 100, 100, 75, 25 and 50 in request order. Preserve raw scores when changing rule versions. There is no clinical threshold or diagnosis. Zero is a valid normalized observation. Leave missing days null, report coverage separately and exclude missing days from averages.

## History and privacy

GET `/api/v1/wellness-logs?start=2026-12-01&until=2027-01-01&limit=25&offset=0` returns items and total with limit (1–100) and offset (0–100000). Both optional YYYY-MM-DD boundaries use the stored local date. Start is inclusive and until is exclusive. Results are newest first, then ordered by athlete UUID. No placeholder records are generated.

Athlete history is personal. Each entry defaults to private. Setting shared_team_id explicitly shares that day's ratings and normalized values with the current owning coach of one active team. Coaches use the same GET with a required team_id query parameter. The database view excludes notes, log IDs, retry keys and timestamps. An empty team result reveals no distinction between missing and private entries. The coach cannot submit, edit or read another team's data.

DELETE `/api/v1/wellness-logs/sharing/{team_id}` as the athlete to revoke sharing across all dates for that team (204). Personal history remains. Membership loss, team archive or missing athlete consent blocks access. Rejoining alone does not reactivate old shares. The view checks the current membership start against the last explicit save. Keep its consent rules aligned with account policy v1.

Forced row security limits base tables to the athlete under the restricted runtime identity. Submission receipts retain the UUID, date, athlete and request digest for retry protection. Profile deletion cascades to both tables. Do not log request bodies or send wellness data to telemetry.

Personal responses now include version. [Offline synchronization](SYNC.md) accepts delayed check-ins for prior local dates and requires a matching version to replace ratings. The single-record endpoint still accepts new check-ins only for today.
