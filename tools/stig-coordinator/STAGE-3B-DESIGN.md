# Stage 3B execution authorization and isolation design

Stage 3B is a proposal. The existing evidence importer and report writer remain separate from execution. Jack’s approved runner-check lists stay empty. The initial acceptance target is one inert synthetic worker in a disposable environment, with no PromptStrike source, application, or security tests present.

## Trust boundaries

| Boundary | Authority and data flow |
|---|---|
| Contributor to coordinator | Registration manifests, code bundles, selectors, receipt files and worker output are untrusted input. Parse bounded schemas and verify pinned digests. Registry and evidence text supply context only. |
| Owners to coordinator | A locally provisioned trust root assigns approval roles and scope to offline signing keys. The coordinator verifies signatures, role authorization, validity and revocation before issuing an executable plan. The approval store is separate from contributor and evidence directories. |
| Coordinator to isolation broker | The controller hands off a digest-bound plan and content-addressed inputs over an authenticated local interface. The broker enforces only named profiles from its own trusted configuration, verifies the plan and effective profile, and returns a worker handle and host-side measurements. It accepts no arbitrary shell command, host mount or network address. |
| Broker to worker | Treat worker code, framework collection hooks, and all emitted bytes as untrusted. The worker receives read-only inputs, a bounded scratch area, and only approved synthetic targets. It cannot reach the controller’s keys, policy, audit trail, review records or final output. |
| Worker to evidence pipeline | Collect from the stopped worker’s sealed scratch space. The controller verifies file types, size, schema, scope and hashes before atomic publication. Apply Stage 3A projections and the existing evidence/reviewer separation. A worker receipt cannot authorize a run or set a final STIG decision. |

## Proposed versioned records

All new schemas have an explicit type and version. Canonical UTF-8 serialization, strict field sets, and domain-separated SHA-256 digests are part of v1. Sign the entire canonical approval payload, including schema and authority domain. Use reviewed offline signature tooling and explicitly provisioned trust keys when that implementation is authorized.

| Schema | Proposed v1 fields |
|---|---|
| `stig-executable-check-registration` | Stable `runner_check_id`, implementation digest, adapter kind and version, exact selectors or synthetic entrypoint ID, source artifact digest and optional commit, fixture and dependency digests, supported profile IDs, requested capabilities, control and Rule ID mappings, expected output schema, and expected case IDs. No free-form commands. |
| `stig-execution-approval` | Approval ID, exact registration digest and check ID, implementation SHA-256, source artifact digest and optional required commit, target and fixture identity, approved capabilities, isolation profile ID and digest, resource ceilings, approval scope, issuance and validity interval, reviewer identities and signature envelope. |
| `stig-execution-policy` | Policy generation, trusted approval set and revoked IDs/key references, allowed targets and profiles, global ceilings and concurrency limits. Load only from a separately authorized policy source. |
| `stig-approved-environment-profile` | Profile ID and version, immutable worker image and broker configuration digests, OS/architecture requirements, privilege mode, mount and network policy, target binding, allowed process/capability policy, limits, and evidence collection rules. |
| `stig-resource-limits` | Wall-clock deadline, termination grace, CPU time/quota, memory bytes, maximum processes, scratch bytes and inodes, output bytes and file count. All numeric limits have explicit units, lower bounds and global ceilings. |
| `stig-immutable-execution-plan` | Plan ID derived from the canonical plan, policy generation/digest, exact approval IDs and digests, registration and source/fixture/dependency digests, bound target and profile digests, fixed selector list, effective capabilities and limits, execution window and deduplication scope. Include a deny/defer record for every requested item that is ineligible. A denied record cannot be submitted to the broker. |
| `stig-execution-receipt` | Run, attempt, plan and check IDs, observed artifact/profile and target identities, timestamps, host exit/termination and resource measurements, machine outcome, per-case outcomes, coverage, missing evidence, artifact digests and sanitized observations. Keep broker observations separate from test-authored claims. |
| `stig-execution-audit` | Operation/run/plan and check IDs, policy generation, approval references, actor or broker identity, event and sanitized reason code. Record policy load and denial, plan authorization, reservation, worker admission, start, timeout or limit event, termination, collection, publication or rejection, and lease recovery. |

An approval payload would bind at least these fields. Example values are placeholders, with no approval implied.

```json
{
  "schema": "stig-execution-approval",
  "schema_version": 1,
  "approval_id": "synthetic-approval-placeholder",
  "runner_check_id": "synthetic.echo",
  "registration_sha256": "<sha256>",
  "implementation_sha256": "<sha256>",
  "source": {"artifact_sha256": "<sha256>", "commit": null},
  "target": {"id": "disposable-fixture", "fixture_sha256": "<sha256>"},
  "required_capabilities": ["read_fixture", "write_scratch"],
  "permitted_capabilities": ["read_fixture", "write_scratch"],
  "isolation_profile": {"id": "synthetic-offline-v1", "sha256": "<sha256>"},
  "resource_limits": {
    "wall_ms": 5000, "termination_grace_ms": 500, "cpu_time_ms": 1000,
    "cpu_quota_millicores": 500, "memory_bytes": 67108864, "max_processes": 4,
    "scratch_bytes": 1048576, "scratch_inodes": 128,
    "output_bytes": 65536, "output_files": 4
  },
  "validity": {"not_before": "<UTC>", "expires_at": "<UTC>"},
  "required_roles": ["check_owner", "environment_owner"],
  "signatures": []
}
```

