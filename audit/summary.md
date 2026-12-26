# Verification results

Full rerun on PostgreSQL 16.2 with Python 3.12 and coverage.py 7.18.0 measured 194 tests (78 integration, 116 other), 0 failures, 0 errors and 0 skipped in 307.661 seconds.

The initial run had 193 passes and one failure in wellness sharing. All ten isolated repetitions passed. These are separate runs and are excluded from the full rerun totals.

Ruff lint and formatting passed (194 files checked for formatting). Mypy found no issues across 175 source files. The offline lock check, uv pip check and wheel and sdist builds succeeded. Alembic traversed head → base → 0017_admin with no pending schema differences.

## Coverage by package

Only app/ is measured. Branches count control-flow destinations. The combined percentage weights each statement and each branch equally. Database functions, migrations, deployment configuration and external services are outside this metric.

| Area | Statements | Branches | Combined |
| --- | ---: | ---: | ---: |
| app/api | 885/903 | 122/134 | 97.11% |
| app/core | 174/185 | 43/50 | 92.34% |
| app/db | 32/32 | 2/2 | 100.00% |
| app/integrations | 172/187 | 50/62 | 89.16% |
| app/jobs | 430/514 | 137/164 | 83.63% |
| app/main.py | 57/57 | 0/0 | 100.00% |
| app/modules/accounts | 69/72 | 3/6 | 92.31% |
| app/modules/admin | 115/115 | 0/0 | 100.00% |
| app/modules/analytics | 299/308 | 82/92 | 95.25% |
| app/modules/coach_risk | 217/217 | 31/32 | 99.60% |
| app/modules/dashboard | 91/91 | 0/0 | 100.00% |
| app/modules/heat | 198/203 | 47/54 | 95.33% |
| app/modules/injuries | 274/279 | 49/56 | 96.42% |
| app/modules/notifications | 177/186 | 24/30 | 93.06% |
| app/modules/planner | 289/305 | 50/62 | 92.37% |
| app/modules/readiness | 321/326 | 81/88 | 97.10% |
| app/modules/reports | 198/201 | 31/34 | 97.45% |
| app/modules/sync | 176/183 | 37/44 | 93.83% |
| app/modules/teams | 166/170 | 17/20 | 96.32% |
| app/modules/training_logs | 171/173 | 30/30 | 99.01% |
| app/modules/wellness_logs | 150/151 | 31/32 | 98.91% |
| **All app** | 4661/4858 | 867/992 | 94.50% |

The combined value uses two decimal places. Coverage.py displays the same result as 94% at its default whole-percent precision. The JUnit host name was removed and test database URLs in parameter names were replaced with fixture numbers. One demo test ran longer than the diagnostic traceback interval of 45 seconds and completed successfully. After Pytest and coverage completed, the demo CLI refused a separate seed invocation missing its explicit demo settings. The query-plan run supplied LOADLENS_DEMO=1 and the dedicated local DEMO_DATABASE_URL and succeeded. Quality checks ran separately.
