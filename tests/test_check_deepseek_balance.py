import io
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from check_deepseek_balance import check_balance


class BalanceCheckTests(unittest.TestCase):
    def test_authoritative_balance(self):
        for response, expected in [(b'{"is_available": true}', 0), (b'{"is_available": false}', 1)]:
            with self.subTest(response=response), patch("check_deepseek_balance.urlopen", return_value=io.BytesIO(response)) as lookup:
                self.assertEqual(check_balance("test"), expected)
                request = lookup.call_args.args[0]
                self.assertEqual(request.get_method(), "GET")
                self.assertEqual(request.full_url, "https://api.deepseek.com/user/balance")
                self.assertEqual(request.get_header("Authorization"), "Bearer test")

    def test_lookup_outage_preserves_generation(self):
        for response in [b"unavailable", b"[]", b'{"is_available":"false"}']:
            with self.subTest(response=response), patch("check_deepseek_balance.urlopen", return_value=io.BytesIO(response)):
                self.assertEqual(check_balance("test"), 0)
        for error, expected in [(TimeoutError(), 0), (HTTPError("", 503, "", None, None), 0), (HTTPError("", 402, "", None, None), 1)]:
            with self.subTest(error=error), patch("check_deepseek_balance.urlopen", side_effect=error):
                self.assertEqual(check_balance("test"), expected)

    def test_missing_key_stops_without_query(self):
        with patch("check_deepseek_balance.urlopen") as lookup:
            self.assertEqual(check_balance(""), 1)
            lookup.assert_not_called()
