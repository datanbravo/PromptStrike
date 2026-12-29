# Stage 2 schemas

The dataclasses and strict parsers are the executable schema definitions. All envelopes below are version 1. The two legacy formats are selected explicitly by the registry loader or Christian adapter because both use the same numeric version.

| Schema | Source or implementation | Contract |
|---|---|---|
| PR #82 registry | `registry.py` | Validates the complete SRS inventory, exact family allocation and proposed benchmark versions, identifier formats and uniqueness, owner and applicability metadata, procedures, evidence references, candidate node mappings, and an empty supplied approval list. Valid input is ordered by the SRS tables. |
| `stig-check-registrations` | `planning.py` | Strict object with `schema`, `schema_version`, and `checks`. Each check has a unique `runner_check_id`, lowercase hexadecimal `implementation_sha256`, an existing `control_id`, and a nonempty list of exact, unique `pytest_node_ids`. Digests are declarations at this stage. |
| `stig-execution-policy` | `models.py`, `planning.py` | Separate `approvals` list. An approval record identifies a registered check, implementation digest, sandbox profile ID and approval reference. The Stage 2 policy is immutable and empty. The CLI accepts no policy input. |
| PR #81 receipt | `evidence.py` | Validates the benchmark against the registry, all four assigned controls, source metadata and internal manifest hash, outcome/count consistency, expected and missing nodes, and the producer review placeholder. The JUnit basename and digest are metadata. |
| `cj-assessment-evidence` | `evidence.py`, `models.py` | Canonical parsed receipt with benchmark hash, source metadata, JUnit reference, and machine evidence by control. A case uses `pytest_node_id`. Its observation, case outcome, group outcome, coverage, and evidence completeness are independent of reviewer decisions. |
| `stig-execution-plan` | `planning.py` | All 42 controls with candidate, registered and approved references and planning status. All rows require human review, including rows with candidate or registered tests. |
| `stig-control-matrix` | `planning.py` | All 42 controls with benchmark provenance, `rule_id`, `stig_check_id`, `stig_fix_id`, and separate applicability, machine and review records. With no imported observations the machine outcome is JSON null. |
| `stig-validation-result` | `cli.py` | Registry validation result and counts, supplied-metadata status, and separate receipt and artifact status if requested. The former `evidence_valid` alias has been removed. |

## States

- Machine outcome is `PASS`, `FAIL`, `ERROR` or `SKIPPED`. The Christian adapter retains the converter’s scoped summary, including the full-inventory semantics for subset runs.
- Coverage is `none`, `partial` or `complete` for the candidate node inventory. An assertion that ran and failed counts toward coverage. An error, skip, or missing node does not count as a completed assertion.
- Evidence completeness is `pending`, `insufficient` or `complete`. A retained Christian JSON receipt has `insufficient` completeness here because the raw JUnit and full control evidence were not verified.
- Applicability is `undetermined`, `applicable` or `inapplicable`. The registry’s supplied condition and review hint remain separate. The initial determination is `undetermined` for every row.
- Human review is `Not Reviewed`, `Open`, `Not a Finding` or `Not Applicable`. The review record has reviewer, date, rationale, evidence IDs, and deployment scope fields. The matrix projects review data supplied independently by the caller. Stage 2 has no CLI write or authentication path for decisions.

JSON intake is capped at 1 MiB and 32 nesting levels. It rejects duplicate object keys, invalid UTF-8, non-finite numeric constants, symlink components and nonregular files. Paths recorded in input are validated as metadata and are never followed. The local file loader uses POSIX descriptor-relative opens and has been tested on macOS.

## Stage 3A evidence publication

The PR #81 receipt format is unchanged. The adapter retains the V-ID, exact Rule ID, pytest identities, supplied run metadata, per-case observations and aggregate outcomes. Optional JUnit validation accepts one UTF-8 pytest xunit1 suite, with or without a `testsuites` wrapper. It reconciles testcase identity properties, name, outcomes, suite counters, and embedded PR #81 run metadata. JUnit is capped at 8 MiB, eight nesting levels, and 4,096 elements. Diagnostic text is discarded. Source comparison checks each listed file under the explicitly supplied snapshot root, with a 4 MiB per-file limit and a 64 MiB total limit. Both paths reject symlinks and traversal.

| Schema | Version 1 fields and behavior |
|---|---|
| `stig-evidence-validation-result` | Receipt and verification IDs, `receipt_structure_valid`, per-artifact verification and verified hashes, missing artifacts, harness status, evidence completeness and its scope, and source authenticity. An invalid supplied artifact returns exit code 2. |
| `stig-evidence-import-result` | Validation fields plus the bundle path relative to `output/`. |
| `stig-receipt-record` | Immutable receipt ID, SHA-256 of the first accepted input bytes, and allowlisted producer, benchmark and artifact digests. Raw receipt data is not retained for new imports. |
| `stig-imported-evidence` | Receipt and verification IDs, input receipt hash, allowlisted provenance, artifact verification and machine control records. |
| `stig-evidence-index` | Receipt and verification IDs, receipt record link, exact input hash, verification summary and verified artifact hashes, plus safe bundle-relative paths, sizes and SHA-256 digests for the three published content artifacts. The index does not list itself. |
| `stig-control-matrix` | Evidence-backed reports add a verification summary and per-row receipt references, missing artifacts and pending review indicators. CSV projects the same 42 rows and escapes formula-shaped cells. |
| `stig-evidence-audit` | Event, unique operation ID, receipt and verification IDs when known, and UTC audit timestamp. Diagnostic text and untrusted paths are excluded. Audit IDs and timestamps stay outside canonical reports. |

