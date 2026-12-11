"""The "current version" rule for pieces, the tick that selects only system posts, the hand check by slot window,
the Missed post that is not a live plan, and the posted-pieces answer. Invented data only."""

import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest import mock

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services import publisher as pub
from jarz_social.services.studio import gate, stage_rules, versions as v
from jarz_social.services.studio.compat.translate import post as post_t
from jarz_social.services.studio.compat.translate._c import Ctx
from jarz_social.services.studio.publish import hand, schedule

NOW = datetime(2026, 12, 1, 12, 0, 0)


class TestCurrentOfAPiece(unittest.TestCase):
	def test_a_hidden_last_version_is_still_the_current_one(self):
		rows = [{"name": "a-v1", "version_no": 1, "piece": "a"}, {"name": "a-v2", "version_no": 2, "hidden": 1, "piece": "a"}]
		self.assertEqual(v.compute_is_current(rows), "a-v2")
		self.assertEqual(v.compute_is_current(rows, piece_owned=True), "a-v2")

	def test_the_old_version_tag_does_not_matter_for_a_piece(self):
		rows = [{"name": "a-v1", "version_no": 1}, {"name": "a-v2", "version_no": 2, "tags": "Old version\nVoted"}]
		self.assertEqual(v.compute_is_current(rows, piece_owned=True), "a-v2")

	def test_withdrawn_and_retired_are_skipped_on_any_tag_line(self):
		rows = [
			{"name": "a-v1", "version_no": 1},
			{"name": "a-v2", "version_no": 2, "tags": "Batch A\nWithdrawn: wrong price"},
			{"name": "a-v3", "version_no": 3, "tags": "retired by team", "hidden": 1},
		]
		self.assertEqual(v.compute_is_current(rows, piece_owned=True), "a-v1")

	def test_a_piece_whose_every_version_is_withdrawn_has_none(self):
		self.assertIsNone(v.compute_is_current([{"name": "a-v1", "version_no": 1, "tags": "Withdrawn"}], piece_owned=True))

	def test_a_tie_takes_the_newest(self):
		rows = [{"name": "x", "version_no": 2, "creation": "2026-01-01", "hidden": 1}, {"name": "y", "version_no": 2, "creation": "2026-02-01", "hidden": 1}]
		self.assertEqual(v.compute_is_current(rows, piece_owned=True), "y")

	def test_a_group_with_no_piece_keeps_the_old_rule(self):
		rows = [
			{"name": "g1", "version_no": 1},
			{"name": "g2", "version_no": 2, "hidden": 1},
			{"name": "g3", "version_no": 3, "tags": "Old version"},
			{"name": "g4", "version_no": 4, "tags": "Withdrawn"},
		]
		self.assertEqual(v.compute_is_current(rows), "g1")
		self.assertEqual(v.compute_is_current(rows, piece_owned=False), "g1")

	def test_the_importer_and_the_site_use_the_same_function(self):
		import inspect

		from jarz_social.migrate.transform import versions as tv

		self.assertIn("compute_is_current", inspect.getsource(tv.current_version))


def due(name, channel="Feed reel", mode="By system", slot=NOW - timedelta(minutes=5), **kw):
	return {"name": name, "studio_channel": channel, "posting_mode": mode, "slot_time": slot, "next_attempt_at": None,
	        "approval_hash": "hash" + name, "posted_by": None, "posted_how": None, "status": "Scheduled", **kw}  # fmt: skip


def run_filters(table, filters, or_filters, limit):
	"""Just enough of ``frappe.get_all`` filtering for the tick's query (NULL counts as blank, like Frappe's ifnull)."""

	def ok(row, field, cond):
		op, val = cond if isinstance(cond, tuple) else ("=", cond)
		cur = row.get(field)
		cur = "" if cur is None else cur
		return {"=": lambda: cur == val, "!=": lambda: cur != val, "<=": lambda: cur <= val, "in": lambda: cur in val, "not in": lambda: cur not in val}[op]()

	def or_ok(row, o):
		field, op, val = o
		if op == "is" and val == "not set":
			return row.get(field) in (None, "")
		return ok(row, field, (op, val))

	out = [r for r in table if all(ok(r, f, c) for f, c in filters.items())]
	if or_filters:
		out = [r for r in out if any(or_ok(r, o) for o in or_filters)]
	return sorted(out, key=lambda r: r["slot_time"])[:limit]


