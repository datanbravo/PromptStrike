# Stage 3B.3A isolation readiness

Assessment date: November 9, 2026 (America/Denver). **Execution is blocked.** A disposable ARM64 Linux VM on QEMU is the candidate environment. The host has the relevant tooling, but hardware acceleration, the guest enforcement controls, and trusted authorization have yet to be demonstrated.

## Local environment observed

Read-only checks used OS metadata, command discovery, bundle metadata, file inspection, and QEMU signing-entitlement display. Runtime services and sockets were not contacted. No VM, container, or worker was launched.

| Environment | Observed on this host | Readiness |
|---|---|---|
| macOS host | macOS 26.6.2, build 25G83, Darwin ARM64. System Integrity Protection is enabled. Apple Hypervisor and Virtualization frameworks exist. | Host protections are available as platform features. The shell denied reads of hardware virtualization support, memory, and CPU counts via `sysctl`. No entitlement or ability to launch a guest was demonstrated for a future broker. |
| QEMU | Homebrew links point to QEMU 11.1.1. Both AArch64 and x86-64 guest binaries are present. The AArch64 binary is native ARM64 and its signature metadata declares `com.apple.security.hypervisor`. | Preferred candidate for a pinned ARM64 Linux guest with the Hypervisor Framework accelerator. The entitlement listing is not a runtime check. Acceleration, guest boot and effective device isolation remain unverified. |
| Docker Desktop | Bundle version 4.95.0 and a native ARM64 Docker CLI are present. Neither the system nor the usual user Docker socket was found at the inspected paths. | Desktop service state and other contexts are unknown. The coordinator should have no Docker socket. Docker Desktop is outside the proposed first profile. |
| VirtualBox | Bundle version 7.2.16 and a `VBoxManage` wrapper exist. | Presence only. Guest compatibility and enforced isolation were not assessed. |
| Other tooling | No Podman, Colima, Lima, Tart, vfkit, Multipass or OrbStack CLI was found on the inspected PATH. UTM, Parallels Desktop and VMware Fusion were absent at the inspected system Applications paths. | These are inventory observations, not an exhaustive search of user installations. |
| Native process controls | `sandbox-exec` exists, and SIP is enabled. The task shell itself restricted `sysctl`. | These facts do not establish Linux cgroup, namespace, seccomp, or filesystem and network containment for a broker-launched process. Ordinary macOS subprocess execution is ineligible. |

Python 3.14.8 is available for the coordinator. The workspace volume reported about 23 GiB free during the assessment. Recheck capacity and the host’s available memory under the approved broker account before provisioning. The inventory establishes installation and file metadata. It does not establish an operational sandbox.

## Threat model and trust boundaries

Treat the future worker and its output as hostile. It may try to read host or guest secrets, reach customer or internet services, spawn descendants, flood the output path, tamper with evidence, or exploit a launch replay. Treat contributed manifests, JSON plans, executable artifacts, fixtures and any guest-originated completion claim as untrusted until verified. Trust in the approved host, hypervisor and guest kernel is a prerequisite. This design does not defend against a compromised hypervisor or privileged host administrator.

| Boundary | Design |
|---|---|
| Policy authority to broker | Independently provisioned trust roots, current policy and revocation state, and trusted time must be available in a future approved stage. The broker recompiles or verifies the complete plan against those trusted inputs. It verifies required approval signatures and roles, policy generation, registry identity, exact artifact bytes and digests, fixture and target binding, profile digest and effective controls before any launch. A self-hashed plan or placeholder signature grants no authority. |
| Controller to host supervisor | Authenticated local interface restricted to a pinned profile. The controller owns the ledger and review and policy stores. The supervisor owns VM lifecycle and its private management endpoint. The broker receives only the authorization material required to verify admission. Signing private keys stay with their owners. |
| Host to guest | No network adapter, port forwards, shared filesystems, agent channels, clipboard, USB passthrough or host sockets. Pass only immutable boot and fixture images and a bounded guest-supervisor output channel. The guest receives no host credentials, repositories, shared databases, agent settings, reviewer records, admission database or trusted policy store. |
| Guest supervisor to worker | Launch as a dedicated nonprivileged UID with clean environment and no inherited descriptors except bounded output channels. Expose only the minimum read-only runtime and input tree, a bounded writable scratch mount, and strictly required devices. Apply kernel restrictions before entering the worker executable. The supervisor and its control channel stay outside the worker’s privileges. |
| Supervisor to evidence publisher | Treat guest bytes as untrusted. Copy bounded bytes into a private staging area and parse a strict schema. The host records observed termination independently. Only the coordinator publishes validated artifacts. A worker result cannot release a lease, grant authorization or set a human finding. |

