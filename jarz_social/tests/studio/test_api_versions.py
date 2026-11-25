"""versions.* endpoints (API_CONTRACT 3.6): get, add, rate, comment, comments."""

from __future__ import annotations

import unittest
from unittest import mock
from datetime import datetime

from jarz_social.services.studio import lifecycle
from jarz_social.api.studio import versions
from jarz_social.tests.studio._content_world import ROLES, USERS, World
from jarz_social.tests.studio.contract import assert_error_envelope, assert_matches_shape

M = lambda n: f"MED-{n:09d}"  # noqa: E731


class VersionTestCase(unittest.TestCase):
	def setUp(self):
		self.w = World(self)
		self.site = self.w.site
		s = self.site
		# a story version with two frames, the second already commented on
		s.add("Studio Version", name="PC-00003-v1", piece="PC-00003", version_no=1, kind="story", is_current=1,
			rating_open=1, hidden=0, locked=0, owner=USERS["reem"], creation=datetime(2026, 11, 22), modified=datetime(2026, 11, 22))  # fmt: skip
		s.add("Studio Version Frame", name="FR-1", parent="PC-00003-v1", parenttype="Studio Version", asset="AST-2", idx=1, status="posted", set_by="reem", set_at=datetime(2026, 11, 22, 10))  # fmt: skip
		s.add(
			"Studio Version Frame",
			name="FR-2",
			parent="PC-00003-v1",
			parenttype="Studio Version",
			asset="AST-1",
			idx=2,
		)
		s.add("Comment", name="COM-F", comment_type="Comment", reference_doctype="Studio Version", reference_name="PC-00003-v1",
			content="Frame two is dark", comment_email=USERS["ali"], studio_frame="FR-2", creation=datetime(2026, 11, 23))  # fmt: skip

	def login(self, who):
		self.site.login(USERS[who], ROLES[who])

	def call(self, fn, **kw):
		return self.w.call(fn, **kw)

	def refused(self, code, fn, **kw):
		self.assertIsNone(self.call(fn, **kw))
		assert_error_envelope(self.site.error, code)


