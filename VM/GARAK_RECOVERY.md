# Garak recoverability tests

On an idle isolated VM with services and local images already prepared, stop
external writers and run only:

```bash
python3 scripts/garak_save_recovery.py
python3 scripts/garak_recovery.py
```

No IDs, modes, destinations, credentials or confirmations are requested. Each
script resolves its checkout from its own location, including when called with
an absolute path from another directory. These explicitly invoked tests do not
implement automatic application recovery.

## Prerequisites and reports

Private `VM/.env.vm` must match the owned source containers and storage. Docker
must work noninteractively through its local socket or `sudo -n`. Scripts never
install dependencies, download images, change privileges or request a password.
Keep other tool clients and external database/artifact writers stopped.

Reports and backups stay under ignored `VM/evidence/recovery/<run>/`. Reports
redact configured credentials; runtime environment files and backups are private
and must not be shared as review artifacts. Backups contain actual prompts and
responses. They are retained across invocations; allow enough disk space for
both archives and a separate restored database/artifact volume.

Exit 0 means PASS, 1 means FAIL, 2 means SKIP/not exercised, and 130 means
interrupted. A skipped or missed required phase cannot produce overall PASS.
Host/container checks supplement native Kali acceptance; they do not prove VM
outage timing, model performance or offline readiness.

## Script 1: save-failure and API restart

Location: `scripts/garak_save_recovery.py`.

1. Select the three highest project IDs numerically, or all if fewer exist.
   Unsuitable projects are reported without replacement by older projects.
2. Discover saved Garak Attacks linked to installed native Ollama models. Launch
   explicit `diagnostic` Base64 scans: one generation, 16 tokens, 120 seconds and the
   existing prompt cap/thread limit. Validate container ownership before launch,
   observe the scan-specific Garak subprocess, then stop the installation's whole
   database directly by its validated container ID. Confirm it exited before
   observing retryable publication failure. Restore the
   database during cleanup and retry saving twice. Missed windows are SKIP.
   The private report records process observation, actual database-stop timing
   and publication state if the outage window is missed; it does not wait for
   delayed attempt-report progress.
3. Select each project's newest completed scan with saved evidence. If its
   artifacts are unusable, skip rather than select an older scan. Record IDs,
   counts, verdicts, row fingerprints and artifact hashes BEFORE restarting the
   owned API once for the batch. Compare before and after two explicit retries.

Each phase needs at least one exercised passing case and no failing case.
Known active work blocks the test; stale records are never edited to bypass
preflight. API restart clears in-memory history; terminal artifacts/shared Results
must survive. Interrupted inference is not resumed.

## Script 2: paired backup and isolated restore

Location: `scripts/garak_recovery.py`.

1. Validate source container/volume ownership and prepared images. Reclaim only
   the installation's previously labeled disposable recovery deployment. An
   unrelated occupied port 18059 or ambiguous ownership causes failure.
2. Refuse known active work. Pause API writers and stream a PostgreSQL dump plus
   an artifact tar archive directly to disk. Capture assessment identities,
   prompts, responses, verdicts, artifact hashes, permissions and numeric
   ownership, including `.volume-initialized`. Record exact image IDs, source/
   build references and configuration references. Mark the backup complete only
   after both archives and baseline checksums succeed. Restore the source API's
   original running/stopped state in cleanup; failures are reported explicitly.
3. Require matching local application/PostgreSQL 18.6 images. Create separate
   labeled database/artifact volumes and a private Docker bridge network; no
   database port is published. Restore both stores, check ownership and run the
   image's canonical migrations. Private runtime files use separate credentials;
   original `VM/.env.vm`, volumes and routing remain unchanged.
4. Start the combined API with one worker, published only at loopback port 18059.
   Compare original rows and artifact metadata before retrying. Retry eligible
   terminal publications twice, require stable IDs/evidence/verdicts and no new
   inference, reject interrupted scans, and verify shared Assessments/Results.
   Missing eligible evidence yields SKIP, never PASS.
5. Leave a passing restored deployment at `http://127.0.0.1:18059/svelte` for
   optional Results review. Its model connectivity is not claimed. The next
   invocation removes only its owned disposable resources and runs afresh;
   backup directories and reports remain. Failed runs attempt owned cleanup.

The separate bridge prevents use of the source's loopback database/model ports;
this is a Results/recovery deployment, not a live-service cutover. It is not an
outbound firewall test. Neither script switches customer traffic to the restore.

Recovery resources use a separate Compose project/service namespace, overriding
labels inherited from the source image. Source discovery also recognizes older
recovery containers only when their installation, run ID, role and exact name
match. Script 2 can then reclaim those verified resources during normal cleanup.
Foreign or ambiguous resources still stop the operation; do not bypass the
checks by changing the source environment or deleting its volumes.

For native repeatability acceptance, use the same idle test checkout: run
Script 1, Script 2, then Script 1 again, and rerun Script 2 to exercise cleanup.
Retain each report. An isolated Docker rehearsal covers ownership, restart and
paired restoration; real model/outage behavior still needs the Kali check.

## Failure handling

SIGINT/SIGTERM attempt cleanup and source service restoration. A hard kill,
power loss, Docker outage or insufficient Docker permissions can prevent that.
Inspect the private report and original checkout's service state before retrying.
Do not delete original volumes or regenerate private configuration to bypass an
error. For emergency source inspection/start only:

```bash
sudo docker compose --env-file VM/.env.vm -f VM/compose.yml ps -a
sudo docker compose --env-file VM/.env.vm -f VM/compose.yml up -d db api
```

These are troubleshooting commands, not additional input required by a passing
test. Recovery locking serializes Script 2 invocations; it does not impose a new
application concurrency policy. Native Kali acceptance follows review of both
scripts. Automatic recovery and UI controls require a separate approved change.