## Approval and admission

1. The check owner submits a manifest and pinned artifact. The coordinator maintainer reviews exact entrypoints, dependencies and selectors. The environment owner approves the target, isolation profile, data scope and limits. Jack confirms STIG mappings independently. An approval to execute carries no authority over final STIG findings.
2. Authorized owners sign the same payload offline. Trusted policy defines required roles and quorum, rather than accepting a role named by the submitter. Verify keys against an independently provisioned trust store, require distinct authorized identities where quorum calls for them, and reject unknown, expired, revoked or conflicting approvals. A validated unsigned registration can only appear as an unapproved planning candidate.
3. The planner defaults to deny. Reject unknown check IDs, missing approvals, conflicting active approvals, wrong revisions, stale source/fixture/profile digests, unsupported adapter or platform, target mismatches and excess capabilities or resource requests. Never merge approval grants. A source commit is provenance, and the matching content digest is mandatory for the bytes passed to the worker.
4. Freeze the resulting plan. Immediately before admission, verify the policy generation, approval validity and revocation, bound artifacts and effective profile again. An updated source, policy or profile requires a new plan. The broker fails closed if a mandatory enforcement feature is unavailable. Admission never falls back to host execution.

## Enforcement

| Python coordinator can enforce | Broker and operating system must enforce |
|---|---|
| Strict parsing, approved identity and digest checks, role/quorum and policy validation, bounded plan construction, selector and output schema validation | Dedicated guest or equivalent isolation, unprivileged identity, read-only image and input mounts, bounded scratch, no host directories or runtime sockets, and disabled privilege escalation |
| Verify declared target, profile and resource ceilings and reject unsupported profiles | Network namespace or isolated guest network with default-deny traffic, disabled DNS/egress for the synthetic profile, and explicit OS policy for any future approved internal target |
| Track lifecycle, issue deadline requests, reconcile receipts and sanitize outputs | Process namespace, syscall and capability restrictions, whole-group termination, CPU quota and time, memory and PID limits, disk quota/inode ceilings, and a host-side monotonic deadline enforced independently of the worker |

For development, use a dedicated disposable Linux guest with a preloaded, pinned synthetic worker and fixture. Deny host networking and access to customer networks. Mount only the exact read-only fixture and dedicated quota-backed scratch. Use a nonprivileged UID, dropped capabilities, a restrictive syscall policy and enforced CPU, memory and PID limits, such as cgroups v2 in the guest plus a supervisor outside the worker. Give the guest no host home, Docker socket, host credential environment, application code, shared database, teammates’ files or agent settings. Test attempts to read forbidden paths, write outside scratch, reach the network, spawn excess processes and exhaust limits using inert fixtures. A development host that cannot enforce the profile is ineligible.

## Concurrency, failure and recovery

Use a coordinator-owned transactional ledger with a unique admission key that binds the complete immutable plan ID, policy generation and digest, registry digest, check, exact artifact and fixture scope, selectors, profile, target, capabilities and limits. Keep incidental timestamps and operation IDs out of the immutable plan identity. Acquire a reservation and target-capacity slot atomically, and record the attempted handoff transactionally before launching a worker. An identical request returns the existing reservation state, including cancellation. A different plan cannot reuse a prior reservation and still conflicts with any exclusive lease on the target. An explicit retry requires a distinct attempt identity, fresh authorization and confirmation that any previous worker is terminal or fenced. Tie leases to broker handles and fencing tokens. Recovery may release an uncertain lease only after authenticated broker confirmation that the old worker has stopped or been fenced off. Lease expiry alone cannot establish that the worker stopped.

Record assertion failure as `FAIL`. Record spawn, timeout, resource termination, malformed output and evidence capture failure as `ERROR` with a reason code. Preserve valid partial observations without promoting them to a scoped pass. An ineligible item has a plan denial or deferral, with no fabricated worker outcome. Run checks in separate isolation units, continue unrelated eligible work after a check-specific failure, and stop new admissions if a shared enforcement or policy dependency fails. Human review remains independent.

## Proposed implementation sequence and files

1. Add `execution/contracts.py`, `execution/policy.py` and `execution/planner.py` for schemas, offline approval verification and immutable plan compilation. Test default-deny cases with synthetic manifests and trust roots.
2. Add `execution/ledger.py` and admission/audit tests for transactionality, idempotency, capacity, revocation before admission and restart recovery.
3. After separate authorization for runtime work, add `execution/broker.py` and a reviewed `profiles/synthetic-offline-v1.json`. Prove actual operating-system restrictions with disposable synthetic workers before enabling any other profile.
4. Add `execution/receipts.py` and integrate host-side evidence collection into the existing evidence publisher. Verify failure isolation, partial receipts and report reproducibility. Activation of Christian’s suite or any real check requires separate, exact owner approval and a proven profile.
