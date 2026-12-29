# Build progress

Checkpoint for the full build (Milestones 4 to 11). Update it after every milestone.

| Milestone | Status |
|---|---|
| 1-3 Foundation, transformation, KPI dashboard | Done, merged into `main` |
| Real-data fixes | Done, committed on `fix/real-data-analytics`, not merged |
| 4 Business analytics | Done on `feature/business-analytics` |
| 5 AI Copilot | Done on `feature/ai-copilot`; never tried with a real API key |
| 6 Database | Done on `feature/database`; checked on a temporary MySQL 8.0 server |
| 7 SQL Copilot | Done on `feature/sql-copilot`; checked on SQLite and the temporary MySQL server |
| 8 Forecasting, anomalies, statistics | Done on `feature/forecasting` |
| 9 Executive reports | Done on `feature/reports`; PDF rendered by Windows, workbook opened in Excel |
| 10 Accounts | Done on `feature/accounts`; checked in Chrome (SQLite) and on the temporary MySQL server |
| 11 Azure readiness | Prepared on `feature/azure-readiness`; production mode checked locally, no image built, nothing deployed |

All branches are stacked: each one contains the ones before it, so merging
`feature/azure-readiness` brings in everything. Nothing is pushed.

Open, because it needs the owner: merge into `main`, push, a paid Claude API test, a first
Azure deployment, and the decisions in section 4 of `CLAUDE.md`.