class TestGet(VersionTestCase):
	def test_get_matches_the_contract(self):
		out = self.call(versions.get, version_id="PC-00163-v2")
		assert_matches_shape(out, "versions.get")
		self.assertEqual(
			out["piece"],
			{"id": "PC-00163", "title": "#3 Thank you, me", "format": "static", "stage": "In review"},
		)
		self.assertEqual([f["media"]["id"] for f in out["files"]], [M(170), M(177)])
		self.assertEqual([f["lang"] for f in out["files"]], ["ar", "en"])
		self.assertTrue(out["awaiting_review"])
		self.assertEqual(out["rating"]["n"], 2)
		self.assertEqual(out["rating"]["waiting"], [{"key": "kareem", "full_name": "Kareem"}])
		self.assertEqual(out["my_rating"]["score"], 5)  # Ali is the caller
		self.assertEqual(out["comments_count"], 2)
		self.assertEqual(out["verdict"]["fixes"], ["12-15 s: cut the closing line"])
		self.assertEqual(out["post"]["id"], "SP-2026-00218")
		self.assertTrue(out["caption"].endswith("#JarzEgypt"))
		self.assertEqual(out["created_by"]["key"], "kareem")

	def test_a_sent_back_version_shows_the_review(self):
		out = self.call(versions.get, version_id="PC-00163-v1")
		assert_matches_shape(out, "versions.get")
		self.assertEqual(
			(out["review_outcome"], out["review_reason"], out["is_current"]),
			("Fix", "Move the headline", False),
		)
		self.assertEqual(out["reviewed_by"]["key"], "abdelrahman")
		self.assertFalse(out["awaiting_review"])
		self.assertEqual(out["tags"], ["Old version", "x"])

	def test_a_story_version_carries_frames_with_comment_counts(self):
		out = self.call(versions.get, version_id="PC-00003-v1")
		assert_matches_shape(out, "versions.get")
		self.assertEqual(out["files"], [])
		self.assertEqual(
			[(f["position"], f["asset"]["id"], f["comments_count"]) for f in out["frames"]],
			[(1, "AST-2", 0), (2, "AST-1", 1)],
		)
		self.assertEqual(out["frames"][0]["status"], "posted")
		self.assertEqual(out["frames"][0]["set_by"]["key"], "reem")

	def test_not_found_and_roles(self):
		self.refused("NOT_FOUND", versions.get, version_id="PC-99999-v1")
		self.site.login("mod@jarz.test", ["Studio Moderator"])
		self.refused("NOT_PERMITTED", versions.get, version_id="PC-00163-v2")
		self.site.login("bot@jarz.test", ["Studio Service"])
		out = self.call(versions.get, version_id="PC-00163-v2")
		self.assertIsNone(out["my_rating"])
		self.assertEqual(out["actions"], [])

	def test_actions_by_role(self):
		def acts(who, vid="PC-00163-v2"):
			self.login(who)
			return self.call(versions.get, version_id=vid)["actions"]

		self.assertEqual(acts("abdelrahman"), ["approve", "fix", "rate", "comment", "edit_meta"])
		self.assertEqual(acts("ali"), ["rate", "comment", "edit_meta"])
		self.assertEqual(acts("kareem"), ["rate", "comment"])
		self.assertEqual(
			acts("abdelrahman", "PC-00163-v1"), ["comment", "edit_meta"]
		)  # not current: nothing to decide or rate
		self.assertEqual(
			acts("abdelrahman", "PC-00188-v1"), ["approve", "fix", "rate", "comment", "edit_meta"]
		)

	def test_the_founder_may_change_or_clear_an_outcome_until_it_is_published(self):
		self.site.row("Studio Version", "PC-00188-v1")["review_outcome"] = "Approved"
		self.site.row("Studio Piece", "PC-00188")["stage"] = "Approved"
		self.login("abdelrahman")
		out = self.call(versions.get, version_id="PC-00188-v1")
		self.assertEqual(out["actions"], ["fix", "clear_review", "rate", "comment", "edit_meta"])
		self.site.add("Social Post", name="SP-PUB", studio_piece="PC-00188", studio_version="PC-00188-v1", studio_channel="Feed reel",
			status="Published", slot_time=datetime(2026, 11, 20), modified=datetime(2026, 11, 20))  # fmt: skip
		out = self.call(versions.get, version_id="PC-00188-v1")
		self.assertEqual(out["actions"], ["rate", "comment", "edit_meta"])
		# a version waiting after Fix sits at To edit: the Founder can still turn it into Approved
		self.site.row("Studio Version", "PC-00188-v1")["review_outcome"] = "Fix"
		self.site.rows("Social Post").remove(self.site.row("Social Post", "SP-PUB"))
		self.site.row("Studio Piece", "PC-00188")["stage"] = "To edit"
		out = self.call(versions.get, version_id="PC-00188-v1")
		self.assertEqual(out["actions"][:2], ["approve", "clear_review"])


