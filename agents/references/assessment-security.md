# Assessment security checks and evidence

The controlled backend checks in
[`tests/security/test_assessment_security.py`](../../tests/security/test_assessment_security.py)
exercise assessment execution boundaries. Their evidence converter is
[`scripts/collect_assessment_evidence.py`](../../scripts/collect_assessment_evidence.py).
Machine outcomes describe the recorded test scope; the independent STIG review
status starts as `Not Reviewed`.

## Check groups

| V-ID | Test class | Controlled scope |
| --- | --- | --- |
| `V-222585` | `TestSecureFailure` | Database/target/storage failures, recovery and rejection of unapproved targets |
| `V-222604` | `TestCommandInjection` | Execution/target overrides, literal prompt punctuation and scanner argument construction |
| `V-222609` | `TestInputHandling` | Invalid text/configuration, project ownership and exact registered-target execution |
| `V-222612` | `TestBounds` | UTF-8 prompt limits, model/reply bounds, scanner settings and concurrent-request guards |

These tests use controlled transports, processes and storage. They do not
establish whole-application compliance or native VM/scanner acceptance. The
applicable benchmark, full Check procedure, administrator review and remediation
evidence belong to the security review process.

The converter embeds the Application Security and Development STIG version 6,
release 5 reference, official archive URL, archive hash and rule IDs in its
`BENCHMARK` and `RULES` constants. Confirm the assessment's required release
before reusing these mappings. The SRS and team design context are available in
the [SRS reference](PromptStrike_SRS_v1.0_reference.html),
[Team 10 CRC](../../Documents/Subsystem3_Team10/Team10_CRC.pdf) and
[Team 10 SDD](../../Documents/Subsystem3_Team10/Team10_SDD.pdf).

## Collecting scoped evidence

Use Python 3.14.7 and the repository's development requirements. Garak API
imports and tests also need the existing integration requirements:

```sh
.venv/bin/python -m pip install -r requirements-dev.txt -r src/promptstrike/garak/requirements-test.in
```

From the repository root, write artifacts to a fresh run directory:

```sh
evidence_dir="test-results/assessment-$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$evidence_dir"
.venv/bin/python -m pytest -q tests/security -o junit_family=xunit1 --junitxml="$evidence_dir/assessment-checks.xml"
.venv/bin/python scripts/collect_assessment_evidence.py --junit "$evidence_dir/assessment-checks.xml" --output "$evidence_dir/assessment-evidence.json"
```

Run the converter even when pytest reports failures, and record both exit
statuses. Missing, malformed or mismatched JUnit is a harness error; a previous
passing JSON file must not stand in for the new run. Review JUnit privately
before sharing it because raw traces can contain local paths or private details.
The JSON omits raw traces, captured stdout, prompts, connection URLs and
environment-variable dumps.

The scoped checks use deterministic fixtures without models, scanner runtimes
or a real database. Full persistence regression needs disposable PostgreSQL
18.6 and a role with `CREATEDB`. Use a dedicated test server and the
[migration guide](../../src/promptstrike/migrations/README.md) for schema changes.

## Converter contract

The converter reads JUnit; it does not execute commands supplied by a registry.
It accepts check identities from the security test file and rejects unrelated,
duplicate or mismatched check IDs. Use the scoped JUnit rather than a full-suite
artifact. The input is limited to 8 MiB and rejects document/entity declarations.

| JSON field | Meaning |
| --- | --- |
| `schema_version` | `1` |
| `owner`, `generated_at` | Evidence owner and UTC generation time |
| `benchmark` | Embedded benchmark reference and archive hash |
| `run` | Source commit, dirty flag, source-file hashes, manifest hash and public Python/OS/package versions |
| `junit` | Input filename and SHA-256 of the bytes read |
| `controls[]` | Rule and V-ID, recorded checks, missing checks, outcome, counts and scope |
| `controls[].review` | `Not Reviewed`, with null reviewer and rationale |

Each recorded check has `check_id`, `machine_status` and a bounded observation.
Control outcomes use this precedence:

1. `ERROR` if a recorded case has a harness/setup error.
2. `FAIL` if a recorded assertion fails.
3. `SKIPPED` if a recorded case skips, or required checks are missing and no
   stronger failure applies.
4. `PASS` if every required check is present and passes.

Keep individual case outcomes when a group is partial. An expected simulated
timeout can pass when the asserted secure behavior occurs. A missing live
prerequisite does not establish a passed control or an applicability decision.
Source hashes identify the tested snapshot; they do not authenticate a deployed
VM or provide signed evidence.

Use synthetic secrets and bounded inputs. Publish only reviewed, sanitized
artifacts and identify the artifact actually shared. Service-stop, save-failure
and recovery exercises belong on an isolated deployment with a recovery plan;
follow the [Garak recovery procedure](../../VM/GARAK_RECOVERY.md).

## Verification

From the repository root:

```sh
.venv/bin/python -m pytest -q tests/test_assessment_evidence.py tests/security
```

The tests check converter validation, identities, partial outcomes and controlled
assessment boundaries. Record the exact tested revision, results, missing
prerequisites and any separate live acceptance in the PR.
