# VM and container STIG observation handoff

This is a **passive, local-only metadata collector** for the 13 controls coordinated by Edward in the November Phase 3 assignment. It does **not** implement or claim 13 passing STIG tests. All controls remain **Not Reviewed**. Jack, and the appropriate environment/authorization owner, must determine applicability, sufficiency and any official finding.

The collector was added for the November 18 rehearsal and November 19 Demo 6 preparation. It is separate from the coordinator's fixture-only demo and its approved-check planner. It does not enable a live execution worker, modify the app, or submit a PR #81 JUnit receipt.

## Run on the approved Kali VM

The operator must have authorization for read-only VM and Docker metadata collection. From the repository root, as the normal `kali` user, without `sudo`:

```bash
python3 tools/stig-coordinator/scripts/collect_vm_evidence.py --repo-root "$PWD"
```

Or, from `tools/stig-coordinator`, use `python3 scripts/collect_vm_evidence.py --repo-root ../..`.

Python 3.13 or 3.14 is sufficient for this standalone standard-library script. Do not change the VM system Python and do not install dependencies for it. The command does not contact Ollama, test login, start a Docker container or run any scanner.

By default, private outputs are created under `~/STIG-VM-Evidence/vm-observation-<UTC>-<random>/`, outside Git. The report and SHA256SUMS files are owner-only (0600); the output folder is owner-only (0700). Only use a private, owner-controlled output parent. Verify the checksum with `cd "<report-folder>" && sha256sum -c SHA256SUMS`.

A Docker metadata query is made only over a **local Unix socket**, if available and accessible. Docker's root-equivalent capabilities mean the operator should use only an approved testing VM and the least-privileged permitted account. If Docker is unavailable or the user lacks socket access, the report says `unavailable`. Do **not** use `sudo` or loosen Docker socket permissions just to get more evidence. Ask the environment owner to collect missing Docker facts through an approved channel.

## Controls covered by observation inventory

| IDs | Evidence gathered | Still required for review |
|---|---|---|
| V-222430, V-233185 | Container user category, added/dropped capabilities, privilege flag, memory/pid limits, Docker socket availability | Effective UID, groups, platform ACLs, database grants, authorized user denial test |
| V-222588, V-222589, V-233220 | Mount type and read/write summary only | Data classification, actual encryption and integrity, approved keystore controls, key custody |
| V-222596, V-222620, V-233224, V-233290 | Basic container network mode only | Approved topology, traffic/TLS/algorithm evidence, segmentation and permitted flows |
| V-222658, V-222659, V-278968 | OS/Python/Docker versions, Git commit when requested, Compose file hashes | Complete SBOM/transitive inventory, dated vendor support records, maintenance/retirement owner |
| V-222662 | No credentials inspected | Default credential inventory, any separately authorized disposable-account tests |

### Exact registry IDs

`V-222430`, `V-222588`, `V-222589`, `V-222596`, `V-222620`, `V-222658`, `V-222659`, `V-222662`, `V-233185`, `V-233220`, `V-233224`, `V-233290`, `V-278968`.

## Evidence integrity and boundaries

The report contains UTC collection time and hashes of selected Compose manifests, but those hashes **do not authenticate the deployed build**. The optional Git commit is from the local checkout, which may differ from the running containers. The tool avoids container names and IDs, file paths of mounted volumes, environment variables, Docker credentials, passwords, real project data, unfiltered configurations and raw `docker inspect` JSON. It does not read secrets, probe the network, check cryptographic algorithms or determine FIPS status.

No result is an automatic machine `PASS`; there is no official finding update. `vm-container-observation.json` is an **independent metadata artifact for manual review**, **not a PR #81-style receipt**. The current coordinator's `import-evidence` command is intended for the approved JSON/JUnit source test format and must not be pointed at this JSON. The reviewer should attach the file/hash through the approved restricted review handoff and determine mapping/acceptance. Do not put generated reports or real environment artifacts in GitHub.

## If collection is incomplete

Run the collector normally and send only the **summary** from its stdout to the team. If `Docker inspection: unavailable`, do not infer that Docker is secure or inaccessible to attackers. If an unexpected error occurs, preserve the command's exit code and a sanitized description, without changing system/daemon permissions. A successful run demonstrates evidence capture, not STIG compliance.

## Verify collector tests separately

From `tools/stig-coordinator`, run:

```bash
python3 -m unittest discover -s tests -p 'test_vm_evidence_collector.py' -q
```

This tests sanitization, missing-Docker handling, isolated output permissions, control mapping and nonmutating command selection without needing Docker installed. The entire coordinator's existing 139 tests can be run separately with the team's approved Python version.
