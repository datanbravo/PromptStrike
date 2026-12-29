# Seven-control evidence demonstration

Use Python 3.14 and a clean POSIX checkout of the coordinator. The workflow reads the original Christian receipt and XML, the separately verified source snapshot if available, the packaged 42-control registry, and the reported Mash results in `examples/seven-control-review/mash-reported.json`. It requires no production output, historical audit log, or admission database. The ordinary `demo` command still produces the original Stage 3C demonstration.

From `work/`, with Christian’s original files supplied in Downloads and the local source snapshot provided alongside this handoff:

```sh
python3.14 -B -m stig_coordinator validate

python3.14 -B -m stig_coordinator inspect-evidence "$HOME/Downloads/assessment-evidence.json" \
  --junit "$HOME/Downloads/assessment-checks.xml" \
  --source-snapshot handoff/christian-pr81/source-snapshot

python3.14 -B -m stig_coordinator demo --output seven-control-review \
  --christian-evidence "$HOME/Downloads/assessment-evidence.json" \
  --junit "$HOME/Downloads/assessment-checks.xml" \
  --source-snapshot handoff/christian-pr81/source-snapshot \
  --browser-claims examples/seven-control-review/mash-reported.json
```

Use a new output name for each run. The demo writes a private `demo-output/<name>/` directory with Markdown, JSON and CSV reports. Success exits 0. Existing destinations, malformed claims, invalid mappings and mismatched supplied artifacts exit 2. If you lack an artifact, omit its option and the report will identify the gap. The raw receipt, JUnit and source files are separate inputs for restricted handoff. Distribute the sanitized reports for review.

For a clean copy with the snapshot stored separately, pass its absolute path to `--source-snapshot`. The safe file reader rejects paths containing `..` and symlink components.

Expect 42 rows, with four Christian controls marked `supporting_artifacts_reconciled`, three Mash controls marked `reported_only`, and 35 without a machine result. Christian’s file bytes match the receipt’s manifest, while source provenance and commit authentication remain unverified. All 42 decisions remain `Not Reviewed`. These are scoped results for review, and production execution remains denied.

The browser record is a coordinator-side annotation of the team status update. It checks V-ID, Rule ID and official Check ID against Jack’s existing registry. It carries no original results, browser test IDs, source proof or approval. Authentic Mash artifacts are needed before a browser-results adapter can be designed against the actual format.

## Reproduce from the separate source archive

Use the private `handoff/christian-pr81-source.zip` and its adjacent checksum. The archive contains the exact 60 listed files, `SHA256SUMS`, and per-file origins. The original receipt and JUnit are supplied separately. Extract into a fresh local directory and verify the snapshot before using it.

From `work/`:

```sh
umask 077
(cd handoff && shasum -a 256 -c christian-pr81-source.zip.sha256)
snapshot_dir=$(mktemp -d "$PWD/handoff/pr81-verify.XXXXXXXX")
unzip -q handoff/christian-pr81-source.zip -d "$snapshot_dir"
(cd "$snapshot_dir" && shasum -a 256 -c SHA256SUMS)

receipt="$HOME/Downloads/assessment-evidence.json"
junit="$HOME/Downloads/assessment-checks.xml"
python3.14 -B -m stig_coordinator validate
python3.14 -B -m stig_coordinator inspect-evidence "$receipt" \
  --junit "$junit" --source-snapshot "$snapshot_dir/source-snapshot"
python3.14 -B -m stig_coordinator demo --output seven-control-next-review \
  --christian-evidence "$receipt" --junit "$junit" \
  --source-snapshot "$snapshot_dir/source-snapshot" \
  --browser-claims examples/seven-control-review/mash-reported.json
python3.14 -B -m unittest discover -s tests -q
```

Stop if either checksum command fails. The 60 hashes verify the source files listed in the run receipt. Ask for authenticated commit-to-tree evidence if commit attribution is required.

## Receive Mash’s original browser results

Ask Mash for the original result file, its separately supplied SHA-256, the tool and reporter versions, and the exact case IDs associated with V-222554, V-222601 and V-222602. Request the tested commit, matching source files or snapshot with hashes, and sanitized browser, target and run metadata. Keep the original bytes in the restricted evidence handoff location.

When the file and expected checksum arrive, repeat the demo using a fresh output name and append:

```sh
--browser-artifact "$browser_result" --browser-sha256 "$browser_sha256"
```

Set those variables to the local artifact path and the expected lowercase SHA-256 supplied in the handoff. The optional intake checks a regular file up to 32 MiB and publishes the matched digest with provenance unverified and case reconciliation pending. Format-specific reconciliation depends on the original artifact and case mapping. The three controls remain `reported_only`.
