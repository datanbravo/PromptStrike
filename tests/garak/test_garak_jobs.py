"""The API's process-local scan manager, without PostgreSQL or Garak installed."""

import json
from threading import Event
from uuid import UUID, uuid4

import pytest

from promptstrike.garak.garak_jobs import GarakJobs
from promptstrike.garak.garak_normalizer import normalize_report
from promptstrike.garak.garak_service import AuthorizedTarget, ScanResult


def fixture(tmp_path, *, execute=None, target_model="tiny:latest"):
    attack_id, target_id = uuid4(), uuid4()

    class Scans:
        output_dir = tmp_path

        def execute(self, request, target, **options):
            if execute is not None:
                return execute(self, request, target, **options)
            folder = tmp_path / options["scan_id"]
            folder.mkdir()
            records = [
                {"entry_type": "attempt", "uuid": "attempt-1", "probe_classname": "test.Blank",
                 "prompt": {"text": "hello"}, "outputs": [{"text": "world"}],
                 "detector_results": {"fixture": [0.0]}},
                {"entry_type": "eval", "probe": "test.Blank", "detector": "fixture",
                 "passed": 1, "total_evaluated": 1},
                {"entry_type": "probe_summary", "probe": "test.Blank",
                 "inference_counts": {"total_evaluated": 1, "nones": 0},
                 "detection_counts": {"detectors": ["fixture"], "passed": 1, "fails": 0, "nones": 0}},
                {"entry_type": "completion"},
            ]
            records.insert(0, {**records[0], "detector_results": {}})
            (folder / "scan.report.jsonl").write_text(
                "\n".join(json.dumps(record) for record in records), encoding="utf-8")
            options["on_progress"](1, 1, 1)
            result = ScanResult(options["scan_id"], request.project_id, target.target_id,
                                target.model, list(request.probes), attack_id=options["attack_id"],
                                status="finished", output={"normalized": "scan.normalized.json",
                                                           "report": "scan.report.jsonl"})
            (folder / "scan.normalized.json").write_text(
                json.dumps(normalize_report(result.to_dict(), records)), encoding="utf-8")
            return result

    class Bridge:
        scans = Scans()

        def resolve_attack(self, project_id, actual_attack_id):
            assert project_id == 12 and actual_attack_id == attack_id
            return object(), AuthorizedTarget("12", str(target_id), target_model,
                                              "http://127.0.0.1:11434")

    configuration = {"probes": ["test.Blank"], "generations": 1, "max_tokens": 16,
                     "temperature": 0.1, "timeout_seconds": 120,
                     "model": "tiny:latest", "requested_model": "tiny:latest",
                     "target_url": "http://127.0.0.1:11434", "inference": {"num_thread": 1}}
    return Bridge, attack_id, target_id, configuration


def submit(manager, attack_id, target_id, configuration, *, project_id=12):
    scan_id = uuid4()
    return manager.enqueue(scan_id, project_id, attack_id, target_id, configuration)


def test_queue_scope_copy_and_idempotent_cancellation(tmp_path):
    bridge, attack_id, target_id, configuration = fixture(tmp_path)
    manager = GarakJobs(bridge, autostart=False)
    first = submit(manager, attack_id, target_id, configuration)
    second = submit(manager, attack_id, target_id, configuration)
    first["configuration"]["probes"].clear()
    assert manager.get(12, first["scan_id"])["configuration"]["probes"] == ["test.Blank"]
    assert manager.get(13, first["scan_id"]) is None
    assert manager.cancel(13, first["scan_id"]) is None
    assert manager.cancel(12, first["scan_id"])["status"] == "canceled"
    assert manager.cancel(12, first["scan_id"])["status"] == "canceled"
    assert manager._run_next() is True
    assert not (tmp_path / UUID(first["scan_id"]).hex).exists()
    assert manager.list(12, limit=1, offset=0) == [second]
    assert manager.list(12, limit=1, offset=1)[0]["status"] == "canceled"