Artifact states include `unavailable`, `digest_and_cases_verified` for JUnit, and `listed_file_hashes_verified` for source. A consistent subset can verify the artifact while retaining incomplete machine coverage. `complete` evidence applies to the scoped machine verification when both artifacts match and all expected assertions ran. A confirmed assertion failure can have complete scoped evidence. A reported setup error stays `ERROR`. An invalid harness artifact is rejected as input. Every imported record keeps the final reviewer status separate.


Receipt IDs hash the canonical original JSON, independent of whitespace and object key order. The no-artifact bundle uses the receipt ID for compatibility with the original Stage 3A layout. Other verification IDs hash the receipt ID and the set of verified artifact hashes. A source-manifest hash identifies the verified set of listed paths and digests. It does not identify the entire source snapshot or authenticate a Git commit. The receipt record preserves the first accepted byte hash. Each verification also records the hash of the specific input bytes it received. Adding verification never mutates earlier bundles.

## Registry publication policy

Plan and matrix JSON declare `registry_publication: structured_fields_only`. The full registry stays available to validation and local review. Published control records keep the official identifier fields, fixed benchmark labels, supplied benchmark digest and verification state, procedure and supplemental evidence IDs, structured applicability state, and candidate check references. Contributor free text and location strings are excluded. CSV includes procedure and supplemental evidence IDs as explicit columns. The same projection applies to evidence bundles rendered after this change.

## Stage 3B.1 declarative planning schemas

Stage 3B.1 adds the following strict version 1 schemas alongside the legacy plan schema. See [the synthetic examples](examples/stage-3b1).

| Schema | Contract |
|---|---|
| `stig-executable-check-registration` | A `checks` array. Each check declares its stable runner ID, known control IDs, exact benchmark family/version/archive digest, method, implementation version and digest, source artifact digest and optional commit, proposed owner, capabilities, expected evidence types, target type and requested limits. A `pytest` method uses exact node IDs under `tests/`. A `synthetic` method uses an opaque entrypoint ID. Registration accepts no command, module path, or host mount. Official Rule and Check IDs come from the validated registry. |
| `stig-approved-environment-profile` | A planning catalog with unique profiles and targets. Profiles declare image and broker configuration digests, OS, architecture, isolation mode, network mode, capabilities and limits. Targets bind a target ID and type to a fixture digest and profile ID. The Stage 3B.1 compatibility rule accepts only a declared offline, disposable Linux VM on ARM64 or x86-64 with a synthetic fixture target. The schema name does not authenticate the declaration. |
| `stig-execution-approval-policy` | Positive generation number, approval claims with unique IDs, and a revocation list. This is an unverified policy input. Its digest can be recorded in a plan. |
| `stig-execution-approval` | Exact check ID, canonical registration digest, implementation version and digest, source binding, target ID/digest, profile ID/digest, capability and resource ceilings, claimed authority ID, UTC validity interval and optional signature entries via the required `signatures` array. An empty array is allowed. An Ed25519-shaped entry is parsed for encoding and length only. |
| `stig-immutable-execution-plan` | Frozen records with the exact registry, policy, target and profile digests, registered check identities, selectors, requested limits and sanitized decisions. All 42 controls remain present. Effective limits are null, `approved` and `executable` are false, and there are no approved runner IDs. |

Canonical digests use sorted-key compact UTF-8 JSON and a versioned domain prefix followed by a null byte. Sets of capabilities, evidence types and control IDs are sorted; explicit pytest selector order is preserved. Multiple unrevoked claims for one check, target and profile are reported as conflicting. Bindings are checked before the verifier-unavailable result so mismatched claims can be diagnosed. The displayed decisions disclose reason codes without reproducing signer or policy details. A matching claim is blocked. An empty policy authorizes zero checks.

Only the planned request is frozen and hashed. Stage 3B.1 does not authenticate signers or clocks, attest artifacts or a VM, start a worker, reserve a target, or enforce resource limits.

## Stage 3B.2 admission ledger

SQLite schema version 1 is identified by both `application_id` and
`user_version`. The coordinator initializes only an empty database at its
fixed private path. Unknown schema versions and unrelated databases fail
closed. The admission database is separate from application storage, evidence
bundles and human-review records.