## Proposed VM profile and prerequisites

Use a dedicated disposable ARM64 Linux guest. The initial candidate is QEMU AArch64 with an explicitly selected Hypervisor Framework accelerator. Pin the hypervisor build, firmware, guest image, broker configuration, and worker and fixture digests. If the specified accelerator, entitlement, guest architecture, or required control fails preflight, deny the launch. Switching hypervisors or acceleration modes requires a separately reviewed profile.

Provisioning is deferred. The following are required before the first authorized synthetic run:

1. Use an approved local, digest-verified ARM64 Linux boot image and matching firmware, built offline from approved inputs. The kernel must expose unified cgroups v2 with `cpu`, `memory`, and `pids` controllers, `cgroup.kill`, mount, PID, and network namespaces, seccomp filtering, and tmpfs byte and inode limits. The guest supervisor needs permission to configure those controls. Verify the effective values in a disposable guest before marking the profile usable.
2. Begin with one vCPU, 1 GiB guest RAM, and an approved read-only boot image of at most 4 GiB. Budget at least 8 GiB of available private host storage for the image, staging and bounded diagnostics, and verify sufficient host RAM for the guest plus supervisor. These are provisioning parameters, separate from worker limits. Use a read-only guest root with bounded ephemeral writable runtime mounts. Provide no unbounded writable virtual disk. Place host management and capture files in private directories with explicit storage bounds.
3. Attach a separate digest-verified read-only fixture image. Configure no guest NIC, shared mount, package download, credential injection, or interactive device passthrough. Use only a private VM management endpoint owned by the host supervisor and a minimal framed output channel from the guest supervisor. The worker cannot open either control endpoint.
4. Review and pin the boot image and device configuration. Run the isolation acceptance tests below using only synthetic data after separate approval. Missing verification, unexpected devices, missing controller limits, an unauthenticated supervisor, or untrusted approvals must block admission. There is no host process fallback.

### Limits for the first synthetic worker

These values are initial profile ceilings for review. They mirror the synthetic planning example in the existing design. Their enforcement has not been tested.

| Restriction | Proposed enforcement and acceptance condition |
|---|---|
| Filesystem | Guest mount namespace with read-only runtime and fixture mounts, dedicated scratch, no shared host paths, and no inherited host files or descriptors. Use `nosuid`, `nodev`, and `noexec` on scratch. Only fixed read-only executable and library paths are available. |
| Network | Remove the VM NIC and use a worker network namespace with loopback down and no routes. Deny socket creation for the worker in the seccomp profile. Test with local synthetic probes only, without attempting to contact real external services. |
| CPU | Use guest cgroup `cpu.max` for a 500-millicore rate and measure guest `cpu.stat`. For the single-process, single-thread baseline, deny process and thread creation and have the guest supervisor set hard `RLIMIT_CPU` to one CPU second. The single-task rule matters because the per-process limit is not a group-wide CPU budget. A future multi-process profile must demonstrate an independently enforced aggregate budget before approval. |
| Memory and processes | Set `memory.max` to 64 MiB, `memory.swap.max` to zero, and `pids.max` to four as a backstop. Disable privilege escalation, drop capabilities, and restrict syscalls. The normal worker uses one task. Separate controlled probes can demonstrate the cgroup backstop before freezing the final profile. |
| Disk and output | Use a dedicated tmpfs scratch mount capped at 1 MiB and 128 inodes. Collect at most four output files and 64 KiB total, including captured diagnostic streams. Limit diagnostics at the host channel as well as in the guest. Fail the run on excess. Reject unexpected names, symlinks, nonregular files and oversized records. |
| Wall clock and cleanup | The trusted supervisor uses a monotonic 5 s execution deadline, with a bounded 500 ms termination grace and a separate bounded guest startup deadline. On expiry, kill the worker cgroup and verify it is empty. If the guest cannot confirm, the host stops the dedicated VM and verifies termination. A limit breach yields a machine error with a reason code. Missing terminal proof retains quarantine and the target lease. |

