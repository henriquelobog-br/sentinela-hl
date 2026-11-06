# R19-B Acceptance Evidence Freeze v1

- **Project:** SENTINELAHUB
- **Phase:** R19_B_ACCEPTANCE_EVIDENCE_FREEZE_R2
- **Acceptance scope:** local scientific admission only
- **Verdict:** PASS (`R19_B_ACCEPTANCE=PASS`)
- **Production activation:** NO

This document freezes local R19-B acceptance evidence. It does not re-run tests, SQL, or HTTP. Historical execution remains `HISTORICAL_REPORT_ONLY`.

## Local acceptance verdict

`R19_B_FINAL_ACCEPTANCE_READ_ONLY_AUDIT=PASS`

Mandatory requirements: 9 passed, 0 blocked.

This local PASS does not imply R18 complete, physical acquisition, n8n activation, production migration 044, git commit, or production deploy.

## Git HEAD and protected SHA256

Expected HEAD: `8689cf56a928b342aeabb8fa5b9b96eef3342e1c`

| Path | SHA256 |
|------|--------|
| sentinela/persistence/run_audit.py | 08cb70fe732b57b8e4519d1233d8b1023640a9839010988e862cd9dad329464e |
| sentinela/cli/tests/test_run_precipitation.py | ccff81035788ea5eb1e0cc62b4bcd705a4af8a974a9d72bffd396eb4d271d668 |
| sentinela/persistence/supabase_store.py | 18fb6a29ddb351731bae6046dde0561f9a8331b19a76342cc24ef4dad29c6fe2 |
| sentinela/cli/run_precipitation.py | 55d40bd68497d67aa98c724c865c4e4b9b345204194f1d99ca5e1226eb5ef4cb |
| supabase/migrations/044_precip_admit_idempotency.sql | 4f2eae902d1029237220dfc440dc6edd136dee782bd53f89fd0a60d56b891a45 |
| supabase/migrations/040_precip_signal_v1.sql | 4cd126fe2cc72406da7dd1bdcdbbb0bf06ef68f367f38659b9f086975acc11ee |
| supabase/migrations/041_precip_observation_sets.sql | 432896ce28063489af02e6b561bc31e10c6a8e6700462cbb5ee93a8c972352a4 |
| supabase/migrations/042_precip_verification_area_gate.sql | 4844b9708ab0da0a8a48bdafed90003d6be7a683cf993308310acab15905b38e |
| supabase/migrations/043_precip_verification_immutable_retry.sql | ea6e3043af7609a7ecd8effd78b696cdcc9976db0fc5bb19ce52cc0a5aaf8928 |
| data/precipitation/r18-input-freeze-2026-11-04-br-es-20mm.v1.json | ddd21e23d8fc1b4d98ace3bb6194d2c71de663db2982875f937a848fe0762c06 |
| data/precipitation/r18-input-freeze-2026-11-04-br-es-20mm.v2.json | 23ea57136b850062c1267c22d2a55ab12338326b2998a72a71d2122b2d99884b |
| docker/operational/workflows/sentinela-precipitation-verification.json | e76e147df99a4957f2be4f50179be7bed93bada6e0e1cf80318e964098a4589e |

n8n workflow `active` is false.

## Historical execution timeline

All execution counts below are historical session reports, not re-runs in R2.

1. R19-B-R4: 43 offline tests passed.
2. R19-B-R5: isolated PostgreSQL atomicity and two-session concurrency.
3. R19-B-R5-R1: PASS_FEASIBILITY.
4. R19-B-R5-R2: HOLD at G08 (`UUID(None)` on `reconciliation_required`).
5. R19-B-R5-R2-R1: Python contract fix; 55 offline tests passed.
6. R19-B-R5-R2-R2: real HTTP E2E PASS; synthetic JWT negatives PASS; 55 offline tests passed.
7. R19-B-FINAL-ACCEPTANCE: PASS; nine mandatory requirements approved.
8. R19-B-EVIDENCE-FREEZE-R1: PASS_READ_ONLY_ARTIFACT_PLAN.

## Nine mandatory acceptance requirements

01. Baseline identities — PASS — DIRECT_STATIC_VERIFICATION.
02. Local Python contract and 55 offline tests — PASS — HISTORICAL_REPORT_ONLY (not re-executed in R2).
03. Migration 044 identity, unified uniqueness and admission RPC — PASS — static SQL plus historical isolated catalog.
04. Isolated PostgreSQL atomicity and two-session concurrency — PASS — HISTORICAL_REPORT_ONLY (cluster discarded).
05. Real HTTP store integration — PASS — HISTORICAL_REPORT_ONLY (stack discarded).
06. Negative JWT authorization — PASS — HISTORICAL_REPORT_ONLY.
07. Blocked outcomes and zero provider execution — PASS — static CLI plus historical tests.
08. Legacy unkeyed precipitation HOLD — PASS — static 044 plus historical E2E.
09. n8n inactive — PASS — DIRECT_STATIC_VERIFICATION.

## Two non-blocking limitations

A. `hold_unknown_state` — ADVISORY — NON_BLOCKING — STATIC_AND_RELATED_OFFLINE — dynamic E2E NOT_TESTED.

B. Unexpected HTTP JSON body — ADVISORY — NON_BLOCKING — RELATED_OFFLINE_TESTS — live HTTP injection NOT_TESTED.

Neither limitation is recorded as dynamically validated.

## Evidence provenance and limitations

Execution evidence in this freeze is `HISTORICAL_REPORT_ONLY` unless labeled `DIRECT_STATIC_VERIFICATION`. No primary execution logs exist in the repository. This freeze does not claim tests, database operations, or HTTP requests were executed in R2.

## Deferred operational and production actions

R18 complete; physical acquisition; R19 production activation; production application of migration 044; n8n activation; git commit; production deploy.

## JSON manifest reference

- Path: `docs/evidence/r19-b-acceptance-evidence-freeze.v1.json`
- SHA256 (complete file bytes, including trailing LF): `7d7b9f1fb7c0863dca2b2619eb4f1d126261e285ab1a82821a733add49a2baff`
- Serialization: PYTHON_JSON_SORTED_KEYS_COMPACT_ASCII_V1

This Markdown file does not embed its own SHA256.

## Future verification procedure

1. Confirm git HEAD is `8689cf56a928b342aeabb8fa5b9b96eef3342e1c` or record a later authorized freeze.
2. Recompute SHA256 of each path in the protected table and compare to this freeze.
3. Recompute SHA256 of the JSON artifact and compare to the value above.
4. Confirm Markdown still lists nine mandatory requirements and two non-blocking limitations.
5. Do not treat this document as production authorization.
