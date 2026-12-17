# Recovered ocean scientific baseline V12

This directory preserves the recovered production V12 baseline for audit and reproducibility only. It is deliberately outside deploy, function, migration, and workflow paths.

```text
BASELINE_PURPOSE=AUDIT_AND_REPRODUCIBILITY_ONLY
PRODUCTION_DEPLOYMENT_APPROVED=NO
MIGRATION_EXECUTION_APPROVED=NO
FUNCTIONAL_CORRECTIONS_INCLUDED=NO
```

- Edge Function: `ocean-scientific-indicators`
- Historical and current observed version: `12`
- Deployed bundle SHA256: `6f5364a8a62fcfa90a3bca0d893edd924b2db455341f08dbe2cd08616c82980e`
- Source recovered at: `2026-12-16T15:28:55Z`
- Current metadata rechecked during R7: V12 remained ACTIVE with the same bundle hash.
- Five recovered modules are preserved byte-for-byte under `deployed-source/`.
- Migration `20261211180019` is reconstructed from four registered statements. Original migration bytes are unproven. The `.sql.txt` file is historical evidence and must not be executed automatically.
- RPC files preserve catalog definitions as recovered, with one final LF in each evidence file.
- I02/I05 methodology identifiers diverge between seed/current rows and V12 code/RPC requirements. No identifier was changed.
- BLK-03 through BLK-11 remain open; BLK-01 and BLK-02 are only locally documented until a later authorized remote publication.
- No scientific, security, concurrency, provenance, telemetry, OIDC, or HTTP-500 correction is included.

See `BASELINE_MANIFEST.json`, `R6_FINDINGS_DISPOSITION.json`, and `HISTORICAL_BLOCKERS.json` for exact evidence and limitations.