## Inert worker contract

Use one pinned ARM64 Linux executable identified as `synthetic.echo`, implemented in a future approved stage. The supervisor resolves that ID through its fixed image configuration, verifies the executable digest and starts it with this argument vector:

```text
["/opt/stig/bin/synthetic-echo", "--input", "/input/fixture.txt",
 "--output", "/scratch/result.json"]
```

Use an exec-style launcher with an absolute executable, no shell, no PATH search, and no dynamic module or test discovery. The paths and flags are constants. The file contains the exact UTF-8 bytes `stage-3b-synthetic-v1\n`. The worker checks the literal bytes and writes one JSON object with exactly the following keys:

```json
{"schema":"stig-synthetic-observation","schema_version":1,"fixture_match":true,"bytes_read":22}
```

The example byte count includes the newline. The schema requires the fixed schema string, integer version 1, a boolean, and an integer byte count between 0 and 22. Reject oversized input. The output contains no fixture content, environment dump or path. The controller verifies the input digest and reconciles the expected result, exit status, limit observations and artifact completeness separately. This observation is synthetic and has no STIG finding.

## Handoff, recovery and acceptance

In the future, a verified admission would first reserve the exact plan scope and exclusive target. Before any VM or worker launch, commit an attempted-handoff record transactionally with a distinct attempt ID, reservation and plan IDs, target, profile, broker identity, and fencing token. The broker must treat that attempt ID and token as a one-time launch request. A retry of the same request returns existing status. A new attempt requires fresh authorization and reconciliation of the previous one. A crash after handoff commit but before a durable launch result is uncertain and retains the lease.

Require authenticated termination confirmation from the trusted host supervisor, bound to the same attempt, broker, worker or VM handle, target, plan, and fencing token. It must report verified cgroup emptiness and revoked access, or confirmed termination of the dedicated VM. Reject stale, replayed or mismatched confirmations. Record verification and any eventual release in one ledger transaction. Guest output, elapsed time, or a successful assertion cannot prove termination. If the supervisor is unreachable or proof is incomplete, quarantine and preserve the lease.

Before any real integration, test the following with inert probes and no actual customer or application data:

- Verify approved fixture reads, failed writes to input or system paths, inaccessible synthetic forbidden markers, bounded scratch writes, and rejection of unsafe output paths or file types.
- Confirm the virtual NIC is absent, the guest namespace lacks usable interfaces and routes, and prohibited socket syscalls fail. Exercise PID controls with a separate approved synthetic probe.
- Force CPU, memory, process, scratch byte, inode and output breaches independently. Confirm each produces a bounded host-observed error and preserves only validated partial evidence.
- Force a worker hang, a descendant hang in the probe profile, output flood, and a guest supervisor failure. Confirm whole-unit termination or quarantine with the lease retained, as appropriate.
- Race duplicate and conflicting requests through independent connections. Fault the broker immediately before and after handoff commit and around launch acknowledgment. Demonstrate one launch per authorized attempt and rejection of forged, replayed or mismatched termination confirmation.

## Implementation sequence and readiness gates

1. **Current:** The coordinator has strict declarative planning, source and profile digest bindings, full-plan comparison, default-deny admission, transactional duplicate and lease handling, quarantine, and an evidence pipeline separate from human review. Approval verification is unavailable. Its tests exercise software contracts and ledger behavior only.
2. **After design approval:** Confirm the host and broker account support the pinned hypervisor configuration and approve offline image and fixture provenance. Provision only the disposable synthetic guest. No current host inspection verifies any guest enforcement mechanism.
3. **After separate authorization:** Implement a narrow authenticated broker and transactional handoff protocol, with independently provisioned approval verification. Validate the proposed Linux controls in the disposable guest, including independent host deadlines and authenticated termination. Stay fail-closed on any missing feature.
4. **After synthetic acceptance:** Review broker receipts, resource measurements, fault-injection results and recovery before considering any real check. Christian’s tests and Jack’s execution mappings remain outside this stage.

Existing coordinator tests ran with `python3.14 -B -m unittest discover -s tests -q`: **89 passed, 0 failed**. No isolation acceptance probe, worker, application service, container or VM was run.
