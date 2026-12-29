# PromptStrike STIG coordinator

Stage 2 is a standalone, offline Python 3.13+ package for validating and planning verification of the 42 CAT 1 controls listed in SRS §3.4.2. It keeps the registry, execution policy, machine evidence, applicability, and human review separate. All benchmarks and evidence-owner assignments are supplied proposals. The execution policy has zero approvals.

Run directly from this directory with Python 3.13 or 3.14. The commands require only the standard library. The examples below use 3.14; on the customer Kali VM, substitute `python3.13` or run `sh scripts/vm-smoke.sh` to select the installed version. The SRS-preferred Python version is 3.14.7; supporting 3.13 is a compatibility accommodation for the customer VM and does not replace deployment-version approval.

```sh
python3.14 -B -m stig_coordinator validate
python3.14 -B -m stig_coordinator plan
python3.14 -B -m stig_coordinator matrix --output control-matrix.json
python3.14 -B -m stig_coordinator validate --christian-evidence tests/fixtures/cj-pr81-scoped-evidence.json
python3.14 -B -m unittest discover -s tests -v
```

Place `--registry PATH` before the subcommand to select a local PR #82 v1 registry. `plan --registrations PATH` accepts declarative pytest registrations for planning. A registration remains unapproved. `matrix --christian-evidence PATH` includes scoped machine observations and labels their provenance as supplied and unverified. Validation errors return exit code 2. The matrix command streams to standard output by default. Use `--output NAME.json` or `--format csv --output NAME.csv` to write a private file under `output/reports/` without overwriting an existing file.

The packaged registry is the added JSON from the local PR #82 patch at `06ab40bce1f5a8759c38630743adb194a363614f`. The test fixture is the added E-09 JSON from the same patch, in Christian’s PR #81 format. The adapter validates identifiers and receipt consistency. It does not read the named JUnit file, attest the source manifest, or treat its producer review placeholder as a decision.

See [SCHEMAS.md](SCHEMAS.md) for the versioned contracts. Stage 3 requires explicit owner approval of the release, registered checks, fixture and dependency snapshots, and OS-level sandbox profiles before any execution. Evidence capture, redaction, audit persistence, and authenticated reviewer writes also require implementation and acceptance before operational use.

## Stage 3A evidence integration

Use the Christian PR #81 receipt schema with the `validate-evidence` and `import-evidence` commands. Supply only artifacts and source snapshots authorized for local inspection.

```sh
python3.14 -B -m stig_coordinator validate-evidence tests/fixtures/cj-pr81-scoped-evidence.json
python3.14 -B -m stig_coordinator validate-evidence receipt.json --junit report.xml --source-snapshot snapshot
python3.14 -B -m stig_coordinator import-evidence receipt.json --junit report.xml --source-snapshot snapshot
python3.14 -B -m stig_coordinator matrix --format csv --output evidence-matrix.csv --christian-evidence tests/fixtures/cj-pr81-scoped-evidence.json
```

Both artifact options are independent and optional. A supplied but invalid artifact rejects validation. An omitted artifact remains unavailable. The validation result distinguishes receipt structure, JUnit digest and case verification, and source file hash verification. Matching source files demonstrates consistency with the receipt for the listed paths. Commit identity, signer identity, freshness, and deployment authenticity require independent provenance. A stale artifact that conflicts with the receipt is rejected.

Imports write one sanitized receipt record under `output/receipts/`, keyed by the canonical JSON receipt ID. It preserves the SHA-256 of the original input bytes. New imports discard raw receipt bytes after validation. Unknown fields and invalid structured values are rejected. Published data comes from an allowlist of validated identity fields, machine outcomes, and digests. Original filenames, source paths, runtime metadata, and diagnostics are omitted. There is no raw-evidence quarantine command.

Each import publishes an immutable verification bundle under `output/evidence/`. It links to the receipt ID and records the exact input hash and any independently verified JUnit and source-manifest hashes. Supply newly available artifacts with another `import-evidence` invocation to publish a distinct verification. Supply both artifacts together for a record that verifies both. Repeating the same receipt and artifact combination is rejected, even after reformatting the JSON. Prior records retain their original verification state. Every bundle contains sanitized evidence, a hash-bearing evidence index, and 42-row JSON and CSV matrices.

The coordinator initializes private output directories as needed. On POSIX, it checks ownership and access mode bits, accepts owner-only directories with special mode bits such as inherited setgid, and refuses symlink paths and group/other mode access. Output storage must be on a filesystem with owner-only access. Files written by the CLI use private permissions and atomic, no-overwrite publication. Evidence operations and saved reports produce structured audit events in `output/audit/`. The registry-only stdout matrix remains read-only.

The retained E-09 bundle is a legacy example created before the hardening pass. It retains its original restricted receipt as historical data. New bundles store only a sanitized receipt record and hashes. Its raw JUnit and an authorized source snapshot were unavailable, so its four machine PASS results retain insufficient evidence and all 42 decisions remain `Not Reviewed`. Complete machine evidence in other bundles describes the scoped machine run. Final STIG review remains independent.

