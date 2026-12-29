# VM handoff — Python STIG coordinator (November 16–17, 2026)

## What this repository folder provides

This is the **working offline Python coordinator**, packaged for a Linux checkout. It validates the 42-control registry, checks the shape and integrity of separately supplied evidence, runs its 139-test offline suite and creates reproducible reports. It supports Python 3.13+ (the package declares `>=3.13`), including the customer Kali VM's Python 3.13.14 and uses only the Python standard library for direct `-m` operation. No API key, database, internet access or Docker container is needed for the offline smoke test.

**This is not an authorized live security-execution worker.** There are zero approved executable checks. `vm-preflight` inspects the local pinned macOS/QEMU profile and is **not** a certification of the Kali or customer VM. Admission is default-deny. Do not represent the fixture demo as a scan of the deployed application or use fixture PASS results as official STIG findings.

## Quick start for Edward on an approved VM

From the repository root:

```sh
cd tools/stig-coordinator
python3.13 --version
sh scripts/vm-smoke.sh
```

Run from an owner-controlled checkout whose parent directories are not group/other writable. The QEMU-preflight unit tests intentionally reject unsafe artifact-directory ancestors; failure in a shared-writable checkout is a security safeguard, not an indication that checks executed. The script runs `validate`, the full unittest suite (expected **139 tests**), and `demo` with an unused output directory. It creates `demo-output/vm-smoke-.../` privately. The packaged fixture-mode demo has all 42 controls and leaves human review states `Not Reviewed`. It does **not** use Christian's private receipt/JUnit, connect to services or execute application checks. Exits nonzero on failure. The smoke script uses `python3.13` if available, or `python3.14` otherwise. Override with `PYTHON_BIN=/path/to/python` when needed. Do not replace the VM's system Python. On the customer Kali VM, use the already installed Python 3.13.14.

To inspect CLI commands:

```sh
python3.13 -B -m stig_coordinator --help
python3.13 -B -m stig_coordinator inspect-evidence --help
python3.13 -B -m stig_coordinator demo --help
```

## Authentic evidence path (only after approved collection and controlled transfer)

Keep the original receipt, JUnit XML, source snapshot and browser files in a restricted folder **outside this repository**, preferably on an owner-only evidence volume. The CLI's `inspect-evidence` is read-only; supply exact paths for any available artifacts:

```sh
python3.13 -B -m stig_coordinator inspect-evidence /path/to/receipt.json \
  --junit /path/to/original-junit.xml \
  --source-snapshot /path/to/authorized-readonly-source-snapshot
```

Only when the original evidence and approved review process are in place, generate a new report directory (make sure the output name is unused):

```sh
python3.13 -B -m stig_coordinator demo --output vm-evidence-review-001 \
  --christian-evidence /path/to/receipt.json \
  --junit /path/to/original-junit.xml \
  --source-snapshot /path/to/authorized-readonly-source-snapshot \
  --browser-claims examples/seven-control-review/mash-reported.json
```

The bundled `mash-reported.json` is a **historical reported-only annotation**, not authentic browser evidence. Do not present the historical 7 reported PASS controls as tests performed on the VM. The demo report is independent of a live environment unless authentic new evidence has been independently verified against the deployed build and approved check identities.

**Before live security checks on the customer VM:** the owner must confirm exact target/commit, scope, check IDs, approved non-destructive commands, execution window, operator, and runtime/resource/isolation rules. The check owner must provide a separate authorized execution mechanism, raw JUnit/evidence receipt and tested source manifest. This offline coordinator has no `run` command and cannot infer authorization from VM access alone. Do not add a bypass or treat the fixture demo as a substitute.

## Repository hygiene and handoff

The `.gitignore` prevents committing generated results, local evidence, private handoff files and caches under this folder. Confirm that the Git staging list includes **only** source, docs, example fixtures and tests. Avoid `git add .` in a dirty checkout. Keep all customer-specific configuration, secrets, approvals, raw results, and unverified source snapshots out of source control.

For Monday TA: demonstrate `validate` + 42-control fixture demo + `Not Reviewed` findings. For Tuesday VM: demonstrate the same package on the VM and, separately, collect results from only explicitly authorized isolated checks when an approved execution mechanism is available. Share the raw evidence via approved restricted channel, not via the Git PR.

## Explicit next engineering gap

The missing live worker is a **separate change request**: approved registration/check identity, authenticated authorization, controlled disposable target, enforcement of resource/process limits, signed or independently approved evidence provenance, and a machine-evidence adapter for the current deployment. This package cannot perform or claim that integration. Coordinate check scope and authorization before any run.
