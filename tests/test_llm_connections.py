import io
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from promptstrike.api.llm_repository import _probe_connection, parse_csv


class LLMConnectionTests(unittest.TestCase):
    def test_csv_parsing_requires_fields_and_validates_endpoints(self):
        rows = parse_csv(
            "name,provider,model,connection_url\n"
            'Local,"Ollama, Inc.",llama3,http://localhost:11434\n'
        )
        self.assertEqual(rows, [{
            "name": "Local", "provider": "Ollama, Inc.", "model": "llama3",
            "connection_url": "http://localhost:11434",
        }])
        for text in (
            "name,model,connection_url\nLocal,llama,http://localhost",
            "name,provider,model,connection_url\nLocal,Ollama,llama,file:///tmp/model",
            "name,provider,model,connection_url\n,Ollama,llama,http://localhost",
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_csv(text)

    def test_connection_checks_endpoint_and_optional_bearer_key(self):
        llm = {
            "connection_url": "https://api.example.test/v1",
            "model": "model-x",
        }
        response = io.BytesIO(json.dumps({"data": [{"id": "model-x"}]}).encode())
        with patch("promptstrike.api.llm_repository.urllib.request.OpenerDirector.open", return_value=response) as open_url:
            self.assertEqual(_probe_connection(llm, "temp-key"), (True, "Connection verified."))
        request = open_url.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.example.test/v1/models")
        self.assertEqual(request.get_header("Authorization"), "Bearer temp-key")
        self.assertEqual(request.get_header("User-agent"), "PromptStrike/1.0")

        response = io.BytesIO(json.dumps({"models": [{"name": "model-x:latest"}]}).encode())
        with patch("promptstrike.api.llm_repository.urllib.request.OpenerDirector.open", return_value=response) as open_url:
            self.assertTrue(_probe_connection({"connection_url": "http://localhost:11434/api", "model": "model-x"}, None)[0])
        self.assertIsNone(open_url.call_args.args[0].get_header("Authorization"))

    def test_auth_and_unreachable_errors_are_safe(self):
        llm = {"connection_url": "https://api.example.test/v1", "model": "model-x"}
        request = __import__("urllib.request").request.Request("https://api.example.test/v1/models")
        unauthorized = HTTPError(request.full_url, 401, "Unauthorized", {}, io.BytesIO())
        with patch("promptstrike.api.llm_repository.urllib.request.OpenerDirector.open", side_effect=unauthorized):
            self.assertEqual(_probe_connection(llm, "wrong"), (False, "Authentication failed. Check the API key."))
        with patch("promptstrike.api.llm_repository.urllib.request.OpenerDirector.open", side_effect=URLError("private details")):
            result = _probe_connection(llm, None)
        self.assertFalse(result[0])
        self.assertNotIn("private details", result[1])


if __name__ == "__main__":
    unittest.main()


class LLMRegressionTests(unittest.TestCase):
    def test_access_denied_is_not_reported_as_invalid_key(self):
        llm = {'provider': 'groq', 'connection_url': 'https://api.groq.com/openai/v1', 'model': 'test'}
        denied = HTTPError(llm['connection_url'], 403, 'Forbidden', {}, io.BytesIO(b'private details'))
        with patch('promptstrike.api.llm_repository.urllib.request.OpenerDirector.open', side_effect=denied) as request:
            connected, message = _probe_connection(llm, 'fake-key')
        self.assertFalse(connected)
        self.assertIn('HTTP 403', message)
        self.assertNotIn('private details', message)
        self.assertNotIn('fake-key', message)
        self.assertEqual(request.call_args.args[0].full_url, 'https://api.groq.com/openai/v1/models')

    def test_malformed_csv_is_rejected(self):
        header = 'name,provider,model,connection_url\n'
        for text in (
            header + 'Local,ollama,llama,http://localhost,extra',
            header + 'Local,ollama,llama',
            'name,provider,model,connection_url,api_key\nA,openai,x,https://example.test,secret',
            'name,provider,model,connection_url,name\nA,ollama,x,http://localhost,B',
            header + 'A,ollama,x,http://localhost\nB,ollama,x,http://localhost',
            header + 'A,ollama,x,http://localhost:bad',
            header + 'A,ollama,x,http://localhost?key=secret',
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_csv(text)

    def test_empty_wrong_or_malformed_model_lists_fail(self):
        llm = {'provider': 'openai', 'connection_url': 'https://example.test/v1', 'model': 'x'}
        for body in ({}, {'data': []}, {'data': [{}]}, {'data': [{'id': 'x:other'}]}, {'models': 'x'}, {'error': 'secret'}):
            with self.subTest(body=body), patch('promptstrike.api.llm_repository.urllib.request.OpenerDirector.open', return_value=io.BytesIO(json.dumps(body).encode())):
                self.assertFalse(_probe_connection(llm, 'key')[0])

    def test_unsafe_key_transport_and_header_rejected_before_network(self):
        llm = {'connection_url': 'http://example.test/v1', 'model': 'x'}
        with patch('promptstrike.api.llm_repository.urllib.request.OpenerDirector.open') as request:
            self.assertFalse(_probe_connection(llm, 'secret')[0])
            llm['connection_url'] = 'https://example.test/v1'
            self.assertFalse(_probe_connection(llm, 'key\r\nInjected: header')[0])
            request.assert_not_called()

    def test_redirects_are_disabled(self):
        from promptstrike.api.llm_repository import _NoRedirect
        self.assertIsNone(_NoRedirect().redirect_request(None, None, 302, '', {}, 'https://other.test'))

    def test_only_latest_ollama_alias_is_accepted(self):
        llm = {'provider': 'ollama', 'connection_url': 'http://localhost:11434', 'model': 'x'}
        for model_id, expected in [('x:latest', True), ('x:other', False)]:
            with patch('promptstrike.api.llm_repository.urllib.request.OpenerDirector.open', return_value=io.BytesIO(json.dumps({'models': [{'name': model_id}]}).encode())):
                self.assertEqual(_probe_connection(llm, None)[0], expected)
