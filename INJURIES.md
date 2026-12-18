# Private athlete pain reports

## Consent and visibility

Require a verified active account and existing v1 consent (assent and guardian evidence for minors). Show the athlete the purpose, retention deadline and access rules before asking separately for storage and sharing consent. Send `consent_version` equal to `injury-v1` only after affirmative agreement. The report records the version and creation time. Sharing records a new grant and time. Deleting the report withdraws storage consent. Revoking sharing preserves the athlete's record.

A team association alone gives nobody access. The athlete may share current structured fields, including dates, body area, severity, status and the active signal with one current team owner. Descriptions remain in an athlete-only table. Coaches see only their own acknowledgements and notes in the current grant. Coach notes are visible to the athlete. Avoid medical advice or sensitive details in notes. No teammate or application administrator access is granted.

Revocation, leaving, removal, archival, owner change, closure and expiry end coach visibility. Rejoining does not restore sharing. New sharing requires another explicit grant. Clients should discard cached details on navigation, scope change or loss of access. Do not put symptoms, notes or identifiers into telemetry or notification previews.

## HTTP contract

All paths below are relative to `/api/v1/injury-reports`. Use a Supabase bearer token except for public guidance. OpenAPI lists the field enums and limits.

| Method and suffix | Use |
| --- | --- |
| GET /guidance | Public support and emergency copy, translation keys, references and configured retention period |
| POST collection | Create a private report, optionally associated with a current team |
| GET collection | Personal history or shared coach inbox. Filter by team_id and status, paginate with offset and limit (default 25, maximum 100) |
| GET /{id} | Current details, permitted timeline and guidance |
| PATCH /{id} | Athlete edits structured fields or description. Send null to erase the description |
| POST /{id}/share | Athlete sends team_id and consent_version |
| DELETE /{id}/share | Athlete revokes access immediately |
| POST /{id}/acknowledge | Coach acknowledges once per grant. Repeating is safe |
| POST /{id}/follow-up | After acknowledgement send action check_in, discuss_adjustment or contact_professional and optional shared note up to 500 characters |
| POST /{id}/close | Athlete ends the report permanently |
| DELETE /{id} | Athlete erases report, description, timeline and events, returning 204 |
| GET /notifications | Paginated recipient events for live grants, newest first |

Coaches supply the team_id query parameter on list, detail, acknowledgement and follow-up. Out-of-scope IDs return 404. Invalid transitions return 409. A minimal creation request looks like this.

```json
{"consent_version":"injury-v1","body_area":"knee","pain_severity":4,"onset_date":"2026-01-05"}
```

Severity is a self-reported integer from 0 to 10. Onset must be on or before report_date, which defaults to today in the athlete's timezone and cannot be in the future. Optional description accepts up to 1000 characters. Reports start active. Active, monitoring and improving all remain open even at zero severity. Closing never clears anyone for sport.

Events for sharing, structured changes while shared, acknowledgement and follow-up are written in the same transaction. No external push or email delivery is configured. Private edits generate no coach event. Readiness uses only an authorized open-report flag for today. Absence means unknown. No severity cutoff, diagnosis, treatment or return decision is inferred.

## Guidance review

Show support and urgent guidance before submission, including when the user is offline. Encourage contact with a trusted coach or adult and a qualified healthcare professional. Never wait for an app response during an emergency. The copy references [CDC head impact danger signs](https://www.cdc.gov/heads-up/signs-symptoms/), [NHS severe breathing difficulty guidance](https://www.nhs.uk/symptoms/shortness-of-breath/) and [Sri Lanka's 1990 ambulance service](https://www.1990.lk/). These are examples, not a triage checklist. Obtain local clinical and safeguarding review of wording, translations and consent before deployment.

## Operations and verification

Run after configuring the database roles described in README.

```sh
uv run --locked alembic upgrade head
uv run --locked uvicorn app.main:create_app --factory --reload --no-access-log
```

Set INJURY_RETENTION_DAYS (default 90, range 1–365) for new reports. Edits never extend expiry. Forced RLS hides expired rows immediately. Schedule the following daily with isolated MIGRATION_DATABASE_URL credentials outside the web process.

```sh
uv run --locked python -m app.jobs.injury_retention
```

The job physically purges expired reports and deletes access metadata after 90 days. Successful API reads, changes, event retrieval and readiness access record actor, athlete, report ID, operation and time without report contents. The runtime can only append audit entries. They survive individual report deletion. Profile deletion cascades to associated access records. Separately restrict and audit privileged database access and configure backup expiry with the hosting provider. The retention defaults are deployment choices pending local policy review.

For a manual check create a private report in Swagger, then confirm an owning coach sees an empty list. Share with the team and check the coach sees structured details without the description. Acknowledge and add a check-in, verify the athlete's timeline, then revoke. Confirm coach detail returns 404 and the team readiness signal disappears. Delete as the athlete and confirm the personal history no longer includes it.
