from unittest.mock import MagicMock

from promptstrike.manual_prompter import ManualPrompter


def test_establish_llm_connection():
    fake_client = MagicMock()
    fake_client.connect.return_value = True

    prompter = ManualPrompter(fake_client)

    result = prompter.establish_llm_connection("smollm2")

    assert result is True
    fake_client.connect.assert_called_once_with("smollm2")