"""meta_client: redaction, encoding, error mapping, and that no token reaches a URL or a log row."""

from __future__ import annotations

import sys
import types
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from jarz_social.tests import _frappe_stub

_frappe_stub.install()
import requests

from jarz_social.services import meta_client as mc

TOKEN = "EAAB-secret-token-123456"


class FakeSettings(dict):
	def get_password(self, field, raise_exception=True):
		return TOKEN if field == "access_token" else ""


def resp(status, body):
	r = MagicMock()
	r.status_code = status
	r.json.return_value = body
	r.text = str(body)
	return r


class PureHelpers(unittest.TestCase):
	def test_redact_masks_keys_and_inline_tokens(self):
		out = mc.redact({"access_token": "abc", "nested": {"client_secret": "x", "ok": 1}, "url": "a?access_token=ABCDEFGHIJKL&x=1"})
		self.assertEqual(out["access_token"], "***")
		self.assertEqual(out["nested"]["client_secret"], "***")
		self.assertEqual(out["nested"]["ok"], 1)
		self.assertNotIn("ABCDEFGHIJKL", out["url"])

	def test_encode_form(self):
		out = mc.encode_form({"a": True, "b": False, "c": {"k": "v"}, "d": ["x"], "e": None, "f": 3})
		self.assertEqual(out, {"a": "true", "b": "false", "c": '{"k": "v"}', "d": '["x"]', "f": 3})

	def test_build_url(self):
		self.assertEqual(mc.build_url("/123/media", "v23.0"), "https://graph.facebook.com/v23.0/123/media")
		self.assertEqual(mc.build_url("https://rupload.facebook.com/x"), "https://rupload.facebook.com/x")

	def test_parse_error(self):
		e = mc.parse_error({"error": {"message": "bad", "code": 100, "error_subcode": 2207, "fbtrace_id": "T"}}, 400)
		self.assertEqual((e.code, e.subcode, e.fbtrace_id, e.http_status), (100, 2207, "T", 400))
		self.assertIn("bad", str(e))
		self.assertEqual(mc.parse_error({}, 502).http_status, 502)

	def test_user_msg_preferred(self):
		e = mc.parse_error({"error": {"message": "m", "error_user_msg": "friendly", "code": 1}}, 400)
		self.assertEqual(e.message, "friendly")


class Transport(unittest.TestCase):
	def setUp(self):
		self.settings = FakeSettings(api_version="v23.0")
		p1 = patch.object(mc, "_settings", return_value=self.settings)
		self.log = patch.object(mc, "log_call")
		p1.start()
		self.log_mock = self.log.start()
		self.addCleanup(p1.stop)
		self.addCleanup(self.log.stop)

	def test_success_sends_bearer_header_not_url(self):
		with patch.object(mc.requests, "request", return_value=resp(200, {"id": "9"})) as rq:
			out = mc.graph_post("/123/media", {"caption": "hi", "trial_params": {"graduation_strategy": "MANUAL"}}, social_post="SP-1", step="s")
		self.assertEqual(out, {"id": "9"})
		args, kw = rq.call_args
		self.assertEqual(args[1], "https://graph.facebook.com/v23.0/123/media")
		self.assertEqual(kw["headers"]["Authorization"], f"Bearer {TOKEN}")
		self.assertNotIn(TOKEN, str(kw.get("data")))
		self.assertEqual(kw["data"]["trial_params"], '{"graduation_strategy": "MANUAL"}')
		self.assertTrue(self.log_mock.call_args.kwargs["ok"])
		self.assertNotIn(TOKEN, str(self.log_mock.call_args))

	def test_explicit_token_overrides(self):
		with patch.object(mc.requests, "request", return_value=resp(200, {})) as rq:
			mc.graph_get("act_1/ads", {"fields": "id"}, token="ADS-TOKEN-1234567")
		self.assertEqual(rq.call_args.kwargs["headers"]["Authorization"], "Bearer ADS-TOKEN-1234567")

	def test_http_error_raises_and_logs(self):
		body = {"error": {"message": "Invalid", "code": 190, "fbtrace_id": "F"}}
		with patch.object(mc.requests, "request", return_value=resp(401, body)):
			with self.assertRaises(mc.MetaAPIError) as cm:
				mc.graph_get("me")
		self.assertEqual(cm.exception.code, 190)
		kw = self.log_mock.call_args.kwargs
		self.assertFalse(kw["ok"])
		self.assertEqual(kw["fbtrace_id"], "F")

	def test_timeout_and_network(self):
		with patch.object(mc.requests, "request", side_effect=requests.Timeout()):
			with self.assertRaises(mc.MetaAPIError) as cm:
				mc.graph_get("me")
		self.assertEqual(cm.exception.code, "timeout")
		with patch.object(mc.requests, "request", side_effect=requests.ConnectionError()):
			with self.assertRaises(mc.MetaAPIError) as cm:
				mc.graph_get("me")
		self.assertEqual(cm.exception.code, "network")

	def test_missing_token_fails_before_http(self):
		self.settings.get_password = lambda f, raise_exception=True: ""
		with patch.object(mc.requests, "request") as rq:
			with self.assertRaises(mc.MetaAPIError):
				mc.graph_get("me")
		rq.assert_not_called()

	def test_json_mode(self):
		with patch.object(mc.requests, "request", return_value=resp(200, {})) as rq:
			mc.graph_post("1/messages", {"a": {"b": 1}}, as_json=True)
		self.assertEqual(rq.call_args.kwargs["json"], {"a": {"b": 1}})
		self.assertNotIn("data", rq.call_args.kwargs)


class LogCall(unittest.TestCase):
	def test_never_raises_and_redacts(self):
		doc = MagicMock()
		with patch.object(mc.frappe, "get_doc", return_value=doc) as gd, patch.object(mc.frappe, "db"):
			mc.log_call(social_post="SP-1", payload={"access_token": TOKEN, "x": 1}, response={"a": f"access_token={TOKEN}"})
		d = gd.call_args.args[0]
		self.assertNotIn(TOKEN, d["request_payload"])
		self.assertNotIn(TOKEN, d["response"])
		with patch.object(mc.frappe, "get_doc", side_effect=RuntimeError("db down")):
			mc.log_call(social_post="SP-1")  # must not raise


if __name__ == "__main__":
	unittest.main()
