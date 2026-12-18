# Explainable readiness and coaching flags

**The demonstration rules are unvalidated. GREEN means no coaching review rule fired. It never confers medical clearance.** Display this limitation with the result, including in historical and team views. No status estimates injury probability, establishes safety or prescribes treatment.

## Evidence and release policy

The LoadLens proposal cites [Foster on training monitoring](https://pubmed.ncbi.nlm.nih.gov/9662690/), [Williams et al. on EWMA](https://bjsm.bmj.com/content/51/3/209), [Hooper and Mackinnon on self-report monitoring](https://pubmed.ncbi.nlm.nih.gov/8571005/) and [Impellizzeri et al. on ACWR limitations](https://pubmed.ncbi.nlm.nih.gov/32502973/). These inform metric selection. The numeric examples, coverage requirements and combinations below are engineering choices for exercising software branches. None has been clinically validated. ACWR by itself cannot escalate an assessment.

- Development and test load [demo.py](app/modules/readiness/demo.py). Every response includes rule_mode demonstration, the unvalidated_demonstration limitation and a demo-v1 version with a hash of the complete configuration.
- APP_ENV=production selects only [production.py](app/modules/readiness/production.py). There is no approved release. The API returns INSUFFICIENT_DATA with readiness.no_reviewed_rules, actual observations and no color. A client or demo configuration cannot approve thresholds.
- A future reviewed release needs a separate reviewed- version and a Review record with reviewer, target population, evidence and approval references. Require documented rationale for every threshold and interaction, representative age/sport and missing-data evaluation, false alert and missed flag analysis, privacy review, a review date, a rollback plan and approval by the responsible sports-science and safeguarding leads. Record evidence outside athlete data. Verify the references in code review. Metadata alone cannot establish validity.
- Change the rule version for changes to evidence windows, precedence, wording semantics or contextual interpretation. Keep the underlying calculation version separate. Never repurpose an existing reviewed version for different thresholds.

## Demonstration rules v1

The assessment for athlete-local date D uses the last **completed** training day D−1 and the check-in on D. The training week ends yesterday even if a session has already been recorded today. See [analytics](ANALYTICS.md) for the EWMA initialization, scale direction and rest handling.

| Indicator | Actual measurement | Inclusive demo trigger |
| --- | --- | --- |
| acwr | 7-day EWMA / 28-day EWMA | ≥ 1.4 |
| workload_change_pct | 100 × (load in D−7…D−1 − load in D−14…D−8) / load in D−14…D−8 | ≥ 25 percent |
| monotony | Population mean / SD over the last completed week | ≥ 2 |
| strain | Last completed weekly load × monotony | ≥ 5,000 |
| wellness_drop | Mean of observed wellness scores in D−7…D−1 minus today's score | ≥ 15 points on the 0–100 scale |
| pain, heat | Fresh active flag from the respective authorized provider | true |

Training completeness counts dates with observed training or confirmed rest over the preceding 28 dates. Wellness completeness counts observed check-ins over the preceding seven dates, with today's presence separately required. Missing values are never filled. Coverage is relative to the viewer's authorized scope. An individual baseline with fewer than the configured observations cannot trigger a wellness decision.

Apply precedence in this order, retaining the observed indicators even when the decision is withheld.

1. **INSUFFICIENT_DATA** if fewer than 28 training dates, fewer than five prior wellness dates, no check-in today, stale supplied context or any required metric unavailable. This includes a zero previous week, zero chronic load and undefined monotony. Check missing records and discuss the gap.
2. **RED** requires a wellness drop and at least one workload change or variation flag. It also requires corroboration by both workload change and variation together, elevated ACWR, or an active contextual flag. Monotony and strain share one variation flag. Prioritize a coaching discussion and reconsider the planned session.
3. **AMBER** for remaining cases with a workload change, variation, wellness drop or active context. Discuss the observation and review the session plan.
4. **GREEN** otherwise. Continue monitoring and check in before training. An isolated ratio trigger is explained by readiness.ratio_only.

Set the optional JSON environment variable below for a complete demonstration override and restart the API. The example reproduces the defaults. Positive finite thresholds, a baseline count from 1 to 7 and a lifetime from 1 to 1440 minutes are enforced at startup.

```dotenv
READINESS_DEMO_THRESHOLDS={"acwr":1.4,"workload_change_pct":25,"monotony":2,"strain":5000,"wellness_drop":15,"min_baseline_days":5,"ttl_minutes":360}
```

## API and explanations

Use the [backend setup](README.md) and apply migration 0009 with `uv run --locked alembic upgrade head`. Authenticate using the current Supabase session. Dates are YYYY-MM-DD in the athlete's profile timezone.

| Endpoint | Scope |
| --- | --- |
| GET /api/v1/readiness/me | Athlete, optional day defaults to today |
| GET /api/v1/readiness/athletes/{athlete_id} | Owning coach, required team_id and optional day |
| GET /api/v1/readiness/history | Inclusive start and exclusive until. Defaults to 28 dates, maximum 90. Coaches pass both athlete_id and team_id. Athletes omit both. |
| POST /api/v1/readiness/recalculate | Athlete, optional day. Recompute and replace the personal snapshot. |

Use the returned keys with localized strings. Render the summary explanation plus the ordered triggered_indicators. Each readiness.indicator.* key carries value and threshold parameters. Show units from the table above. For count requirements the observation is below the minimum. A missing today_wellness shows false against true. Use raw numbers before rounding. Explanation parameters include training_days, wellness_days and indicator_count.

| Summary key | Suggested meaning |
| --- | --- |
| readiness.no_reviewed_rules | No reviewed rule set is available for this deployment. |
| readiness.incomplete_evidence | Check missing or outdated observations before interpreting the indicators. |
| readiness.combined_priority_review | Wellness declined alongside multiple training or context flags. Prioritize review. |
| readiness.review_indicators | Review the listed observations with the athlete. |
| readiness.ratio_only | Only the ratio crossed its threshold. It cannot determine readiness on its own. |
| readiness.no_review_flags | No review rule fired in the available observations. |

Actions are localization keys. Present them as coaching prompts. Always show rule maturity, the assessment timestamp, limitations and missing inputs. A null metric has its own status and reason. Absence of pain or heat data is unknown.

## Freshness, privacy and future context

Personal snapshots use forced RLS and are keyed by athlete, day, analytics version and rule version. Analytics invalidation cascades to related assessments after training, wellness, rest or timezone changes. Profile deletion also cascades. The API recomputes from current inputs before reusing an unchanged timestamp. The explicit POST forces a new timestamp. Current snapshots expire at the earliest of the configured lifetime, athlete-local midnight and any supplied signal expiry. Stop showing the current color at valid_until and refetch. Future-dated snapshots are rejected. History reconstructs past days with current rules and visibility. Historical items have historical=true and valid_until=null. They cannot substitute for today's assessment.

Coaches receive a live calculation using team-visible observations only. They never read personal readiness snapshots. Sharing withdrawal, loss of consent or membership changes apply on the next request. Notes and medical details are excluded.

To connect future modules, register a server-side ContextProvider on app.state.readiness_provider. It receives the verified transaction, athlete/team scope and half-open local date range. Return a mapping of dates to Context with optional pain and heat flags. Enforce separate permissions and consent per source. Supply only active, observed_at and expires_at with timezone-aware timestamps. For historical dates evaluate at the last instant of that local day. A signal outside its validity interval blocks a color. An active signal includes a prompt to follow the local reporting protocol even if the evidence is incomplete. Unconnected sources have explicit unavailable limitations. Never accept provider values from the request.

## Verification

Run `uv run --locked pytest tests/test_readiness.py tests/integration/test_readiness_api.py` with the [disposable PostgreSQL configuration](README.md). In Swagger, read an athlete with no history and verify INSUFFICIENT_DATA. Confirm yesterday as rest and read again. Training coverage should increase by one day. Recalculate and check that equivalent inputs preserve the explanation and refresh the timestamp.

[Injury reporting](INJURIES.md) supplies a live pain signal for today only. Personal assessments include private reports. Coach assessments and plan previews include only open reports currently shared with that team's owner. The service does not save assessments containing an active pain flag or reconstruct past pain from current reports.
