# LoadLens analytics v1 — calculation conventions

Decision record written before implementation. Sources follow *LoadLens – Blind Bandits*, §08, pp. 9–10. The proposal specifies the indicators and 7/28 horizons. Initialization, gap handling, precision, baseline windows and coverage below are versioned LoadLens engineering choices.

## Training

- Following proposal [3], [Foster et al. (2001)](https://pubmed.ncbi.nlm.nih.gov/11708692/), session load in arbitrary units is duration in minutes × session RPE (0–10). Sum all sessions by start date in the athlete's current IANA timezone. A zero-effort session is logged training. Only an explicitly confirmed rest day supplies a rest zero. Without either observation the day is missing. The current day is provisional.
- Each window ends on the requested local day d, including d. Weekly load sums d−6 through d, requiring all seven dates. Under [7], [Foster (1998)](https://pubmed.ncbi.nlm.nih.gov/9662690/), monotony = daily mean / daily SD and strain = weekly total × monotony. Treat all seven days as the population (ddof 0, variance divisor 7). Constant weeks have undefined monotony and strain, even when all seven days are rest.
- For [4], [Williams et al. (2017)](https://bjsm.bmj.com/content/51/3/209), use the [EWMA recurrence](https://media.springernature.com/original/springer-static/esm/art%3A10.1007%2Fs40279-020-01280-1/MediaObjects/40279_2020_1280_MOESM1_ESM.pdf). Set λ = 2/(N+1), giving 1/4 for 7 days and 2/29 for 28. Seed each uninterrupted series with the first observed daily load. Then E(d) = λ L(d) + (1−λ) E(d−1). Use unadjusted weights and full contiguous history, without truncating to N terms. Suppress output until N consecutive observed dates. A gap breaks both series. Restart on the next observation.
- Coupled EWMA ACWR = acute / chronic for the same end date. A zero denominator is undefined. Following [5], [Impellizzeri et al. (2020)](https://pubmed.ncbi.nlm.nih.gov/32502973/), this is descriptive only. No causal interpretation, injury probabilities, safety cutoffs or readiness prescriptions.

## Wellness and data quality

- Proposal [6], [Hooper & Mackinnon (1995)](https://pubmed.ncbi.nlm.nih.gov/8571005/), motivates self-report monitoring. Use the [LoadLens scale](WELLNESS.md). Convert sleep and mood to 25(x−1), soreness, fatigue and stress to 25(5−x). Daily wellness is the arithmetic mean of all five normalized scores (0–100). Keep the check-in's stored local date. Missing wellness stays missing even on rest days.
- Report the current seven-day mean, trend as that mean minus the preceding seven-day mean, and baseline difference as that mean minus the preceding 28-day mean (d−34 through d−7). Differences are points. Require complete, disjoint windows so missing days cannot improve a comparison.
- Training and wellness completeness each count observed dates divided by 7, expressed as percentages. Report missing counts and consecutive training days. Coverage describes visibility in the requested scope, including before the first log. A coach sees only that team's sessions, expressly shared wellness entries and explicitly shared rest. Unavailable and private observations look identical.
- Missing inputs and warm-up yield insufficient_data. Invalid or nonfinite inputs, arithmetic overflow and zero divisors yield undefined. Both use null numeric values. Keep finite results at float64 precision until display. Changes to these conventions require a calculation version bump.

## HTTP contract

Run the [normal setup](README.md), including migration 0008. Use an active consented account with a Supabase bearer token. All dates are YYYY-MM-DD.

| Method and path | Behavior |
| --- | --- |
| GET /api/v1/analytics/me | Personal snapshot. Optional day defaults to today. |
| GET /api/v1/analytics/athletes/{athlete_id} | Coach snapshot. Include team_id and optionally day. |
| GET /api/v1/analytics/history | Ascending items and athlete-local today. Optional start inclusive and until exclusive. Default 28 days ending today, maximum 366. Coaches supply both athlete_id and team_id. |
| POST /api/v1/analytics/rest-days | Athlete confirms or changes sharing with `{"day":"2026-12-16"}` and optional shared_team_id. Private by default. Returns 204, 409 for existing sessions or 422 for future dates. |
| DELETE /api/v1/analytics/rest-days/{day} | Athlete withdraws a confirmation. Returns 204. |

Metrics have status ok, insufficient_data or undefined, a nullable value and a reason code. Use the status before displaying numbers. An example check is to read an empty date, confirm rest and read again. Daily load changes from null to 0 and training_state from missing to rest. Withdraw the confirmation to restore missing. Seven days of rest produce a weekly total of 0 and undefined monotony. Logging a session supersedes a confirmation. Moving or deleting the last session does not restore it.

An active owning coach can read one current, consented athlete at a time. Calculations use the team training view, wellness records explicitly shared with that team and rest confirmations shared during this membership. Personal snapshots, notes and private observations are never returned in this scope. Keep the membership view aligned with consent policy v1. Reconfirm sharing after rejoining. Athlete profile deletion removes rest records and snapshots.

## Storage and scheduling

Run from loadlens-bk. Use the existing migration credential only in the isolated operator environment. Keep it out of the API service. No new environment variables are required.

```sh
uv sync --locked --python 3.12
uv run --locked alembic upgrade head
uv run --locked python -m app.jobs.analytics
```

Schedule the last command once nightly on an external scheduler, for example at 00:15 Asia/Colombo (18:45 UTC). The job locks one eligible athlete at a time, recomputes the last 35 local dates including today, and only writes new or changed snapshots. An unchanged rerun preserves calculation timestamps. Retry the command after a failure. Earlier transactions remain committed.

Personal snapshots are keyed by athlete, date and calculation version with UTC calculation timestamps and a JSON payload containing data quality and metrics. Training, wellness and rest changes invalidate affected snapshots from the earliest changed day onward within the write transaction. A timezone change invalidates the athlete's entire cache and clears rest dates that now overlap training. Stored wellness and rest dates retain their original calendar labels. On demand, reads regenerate missing dates, including older dates outside the nightly range. The EWMA seed follows the full uninterrupted training run. Coach calculations always read current permissions and visible logs directly.
