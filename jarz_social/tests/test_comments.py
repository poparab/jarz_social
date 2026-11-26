import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services import comments


def settings(**kw):
	base = {"comments_sync_enabled": 1, "fb_page_id": "PAGE1"}
	base.update(kw)
	s = SimpleNamespace(**base)
	s.get = lambda k, d=None: base.get(k, d)
	return s


IG_PAGE = {
	"data": [
		{
			"id": "c1", "text": "love it", "username": "sara", "timestamp": "2026-10-21T10:00:00+00:00",
			"like_count": 2,
			"replies": {"data": [{"id": "r1", "text": "thanks", "username": "jarz", "timestamp": "2026-10-21T11:00:00+00:00"}]},
		}
	]
}


class TestNormalize(unittest.TestCase):
	def test_ig_with_replies(self):
		with patch.object(comments.meta_client, "graph_get", return_value=IG_PAGE) as g:
			items = comments.fetch_ig_comments("M1")
		self.assertEqual([i["comment_id"] for i in items], ["c1", "r1"])
		self.assertEqual(items[1]["parent_comment_id"], "c1")
		self.assertIn("replies{", g.call_args[0][1]["fields"])

	def test_paging_follows_cursor(self):
		pages = [
			{"data": [{"id": "a"}], "paging": {"cursors": {"after": "X"}, "next": "u"}},
			{"data": [{"id": "b"}]},
		]
		with patch.object(comments.meta_client, "graph_get", side_effect=pages) as g:
			items = comments.fetch_ig_comments("M1")
		self.assertEqual([i["comment_id"] for i in items], ["a", "b"])
		self.assertEqual(g.call_args_list[1][0][1]["after"], "X")

	def test_fb_normalize(self):
		item = comments.normalize_fb(
			{"id": "f1", "message": "hi", "from": {"name": "Omar"}, "created_time": "t", "is_hidden": True, "parent": {"id": "f0"}}
		)
		self.assertEqual((item["username"], item["parent_comment_id"], item["hidden"]), ("Omar", "f0", 1))


class TestUpsert(unittest.TestCase):
	item = {"comment_id": "c1", "parent_comment_id": "", "username": "u", "text": "t",  # noqa: RUF012
		"commented_at": "2026-10-21T10:00:00", "like_count": 1, "hidden": 0}

	def test_existing_never_resets_status(self):
		with patch.object(comments.frappe.db, "exists", return_value=True), \
			patch.object(comments.frappe.db, "set_value") as sv:
			self.assertFalse(comments.upsert_comment(self.item, "SP-1", "Instagram", "M1"))
		fields = sv.call_args[0][2]
		self.assertNotIn("status", fields)

	def test_new_inserted_as_new(self):
		doc = MagicMock()
		with patch.object(comments.frappe.db, "exists", return_value=False), \
			patch.object(comments.frappe, "get_doc", return_value=doc) as gd:
			self.assertTrue(comments.upsert_comment(self.item, "SP-1", "Instagram", "M1"))
		self.assertEqual(gd.call_args[0][0]["status"], "New")
		doc.insert.assert_called_once()

	def test_own_reply_skipped(self):
		with patch.object(comments.frappe.db, "exists", side_effect=[False, True]), \
			patch.object(comments.frappe, "get_doc") as gd:
			self.assertFalse(comments.upsert_comment(self.item, "SP-1", "Instagram", "M1"))
		gd.assert_not_called()


class TestPoll(unittest.TestCase):
	def test_skipped_when_disabled(self):
		with patch.object(comments, "_settings", return_value=settings(comments_sync_enabled=0)), \
			patch.object(comments.frappe, "get_all") as ga:
			self.assertEqual(comments.poll(), {"skipped": True})
		ga.assert_not_called()

	def test_poll_counts_and_notifies_once(self):
		posts = [{"name": "SP-1", "ig_media_id": "M1", "fb_post_id": "F1"},
			{"name": "SP-2", "ig_media_id": "M2", "fb_post_id": None}]
		ig = [{"comment_id": "a"}, {"comment_id": "b"}]
		with patch.object(comments, "_settings", return_value=settings()), \
			patch.object(comments.frappe, "get_all", return_value=posts), \
			patch.object(comments, "fetch_ig_comments", return_value=ig), \
			patch.object(comments, "page_token", return_value="PT") as pt, \
			patch.object(comments, "fetch_fb_comments", return_value=[{"comment_id": "f"}]), \
			patch.object(comments, "upsert_comment", side_effect=[True, False, True, True, False]) as up, \
			patch.object(comments, "notify_moderators") as nm, \
			patch.object(comments.frappe.db, "set_single_value") as ssv, \
			patch.object(comments.frappe.db, "commit"):
			res = comments.poll()
		self.assertEqual(res["new"], 3)
		self.assertEqual(up.call_count, 5)
		pt.assert_called_once()  # page token fetched once per run
		nm.assert_called_once_with(3, "a")
		self.assertEqual(ssv.call_args[0][1], "comments_last_synced_at")

	def test_one_post_failure_does_not_stop_run(self):
		posts = [{"name": "SP-1", "ig_media_id": "M1", "fb_post_id": None},
			{"name": "SP-2", "ig_media_id": "M2", "fb_post_id": None}]
		with patch.object(comments, "_settings", return_value=settings()), \
			patch.object(comments.frappe, "get_all", return_value=posts), \
			patch.object(comments, "fetch_ig_comments", side_effect=[RuntimeError("x"), [{"comment_id": "z"}]]), \
			patch.object(comments, "upsert_comment", return_value=True), \
			patch.object(comments, "notify_moderators"), \
			patch.object(comments.frappe, "log_error"), \
			patch.object(comments.frappe.db, "set_single_value"), \
			patch.object(comments.frappe.db, "commit"):
			res = comments.poll()
		self.assertEqual((res["new"], res["errors"]), (1, 1))


