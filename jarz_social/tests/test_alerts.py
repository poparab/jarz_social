"""alerts: recipient parsing, WhatsApp payload, and the promise that send_alert never raises."""

from __future__ import annotations

import sys
import types
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services import alerts


class Settings(dict):
	def get_password(self, field, raise_exception=True):
		return self.get("_pw_" + field, "")


def settings(**kw):
	base = {"alert_users": [SimpleNamespace(user="ali@example.com", get=lambda k: "ali@example.com")], "alert_emails": "boss@example.com, ; boss@example.com"}
	base.update(kw)
	return Settings(base)


class Helpers(unittest.TestCase):
	def test_split_list_dedupes(self):
		self.assertEqual(alerts.split_list("a@x.com, b@x.com;a@x.com\n c@x.com"), ["a@x.com", "b@x.com", "c@x.com"])
		self.assertEqual(alerts.split_list(None), [])

	def test_truncate(self):
		out = alerts.truncate("x" * 2000)
		self.assertEqual(len(out), 900)
		self.assertEqual(alerts.truncate("a\nb  c"), "a b c")

	def test_whatsapp_payload(self):
		p = alerts.build_whatsapp_payload("+201001112222", "post_alert", "en", "hello")
		self.assertEqual(p["to"], "201001112222")
		self.assertEqual(p["template"]["components"][0]["parameters"], [{"type": "text", "text": "hello"}])
		self.assertEqual(p["template"]["language"]["code"], "en")


class SendAlert(unittest.TestCase):
	def setUp(self):
		self.frappe = MagicMock()
		self.frappe.db.get_value.return_value = "ali@example.com"
		patch.object(alerts, "frappe", self.frappe).start()
		self.mc = patch.object(alerts, "meta_client").start()
		self.addCleanup(patch.stopall)

	def user(self, name):
		u = {"user": name}
		return SimpleNamespace(get=u.get)

	def test_email_notification_and_log(self):
		s = settings(alert_users=[self.user("ali@example.com")])
		self.frappe.get_single.return_value = s
		alerts.send_alert("Failed", "boom", "SP-1")
		kw = self.frappe.sendmail.call_args.kwargs
		self.assertEqual(sorted(kw["recipients"]), ["ali@example.com", "boss@example.com"])
		self.assertIn("[Jarz Social] Failed", kw["subject"])
		doc = self.frappe.get_doc.call_args.args[0]
		self.assertEqual((doc["doctype"], doc["for_user"], doc["document_name"]), ("Notification Log", "ali@example.com", "SP-1"))
		self.assertEqual(self.mc.log_call.call_args.kwargs["channel"], "Alert")
		self.mc.graph_post.assert_not_called()  # WhatsApp is off

	def test_whatsapp_when_configured(self):
		s = settings(whatsapp_enabled=1, whatsapp_phone_number_id="PN1", whatsapp_template="t", whatsapp_recipients="+2010, +2011", _pw_whatsapp_token="WT")
		self.frappe.get_single.return_value = s
		alerts.send_alert("Failed", "boom")
		self.assertEqual(self.mc.graph_post.call_count, 2)
		kw = self.mc.graph_post.call_args.kwargs
		self.assertEqual((kw["token"], kw["as_json"]), ("WT", True))

	def test_whatsapp_skipped_without_token(self):
		s = settings(whatsapp_enabled=1, whatsapp_phone_number_id="PN1", whatsapp_template="t", whatsapp_recipients="+2010")
		self.frappe.get_single.return_value = s
		alerts.send_alert("x", "y")
		self.mc.graph_post.assert_not_called()

	def test_never_raises(self):
		self.frappe.get_single.side_effect = RuntimeError("db down")
		alerts.send_alert("x", "y")
		s = settings()
		self.frappe.get_single.side_effect = None
		self.frappe.get_single.return_value = s
		self.frappe.sendmail.side_effect = RuntimeError("smtp")
		self.frappe.get_doc.side_effect = RuntimeError("insert")
		self.mc.log_call.side_effect = RuntimeError("log")
		alerts.send_alert("x", "y")

	def test_whatsapp_failure_does_not_stop_others(self):
		s = settings(whatsapp_enabled=1, whatsapp_phone_number_id="PN1", whatsapp_template="t", whatsapp_recipients="+2010,+2011", _pw_whatsapp_token="WT")
		self.frappe.get_single.return_value = s
		self.mc.graph_post.side_effect = RuntimeError("meta down")
		alerts.send_alert("x", "y")
		self.assertEqual(self.mc.graph_post.call_count, 2)


if __name__ == "__main__":
	unittest.main()