class TestTickIgnoresHandPosts(unittest.TestCase):
	def setUp(self):
		self.frappe = mock.MagicMock()
		self.frappe.db.get_single_value.return_value = 1
		self.enq = mock.patch.object(pub, "enqueue_publish").start()
		mock.patch.object(pub, "frappe", self.frappe).start()
		mock.patch.object(pub, "now_datetime", return_value=NOW).start()
		mock.patch.object(pub.publish_config, "conf_value", return_value="erp.orderjarz.com").start()
		mock.patch.object(pub.publish_config, "site_name", return_value="erp.orderjarz.com").start()
		mock.patch.object(schedule.config, "grace_hours", return_value=3).start()
		mock.patch.object(schedule, "studio_live", return_value=True).start()
		mock.patch.object(schedule, "first_asset_types", return_value={}).start()
		self.side = mock.patch.object(schedule, "run_side_jobs").start()
		self.addCleanup(mock.patch.stopall)

	def fake_db(self, table):
		def get_all(doctype, filters=None, or_filters=None, fields=None, order_by=None, limit_page_length=None, pluck=None, **kw):
			if filters.get("status") == "Publishing":
				return []
			return [SimpleNamespace(**r) for r in run_filters(table, filters, or_filters, limit_page_length)]

		self.frappe.get_all.side_effect = get_all

	def test_sixty_stale_hand_posts_do_not_starve_a_real_slot(self):
		stale = [due(f"H{i}", channel="Feed static", mode="By hand", slot=NOW - timedelta(days=30, minutes=i)) for i in range(40)]
		stale += [due(f"C{i}", channel="Feed carousel", mode="By system", slot=NOW - timedelta(days=20, minutes=i)) for i in range(20)]
		real = due("REAL", slot=NOW - timedelta(minutes=2))
		self.fake_db(stale + [real])
		pub.run_due()
		self.assertEqual([c.args[0] for c in self.enq.call_args_list], ["REAL"])

	def test_the_query_leaves_out_hand_modes_and_posts_a_person_made(self):
		table = [
			due("OK"),
			due("NOCHANNEL", channel=None, mode=None),  # a pre-Studio post
			due("MODE", mode="By hand"),
			due("HOW", posted_how="hand"),
			due("MATCHED", posted_how="matched"),
			due("PERSON", posted_by="ali"),
			due("SERVER", posted_by="server"),
			due("STATIC", channel="Feed static"),
			due("LATER", slot=NOW + timedelta(hours=1)),
		]
		q = schedule.due_query(NOW)
		got = [r["name"] for r in run_filters(table, q["filters"], q["or_filters"], 50)]
		self.assertEqual(sorted(got), ["NOCHANNEL", "OK", "SERVER"])
		# the query and the pure rule agree on every row that is due
		for r in table:
			if r["slot_time"] <= NOW:
				self.assertEqual(r["name"] in got, schedule.posted_by_system(r), r["name"])


class TestHandCheckBySlotWindow(unittest.TestCase):
	def setUp(self):
		self.frappe = mock.MagicMock()
		mock.patch.object(hand, "frappe", self.frappe).start()
		mock.patch.object(hand.config, "rule_number", side_effect=lambda k: {"hand_match_before_h": 2, "hand_late_remind_h": 2, "hand_remind_until_h": 24}[k]).start()
		mock.patch.object(hand, "fetch_account_media", return_value=[]).start()
		self.tell = mock.patch.object(hand, "tell").start()
		mock.patch("jarz_social.services.studio.publish.schedule.first_asset_types", return_value={}).start()
		self.addCleanup(mock.patch.stopall)

	def test_the_query_is_the_slot_window_from_the_rules_not_modified(self):
		self.frappe.get_all.return_value = []
		hand.hand_check(NOW, account_media=[])
		f = self.frappe.get_all.call_args_list[0].kwargs["filters"]  # the first query is the hand-post window
		self.assertNotIn("modified", f)
		self.assertEqual(f["slot_time"], ["between", [NOW - timedelta(hours=24), NOW + timedelta(hours=2)]])

	def test_an_imported_post_with_an_old_modified_time_is_reminded(self):
		imported = {"name": "SP-OLD", "status": "Scheduled", "studio_channel": "Feed static", "slot_time": NOW - timedelta(hours=1),
		            "caption": "A caption", "assignee": "ali", "posting_mode": "By hand", "posted_by": None, "modified": datetime(2026, 11, 1)}  # fmt: skip
		self.frappe.get_all.return_value = [imported]
		out = hand.hand_check(NOW, account_media=[])
		self.assertEqual(out["reminded"], ["SP-OLD"])
		self.tell.hand_didnt_go.assert_called_once()