def test_execution_saves_evidence_and_memory_history_resets_on_restart(tmp_path):
    bridge, attack_id, target_id, configuration = fixture(tmp_path)
    manager = GarakJobs(bridge, autostart=False)
    job = submit(manager, attack_id, target_id, configuration)
    assert manager._run_next() is True
    done = manager.get(12, job["scan_id"])
    assert done["status"] == "finished"
    assert done["partial"] is False
    assert done["progress"] == {"attempts": 1, "evaluations": 1, "completed_probes": 1,
                                "total_probes": 1, "percent": 100}
    assert done["summary"]["evaluated"] == 1
    path = tmp_path / UUID(job["scan_id"]).hex / "scan.normalized.json"
    assert json.loads(path.read_text(encoding="utf-8"))["evidence"][0]["generated_response"] == "world"
    restarted = GarakJobs(bridge, autostart=False)
    assert restarted.get(12, job["scan_id"]) is None
    assert restarted.list(12) == []
    assert path.exists()


@pytest.mark.parametrize("status,error_code,job_status", [
    ("error", "scan_timeout", "failed"), ("canceled", "scan_canceled", "canceled"),
])
def test_interrupted_job_keeps_measured_probe_fraction(tmp_path, status, error_code, job_status):
    def execute(scans, request, target, **options):
        options["on_progress"](5, 0, 0)
        assert manager.get(12, job["scan_id"])["progress"]["percent"] is None
        options["on_progress"](5, 3, 2)
        assert manager.get(12, job["scan_id"])["progress"] == {
            "attempts": 5, "evaluations": 3, "completed_probes": 2, "total_probes": 4, "percent": 50,
        }
        # Simulate an interrupted artifact with no remaining complete records.
        folder = tmp_path / options["scan_id"]
        folder.mkdir()
        result = ScanResult(options["scan_id"], request.project_id, target.target_id, target.model,
                            list(request.probes), status=status, error={"code": error_code},
                            output={"normalized": "scan.normalized.json"})
        (folder / "scan.normalized.json").write_text(
            json.dumps(normalize_report(result.to_dict(), [])), encoding="utf-8")
        return result

    bridge, attack_id, target_id, config = fixture(tmp_path, execute=execute)
    config["probes"] = ["test.First", "test.Second", "test.Third", "test.Fourth"]
    manager = GarakJobs(bridge, autostart=False)
    job = submit(manager, attack_id, target_id, config)
    assert job["progress"] == {"attempts": 0, "evaluations": 0, "completed_probes": 0,
                               "total_probes": 4, "percent": None}
    assert manager._run_next()
    stopped = manager.get(12, job["scan_id"])
    assert stopped["status"] == job_status and stopped["error"]["code"] == error_code
    assert stopped["progress"]["completed_probes"] == 2 and stopped["progress"]["percent"] == 50


def test_target_change_fails_before_inference_and_preserves_error_artifact(tmp_path):
    bridge, attack_id, target_id, configuration = fixture(tmp_path, target_model="changed:latest")
    manager = GarakJobs(bridge, autostart=False)
    job = submit(manager, attack_id, target_id, configuration)
    assert manager._run_next() is True
    done = manager.get(12, job["scan_id"])
    assert done["status"] == "failed" and done["error"]["code"] == "target_changed"
    artifact = json.loads((tmp_path / UUID(job["scan_id"]).hex /
                           "scan.normalized.json").read_text(encoding="utf-8"))
    assert artifact["execution"]["partial"] is True
    assert artifact["evidence"] == []


def test_worker_receives_frozen_profile_and_setting_origins(tmp_path):
    observed = {}
    bridge, attack_id, target_id, configuration = fixture(tmp_path)
    original = bridge.scans.execute

    def execute(request, target, **options):
        observed.update(configuration=options['configuration'], profile=request.profile)
        return original(request, target, **options)

    bridge.scans.execute = execute
    configuration.update(profile='standard', timeout_seconds=None, max_tokens=64)
    configuration['inference'] = {'setting_sources': {'max_tokens': 'saved_attack'}}
    manager = GarakJobs(bridge, autostart=False)
    submit(manager, attack_id, target_id, configuration)
    configuration['max_tokens'] = 999
    configuration['inference']['setting_sources']['max_tokens'] = 'request'
    assert manager._run_next() is True
    assert observed['profile'] == 'standard'
    assert observed['configuration']['max_tokens'] == 64
    assert observed['configuration']['timeout_seconds'] is None
    assert observed['configuration']['inference']['setting_sources']['max_tokens'] == 'saved_attack'