class TestAdd(VersionTestCase):
	def add(self, **kw):
		args = {"piece_id": "PC-00004", "kind": "static", "media_ids": f'["{M(100)}"]', "request_id": "a1"}
		args.update(kw)
		return self.call(versions.add, **args)

	def test_a_lead_adds_a_static_cut(self):
		out = self.add(title="Cut one", rate_prompt="Is the headline clear?", tags='["batch a"]')
		assert_matches_shape(out, "versions.add")
		self.assertEqual(
			(out["id"], out["version_no"], out["kind"], out["title"]), ("PC-00004-v1", 1, "static", "Cut one")
		)
		self.assertEqual([f["media"]["id"] for f in out["files"]], [M(100)])
		self.assertEqual((out["review_outcome"], out["awaiting_review"], out["locked"]), (None, False, False))
		self.assertEqual((out["rate_prompt"], out["tags"]), ("Is the headline clear?", ["batch a"]))
		self.assertEqual(out["created_by"]["key"], "ali")

	def test_a_second_cut_is_number_two_and_langs_are_kept(self):
		self.add()
		out = self.add(request_id="a2", media_ids=f'["{M(177)}"]', langs='["en"]')
		self.assertEqual(out["version_no"], 2)
		self.assertEqual([f["lang"] for f in out["files"]], ["en"])
		self.assertFalse(self.site.row("Studio Version", "PC-00004-v1")["is_current"])

	def test_the_lifecycle_hook_is_called(self):
		seen = []
		with mock.patch.object(lifecycle, "on_version_added", lambda doc: seen.append(doc.name)):
			self.add()
		self.assertEqual(seen, ["PC-00004-v1"])

	def test_a_creator_adds_to_her_own_piece_only(self):
		self.login("kareem")
		out = self.add(piece_id="PC-00188", kind="video", media_ids=f'["{M(184)}"]')
		self.assertEqual(out["id"], "PC-00188-v2")
		self.assertEqual(out["actions"], ["rate", "comment"])
		self.refused(
			"NOT_PERMITTED",
			versions.add,
			piece_id="PC-00004",
			kind="static",
			media_ids=f'["{M(100)}"]',
			request_id="a9",
		)

	def test_the_story_lead_adds_frames_to_a_story_piece_only(self):
		self.login("reem")
		out = self.call(
			versions.add, piece_id="PC-00003", kind="story", frames='["AST-2", "AST-1"]', request_id="s1"
		)
		assert_matches_shape(out, "versions.add")
		self.assertEqual([f["asset"]["id"] for f in out["frames"]], ["AST-2", "AST-1"])
		self.refused(
			"NOT_PERMITTED",
			versions.add,
			piece_id="PC-00004",
			kind="static",
			media_ids=f'["{M(100)}"]',
			request_id="s2",
		)

	def test_customer_content_without_consent_is_refused_on_frames(self):
		self.login("reem")
		self.refused(
			"VALIDATION", versions.add, piece_id="PC-00003", kind="story", frames='["AST-3"]', request_id="c1"
		)
		self.assertEqual(self.site.error["error"]["field"], "frames")

	def test_customer_content_in_the_files_needs_consent_too(self):
		self.site.row("Studio Asset", "AST-3")["media"] = M(121)
		self.refused(
			"VALIDATION",
			versions.add,
			piece_id="PC-00004",
			kind="static",
			media_ids=f'["{M(121)}"]',
			request_id="c2",
		)
		self.assertEqual(self.site.error["error"]["field"], "media_ids")

	def test_validation_names_the_field(self):
		for kw, field in (
			({"kind": "gif"}, "kind"),
			({"kind": "video"}, "kind"),  # PC-00004 is a static
			({"media_ids": "[]"}, "media_ids"),
			({"media_ids": '["MED-404"]'}, "media_ids"),
			({"media_ids": f'["{M(184)}"]'}, "media_ids"),  # a video file in a static
			({"langs": '["en", "ar"]'}, "langs"),
			({"langs": '["fr"]'}, "langs"),
			({"piece_id": "PC-00001", "kind": "video"}, "piece_id"),  # an idea takes no cut yet
		):
			self.refused(
				"VALIDATION",
				versions.add,
				**{
					"piece_id": "PC-00004",
					"kind": "static",
					"media_ids": f'["{M(100)}"]',
					"request_id": field,
					**kw,
				},
			)
			self.assertEqual(self.site.error["error"]["field"], field, kw)
		self.refused(
			"VALIDATION", versions.add, piece_id="PC-00003", kind="story", frames="[]", request_id="f"
		)
		self.assertEqual(self.site.error["error"]["field"], "frames")
		self.refused(
			"VALIDATION",
			versions.add,
			piece_id="PC-00003",
			kind="story",
			frames='["AST-404"]',
			request_id="g",
		)
		self.refused(
			"NOT_FOUND",
			versions.add,
			piece_id="PC-99999",
			kind="static",
			media_ids=f'["{M(100)}"]',
			request_id="h",
		)

	def test_replay_adds_nothing_twice(self):
		first = self.add()
		again = self.add()
		self.assertEqual(first["id"], again["id"])
		self.assertEqual(len([v for v in self.site.rows("Studio Version") if v["piece"] == "PC-00004"]), 1)

	def test_shadow_and_uploader_are_refused(self):
		self.site.login("robot@jarz.test", ["Studio Uploader"])
		self.refused(
			"NOT_PERMITTED",
			versions.add,
			piece_id="PC-00004",
			kind="static",
			media_ids=f'["{M(100)}"]',
			request_id="u",
		)
		self.login("ali")
		self.site.mode = "Shadow"
		self.refused(
			"SHADOW_MODE",
			versions.add,
			piece_id="PC-00004",
			kind="static",
			media_ids=f'["{M(100)}"]',
			request_id="v",
		)