class TestMissedIsNotALivePlan(unittest.TestCase):
	def test_a_missed_post_alone_does_not_keep_a_piece_scheduled(self):
		missed = {"name": "P", "status": "Failed", "studio_fail_kind": "Missed", "slot_time": "2026-11-20 12:00:00", "posting_mode": "By system", "studio_version": "V1"}
		self.assertFalse(gate.live_dated_post([missed], "V1"))
		scheduled = {"name": "Q", "status": "Scheduled", "slot_time": "2026-12-20 12:00:00", "posting_mode": "By system", "studio_version": "V1"}
		self.assertTrue(gate.live_dated_post([missed, scheduled], "V1"))

	def test_a_failed_post_for_another_reason_is_still_live(self):
		for kind in ("Error", "Refused", None):
			p = {"name": "P", "status": "Failed", "studio_fail_kind": kind, "slot_time": "2026-11-20 12:00:00", "posting_mode": "By system"}
			self.assertTrue(gate.live_dated_post([p], None), kind)

	def test_the_stage_of_a_scheduled_piece_with_only_a_missed_post_is_approved(self):
		piece = {"name": "cx-1", "stage": "Scheduled", "format": "reel", "use": "Feed + paid"}
		ver = {"name": "V1", "is_current": 1, "review_outcome": "Approved"}
		missed = {"name": "P", "status": "Failed", "studio_fail_kind": "Missed", "slot_time": "2026-11-20 12:00:00", "posting_mode": "By system", "studio_version": "V1"}
		self.assertEqual(stage_rules.derive_stage(piece, {"version": ver, "any_approved": True, "posts": [missed], "shots": []}), "Approved")
		self.assertEqual(stage_rules.derive_stage(piece, {"version": ver, "any_approved": True, "posts": [dict(missed, studio_fail_kind="Error")], "shots": []}), "Scheduled")


class TestPostedPieces(unittest.TestCase):
	def pieces(self, posts, frames=None):
		return post_t.posted_pieces(posts, frames or {}, Ctx())

	def test_one_entry_per_published_post_with_a_version_and_one_per_unskipped_story_frame(self):
		posts = [
			{"legacy_id": "ev-1", "status": "Published", "studio_channel": "Feed reel", "studio_version": "reel-a-v2", "published_at": "2026-11-13 18:49:00", "ig_permalink": "https://www.instagram.com/reel/X/"},
			{"legacy_id": "ev-2", "status": "Published", "studio_channel": "Trial reel", "studio_version": "reel-b-v1", "published_at": "2026-11-14 12:00:00"},
			{"legacy_id": "hist:ev-1:reel-a-v1", "status": "Published", "studio_channel": "Feed reel", "studio_version": "reel-a-v1", "published_at": "2026-11-13 18:49:00"},
			{"legacy_id": "task:5", "status": "Published", "studio_channel": "Story", "studio_version": "task:5", "published_at": "2026-11-10 20:30:00"},
			{"legacy_id": "ev-3", "status": "Published", "studio_channel": "Feed static", "studio_version": None, "published_at": "2026-11-15 10:00:00"},
			{"legacy_id": "ev-4", "status": "Scheduled", "studio_channel": "Feed reel", "studio_version": "reel-c-v1"},
			{"legacy_id": "hist:used:sty-9", "status": "Published", "studio_channel": "Story", "studio_version": "task:9", "published_at": "2026-11-09 20:30:00"},
		]
		frames = {"task:5": [{"asset": "sty-1", "status": "posted"}, {"asset": "sty-2", "status": "skipped"}, {"asset": "sty-3", "status": None}],
		          "task:9": [{"asset": "sty-9", "status": "posted"}]}  # fmt: skip
		out = self.pieces(posts, frames)
		self.assertEqual([(e["piece"], e["where"]) for e in out], [("reel-a-v2", "feed"), ("reel-b-v1", "trial"), ("reel-a-v1", "feed"), ("sty-1", "story"), ("sty-3", "story")])
		self.assertEqual(set(out[0]), {"piece", "where", "at", "link"})
		self.assertEqual(out[0]["link"], "https://www.instagram.com/reel/X/")
		self.assertEqual(out[1]["link"], "")


if __name__ == "__main__":
	unittest.main()
