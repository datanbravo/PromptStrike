# Christian PR 81 evidence handoff

Provide the original artifacts from the same scoped run. Keep the PR #81 v1 JSON format and existing test implementation.

| Item | What to provide |
|---|---|
| Receipt and raw JUnit | Original converter JSON and the exact UTF-8 pytest xunit1 XML bytes it references. For E-09, the expected file is `pr81-scoped.xml` with SHA-256 `d8c5ab2edd5cb868c48543fe010ad23dadaafdd485a5e8219e405607f5c66f84`. The person who retained the replay should supply that exact XML. A later run needs its own receipt and hashes. |
| Tested source | Full tested commit, dirty-tree flag, and the read-only snapshot preserving every repository-relative path in `run.source_files`. Include the original per-file manifest and the tested manifest digest if delivered separately. If the worktree was dirty or the commit was a synthetic replay commit, explain how it relates to the original PR head and provide the tested bytes. Commit details or a manifest alone cannot verify file bytes. |
| Run metadata | UTC start and end times if recorded, receipt generation time, operating system, architecture, Python and package versions, and the test scope. Preserve the embedded JUnit `assessment_evidence_metadata`. Supply sanitized notes on the exact command, selected node IDs, pytest JUnit family, and converter command. Distinguish the controlled fixture run from any live environment. |
| Integrity and provenance | Provide SHA-256 values for the delivered receipt, raw XML, and any snapshot archive, plus the authorized handoff source. Preserve the original test and converter artifact filenames in private handoff metadata. |

E-09 records the synthetic local replay commit `b40b164260bbc8eab0378d7589bbac6bf4057118`. The exported PR #81 head is `b5b24a91ad7603d8c7a9417dadeb21826c1b9659`. Explain that relationship explicitly when supplying the replay source. Use the embedded run metadata and `controls[].checks[].check_id` to identify each case. In the XML, the testcase properties `v_id` and `check_id` bind the exact V-ID and pytest node ID, including parameter suffixes. The official C-ID remains a separate registry field. The 23 E-09 cases are grouped under V-222585, V-222604, V-222609, and V-222612.

Use an approved restricted handoff location. Raw JUnit can contain diagnostic text. Keep original XML byte-for-byte for digest comparison and limit access. If the raw artifact cannot be shared safely, record it as withheld and leave it unverified. Share sanitized derivatives separately with their own hashes. Exclude passwords, API keys, private signing keys, real request data, full environment dumps, and unrelated files. The coordinator never publishes raw diagnostics.

## Inspect locally

From `work/`, using Python 3.14:

```sh
python3.14 -B -m stig_coordinator inspect-evidence tests/fixtures/cj-pr81-scoped-evidence.json
python3.14 -B -m stig_coordinator inspect-evidence handoff/receipt.json \
  --junit handoff/original.xml --source-snapshot handoff/snapshot \
  --deployment-context handoff/context.json
```

The second command is for later use with supplied artifacts. Omit an unavailable option. The command is read-only and emits sanitized JSON on stdout. It does not write a production audit, evidence bundle, or reviewer record. Exit 0 means inspection completed without invalid or missing *supplied* inputs. Omitted artifacts remain `not_supplied`. Exit 2 identifies invalid or missing supplied inputs, and the JSON preserves independent checks that succeeded. If the receipt is invalid, the report keeps all 42 controls with no accepted machine outcomes.

Use `case_evidence` to see the exact pytest node, reported outcome, and whether that case reconciled against the raw JUnit. `supporting_artifacts_reconciled` means the JUnit and listed source bytes match and the machine scope is complete. `junit_reconciled_support_incomplete` means case evidence matched but other support or scope is incomplete. `reported_only` keeps the producer's outcome separate from verification. Source provenance, applicability, and human review remain independent.

After authorized review of the handoff, the existing `import-evidence` command accepts the same original JSON with `--junit` and `--source-snapshot`. It preserves prior verification bundles and rejects duplicate imports. Use `inspect-evidence` for read-only assessment and optional context validation. Context is not an input to evidence publication or execution authorization in Stage 3D.