class TestRate(VersionTestCase):
	def rate(self, who, score, vid="PC-00188-v1", rid=None, **kw):
		self.login(who)
		return self.call(versions.rate, version_id=vid, score=score, request_id=rid or f"{who}-{score}", **kw)

	def test_rating_returns_the_version_with_my_rating(self):
		out = self.rate("kareem", 4, comment="Nice")
		assert_matches_shape(out, "versions.rate")
		self.assertEqual((out["my_rating"]["score"], out["my_rating"]["comment"]), (4, "Nice"))
		self.assertEqual((out["rating"]["n"], out["rating"]["avg"]), (1, 4.0))
		self.assertEqual(out["rating"]["with_comment"], 1)

	def test_rating_again_updates_the_same_row(self):
		self.rate("kareem", 4)
		out = self.rate("kareem", 2)
		self.assertEqual((out["rating"]["n"], out["my_rating"]["score"]), (1, 2))
		self.assertEqual(len(self.site.rows("Studio Rating")), 3)  # two on v2 of PC-00163 and this one

	def test_everyone_with_a_login_rates_and_the_owner_hears_about_it(self):
		for who, score in (("abdelrahman", 5), ("ali", 4), ("reem", 3)):
			self.rate(who, score)
		out = self.call(versions.get, version_id="PC-00188-v1")
		self.assertEqual(out["rating"]["distribution"], [0, 0, 1, 1, 1])
		self.assertEqual(out["rating"]["waiting"], [{"key": "kareem", "full_name": "Kareem"}])
		events = [(n["for_user"], n["studio_event"]) for n in self.site.rows("Notification Log")]
		self.assertEqual(set(events), {(USERS["kareem"], "studio_rated")})

	def test_validation(self):
		for score, field in ((0, "score"), (6, "score")):
			self.assertIsNone(self.rate("ali", score, rid=f"v{score}"))
			assert_error_envelope(self.site.error, "VALIDATION")
			self.assertEqual(self.site.error["error"]["field"], field)
		self.refused("NOT_FOUND", versions.rate, version_id="PC-99999-v1", score=3, request_id="n")
		self.site.row("Studio Version", "PC-00188-v1")["rating_open"] = 0
		self.assertIsNone(self.rate("ali", 3, rid="closed"))
		assert_error_envelope(self.site.error, "VALIDATION")
		self.site.row("Studio Version", "PC-00188-v1")["rating_open"] = 1
		self.site.row("Studio Piece", "PC-00188")["stage"] = "Script"
		self.assertIsNone(self.rate("ali", 3, rid="early"))
		assert_error_envelope(self.site.error, "VALIDATION")

	def test_a_login_without_a_person_cannot_rate_and_the_bot_cannot_call(self):
		self.site.login("x@jarz.test", ["Studio Creator"])
		self.refused("VALIDATION", versions.rate, version_id="PC-00188-v1", score=3, request_id="p")
		self.site.login("bot@jarz.test", ["Studio Service"])
		self.refused("NOT_PERMITTED", versions.rate, version_id="PC-00188-v1", score=3, request_id="b")

	def test_replay_and_shadow(self):
		first = self.rate("ali", 4, rid="same")
		again = self.rate("ali", 4, rid="same")
		self.assertEqual(first, again)
		self.site.mode = "Shadow"
		self.refused("SHADOW_MODE", versions.rate, version_id="PC-00188-v1", score=3, request_id="sh")

	def test_there_is_no_way_to_delete_a_rating(self):
		self.assertFalse(hasattr(versions, "delete_rating") or hasattr(versions, "unrate"))


