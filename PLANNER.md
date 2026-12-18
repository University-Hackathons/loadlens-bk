# Coach session planner

Use the service's existing Supabase bearer token and team permissions. Apply migration
`0012_planner` before starting the API. No new environment variables are needed.

## API

All paths are relative to `/api/v1/planned-sessions`. Provide `team_id` in JSON for create and preview and as a query parameter elsewhere. Upcoming accepts an optional team filter.

| Method | Path | Behavior |
| --- | --- | --- |
| POST | base | Owner creates a draft (default) or scheduled session, returning 201. |
| GET | base | Owner calendar with `day=YYYY-MM-DD` and `period=week` or `month`. |
| GET | `/{plan_id}` | Owner detail or assigned athlete's individual view. |
| PATCH | `/{plan_id}` | Owner changes fields or status. An assignments array replaces the roster. |
| POST | `/{plan_id}/cancel` | Owner cancels the plan. Repeating a cancellation is idempotent. |
| GET | `/upcoming` | Active athlete's future scheduled team sessions, earliest first. |
| POST | `/preview` | Hypothetical workload, current readiness and venue heat for a future start. |
| POST, GET | `/{plan_id}/adjustments` | Owner records and retrieves private, session-linked coaching notes. |

Upcoming and adjustment lists accept `limit` (1–100, default 25) and `offset` (default 0). Dates are ISO 8601 with an explicit offset. Store UTC and group calendar entries by the venue timezone captured on save. Week begins Monday. The response's `until` date is exclusive. A deleted venue leaves its plans and timezone intact. Choose an existing venue when editing or previewing.

Example create body using illustrative identifiers

```json
{
  "team_id": "025f40ad-b7b0-4bb8-9c1a-a57047d9d704",
  "venue_id": "494515b9-e075-4ba4-9b2c-9c95ca8f7c6c",
  "title": "Fielding practice",
  "activity": "practice",
  "session_at": "2030-03-01T16:00:00+05:30",
  "duration_minutes": 60,
  "expected_rpe": 5,
  "status": "scheduled",
  "assignments": [
    {"athlete_id": "5cfcc494-a40a-43a0-b8d0-b31c0105f89b", "duration_minutes": 40}
  ]
}
```

The base estimate is 300 and the athlete's estimate is 200. Omitted or null individual values inherit session defaults. An explicit RPE of zero is preserved. Minutes are integers from 1 to 720 and expected RPE from 0 to 10. Activity uses the training-log vocabulary. Assigned athletes must be distinct, active, consented members of the selected team. Drafts may have no assignments. Scheduling requires at least one.

A draft can become scheduled or cancelled. Scheduled sessions can be edited, cancelled or marked completed once their start has passed. Send terminal changes alone, e.g. `{"status":"completed"}`. Terminal states are immutable. A coach may log an adjustment using an assigned `athlete_id`, a `note` (1–1000 characters) and optional `follow_up_date`. This records a private action in the existing coach history. Use PATCH separately for prescription changes.

## What-if calculations

Send the create fields without `status`. When editing, include `replaces_id` to exclude the existing session. Team-visible training, explicitly shared rest and wellness are read in batches through the same restricted views as the squad dashboard. Each athlete's profile timezone determines their workload dates.

- `current` contains today's observed analytics. `readiness` reflects actual history and current evidence only.
- `projected` uses a temporary copy of the athlete's load series. Add scheduled team prescriptions from now through the proposed start, including same-day sessions, plus the proposed session. Exclude drafts, cancellations, completed sessions, replacements and existing scheduled loads already linked to actual team logs.
- Reuse [analytics conventions](ANALYTICS.md) for session load, rolling windows, EWMA, ratios and data quality. Future gaps stay unknown. A shared rest conflict is flagged and left undefined. Projected completeness is hypothetical. No training, rest, wellness, heat, readiness or analytics rows are written by preview.
- `heat` reuses the [venue heat advisor](HEAT.md) for the start instant and remains separate from readiness. Review conditions throughout practice. Neither forecast nor readiness establishes clearance.

## Data boundaries and verification

Migration 0012 extends existing individual plans without changing their identifiers. The new composite assignment key prevents duplicate athletes. Forced RLS limits reads to eligible owners or the individual assignee. Leaving a team retires prescriptions. Rejoining requires a new assignment. Calendar, assignment, adjustment and linked-log indexes support batched queries. Downgrade discards team plans and assignments, leaving original individual plans and submitted training rows.

The athlete dashboard and training-log selector include the effective prescription. Actual load is created only by the athlete's `POST /api/v1/training-logs` using actual duration and effort. Linking a team plan requires matching `team_id` and `planned_session_id`. Cancellation blocks new links while existing actuals remain editable.

In Swagger, create a draft and confirm it is absent from the athlete's upcoming sessions. Schedule it and check the athlete-specific override. Preview with `replaces_id` and confirm training history stays unchanged. Cancel, then check upcoming again. Run `uv run --locked pytest tests/test_planner.py tests/integration/test_planner.py` with the disposable PostgreSQL setup in README.
