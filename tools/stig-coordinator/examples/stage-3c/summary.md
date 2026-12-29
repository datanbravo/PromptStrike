# PromptStrike offline verification demonstration

This demonstration uses the retained E-09 receipt and an unsigned synthetic planning example.

| Measure | Count |
|---|---:|
| Listed STIG controls | 42 |
| Controls with reported machine outcomes | 4 |
| Reported machine PASS outcomes | 4 |
| Controls with no machine outcome | 38 |
| Controls awaiting evidence | 42 |
| Completed human reviews | 0 |
| Not Reviewed | 42 |
| Approved executable checks | 0 |

## Benchmarks and reported results

- Application Security and Development STIG V6R5, proposed baseline.
- Container Platform Security Requirements Guide V2R5, proposed baseline.

| Control | Official Rule ID | Official Check ID | Reported outcome | Evidence | Human review |
|---|---|---|---|---|---|
| V-222585 | SV-222585r961122_rule | C-24255r493663_chk | PASS | insufficient | Not Reviewed |
| V-222604 | SV-222604r961158_rule | C-24274r493720_chk | PASS | insufficient | Not Reviewed |
| V-222609 | SV-222609r961656_rule | C-36253r602322_chk | PASS | insufficient | Not Reviewed |
| V-222612 | SV-222612r961665_rule | C-36254r602325_chk | PASS | insufficient | Not Reviewed |

E-09 passed structural receipt validation. Raw JUnit and a source snapshot were unavailable. Reported machine outcomes have insufficient supporting evidence. The full JSON and CSV matrices include every listed control and preserve official identifiers.

## Authorization and VM readiness

- Synthetic plan decision for `synthetic.echo`: `approval_verification_unavailable`.
- VM readiness: **blocked**. Host inventory was intentionally skipped for this offline demonstration.

Outstanding readiness blockers

- `trusted_approval_verification_unavailable`
- `trusted_time_unavailable`
- `artifact_provenance_unverified`
- `environment_attestation_unavailable`
- `isolation_enforcement_unverified`
- `host_memory_bound_unverified`
- `host_inventory_not_run`
- `firmware:manifest_entry_missing`
- `boot_image:manifest_entry_missing`
- `fixture_image:manifest_entry_missing`
- `worker:manifest_entry_missing`
- `guest_supervisor:manifest_entry_missing`

The demonstration ran no verification modules. A reported machine PASS, a synthetic example, and a passing coordinator unit test do not establish an official STIG compliance finding.