class TestComment(VersionTestCase):
	def comment(self, who="ali", **kw):
		self.login(who)
		args = {"version_id": "PC-00163-v2", "body": "Looks right", "request_id": f"{who}-c"}
		args.update(kw)
		return self.call(versions.comment, **args)

	def test_a_comment_returns_it_with_the_count(self):
		out = self.comment(body="Move the headline up")
		assert_matches_shape(out, "versions.comment")
		self.assertEqual(out["comment"]["body"], "Move the headline up")
		self.assertEqual(
			(out["comment"]["target_type"], out["comment"]["target_id"], out["comment"]["frame"]),
			("version", "PC-00163-v2", None),
		)
		self.assertEqual((out["comment"]["person"]["key"], out["comments_count"]), ("ali", 3))

	def test_it_locks_the_version_and_tells_the_owner(self):
		self.comment(version_id="PC-00188-v1", who="abdelrahman")
		self.assertEqual(self.site.row("Studio Version", "PC-00188-v1")["locked"], 1)
		self.assertEqual(
			[n["studio_event"] for n in self.site.rows("Notification Log")], ["studio_commented"]
		)

	def test_html_is_kept_as_text(self):
		out = self.comment(body="a <b>bold</b> & more")
		self.assertEqual(out["comment"]["body"], "a <b>bold</b> & more")

	def test_a_frame_comment_carries_the_frame(self):
		out = self.comment(version_id="PC-00003-v1", frame=2, body="Brighter please")
		assert_matches_shape(out, "versions.comment")
		self.assertEqual(out["comment"]["frame"], 2)
		self.assertEqual(self.site.rows("Comment")[-1]["studio_frame"], "FR-2")

	def test_validation(self):
		for kw in (
			{"body": "  "},
			{"body": "x" * 2001},
			{"frame": 1},
			{"version_id": "PC-00003-v1", "frame": 9},
		):
			self.assertIsNone(self.comment(**kw))
			assert_error_envelope(self.site.error, "VALIDATION")
		self.assertEqual(self.site.error["error"]["field"], "frame")
		self.refused("NOT_FOUND", versions.comment, version_id="PC-99999-v1", body="x", request_id="n")

	def test_the_bot_cannot_comment_and_replay_adds_one(self):
		self.site.login("bot@jarz.test", ["Studio Service"])
		self.refused("NOT_PERMITTED", versions.comment, version_id="PC-00163-v2", body="x", request_id="b")
		a = self.comment(request_id="same")
		b = self.comment(request_id="same")
		self.assertEqual(a, b)
		self.assertEqual(
			len([c for c in self.site.rows("Comment") if c["reference_name"] == "PC-00163-v2"]), 3
		)
		self.site.mode = "Shadow"
		self.refused("SHADOW_MODE", versions.comment, version_id="PC-00163-v2", body="x", request_id="sh")


class TestComments(VersionTestCase):
	def test_oldest_first_with_paging(self):
		out = self.call(versions.comments, version_id="PC-00163-v2")
		assert_matches_shape(out, "versions.comments")
		self.assertEqual([c["body"] for c in out["items"]], ["Looks right", "Cut the closing line"])
		self.assertEqual(out["items"][0]["person"]["key"], "ali")
		first = self.call(versions.comments, version_id="PC-00163-v2", limit=1)
		self.assertEqual(len(first["items"]), 1)
		self.assertIsNotNone(first["next"])
		second = self.call(versions.comments, version_id="PC-00163-v2", limit=1, after=first["next"])
		self.assertEqual([c["body"] for c in second["items"]], ["Cut the closing line"])
		self.assertIsNone(second["next"])

	def test_a_frame_filter_and_story_comment_frames(self):
		out = self.call(versions.comments, version_id="PC-00003-v1", frame=2)
		assert_matches_shape(out, "versions.comments")
		self.assertEqual([(c["body"], c["frame"]) for c in out["items"]], [("Frame two is dark", 2)])
		self.assertEqual(self.call(versions.comments, version_id="PC-00003-v1", frame=1)["items"], [])

	def test_not_found_and_story_lead_reads(self):
		self.refused("NOT_FOUND", versions.comments, version_id="PC-99999-v1")
		self.login("reem")
		self.assertIsNotNone(self.call(versions.comments, version_id="PC-00163-v2"))
		self.site.login("bot@jarz.test", ["Studio Service"])
		self.refused("NOT_PERMITTED", versions.comments, version_id="PC-00163-v2")


if __name__ == "__main__":
	unittest.main()
