# Juniper Health Service

FastAPI backend for tenant-scoped healthcare member ingestion, reconciliation, and care-management worklists.

## Features
- Idempotent member and claims ingestion.
- Event-time-based reconciliation and field provenance.
- Member lookup and care-manager filtering.
- Configurable priority worklists and outreach eligibility.
- Idempotent outreach outcome recording.
- Ingestion status, rejected-row tracking, health and readiness endpoints.

## Run Locally
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload

## API
Health: GET /health
Readiness: GET /ready
Admin endpoints require X-Admin-Key:
- POST /admin/ingest?source=members_page_1
- POST /admin/ingest?source=members_page_2
- POST /admin/ingest?source=claims
- POST /admin/ingest/upload?source=members
- POST /admin/ingest/upload?source=claims
- POST /admin/members/lookup
- GET /admin/members
- GET /admin/worklist/{care_manager}
- POST /admin/outcomes
- GET /admin/status

## Assumptions
- Identity is tenant_id plus member_key; no fuzzy matching.
- Member snapshot_date is used as the effective event time.
- Claims use service_date as event time; received_date is arrival time.
- Only claims marked closes_gap close an exact matching gap.
- Only granted consent, valid phone, and non-deceased status qualify for outreach.
- Missing appointment data remains unknown.
- Priority scoring is an illustrative configurable heuristic, not clinical advice.

## Priority Formula
(5 - risk_tier) * PRIORITY_RISK_WEIGHT + min(open_gap_count, MAX_SCORED_GAPS) * PRIORITY_GAP_WEIGHT

## Tests
Run: python -m pytest -q

## Scaling to 5 Million Members per Tenant
For production scale, move ingestion to asynchronous workers backed by a durable queue. Process bounded batches with retries and idempotent writes. Use PostgreSQL with tenant-scoped indexes, bulk upserts, connection pooling, and separately indexed claims and provenance. Precompute or cache read-heavy worklists, with invalidation when member data changes. Add tenant-aware authorization, audit trails, and production monitoring.

## AI Use
AI assistance was used for implementation guidance, code drafting, debugging, and test suggestions. I reviewed and adapted the code, ran the application and tests, and made the final implementation decisions. No AI-generated clinical decisions are used.

## Limitations / Cut List
- Single-process synchronous MVP; no background queue.
- Shared admin API key; no full user roles or RBAC.
- No appointment data or messaging integration.
- Priority weights require approval by operations.