| Table | Record and invariants |
|---|---|
| `reservations` | Primary key for new records is the domain-separated v2 canonical scope hash. It binds the full compiled plan ID, policy generation and digest, registry digest, check and registration, implementation version and digest, source artifact and optional commit, target and fixture, profile, selectors, capabilities and requested limits. Operation timestamps and random IDs stay outside the key. Existing keys and rows retain their original scope and are never migrated or reused as v2 identities. |
| `target_leases` | One row per exclusive target ID and one lease per reservation, with a composite foreign key to the matching reservation and target. An optional expiry is informational. A database trigger prevents deletion until the reservation is cancelled. A future trusted target catalog must assign one stable target ID per exclusive resource. |
| `attempts` | At most one attempt marker per reservation in v1. A marker records that a worker could exist and may be quarantined. There is no production attempt creation or completion path. Broker handles, fencing tokens and explicit reruns require a later schema. |
| `audit_events` | Ordered rows for requests, denials, duplicates, conflicts, cancellation and blocked recovery. They carry fixed reason codes, validated IDs and state transitions where applicable. Triggers reject update, delete and replacement through the ledger connection. Raw plans, arbitrary commands, test output and credentials are excluded. |

Every operation uses an explicit `BEGIN IMMEDIATE` transaction. Reservation,
exclusive lease and audit writes commit together. Duplicate requests return
the existing reservation and state under the same complete context, including
after restart or cancellation. A changed policy, registry or plan produces a
different identity. An existing exclusive lease still defers it with
`target_reserved`, including leases held by older reservation keys. If a write
or interruption rolls back a transaction, its state and audit writes both roll
back. A denied but validly processed request commits its denial audit. Inputs
that fail CLI parsing and unavailable storage may leave no ledger audit.

A proposed `reserved` record may transition to `cancelled` only if there is
no attempt or handoff. Cancellation releases that lease atomically and leaves
the reservation identity intact. Replaying an identical cancelled request
returns the cancelled reservation without acquiring another lease or creating
an attempt. A future explicitly authorized retry will need a distinct attempt
identity, fresh authorization and an eligible target. A future broker must
record the attempted handoff transactionally before launching a worker.
`active` represents possible handoff, even
if a worker marker was never written. Recovery moves a possible handoff to
`quarantined` and retains the exclusive lease. Restart, expiry and a repeated
recovery call cannot release it or imply completion. Release of an uncertain
lease requires future authenticated broker confirmation that the worker has
terminated or is fenced. This stage has no confirmation interface.

The public admission path recompiles the whole plan from the current supplied
registry, registrations, policy and environment catalog, including the exact
source and profile references. It compares the complete document, including
derived fields, so a forged self-hash is insufficient. These inputs are still
declarations. Future admission must independently resolve trusted policy and
revocation state, verify approvals and artifact bytes, and authenticate the
effective broker profile and target before any reservation can confer admission.
This stage always denies admission and makes no calls to a broker.

Storage uses POSIX owner-only directories and a singly linked regular database
with private file access, a SQLite rollback journal and full synchronous
commits. A short directory lock protects file bootstrap. SQLite handles
reservation concurrency after bootstrap. Symlinked paths, unsafe access modes
and unsupported journal sidecars fail closed. Use a local filesystem with
working POSIX permissions and locking. The schema uses SQLite STRICT tables
(SQLite 3.37 or later). SQLite transactions, triggers and local permissions
provide neither cryptographic authenticity nor protection from a privileged
host administrator or a process with control of the coordinator account.

## Stage 3B.3B QEMU preflight contracts

- `stig-qemu-vm-profile` v1 is the fixed bundled HVF profile. Its QEMU identity, machine, device allowlist, network setting, channel, required controls and resource limits must match exactly. Only the five `artifact_sha256` pins can vary. Null pins represent unavailable inputs. A reviewed copy with real pins is required for future provisioning.
- `stig-vm-artifact-manifest` v1 is described in [vm-artifact-manifest.schema.json](stig_coordinator/data/vm-artifact-manifest.schema.json). The runtime also checks bounded nonempty provenance text, exact role basenames, safe opens and per-role file limits. A partial manifest is valid input for reporting missing roles. Provenance references are untrusted metadata and cannot grant approval.
- `stig-isolation-preflight` v1 reports host binary integrity, version and advertised HVF support separately from the host capability query, artifact digest matches, provenance and experimental enforcement. It returns `readiness: blocked` and `execution_authorized: false`. Proposed launch arguments are deterministic literal templates, excluded on invalid profile or manifest, and never executed by preflight.

## Stage 3D read-only integration status

`stig-contributor-integration-status` v1 extends the sanitized control projection with receipt structure, independent artifact status and reason, verified hashes, source provenance, an unauthenticated optional deployment context, and per-control integration status with exact case mappings. An invalid receipt retains 42 rows and suppresses machine outcomes. Existing stored evidence and Stage 3C reports keep their existing schemas. The optional [deployment context](DEPLOYMENT-CONTEXT.md) is validated locally and never grants authority or updates an evidence bundle.
