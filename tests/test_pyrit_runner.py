import subprocess
import unittest
from unittest.mock import patch
from uuid import uuid4
from promptstrike.pyrit_runner import PyritRunner
from promptstrike.pyrit_config import PyritScanConfig


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.config = PyritScanConfig(project_id=2, attack_id=uuid4(), llm_id=uuid4())

    def test_command_follows_repository_readme_not_old_draft_syntax(self):
        command = PyritRunner().build_command(self.config)
        self.assertEqual(command[:2], ["pyrit_scan", "garak.encoding"])
        self.assertEqual(command[command.index("--strategies") + 1], "base64")
        self.assertEqual(command[command.index("--max-dataset-size") + 1], "1")
        self.assertNotIn("--initializers", command)
        self.assertNotIn("--techniques", command)

    @patch('promptstrike.pyrit_runner.subprocess.run')
    @patch('promptstrike.pyrit_runner.shutil.which', return_value='/usr/bin/pyrit_scan')
    def test_runs_scanner_without_shell(self, _which, run):
        run.return_value.stdout = 'scenario_result_id: 9b27f101-1440-4454-9609-b307230f36a9'
        run.return_value.stderr = ''
        run.return_value.returncode = 0
        result = PyritRunner().run(self.config)
        self.assertEqual(str(result.scenario_result_id), '9b27f101-1440-4454-9609-b307230f36a9')
        self.assertEqual(run.call_args.kwargs['timeout'], 180)
        self.assertFalse(run.call_args.kwargs['shell'])

    @patch('promptstrike.pyrit_runner.subprocess.run')
    @patch('promptstrike.pyrit_runner.shutil.which', return_value='/usr/bin/pyrit_scan')
    def test_exit_zero_does_not_require_scenario_result_id(self, _which, run):
        run.return_value.stdout = 'scan completed'
        run.return_value.stderr = ''
        run.return_value.returncode = 0
        self.assertIsNone(PyritRunner().run(self.config).scenario_result_id)

    @patch('promptstrike.pyrit_runner.subprocess.run')
    @patch('promptstrike.pyrit_runner.shutil.which', return_value=None)
    def test_missing_executable(self, _which, run):
        with self.assertRaises(RuntimeError):
            PyritRunner().run(self.config)
        run.assert_not_called()

    def test_invalid_operator_executable_name(self):
        for executable in (None, 1, "", "/bin/sh", r"C:\tools\pyrit_scan.exe"):
            with self.subTest(executable=executable), self.assertRaises(ValueError):
                PyritRunner(executable=executable)

    def test_invalid_timeout(self):
        for timeout in (None, True, 0, -1, 3601, 1.5, "180"):
            with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                PyritRunner(timeout_seconds=timeout)

    def test_invalid_configuration(self):
        for config in (None, {}, "garak.encoding"):
            with self.subTest(config=config), self.assertRaises(ValueError):
                PyritRunner().build_command(config)

    def test_command_has_bounded_flags(self):
        config = PyritScanConfig(project_id=2, attack_id=uuid4(), llm_id=uuid4(),
                                 max_concurrency=2)
        self.assertEqual(PyritRunner().build_command(config), [
            "pyrit_scan", "garak.encoding", "--target", "openai_chat",
            "--strategies", "base64", "--max-dataset-size", "1",
            "--max-concurrency", "2",
        ])

    @patch('promptstrike.pyrit_runner.subprocess.run')
    @patch('promptstrike.pyrit_runner.shutil.which', return_value='/usr/bin/pyrit_scan')
    def test_result_includes_captured_output_and_command(self, _which, run):
        run.return_value = subprocess.CompletedProcess(
            [], 0, stdout='scan completed', stderr='scanner warning')
        runner = PyritRunner(timeout_seconds=42)
        result = runner.run(self.config)
        self.assertEqual(result.output, 'scan completed\nscanner warning')
        self.assertEqual(result.return_code, 0)
        self.assertEqual(result.command, tuple(runner.build_command(self.config)))
        run.assert_called_once_with(
            list(result.command), capture_output=True, text=True, shell=False,
            timeout=42, check=False,
        )

    @patch('promptstrike.pyrit_runner.subprocess.run')
    @patch('promptstrike.pyrit_runner.shutil.which', return_value='/usr/bin/pyrit_scan')
    def test_scanner_failure_does_not_expose_output(self, _which, run):
        run.return_value = subprocess.CompletedProcess(
            [], 1, stdout='private prompt', stderr='private backend credentials')
        with self.assertRaises(RuntimeError) as error:
            PyritRunner().run(self.config)
        self.assertNotIn('private', str(error.exception))

    @patch('promptstrike.pyrit_runner.subprocess.run')
    @patch('promptstrike.pyrit_runner.shutil.which', return_value='/usr/bin/pyrit_scan')
    def test_timeout_and_startup_failures(self, _which, run):
        for failure in (subprocess.TimeoutExpired('pyrit_scan', 180,
                                                 output='private prompt'),
                        OSError('private backend details'),
                        UnicodeDecodeError('utf-8', b'\xff', 0, 1, 'invalid text')):
            with self.subTest(failure=type(failure).__name__):
                run.side_effect = failure
                with self.assertRaises(RuntimeError) as error:
                    PyritRunner().run(self.config)
                self.assertIs(error.exception.__cause__, failure)
                self.assertNotIn('private', str(error.exception))

    @patch('promptstrike.pyrit_runner.subprocess.run')
    @patch('promptstrike.pyrit_runner.shutil.which', return_value='/usr/bin/pyrit_scan')
    def test_result_id_can_be_reported_on_stderr(self, _which, run):
        result_id = uuid4()
        run.return_value = subprocess.CompletedProcess(
            [], 0, stdout='', stderr=f'SCENARIO RESULT ID = {str(result_id).upper()}')
        self.assertEqual(PyritRunner().run(self.config).scenario_result_id, result_id)

    @patch('promptstrike.pyrit_runner.subprocess.run')
    @patch('promptstrike.pyrit_runner.shutil.which', return_value='/usr/bin/pyrit_scan')
    def test_malformed_result_ids_are_not_accepted(self, _which, run):
        for value in ('9b27f101-' + '-' * 27,
                      '9b27f101-1440-4454-9609-b307230f36a9extra',
                      '9b27f101-1440-4454-9609-b307230f36a999'):
            with self.subTest(value=value):
                run.return_value = subprocess.CompletedProcess(
                    [], 0, stdout=f'scenario_result_id: {value}', stderr='')
                self.assertIsNone(PyritRunner().run(self.config).scenario_result_id)


if __name__ == '__main__': unittest.main()
