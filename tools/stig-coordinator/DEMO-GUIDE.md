# Offline demonstration guide

Run the demonstration from the standalone coordinator checkout with Python 3.14. No packages, credentials, runtime services or existing output files are required. The checkout must include the package data, the Stage 3B example directories, and the retained E-09 receipt under `tests/fixtures/`.

## Reproduce in a clean copy

From the coordinator's `work/` directory:

```sh
clean=$(mktemp -d "$PWD/.stage3c.XXXXXXXX")
cp -R stig_coordinator tests examples "$clean/"
cd "$clean"
python3.14 -B -m stig_coordinator demo --output customer-review
python3.14 -B -m stig_coordinator demo --output repeat-review
diff -r demo-output/customer-review demo-output/repeat-review
python3.14 -B -m unittest discover -s tests -q
```

The two exports should be byte-identical. The command prints a relative output directory and exits 0 after publishing all files, even though the authorization and readiness decisions are blocked. Invalid names, occupied destinations, invalid input, or unsafe storage return exit 2. Use a new single directory name each time. A blocked decision in the reports is the expected result.

The command calls existing receipt, report, planning and preflight functions directly. It validates E-09 without JUnit or a source snapshot, uses the unsigned synthetic registration and policy fixtures, and evaluates preflight with host inventory explicitly skipped. It does not call the live inventory CLI or write to the production evidence store, audit log, admission ledger or review records. Output is published to a private `demo-output/` directory with a fresh, non-overwriting destination for each run.

## Review the output

| File | What it shows |
|---|---|
| `summary.md` | Customer-facing counts, proposed benchmarks, reported results, and readiness blockers. See the [checked-in example](examples/stage-3c/summary.md). |
| `control-matrix.json`, `control-matrix.csv` | All 42 listed controls in SRS order, with official identifiers, scoped evidence and independent review status. |
| `receipt-validation.json` | Valid receipt structure, unavailable JUnit and source snapshot, and unverified provenance. |
| `evidence.json`, `evidence-index.json` | Sanitized E-09 observations and the hashes of the indexed evidence and matrix artifacts. |
| `execution-plan.json` | All 42 control rows and the unsigned synthetic check blocked as `approval_verification_unavailable`. |
| `vm-readiness.json` | Blocked readiness, missing artifacts and unverified controls. Host inventory was intentionally skipped, so this file does not characterize the host's QEMU or HVF support. |

E-09 reports machine PASS for four controls with insufficient supporting evidence. The other 38 have no machine result. All 42 await evidence for final disposition and remain `Not Reviewed`. Zero checks are approved or executable. Neither the unsigned plan nor the unit tests establish STIG compliance.
