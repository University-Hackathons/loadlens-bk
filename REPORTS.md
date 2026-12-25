# Athlete and squad reports

Apply migration 0016 with `uv run --locked alembic upgrade head`. No additional configuration is needed.

Use a verified bearer token and an active, consented account. All four routes use GET.

| Path | Access |
| --- | --- |
| /api/v1/reports/me | Athlete's own report across teams |
| /api/v1/reports/me/export | Same scope, CSV |
| /api/v1/reports/teams/{team_id} | Coach owning this active team |
| /api/v1/reports/teams/{team_id}/export | Same scope, CSV |

The default week runs Monday through Sunday around the viewer's local today. Pass `?period=week&start=2026-01-01` to choose a week. Omit until for weeks. For custom ranges and seasons use explicit dates, for example `?period=season&start=2026-01-01&until=2026-04-01`. Start is inclusive and until is exclusive. Use 1–366 days and a start no later than today. No season registry is required. Training, wellness and assignments use athlete-local days. Coach actions and heat assessments use coach-local dates. In-progress periods include only observed data.

## Measures and limits

- Total load sums observed duration × RPE across actual sessions. Confirmed rest can establish zero. Missing load stays null when no observations exist. Daily and overall mean wellness weight each visible athlete-day equally on the existing normalized 0–100 scale. Inspect sample counts for gaps.
- Each due scheduled or completed assignment expects one log. Use the session start date for inclusion and the individual duration override when checking whether the session has ended. Only current assignments in the current active membership qualify. At least one actual log linked to that plan, team and athlete earns one completion. Extra logs contribute load only.
- Expect one wellness check-in per distinct athlete-local day with due assignments, including double-session days. Count one visible wellness record on that date. A private check-in cannot be verified by the coach. Interpret coach rates as visible coverage and never infer non-participation from a gap.
- Combined compliance is 100 × (linked assignments + verified check-ins) / (due assignments + expected check-ins), rounded to two decimals. Squad percentages pool counts. Two due sessions with one linked log and one check-in give 2/3 or 66.67%. No expectations yield null.
- Readiness counts athlete-days by status including insufficient history. Reports reconstruct using the returned rule version and mode with visible training and wellness, excluding pain and heat context. Counts can change after edits, policy changes or consent withdrawal. These are decision support only.
- Team reports count recorded reviews, acknowledgements and adjustments. A Monday-keyed active week means at least one documented coach action in that window, including follow-up. This is a lower bound on weekly coach usage. Passive visits are unmeasured.
- Red follow-through uses visible red alert events as the denominator. Count an alert once for a subsequent documented adjustment for the same team and athlete within seven days, before the next alert and before the report ends. This temporal association cannot establish causation. Muted, expired or unobserved alerts can be missing and recent alerts have shorter follow-up. Do not divide by reconstructed readiness days.
- Heat history lists stored team advisories by assessment time. Personal heat and coaching fields are null. Injury events count retained reports by report date under current access, including explicit sharing for coaches. Reads are audited. These counts cannot establish injury reductions. Days lost, pilot usability and SUS remain null because no dedicated observations are collected.

## Privacy and scheduling

Current roster, consent and database visibility rules apply even for historical periods. Treat small groups as identifiable. Only the owning coach gets a named compliance breakdown. CSV uses section, date, metric and value with blank unavailable values. It excludes names, individual breakdowns and free text. Each generated export records actor, optional team, period, bounds and timestamp in report_exports. Runtime cannot read or modify existing audit rows. Profile deletion cascades to its records. Protect downloaded copies separately.

Run `uv run --locked python -m app.jobs.notifications schedule` every 15 minutes as in [worker setup](NOTIFICATIONS.md). From Monday 08:00 local time the scheduler generates the previous full week once per athlete and owned active team. Profile locks, transactional receipts and a unique actor/scope/week key prevent duplicate weekly_reports. Notification preferences control delivery independently. Operator-only rollups retain session count, load and assigned/logged counts at generation time. Interactive reads recompute from source to honor corrections and current sharing. The job catches up within the week and does not backfill missed weeks.
