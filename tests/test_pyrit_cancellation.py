import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

import pytest

from promptstrike.api import pyrit_web_routes
from promptstrike.api.pyrit_web_repository import PyritWebRepository
from promptstrike.pyrit_web_runner import PyritRunCancelled, PyritWebRunner


class FakeProcess:
    def __init__(self):
        self.returncode = -15
        self.terminated = False

    def poll(self):
        return None if not self.terminated else self.returncode

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        self.terminated = True


def test_runner_terminates_worker_when_cancelled():
    runner = object.__new__(PyritWebRunner)
    runner.python = "/usr/bin/python3"
    runner.worker = Path("/tmp/pyrit_sdk_worker.py")
    runner.timeout = 10
    process = FakeProcess()
    cancel_event = threading.Event()

    def launch(*args, **kwargs):
        cancel_event.set()
        return process

    with patch("promptstrike.pyrit_web_runner.subprocess.Popen", side_effect=launch):
        with pytest.raises(PyritRunCancelled, match="cancelled by operator"):
            runner.run(
                model="fixture-model",
                connection_url="http://127.0.0.1:11434",
                assessment_id=uuid4(),
                on_progress=Mock(),
                cancel_event=cancel_event,
            )

    # The event is set after launch to model a user pressing the UI button.
    # The process remains alive for the first poll, then observes cancellation.


def test_worker_cancellation_marks_the_interrupted_attack():
    run_id = uuid4()
    target = SimpleNamespace(
        project_id=4, attack_id=uuid4(), llm_id=uuid4(),
        model="fixture-model", connection_url="http://127.0.0.1:11434",
    )
    state = {
        "project_id": "4",
        "attack_id": str(target.attack_id),
        "execution_status": "running",
        "assessment_status": "awaiting_execution",
        "attacks": [],
        "seen_attacks": set(),
        "cancel_event": threading.Event(),
        "cancel_requested": True,
        "cancel_recorded": False,
    }
    state["cancel_event"].set()
    record = {"target": target, "scenario": "garak.web_injection", "technique": "task_xss"}
    repo = Mock()
    results = Mock()
    original_repo, original_results = pyrit_web_routes.repo, pyrit_web_routes.results
    original_capacity = pyrit_web_routes.capacity
    pyrit_web_routes.repo = repo
    pyrit_web_routes.results = results
    pyrit_web_routes.capacity = Mock()
    pyrit_web_routes.active_runs[run_id] = state
    try:
        runner = Mock()
        runner.run.side_effect = PyritRunCancelled("PyRIT run cancelled by operator")
        pyrit_web_routes.worker(run_id, record, runner)
    finally:
        pyrit_web_routes.active_runs.pop(run_id, None)
        pyrit_web_routes.repo = original_repo
        pyrit_web_routes.results = original_results
        pyrit_web_routes.capacity = original_capacity

    assert state["execution_status"] == "cancelled"
    repo.insert_run_marker.assert_called_once_with(
        target, run_id, "garak.web_injection", "task_xss", "cancelled",
        "PyRIT run cancelled by operator",
    )


def test_repository_marker_preserves_run_failure_for_results():
    assessments = Mock()
    assessments.insert_assessment.return_value = {"assessment_id": uuid4()}
    repository = PyritWebRepository(assessments=assessments)
    target = SimpleNamespace(project_id=4, attack_id=uuid4(), llm_id=uuid4())

    repository.insert_run_marker(
        target, uuid4(), "garak.encoding", "base64", "failed", "worker stopped",
    )

    fields = assessments.insert_assessment.call_args.kwargs
    assert fields["execution_status"] == "failed"
    assert fields["attack_success"] is None
    assert fields["tool_result"]["outcome"] == "failed"
    assert fields["tool_result"]["error"] == "worker stopped"
