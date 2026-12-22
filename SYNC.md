# Offline synchronization

## API contract

Use `POST /api/v1/sync/batch` with the current Supabase bearer token and JSON. Submit 1–50 records in queue order. Keep queues partitioned by the authenticated profile UUID. Persist that UUID as account_id when the items are captured and compare it again after login. The API requires it to equal the verified athlete's ID. It cannot select a target user. The API checks the live session, account status, role and consent before any writes. Team and plan access are evaluated on the server at synchronization time.

```json
{
  "account_id": "367cf6c5-792d-43ca-8823-9e7e07201649",
  "records": [
    {
      "kind": "training",
      "operation": "create",
      "client_timestamp": "2026-08-08T18:30:00+05:30",
      "data": {
        "idempotency_id": "23f19785-b5d0-4fb6-9196-e342e8d08c07",
        "session_at": "2026-08-08T17:30:00+05:30",
        "activity": "practice",
        "duration_minutes": 45,
        "rpe": 6
      }
    },
    {
      "kind": "wellness",
      "operation": "create",
      "client_timestamp": "2026-08-08T07:10:00+05:30",
      "data": {
        "idempotency_id": "17e13464-bde0-4882-b2fb-7cce9faeda03",
        "wellness_date": "2026-08-08",
        "sleep_quality": 4,
        "muscle_soreness": 2,
        "fatigue": 3,
        "stress": 2,
        "mood": 4
      }
    }
  ]
}
```

Use the same client-generated data.idempotency_id as the corresponding single-record submission. Generate a fresh UUID for every distinct mutation. A successful key is scoped to one athlete and log kind. Never send athlete IDs, roles, permissions, server timestamps, record versions inside data, or calculated loads. Unknown fields are rejected. PostgreSQL calculates duration × RPE.

| Kind and operation | Data and preconditions |
| --- | --- |
| training create | Existing [training submission](TRAINING_LOGS.md) with a completed session_at |
| training update | Key and at least one changed training field. Explicit null clears notes, team or planned session |
| training delete | Key only. The original creation key is retired |
| wellness create | Existing [wellness check-in](WELLNESS.md) with a local date up to today. A different submission for an occupied day conflicts |
| wellness update | Same local date and all five ratings. Omitted notes and sharing are preserved. Explicit null clears them. An expired team grant requires an explicit sharing decision |

For every update or delete include record_id and base_version alongside kind and operation. Read them from the personal log's id and version. Records start at 1. A database trigger increments the version on every SQL update including ordinary online changes and sharing withdrawals. The delete receipt reports the next version. Existing online endpoints retain their original write behavior. The version precondition applies to batch updates and deletes.

```json
{
  "kind": "training",
  "operation": "update",
  "record_id": "36e923e6-847e-45f8-b498-efc96bbd8e37",
  "base_version": 1,
  "client_timestamp": "2026-08-08T19:00:00+05:30",
  "data": {"idempotency_id":"db02dbb5-026d-45d9-829a-51cb3c5b4119","rpe":7}
}
```

## Responses and recovery

HTTP 200 returns server_timestamp and ordered results. Match each item by its zero-based index. A malformed item can have a null idempotency_id. processed_at is the first server receipt time. Both server timestamps use UTC. client_timestamp requires an explicit offset and is normalized to UTC for diagnostics. Changing only the client clock cannot override a version or turn a replay into a new write. session_at determines the training day in the profile timezone. wellness_date is an explicit local calendar date so delayed check-ins survive midnight.

| Status | Client action |
| --- | --- |
| success | Persist record_id and version, acknowledge the queue item |
| duplicate | Acknowledge it without applying another write. A receipt describes the accepted mutation. Later edits or deletion may have superseded it. Refresh current server state before editing |
| validation_failure | Stop automatic retries. Correct invalid_record, invalid_date or invalid_plan and submit a corrected mutation |
| conflict | Preserve the local draft. Do not silently overwrite or replay it with an incremented version |

For stale_version or day_exists, retrieve the current personal training record or wellness history for that day. Offer the athlete a choice to keep the server copy or explicitly merge and resubmit with a fresh key and the observed version. A further intervening change will conflict again. For key_reused, reconcile the original operation before creating a different mutation. For unavailable, recheck team membership or record availability without inferring another user's data. No client timestamp breaks ties.

A missing or expired session returns 401. Refresh authentication and resume only under the same account. A mismatched account, disallowed role or missing consent returns 403. An invalid envelope returns 422. For transport errors, timeouts or 5xx, retry the unchanged batch with bounded exponential backoff and jitter. Keep private drafts out of logs, analytics telemetry and shared caches.

The request locks the authenticated profile, as do the single-record write paths. A savepoint isolates each expected rejection. All accepted writes, submission keys, receipts and analytics updates commit together. Unexpected failure rolls back the request. A lost response after commit is safe to replay. Receipts retain the operation digest, identifiers, version and timestamps without raw log content. Account deletion removes them.

Existing triggers invalidate analytics from the earliest affected day, including both dates of a moved session. Dependent readiness snapshots cascade. After successful writes the server rebuilds the current analytics evidence window once per batch. Older invalidated history recomputes on demand. Duplicate-only batches leave analytics untouched.

## Local verification

```sh
uv run --locked alembic upgrade head
uv run --locked uvicorn app.main:create_app --factory --reload --no-access-log
```

With an active athlete in Swagger, substitute the verified account UUID and submit the sample twice. Expect two successes, then two duplicates. Check the training session load is 270. Edit the session online, then submit the update example with the correct record ID and the old version. Expect stale_version. Retry the original batch from another authenticated account and verify HTTP 403.