class TestActions(unittest.TestCase):
	def setUp(self):
		from jarz_social.services.studio.publish import checks

		p = patch.object(checks, "check_comment_action", return_value=[])
		p.start()
		self.addCleanup(p.stop)

	def doc(self, channel="Instagram", status="New"):
		d = MagicMock()
		d.comment_id, d.channel, d.status = "c1", channel, status
		return d

	def test_reply_instagram(self):
		d = self.doc()
		with patch.object(comments.frappe, "get_doc", return_value=d), \
			patch.object(comments, "now_datetime", return_value="2026-10-21 10:00:00"), \
			patch.object(comments.meta_client, "graph_post", return_value={"id": "rid"}) as gp:
			res = comments.reply("c1", " thanks ")
		self.assertEqual(gp.call_args[0][0], "/c1/replies")
		self.assertEqual(gp.call_args[0][1], {"message": "thanks"})
		self.assertEqual(res["reply_comment_id"], "rid")
		self.assertEqual(d.db_set.call_args[0][0]["status"], "Replied")

	def test_reply_facebook_uses_page_token(self):
		d = self.doc("Facebook")
		with patch.object(comments.frappe, "get_doc", return_value=d), \
			patch.object(comments, "_settings", return_value=settings()), \
			patch.object(comments, "page_token", return_value="PT"), \
			patch.object(comments, "now_datetime", return_value="2026-10-21 10:00:00"), \
			patch.object(comments.meta_client, "graph_post", return_value={"id": "x"}) as gp:
			comments.reply("c1", "ok")
		self.assertEqual(gp.call_args[0][0], "/c1/comments")
		self.assertEqual(gp.call_args[1]["token"], "PT")

	def test_reply_validation(self):
		with self.assertRaises(Exception):
			comments.reply("c1", "   ")
		with self.assertRaises(Exception):
			comments.reply("c1", "x" * 2201)

	def test_hide_and_unhide_instagram(self):
		d = self.doc()
		with patch.object(comments.frappe, "get_doc", return_value=d), \
			patch.object(comments.meta_client, "graph_post", return_value={"success": True}) as gp:
			comments.hide("c1", True)
		self.assertEqual(gp.call_args[0][1], {"hide": "true"})
		self.assertEqual(d.db_set.call_args[0][0], {"hidden": 1, "status": "Hidden"})
		d2 = self.doc(status="Hidden")
		with patch.object(comments.frappe, "get_doc", return_value=d2), \
			patch.object(comments.meta_client, "graph_post", return_value={}) as gp:
			comments.hide("c1", False)
		self.assertEqual(gp.call_args[0][1], {"hide": "false"})
		self.assertEqual(d2.db_set.call_args[0][0], {"hidden": 0, "status": "New"})

	def test_hide_facebook_is_hidden(self):
		d = self.doc("Facebook")
		with patch.object(comments.frappe, "get_doc", return_value=d), \
			patch.object(comments, "_settings", return_value=settings()), \
			patch.object(comments, "page_token", return_value="PT"), \
			patch.object(comments.meta_client, "graph_post", return_value={}) as gp:
			comments.hide("c1")
		self.assertEqual(gp.call_args[0][1], {"is_hidden": "true"})

	def test_notify_batches_one_log_per_user(self):
		with patch.object(comments.frappe, "get_all", side_effect=[["a@x", "b@x", "Administrator"], ["a@x", "b@x"]]), \
			patch.object(comments.frappe, "get_doc") as gd:
			comments.notify_moderators(5, "c1")
		self.assertEqual(gd.call_count, 2)
		self.assertIn("5 new", gd.call_args[0][0]["subject"])
		with patch.object(comments.frappe, "get_all") as ga:
			comments.notify_moderators(0, None)
		ga.assert_not_called()


if __name__ == "__main__":
	unittest.main()
