# Venue heat advisor

The planner can display the venue forecast and athlete readiness independently. No heat result changes readiness, and no athlete information goes to the weather provider. **A forecast cannot establish that training is safe.** Current official restrictions, school decisions, and observed venue conditions take precedence. Check the full session interval, including conditions during activity. This API evaluates individual start times only.

## HTTP contract

All routes require a verified bearer token and current consent. Pass the team's UUID as `team_id`, its existing venue UUID as `venue_id`, and the planned instant as `session_at` (ISO 8601 with offset, e.g. `2026-12-20T15:45:00+05:30`). Encode the plus sign in query strings. A venue lookup uses stored coordinates and its IANA timezone. Arbitrary request coordinates and rule overrides are rejected.

| Method and path | Access and response |
| --- | --- |
| GET `/api/v1/heat/forecast` | Team owner or active athlete member. Query parameters above. Returns the hourly series and selected hour. |
| GET `/api/v1/heat/assessment` | Owner only. Same query. Preview the selected assessment, venue-local day's hours and upcoming alternative slots without saving. |
| POST `/api/v1/heat/assessment` | Owner only. Same three fields as JSON. Returns 201 with a new assessment, including UNKNOWN outcomes. |
| GET `/api/v1/heat/assessment/history` | Owner only. Query by team and venue, `limit` 1–100 (default 25), `offset` 0–100000. Newest first. |

401 indicates authentication failure, 403 a role or account restriction, 404 inaccessible team or venue, 409 a changed venue and 422 invalid inputs. Weather failures are normal response states. History preserves original evidence and freshness **at evaluation time** and must never be presented as current advice. Forced PostgreSQL RLS restricts history to owners of active teams. Runtime permissions allow select and insert. Venue deletion removes its history.

## Weather and uncertainty

Display attribution [Weather data by Open-Meteo](https://open-meteo.com/) alongside forecasts. Check [provider terms](https://open-meteo.com/en/terms) before deployment. This integration targets the public endpoint. The [Forecast API](https://open-meteo.com/en/docs) requests 168 hourly UTC Unix timestamps, air temperature at 2 m (°C), relative humidity at 2 m (%), shortwave radiation (W/m², mean over the preceding hour), and wind speed at 10 m (m/s). Select the UTC hour containing the planned start, without interpolation or substituting a nearby slot. Convert timestamps to the venue timezone for display. A 12:00 Colombo start selects 06:00 UTC (11:30 Colombo).

`fetched_at`, `age_seconds` and `expires_at` describe retrieval freshness. The best-match series does not establish a single model issuance time. `lead_seconds` is time until the session at selection. Grid values may differ from local shade, surfaces and exposure. Neither a confidence interval nor exact local conditions can be inferred. Display `uncertainty`, `limitations`, `issue` and `missing_fields` alongside results. Recheck before activity.

Each worker maintains a 256-coordinate LRU cache, with `WEATHER_CACHE_SECONDS` defaulting to 900 and `WEATHER_TIMEOUT_SECONDS` to 2 per HTTP phase. Concurrent refreshes for a coordinate receive a pending state. A transport error, 408 or 5xx gets one retry after 100 ms. Other failures back off for 30 seconds. HTTP 429 pauses upstream calls across that worker for Retry-After or one minute. Expired data can be shown for up to six hours from retrieval on refresh failure. Missing slots, partial data, wrong units, stale results and unavailable weather cannot authorize exercise.

## Calculation and policy

`nws_heat_index_v1` implements the [NWS/WPC equation](https://www.wpc.ncep.noaa.gov/heat_index/details_hi.html) for environmental screening in shade with light wind. Convert temperature to Fahrenheit T and use humidity R in percent. Average T with the simple estimate 0.5 × (T + 61 + 1.2 × (T − 68) + 0.094 × R). At an average of 80°F or above use the Rothfusz regression and its low-humidity or high-humidity adjustment. Convert back to Celsius. The implementation conservatively restricts inputs to 80–112°F and 0–100% RH to limit extrapolation. These are method guards, not sport thresholds. Estimates can be unreliable at extreme combinations. No heat index is returned outside that temperature interval.

This is **not WBGT**. Radiation and wind are reported separately. The estimate cannot account for direct sun, exertion, clothing or acclimatization. Never apply WBGT thresholds to it. See [NWS heat tools](https://www.weather.gov/media/safety/Heat-Tools-2026.pdf) and [NATA exertional heat illness guidance](https://pmc.ncbi.nlm.nih.gov/articles/PMC4639891/), especially recommendation 12. The latter's example WBGT bands are unsuitable as Sri Lankan school heat-index thresholds. A [Sri Lankan Department of Meteorology advisory](https://www.drrweb.dmc.gov.lk/images/dmcreports/Warm_Weather_Advisory_at_1600hrs_on_2026__1788345385.pdf) illustrates date-specific warnings. It supplies no standing school exercise permission. Check current [Ministry of Education](https://moe.gov.lk/) and school directives for each venue. There is no automated circular feed.

`HEAT_POLICIES` is a server-only JSON map indexed by venue UUID. It ships empty. Operators must verify applicable official restrictions and obtain documented local review before adding a policy. Configuration validation cannot authenticate a sign-off. Restart workers after changes. Record new versions when evidence changes and recheck after venue relocation.

- Require `version`, `reviewer`, `approval`, `source` (reviewed exertional guidance reference), `school_directive` and offset-aware `start`, `end`. Use public references for source and directive. Review and approval identifiers stay server-side.
- `closures` is an array of objects with offset-aware `start`, `end` and official `source`. Express Sri Lankan dates using +05:30. Windows include the start and exclude the end. A closure matching the requested start always yields STOP, including during provider failures. Closure windows have independent validity.
- Omit both thresholds for closure-only operation. Otherwise set reviewed `caution_c < stop_c` specifically for this forecast shade heat index. Both evaluation time and session start must fall inside the policy window. Compare unrounded values. At or above stop yields STOP, at or above caution yields CAUTION. Lower values yield UNKNOWN unless `allow_go` was explicitly approved and enabled. GO means only that the configured planning screen did not flag the start.
- Keep `include_nata_breaks` false unless local review adopts NATA recommendation 12. When enabled for GO or CAUTION, `heat.nata2015.shaded_breaks` means plan shaded or cooled breaks adapted to intensity and conditions. `heat.nata2015.time_to_drink` means leave sufficient time for everyone to drink. No fixed volumes or schedules are generated.
- Missing or expired approval, missing weather inputs or an unsupported calculation yield UNKNOWN unless a closure takes precedence. Never interpret UNKNOWN as permission.

## Verification

Run `uv run --locked alembic upgrade head` and `uv run --locked uvicorn app.main:create_app --factory --reload --no-access-log`. In [Swagger](http://127.0.0.1:8000/docs) authorize a coach, create a venue under an owned team and preview a future start within the forecast window. Confirm UNKNOWN with empty policies. POST the same inputs and verify the saved ID in history. A different coach must receive 404. For automated verification use the README's disposable PostgreSQL setup and `uv run --locked pytest tests/test_heat.py tests/integration/test_heat_api.py`. All weather requests in tests use synthetic responses.