Stage 3A runs only the offline evidence workflow. POSIX file access and storage were tested on macOS. This stage has no persistent reviewer editing, sender authentication, sandbox execution, or live evidence collection.

## Published registry fields

Plans and matrices publish validated benchmark labels, identifier and status fields, procedure IDs, and evidence references. Benchmark labels come from fixed accepted values. A supplied benchmark digest remains unverified provenance. Contributor descriptions, applicability conditions, procedures, fix guidance, evidence notes, owner text, and candidate scope and location fields stay in the local registry and are excluded from ordinary reports. This is an explicit field projection and does not depend on recognizing credential patterns. Previously published bundles remain historical records.

See [STAGE-3B-DESIGN.md](STAGE-3B-DESIGN.md) for the proposed authorization and isolation design.

## Stage 3B.1 authorization planning

The legacy `plan` command and registration format still work as before. For versioned authorization planning, use the synthetic examples:

```sh
python3.14 -B -m stig_coordinator plan \
  --registrations examples/stage-3b1/registrations.json \
  --approval-policy examples/stage-3b1/unsigned-policy.json \
  --environments examples/stage-3b1/environments.json \
  --target disposable-fixture
```

The output matches [blocked-plan.json](examples/stage-3b1/blocked-plan.json). The example policy is an unsigned claim. It produces `approval_verification_unavailable`, with zero executable checks. Omit the policy to see `approval_missing`. Optionally pass `--profile` to require the exact profile ID, or `--output plan.json` to save the result privately under `output/reports/`.

Registration records reference artifact digests and typed selectors. The planner does not open artifacts, import modules, or interpret commands. It checks the exact registry, registration, implementation, source, fixture, target and profile bindings, plus declared capabilities and limits. It excludes claimed authority IDs, signatures and contributor text from plan output. No public-key verifier or authorized trust roots have been provisioned. Signature-shaped data and structurally matching claims grant no authority. Validity intervals are parsed but there is no trusted time or signature validation in this stage. Profile and resource limits are planning declarations and still need OS enforcement in a separately approved stage.

## Stage 3B.2 admission ledger

The ledger uses the standard-library SQLite driver and creates
`output/admission/ledger.sqlite3` on first use. The public admission command
rebuilds a submitted plan from the separately supplied planning inputs, compares
the whole document, and records a denial. The following synthetic example
returns exit code 3 with `approval_verification_unavailable`:

```sh
python3.14 -B -m stig_coordinator admission-request \
  --plan examples/stage-3b1/blocked-plan.json \
  --registrations examples/stage-3b1/registrations.json \
  --approval-policy examples/stage-3b1/unsigned-policy.json \
  --environments examples/stage-3b1/environments.json \
  --check synthetic.echo --target disposable-fixture
```

Input and storage errors return exit code 2. Production requests create no
reservations, attempts, or workers. Transactional reservation and recovery
scenarios are exercised only through isolated synthetic unit-test fixtures.
See [the ledger schema](SCHEMAS.md#stage-3b2-admission-ledger) for storage
guarantees and recovery limits.

## Stage 3B.3B QEMU preflight

Run the read-only inventory without provisioning or launching a VM:

```sh
python3.14 -B -m stig_coordinator vm-preflight
```

Optionally supply `--profile`, `--manifest` and `--artifact-root` for local artifact checks. The command emits an inspection-only argument vector for a valid profile and exits 3 while blocked. CLI input errors exit 2. The fixed QEMU version and accelerator-help queries do not boot a guest. Null artifact pins in the bundled profile are blockers. See the [acceptance plan](STAGE-3B3B-ACCEPTANCE.md) and [unprovisioned manifest example](examples/stage-3b3b/unprovisioned-manifest.json). The admission CLI remains separate.

The inventory drains stdout and stderr with independent 8 KiB caps and a
four-second monotonic deadline per fixed query. Failed queries are unverified.
The checker kills the inventory process group and makes a bounded reap attempt
on failure. Artifact checks require a protected path and files owned by root or
the coordinator user with no group or other write access. macOS extended ACLs
may contain deny entries only. An unreadable ACL blocks inspection. Matching
hashes remain integrity observations. The 2 GiB host VM process-tree memory
ceiling remains an explicit blocker. See the acceptance plan for the host
decision and point-of-use verification requirements.

## Stage 3C offline demonstration

`python3.14 -B -m stig_coordinator demo --output customer-review` writes a
fixture-only demonstration to a new private directory under `demo-output/`.
The fixture-only demo uses the bundled registry and rejects a custom `--registry`
path instead of silently using a different registry. Contributor evidence demos
can use a custom registry and validate it before generating reports.
See the [demonstration guide](DEMO-GUIDE.md), [example summary](examples/stage-3c/summary.md)
and [implementation status](IMPLEMENTATION-STATUS.md).

## Stage 3D contributor evidence inspection

Use `python3.14 -B -m stig_coordinator inspect-evidence tests/fixtures/cj-pr81-scoped-evidence.json`
for a read-only status report. See the [contributor handoff guide](CONTRIBUTOR-EVIDENCE-GUIDE.md),
[deployment context](DEPLOYMENT-CONTEXT.md), and [Stage 3D status](STAGE-3D-STATUS.md).
