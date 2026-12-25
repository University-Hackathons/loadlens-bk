# Notifications and offline jobs

## Deployment

Apply migration 0014 with the offline operator credentials described in README. Run the API with runtime credentials only.

```sh
uv run --locked alembic upgrade head
uv run --locked uvicorn app.main:create_app --factory --reload --no-access-log
```

Use a cron host or managed scheduled containers independent of the web service. [Example crontab](scripts/notifications.crontab) assumes an installed virtual environment. Both commands run once and exit. In containers use the same commands without the uv prefix. Configure both with DATABASE_URL for recipient-scoped reads, MIGRATION_DATABASE_URL for offline maintenance and queue operations, and the same APP_ENV, SUPABASE_ISSUER, TEAM_FRONTEND_ORIGIN and readiness configuration as the API. Keep the privileged operator login isolated from the API, frontend and untrusted workloads. Use verified TLS for remote PostgreSQL.

Run every 15 minutes, replacing the separate nightly analytics cron.

```sh
uv run --locked python -m app.jobs.notifications schedule
```

Run every minute when web push is enabled. Enable the Firebase Cloud Messaging API in the same project as the browser registration. Mount a service account JSON file with FCM send permission as a private, read-only worker secret. Keep it out of source control, images, logs and browser variables. Only the delivery command needs this file.

```sh
FCM_CREDENTIALS_FILE=/run/secrets/loadlens-fcm.json uv run --locked python -m app.jobs.notifications deliver
```

The provider signs short-lived OAuth assertions and calls [FCM HTTP v1](https://firebase.google.com/docs/cloud-messaging/send/v1-api). For the browser configure the public web app identifiers and public VAPID key according to [Firebase web setup](https://firebase.google.com/docs/cloud-messaging/js/client). Serve over HTTPS or localhost. Obtain permission through a user action, register the current token, then enable push. Refresh registration on token rotation. Remove the current subscription when permission is revoked or the user signs out. The backend independently checks the Supabase session before dispatch. No Firebase credentials are required for inbox-only operation.

## Schedule and visibility

| Kind | Recipient and trigger |
| --- | --- |
| wellness_reminder | Athlete once per profile-local day at or after wellness_hour (default 08), if today's check-in is missing |
| training_reminder | Assigned athlete once per scheduled or completed plan, 30 minutes to 24 hours after the individual planned end, if no linked log exists |
| session_update | Affected athletes when scheduled assignments are created, replaced or removed, or the scheduled plan completes or is cancelled. Draft changes are silent |
| pain_report | Owning coach on an explicit new share. Private creation sends nothing. Revoking access also hides the notification |
| red_flag | Owning coach for each new unacknowledged RED flag from the scoped squad engine. No private athlete snapshot is used. Production follows the existing reviewed-rule gate |
| weekly_summary | Coach per active owned team from Monday 08 local time, with a count of visible training logs for the preceding Monday through Sunday. local_day is the week's start |

The same scheduler generates [weekly training summaries](REPORTS.md) for athletes and owned squads independently of notification opt-in.

Nightly analytics refreshes the lookback window from 01 local time. Readiness recalculates yesterday and today, retaining the existing active-pain snapshot restriction. Daily and weekly jobs catch up within their current period. Local calendar keys tolerate skipped and repeated hours. Time-based checks resume on the next tick after downtime. Expired reminder windows are skipped.

Each recipient transaction claims a profile lock with SKIP LOCKED. A unique job receipt per person, task and period commits with its effects. Failures roll back that person's work and cause a nonzero exit after other profiles are processed. Receipts expire after ten days. Source triggers and scheduled inserts share a unique recipient and event key. Assignment edits coalesce per transaction. Each notification queues at most one delivery per opted-in device. The inbox remains available during provider failures.

Delivery workers claim up to 100 rows per invocation, one transaction per device with SKIP LOCKED. They recheck recipient access, live session, preferences, read state and reminder relevance. A lost connection releases its claim. Transient failures retry up to six total attempts with exponential delays starting at one minute, jitter and Retry-After handling. Permanent failures stop. Invalid registrations are removed together with queued deliveries. See [FCM error codes](https://firebase.google.com/docs/cloud-messaging/error-codes). Push older than one day is suppressed. Monitor worker exit codes and aggregate pending age, failed and sent counts from notification_delivery using the operator role. Never log tokens or payloads.

Delivery is at least once across the external send boundary. A crash after Firebase acceptance but before commit may repeat a send. A stable opaque web notification tag allows the browser to replace duplicates. Acceptance does not establish display or reading. All push messages use the same generic prompt in the recipient’s [profile language](LOCALIZATION.md) without names, scores, categories, report contents, team details or deep links. Only the authenticated inbox exposes the event kind and applicable navigation IDs.

## API and verification

Use a current Supabase bearer token with active profile and consent. All routes below are under `/api/v1`. Ownership comes from the verified session. Runtime RLS filters the inbox, devices and preferences. Clients cannot insert notifications, inspect deliveries or invoke jobs.

| Request | Contract |
| --- | --- |
| GET /notifications | Optional unread_only, offset and limit (1–100). Returns items newest first, total, unread_count, has_more, limit and offset. Translate kind using the table above |
| PATCH /notifications/{id} | Send `{"read":true}` or false. A null read_at means unread |
| POST /notifications/read-all | Mark visible items read and return unread_count |
| GET or PATCH /notification-preferences | Partial updates to enabled, push_enabled, muted (array of kinds) and wellness_hour (0–23). Global opt-out suppresses new events. Muting cancels queued pushes. Existing inbox history remains |
| GET or POST /push-subscriptions | List devices or submit `{"token":"<FCM registration token>"}`. Responses contain only id, created_at and current. Re-registering the same session and token is idempotent |
| DELETE /push-subscriptions/session | Detach the verified current login before logout |
| DELETE /push-subscriptions/{id} | Remove an owned device and its pending deliveries |

For a smoke test, register an opted-in browser and schedule a practice for that athlete. Check the athlete inbox and dashboard count. Run delivery and inspect the generic lock-screen text. Mark the item read, verify the count and try the same ID from a different account (404). Disable notifications, change the practice and verify no new item appears. Repeat the scheduler within one time slot and confirm the same event is never queued twice.
