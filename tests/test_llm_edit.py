from unittest.mock import patch
from uuid import uuid4

import pytest
from fastapi import HTTPException

from promptstrike.api.llm_routes import LLMInput, edit_llm


def test_edit_validates_and_preserves_identity():
    llm_id = uuid4()
    data = LLMInput(name=' Renamed ', provider='groq', model='example', connection_url='https://api.groq.com/openai/v1/')
    saved = {'llm_id': llm_id, 'name': 'Renamed'}
    with patch('promptstrike.api.llm_routes.update_llm', return_value=saved) as update:
        assert edit_llm(3, llm_id, data) == saved
    assert update.call_args.args == (3, llm_id, {
        'name': 'Renamed', 'provider': 'groq', 'model': 'example',
        'connection_url': 'https://api.groq.com/openai/v1',
    })


@pytest.mark.parametrize('result,code', [(None, 404), (ValueError('Shared LLM connections cannot be edited here'), 409)])
def test_edit_missing_or_shared_connection(result, code):
    data = LLMInput(name='Example', provider='groq', model='example', connection_url='https://api.groq.com/openai/v1')
    with patch('promptstrike.api.llm_routes.update_llm', **({'side_effect': result} if isinstance(result, Exception) else {'return_value': result})):
        with pytest.raises(HTTPException) as error:
            edit_llm(3, uuid4(), data)
        assert error.value.status_code == code


def test_invalid_edit_does_not_write():
    data = LLMInput(name=' ', provider='groq', model='example', connection_url='https://api.groq.com/openai/v1')
    with patch('promptstrike.api.llm_routes.update_llm') as update:
        with pytest.raises(HTTPException):
            edit_llm(3, uuid4(), data)
        update.assert_not_called()
