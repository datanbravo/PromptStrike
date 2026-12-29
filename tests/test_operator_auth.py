import os
import unittest
from unittest.mock import patch
from fastapi import HTTPException
from promptstrike.api.operator_auth import require_operator_token


class OperatorAuthTests(unittest.TestCase):
    def test_no_server_token_disables_mutating_routes(self):
        with patch.dict(os.environ, {}, clear=True), self.assertRaises(HTTPException) as ctx:
            require_operator_token("anything")
        self.assertEqual(ctx.exception.status_code, 503)

    def test_invalid_token_is_forbidden(self):
        with patch.dict(os.environ, {"PROMPTSTRIKE_OPERATOR_TOKEN": "correct"}):
            with self.assertRaises(HTTPException) as ctx:
                require_operator_token("wrong")
            self.assertEqual(ctx.exception.status_code, 403)
            self.assertIsNone(require_operator_token("correct"))


if __name__ == '__main__': unittest.main()
