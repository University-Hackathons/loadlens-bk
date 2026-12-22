# Backend localization

The profile is the source of truth for notification language. The supported identifiers are `en` (English), `si` (Sinhala) and `ta` (Tamil). Registration through POST /api/v1/auth/bootstrap defaults to English. Repeating bootstrap preserves an existing preference. Send `{"language":"si"}` to PATCH /api/v1/users/me and confirm through GET /api/v1/auth/me. Unsupported identifiers, regional variants and explicit null return HTTP 422. A request header cannot silently change a saved preference.

## Response contract

GET /api/v1/notifications and PATCH /api/v1/notifications/{notification_id} include a message on each item. A weekly summary can return the following message.

```json
{
  "key": "notifications.weekly_summary",
  "parameters": {"week_start": "2026-12-14", "count": 17},
  "language": "ta",
  "text": "2026-12-14 தொடங்கும் வாரத்தில் அணி பதிவு செய்த பயிற்சி அமர்வுகள் — 17"
}
```

The inbox renders on read. Push delivery reads the current preference immediately before each send. Lock-screen text uses only notifications.push and contains no report, team, metric or identity data. A missing or empty translation for a known key or an unsupported stored preference falls back to English. The language field identifies the rendered text. Each new key requires an English template. Only trusted templates are formatted. A zero count remains zero. An absent count or date produces an unavailable message.

Readiness explanations and triggered indicators carry key and parameters. Heat assessments, planner previews, comparison slots and history also carry explanation.key and explanation.parameters. The original heat reason remains available. Parameters include the recommendation and available heat_index_c, caution_c and stop_c values. Missing measurements are omitted. Render keys with a reviewed client catalog and fall back to the English entry if a translation is missing. Keep values numeric until display. Locale never selects rules, units, thresholds, dates or timezones.

API errors retain code and request_id. Stable codes include unauthorized (401), forbidden (403), not_found (404), conflict (409), unprocessable_entity (422), internal_server_error (500) and service_unavailable (503). Translate display labels on the client. Branch on the code or HTTP status. Keep machine identifiers, enum values, timestamps, hashes and user text intact.

Use UTF-8 JSON and PostgreSQL UTF8. Display names, team and venue names, descriptions, session titles, notes and report text accept Unicode subject to their existing length, whitespace and control-character rules. Do not translate these fields or interpret them as templates.

## Production review

**Pending native-speaker and domain review for Sinhala and Tamil.** Before releasing localized health, pain, readiness or heat-safety guidance, have a native speaker and the relevant health or heat-safety specialist check each translated key against the English source. Include urgency, uncertainty, thresholds, units, official restrictions and clearance disclaimers. Record the reviewers, catalog revision and approval date. Keep unapproved safety wording in English. The backend emits keys and structured values for readiness and heat, with no translated clinical guidance. Operational notification prompts carry no medical advice.

## Verification

Run the PostgreSQL integration suite as documented in README. To check manually, switch an account with a weekly summary through all three languages, reload its inbox and compare the message text, key and count. Read the same historical heat assessment in each language. The recommendation and numeric parameters must match. Try an unsupported language and verify the previous preference remains intact.
