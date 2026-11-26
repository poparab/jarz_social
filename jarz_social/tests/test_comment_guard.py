"""Comment actions (reply, hide, unhide) pass the publisher's locks before any network call."""

import inspect
import unittest
from unittest.mock import MagicMock, patch

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services import comments
from jarz_social.services.studio import errors
from jarz_social.services.studio import settings as studio_settings
from jarz_social.services.studio.publish import checks, config, resume

PROD = "erp.orderjarz.com"
STAGING = "erpstg.orderjarz.com"


def comment(channel="Instagram"):
	d = MagicMock()
	d.name, d.comment_id, d.channel, d.status, d.social_post = "SC-1", "c1", channel, "New", "SP-1"
	d.get = lambda k, default=None: getattr(d, k, default)
	return d


class Site:
	"""A site with the four things the guard reads set as asked; the network and the log are mocked."""

	def __init__(self, on=True, host=PROD, site=PROD, live=True, channel="Instagram"):
		self.doc = comment(channel)
		self.on, self.host, self.site, self.live = on, host, site, live

	def __enter__(self):
		patch.object(checks, "kill_switch_on", return_value=self.on).start()
		patch.object(config, "conf_value", return_value=self.host).start()
		patch.object(config, "site_name", return_value=self.site).start()
		patch.object(studio_settings, "is_live", return_value=self.live).start()
		patch.object(comments.frappe, "get_doc", return_value=self.doc).start()
		patch.object(comments, "_settings", return_value=MagicMock(fb_page_id="PAGE1")).start()
		patch.object(comments, "now_datetime", return_value="2026-11-26 10:00:00").start()
		self.write_log = patch.object(resume, "write_log").start()
		self.post = patch.object(comments.meta_client, "graph_post", return_value={"id": "rid"}).start()
		self.token = patch.object(comments, "page_token", return_value="PT").start()
		return self

	def __exit__(self, *exc):
		patch.stopall()


def run_action(action):
	return {
		"reply": lambda: comments.reply("SC-1", "thanks"),
		"hide": lambda: comments.hide("SC-1", True),
		"unhide": lambda: comments.hide("SC-1", False),
	}[action]()


class TestCommentProblems(unittest.TestCase):
	def codes(self, *a):
		return checks.codes(checks.comment_problems(*a))

	def test_ready_site_has_no_problems(self):
		self.assertEqual(self.codes(True, PROD, PROD, True), [])

	def test_each_lock(self):
		self.assertEqual(self.codes(False, PROD, PROD, True), ["kill_switch_off"])
		self.assertEqual(self.codes(True, None, PROD, True), ["host_not_configured"])
		self.assertEqual(self.codes(True, PROD, STAGING, True), ["wrong_host"])
		self.assertEqual(self.codes(True, PROD, PROD, False), ["shadow_mode"])

	def test_check_failed_refuses(self):
		with patch.object(checks, "kill_switch_on", side_effect=RuntimeError("db down")):
			self.assertEqual(checks.codes(checks.check_comment_action()), ["check_failed"])


class TestCommentActionsGuarded(unittest.TestCase):
	ACTIONS = ("reply", "hide", "unhide")
	CASES = (
		("kill_switch_off", {"on": False}),
		("host_not_configured", {"host": None}),
		("wrong_host", {"site": STAGING}),
		("shadow_mode", {"live": False}),
	)

	def test_refusals_make_no_network_call_and_are_logged(self):
		for channel in ("Instagram", "Facebook"):
			for action in self.ACTIONS:
				for code, kw in self.CASES:
					with self.subTest(channel=channel, action=action, code=code), Site(channel=channel, **kw) as s:
						with self.assertRaises(errors.StudioGateError) as cm:
							run_action(action)
						self.assertEqual(cm.exception.code, "GATE_FAILED")
						self.assertEqual([p["code"] for p in cm.exception.problems], [code])
						s.post.assert_not_called()
						s.token.assert_not_called()
						s.doc.db_set.assert_not_called()
						args, kwargs = s.write_log.call_args
						self.assertEqual(args[:4], ("SP-1", "Alert", "refused", False))
						self.assertEqual(kwargs["error_code"], code)
						self.assertEqual(kwargs["response"]["action"], action)

	def test_open_site_lets_the_call_through(self):
		for action, path, data in (
			("reply", "/c1/replies", {"message": "thanks"}),
			("hide", "/c1", {"hide": "true"}),
			("unhide", "/c1", {"hide": "false"}),
		):
			with self.subTest(action=action), Site() as s:
				run_action(action)
				s.post.assert_called_once_with(path, data)
				s.write_log.assert_not_called()
				s.doc.db_set.assert_called_once()

	def test_open_site_facebook_uses_the_page_token(self):
		with Site(channel="Facebook") as s:
			run_action("reply")
			self.assertEqual(s.post.call_args[0][0], "/c1/comments")
			self.assertEqual(s.post.call_args[1]["token"], "PT")
			run_action("hide")
			self.assertEqual(s.post.call_args[0][1], {"is_hidden": "true"})

	def test_every_meta_write_in_comments_goes_through_write(self):
		src = inspect.getsource(comments)
		body = inspect.getsource(comments._write)
		self.assertEqual(src.count("meta_client.graph_post("), body.count("meta_client.graph_post("))
		self.assertLess(body.index("guard_comment_action"), body.index("meta_client.graph_post("))
		self.assertLess(body.index("guard_comment_action"), body.index("page_token("))
		self.assertNotIn("graph_delete", src)


if __name__ == "__main__":
	unittest.main()