def test_live_execution_update_exposes_revision_without_publishing_early(tmp_path):
    bridge, attack_id, target_id, configuration = fixture(tmp_path)
    original = bridge.scans.execute
    manager = GarakJobs(bridge, autostart=False)
    job = submit(manager, attack_id, target_id, configuration)

    def execute(request, target, **options):
        options['on_update']({'snapshot': {'revision': 'snapshot-one', 'evidence_count': 1},
                              'rendering': {'html': {'state': 'pending', 'error': None}},
                              'output': {'report': 'scan.report.jsonl'}})
        observed = manager.get(12, job['scan_id'])
        assert observed['status'] == 'running' and observed['publication']['state'] == 'not_ready'
        assert observed['results']['revision'] == 'snapshot-one'
        assert observed['summary']['artifacts']['report'] == 'scan.report.jsonl'
        return original(request, target, **options)

    bridge.scans.execute = execute
    assert manager._run_next() is True
    assert manager.get(12, job['scan_id'])['status'] == 'finished'


def test_only_one_scan_runs_and_active_cancellation_is_observed(tmp_path):
    entered, release, observed_cancel = Event(), Event(), Event()

    def execute(scans, request, target, **options):
        entered.set()
        assert release.wait(5)
        if options["should_cancel"]():
            observed_cancel.set()
        result = ScanResult(options["scan_id"], request.project_id, target.target_id,
                            target.model, list(request.probes), status="canceled",
                            error={"code": "scan_canceled", "message": "Canceled"},
                            output={"normalized": "scan.normalized.json"})
        folder = tmp_path / options["scan_id"]
        folder.mkdir()
        (folder / "scan.normalized.json").write_text(
            json.dumps(normalize_report(result.to_dict(), [])), encoding="utf-8")
        return result

    bridge, attack_id, target_id, configuration = fixture(tmp_path, execute=execute)
    manager = GarakJobs(bridge)
    first = submit(manager, attack_id, target_id, configuration)
    assert entered.wait(5)
    second = submit(manager, attack_id, target_id, configuration)
    assert manager.get(12, second["scan_id"])["status"] == "queued"
    assert manager.cancel(12, first["scan_id"])["cancel_requested"] is True
    assert manager.cancel(12, second["scan_id"])["status"] == "canceled"
    release.set()
    assert observed_cancel.wait(5)
    manager._queue.join()
    assert manager.get(12, first["scan_id"])["status"] == "canceled"
    assert manager.get(12, second["scan_id"])["status"] == "canceled"


def test_transient_credentials_are_hidden_and_cleared_after_execution(tmp_path):
    bridge, attack_id, target_id, config = fixture(tmp_path)
    observed = []
    original = bridge.scans.execute
    def execute(request, target, **options):
        observed.append(options.pop('api_key'))
        return original(request, target, **options)
    bridge.scans.execute = execute
    manager = GarakJobs(bridge, autostart=False)
    row = manager.enqueue(uuid4(), 12, attack_id, target_id, config, api_key='private-run-key')
    assert 'private-run-key' not in json.dumps([row, manager.list(12), manager.get(12, row['scan_id'])])
    manager._run_next()
    assert observed == ['private-run-key'] and manager._credentials == {}
    assert 'private-run-key' not in json.dumps(manager.get(12, row['scan_id']))


def test_cancel_clears_queued_credentials_and_failure_logs_are_redacted(tmp_path, caplog):
    bridge, attack_id, target_id, config = fixture(tmp_path)
    manager = GarakJobs(bridge, autostart=False)
    row = manager.enqueue(uuid4(), 12, attack_id, target_id, config, api_key='private-run-key')
    manager.cancel(12, row['scan_id'])
    assert manager._credentials == {}
    manager._run_next()
    row = manager.enqueue(uuid4(), 12, attack_id, target_id, config, api_key='private-run-key')
    def fail(job):
        raise RuntimeError('private-run-key')
    manager._execute = fail
    manager._run_next()
    assert manager._credentials == {} and 'private-run-key' not in caplog.text
    assert manager.get(12, row['scan_id'])['status'] == 'failed'
