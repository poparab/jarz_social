"""pieces.* endpoints (API_CONTRACT 3.5) against an in-memory site: read side and the plain writes."""

from __future__ import annotations

import unittest
from datetime import datetime

from jarz_social.api.studio import pieces
from jarz_social.tests.studio._content_world import ROLES, USERS, World
from jarz_social.tests.studio.contract import assert_error_envelope, assert_matches_shape


class PieceTestCase(unittest.TestCase):
	def setUp(self):
		self.w = World(self)
		self.site = self.w.site

	def login(self, who):
		self.site.login(USERS[who], ROLES[who])

	def call(self, fn, **kw):
		return self.w.call(fn, **kw)

	def refused(self, code, fn, **kw):
		self.assertIsNone(self.call(fn, **kw))
		assert_error_envelope(self.site.error, code)


class TestReads(PieceTestCase):
	def test_get_matches_the_contract(self):
		out = self.call(pieces.get, piece_id="PC-00163")
		assert_matches_shape(out, "pieces.get")
		self.assertEqual(out["legacy_id"], "cx-163")
		self.assertEqual(out["current_version"]["id"], "PC-00163-v2")
		self.assertTrue(out["current_version"]["awaiting_review"])
		self.assertEqual([v["id"] for v in out["versions"]], ["PC-00163-v2", "PC-00163-v1"])
		self.assertEqual(out["flavours"], [{"id": "red-velvet-cheesecake", "name": "Red Velvet Cheesecake"}])
		self.assertEqual(out["script"]["holds"], ["Check the layer count"])
		self.assertEqual(out["script"]["lines"], [{"lang": "ar", "t": "0-3", "line": "شكراً"}])
		self.assertEqual(
			out["verdict"], {"label": "RUN", "phase": "final", "stale": False, "sell": 4.2, "pct": 81.0}
		)
		self.assertEqual(out["next_post"]["id"], "SP-2026-00218")
		self.assertEqual(out["picture"]["id"], "MED-000000170")
		self.assertEqual(out["verdicts"][0]["fixes"], ["12-15 s: cut the closing line"])
		self.assertEqual([m["to"] for m in out["next_moves"]], ["Idea", "Script", "To shoot"])  # the lifecycle's
		self.assertEqual(out["gate"]["version_id"], "PC-00163-v2")

	def test_get_unknown_is_not_found_and_archived_too(self):
		self.refused("NOT_FOUND", pieces.get, piece_id="PC-99999")
		self.site.row("Studio Piece", "PC-00001")["archived"] = 1
		self.refused("NOT_FOUND", pieces.get, piece_id="PC-00001")

	def test_the_bot_reads_but_a_moderator_does_not(self):
		self.site.login("bot@jarz.test", ["Studio Service"])
		self.assertIsNotNone(self.call(pieces.get, piece_id="PC-00163"))
		self.site.login("mod@jarz.test", ["Studio Moderator"])
		self.refused("NOT_PERMITTED", pieces.get, piece_id="PC-00163")

	def test_list_filters_and_pages(self):
		out = self.call(pieces.list, limit=2)
		assert_matches_shape(out, "pieces.list")
		self.assertEqual(len(out["items"]), 2)
		self.assertIsNotNone(out["next"])
		more = self.call(pieces.list, limit=10, after=out["next"])
		self.assertEqual(len(more["items"]) + 2, 6)
		in_review = self.call(pieces.list, stage="In review")
		self.assertEqual({p["id"] for p in in_review["items"]}, {"PC-00163", "PC-00188"})
		parked = self.call(pieces.list, parked=True)
		self.assertEqual([p["id"] for p in parked["items"]], ["PC-00002"])
		self.assertEqual(parked["items"][0]["parked"], "Waits for the label")
		team = self.call(pieces.list, assignee="claude")
		self.assertEqual([p["id"] for p in team["items"]], ["PC-00001"])
		due = self.call(pieces.list, due_before="2026-11-27")
		self.assertEqual([p["id"] for p in due["items"]], ["PC-00003"])
		self.refused("VALIDATION", pieces.list, stage="Nonsense")
		self.assertEqual(self.site.error["error"]["field"], "stage")
		self.refused("VALIDATION", pieces.list, limit=500)

	def test_list_finds_a_piece_by_legacy_id_and_by_title(self):
		by_legacy = self.call(pieces.list, q="cx-188")
		self.assertEqual([p["id"] for p in by_legacy["items"]], ["PC-00188"])
		by_title = self.call(pieces.list, q="thank you")
		self.assertEqual([p["id"] for p in by_title["items"]], ["PC-00163"])
		by_arabic = self.call(pieces.list, q="شكراً")
		self.assertEqual([p["id"] for p in by_arabic["items"]], ["PC-00163"])

	def test_board_counts_columns_and_parked(self):
		out = self.call(pieces.board)
		assert_matches_shape(out, "pieces.board")
		by_stage = {c["stage"]: c for c in out["columns"]}
		self.assertEqual([c["stage"] for c in out["columns"]][:3], ["Idea", "Script", "To shoot"])
		self.assertEqual(by_stage["In review"]["count"], 2)
		self.assertEqual(by_stage["Script"]["count"], 0)  # the parked one is hidden by default
		self.assertEqual(out["parked_count"], 1)
		self.assertEqual(out["total"], 5)
		with_parked = self.call(pieces.board, include_parked=True)
		self.assertEqual({c["stage"]: c["count"] for c in with_parked["columns"]}["Script"], 1)
		small = self.call(pieces.board, limit_per_stage=1)
		col = {c["stage"]: c for c in small["columns"]}["In review"]
		self.assertEqual((col["count"], len(col["items"])), (2, 1))
		self.assertIsNotNone(col["next"])
		page2 = self.call(pieces.list, stage="In review", limit=1, after=col["next"])
		self.assertEqual(len(page2["items"]), 1)
		self.assertNotEqual(page2["items"][0]["id"], col["items"][0]["id"])
		self.refused("VALIDATION", pieces.board, limit_per_stage=99)

	def test_board_filters(self):
		out = self.call(pieces.board, flavour_id="red-velvet-cheesecake")
		self.assertEqual(out["total"], 1)
		out = self.call(pieces.board, format="story")
		self.assertEqual(out["total"], 1)
		out = self.call(pieces.board, q="mango")
		self.assertEqual(out["total"], 1)

	def test_this_week_groups_by_person_team_and_nobody(self):
		self.site.add("Studio Task", name="TASK-1", kind="todo", text="Send Karim the jar counts", assignee="ali",
			due=datetime(2026, 11, 25).date(), done=0, skipped=0, archived=0, sort_order=1, modified=datetime(2026, 11, 24))  # fmt: skip
		self.site.add("Studio Shoot", name="SHOOT-1", title="Home set", shoot_date=datetime(2026, 11, 26).date(),
			assignee="kareem", archived=0)  # fmt: skip
		self.site.add(
			"Studio Shot", name="SHOT-1", shoot="SHOOT-1", what="Spoon", done=0, archived=0, sort_order=1
		)
		self.site.add("Studio Piece", name="PC-00005", title="Unowned", format="reel", stage="Script", archived=0,
			due_date=datetime(2026, 11, 27).date(), modified=datetime(2026, 11, 22))  # fmt: skip
		out = self.call(pieces.this_week, week_start="2026-11-25")
		assert_matches_shape(out, "pieces.this_week")
		self.assertEqual((out["week_start"], out["week_end"]), ("2026-11-21", "2026-11-27"))
		keys = [((g["person"] or {}).get("key"), g["team"]) for g in out["groups"]]
		self.assertEqual(keys, [("ali", None), ("kareem", None), ("reem", None), (None, None)])
		ali = out["groups"][0]
		self.assertEqual([p["id"] for p in ali["pieces"]], ["PC-00004"])
		self.assertEqual(ali["tasks"][0]["id"], "TASK-1")
		self.assertEqual(out["groups"][1]["shots"][0]["what"], "Spoon")
		self.assertEqual(out["groups"][3]["pieces"][0]["id"], "PC-00005")

	def test_this_week_defaults_to_the_current_week_and_a_creator_sees_only_hers(self):
		out = self.call(pieces.this_week)
		self.assertEqual(out["week_start"], "2026-11-21")
		self.login("kareem")
		self.site.add("Studio Shoot", name="SHOOT-1", title="Home set", shoot_date=datetime(2026, 11, 26).date(),
			assignee="kareem", archived=0)  # fmt: skip
		self.site.add(
			"Studio Shot", name="SHOT-1", shoot="SHOOT-1", what="Spoon", done=0, archived=0, sort_order=1
		)
		out = self.call(pieces.this_week)
		self.assertEqual([(g["person"] or {}).get("key") for g in out["groups"]], ["kareem"])


class TestActions(PieceTestCase):
	def test_actions_by_role(self):
		def acts(who, pid="PC-00163"):
			self.login(who)
			return self.call(pieces.get, piece_id=pid)["actions"]

		self.assertEqual(acts("ali"), ["edit", "assign", "move", "park", "add_version", "reject"])
		self.assertEqual(acts("abdelrahman"), ["edit", "assign", "move", "park", "add_version", "reject"])
		self.assertEqual(acts("kareem"), ["edit", "add_version"])  # her own piece; To edit to In review is a reviewer's move
		self.assertEqual(acts("kareem", "PC-00004"), [])  # not hers
		self.assertEqual(acts("reem", "PC-00003"), ["add_version"])  # a story piece for the Story Lead
		self.assertEqual(acts("reem", "PC-00163"), [])
		self.assertEqual(acts("ali", "PC-00002"), ["edit", "assign", "unpark", "reject"])  # parked, Script: no moves
		self.assertEqual(
			acts("ali", "PC-00001"), ["edit", "assign", "move", "park", "reject"]
		)  # an Idea takes no version yet


class TestCreate(PieceTestCase):
	def create(self, **kw):
		args = {"title": "Spoon through Mango", "format": "reel", "use": "Feed only", "request_id": "r-1"}
		args.update(kw)
		return self.call(pieces.create, **args)

	def test_a_lead_creates_a_piece_at_idea(self):
		out = self.create(
			title_ar="ملعقة مانجا", use="Feed only", persona="Household", situation="Jars for the house",
			layer="Hub", level=3, flavour_ids='["mango-cheesecake"]', assignee="kareem", due_date="2026-11-30",
			route="Real shoot", lane="Kitchen", note="First idea",
		)  # fmt: skip
		assert_matches_shape(out, "pieces.create")
		self.assertEqual(
			(out["stage"], out["title"], out["assignee"]["key"], out["level"]),
			("Idea", "Spoon through Mango", "kareem", 3),
		)
		self.assertEqual(out["flavours"][0]["id"], "mango-cheesecake")
		self.assertEqual(out["due_date"], "2026-11-30")
		self.assertEqual(out["route"], "Real shoot")

	def test_replay_returns_the_first_result_and_adds_nothing(self):
		first = self.create()
		again = self.create()
		self.assertEqual(first["id"], again["id"])
		self.assertEqual(
			len([r for r in self.site.rows("Studio Piece") if r["title"] == "Spoon through Mango"]), 1
		)
		self.refused("VALIDATION", pieces.create, title="Different", format="reel", request_id="r-1")
		self.assertEqual(self.site.error["error"]["field"], "request_id")

	def test_a_creator_gets_her_own_piece(self):
		self.login("kareem")
		out = self.create(request_id="r-2")
		self.assertEqual(out["assignee"]["key"], "kareem")
		self.assertIn("edit", out["actions"])

	def test_validation_names_the_field(self):
		for kw, field in (
			({"title": " "}, "title"),
			({"format": "gif"}, "format"),
			({"format": "story", "use": "Feed only"}, "use"),
			({"level": 9}, "level"),
			({"persona": "Alien"}, "persona"),
			({"flavour_ids": '["nope"]'}, "flavour_ids"),
			({"assignee": "nobody"}, "assignee"),
			({"due_date": "soon"}, "due_date"),
		):
			self.refused(
				"VALIDATION", pieces.create, **{"title": "T", "format": "reel", "use": "Feed only", "request_id": field, **kw}
			)
			self.assertEqual(self.site.error["error"]["field"], field, kw)

	def test_a_piece_needs_its_use_from_creation(self):
		self.refused("VALIDATION", pieces.create, title="T", format="reel", request_id="nu-1")
		self.assertEqual(self.site.error["error"]["field"], "use")
		self.assertIn("Say where this piece is used", self.site.error["error"]["message"])
		self.refused("VALIDATION", pieces.create, title="T", format="reel", use="", request_id="nu-2")

	def test_story_lead_cannot_create_and_shadow_refuses(self):
		self.login("reem")
		self.refused("NOT_PERMITTED", pieces.create, title="T", format="story", request_id="x")
		self.login("ali")
		self.site.mode = "Shadow"
		self.refused("SHADOW_MODE", pieces.create, title="T", format="reel", request_id="y")


class TestUpdate(PieceTestCase):
	def update(self, fields, pid="PC-00163", **kw):
		return self.call(pieces.update, piece_id=pid, fields=fields, **kw)

	def test_labels_and_script_change(self):
		out = self.update(
			{
				"title": "New title", "persona": "Household", "level": 4, "flavour_ids": ["mango-cheesecake"],
				"script": {"opening": "Spoon first", "holds": ["Confirm the layers"], "lines": [{"lang": "en", "t": "0-3", "line": "Hello"}]},
			}
		)  # fmt: skip
		assert_matches_shape(out, "pieces.update")
		self.assertEqual((out["title"], out["persona"], out["level"]), ("New title", "Household", 4))
		self.assertEqual(out["flavours"][0]["id"], "mango-cheesecake")
		self.assertEqual(out["script"]["opening"], "Spoon first")
		self.assertEqual(out["script"]["holds"], ["Confirm the layers"])
		self.assertEqual(out["script"]["lines"][0]["line"], "Hello")

	def test_an_update_may_change_the_use_but_never_blank_it(self):
		self.assertIsNone(self.update({"use": ""}))
		self.assertEqual(self.site.error["error"]["field"], "use")
		self.assertIsNone(self.update({"use": None}))

	def test_a_script_or_copy_change_marks_the_script_verdict_stale(self):
		self.site.add("Studio Verdict", name="VRD-S", piece="PC-00163", version=None, phase="script", verdict="RUN",
			stale=0, judged_on=datetime(2026, 11, 1).date(), creation=datetime(2026, 11, 1))  # fmt: skip
		self.update({"note": "only a note"})
		self.assertFalse(self.site.row("Studio Verdict", "VRD-S")["stale"])
		self.update({"ad_copy": "New ad copy"})
		self.assertEqual(self.site.row("Studio Verdict", "VRD-S")["stale"], 1)
		self.assertEqual(
			self.site.row("Studio Verdict", "VRD-000489")["stale"], 0
		)  # the final one stays as it was

	def test_unknown_or_empty_fields_are_refused(self):
		self.refused("VALIDATION", pieces.update, piece_id="PC-00163", fields={"stage": "Approved"})
		self.assertEqual(self.site.error["error"]["field"], "fields")
		self.refused("VALIDATION", pieces.update, piece_id="PC-00163", fields={})
		self.refused("VALIDATION", pieces.update, piece_id="PC-00163", fields={"use": "Trial only"})
		self.refused(
			"VALIDATION",
			pieces.update,
			piece_id="PC-00163",
			fields={"script": {"lines": [{"lang": "fr", "line": "x"}]}},
		)
		self.refused("NOT_FOUND", pieces.update, piece_id="PC-99999", fields={"note": "x"})

	def test_stale_returns_the_fresh_piece(self):
		self.refused(
			"STALE",
			pieces.update,
			piece_id="PC-00163",
			fields={"note": "x"},
			base_modified="2026-11-01T00:00:00+02:00",
		)
		self.assertEqual(self.site.error["error"]["current"]["id"], "PC-00163")
		ok = self.update({"note": "x"}, base_modified="2026-11-24T18:00:00+02:00")
		assert_matches_shape(ok, "pieces.update")
		self.assertIsNone(self.site.error)

	def test_creator_edits_only_her_own(self):
		self.login("kareem")
		self.assertIsNotNone(self.update({"note": "mine"}))
		self.refused("NOT_PERMITTED", pieces.update, piece_id="PC-00004", fields={"note": "not mine"})

	def test_story_lead_and_shadow_are_refused(self):
		self.login("reem")
		self.refused("NOT_PERMITTED", pieces.update, piece_id="PC-00003", fields={"note": "x"})


class TestAssignParkUnpark(PieceTestCase):
	def test_assign_a_person_and_a_due_date_notifies(self):
		out = self.call(pieces.assign, piece_id="PC-00004", assignee="kareem", due_date="2026-11-29")
		assert_matches_shape(out, "pieces.assign")
		self.assertEqual(
			(out["assignee"]["key"], out["due_date"], out["assignee_team"]), ("kareem", "2026-11-29", None)
		)
		notes = self.site.rows("Notification Log")
		self.assertEqual(
			[(n["for_user"], n["studio_event"]) for n in notes], [(USERS["kareem"], "studio_assigned")]
		)

	def test_assign_a_team_clears_the_person_and_null_clears_the_date(self):
		out = self.call(pieces.assign, piece_id="PC-00163", assignee_team="claude")
		self.assertEqual((out["assignee"], out["assignee_team"]), (None, "claude"))
		self.site.row("Studio Piece", "PC-00004")["due_date"] = datetime(2026, 11, 27).date()
		out = self.call(pieces.assign, piece_id="PC-00004", due_date=None)
		self.assertIsNone(out["due_date"])

	def test_assign_validation_and_roles(self):
		self.refused("VALIDATION", pieces.assign, piece_id="PC-00004")
		self.refused("VALIDATION", pieces.assign, piece_id="PC-00004", assignee="nobody")
		self.refused("VALIDATION", pieces.assign, piece_id="PC-00004", assignee_team="aliens")
		self.refused("NOT_FOUND", pieces.assign, piece_id="PC-99999", assignee="ali")
		self.refused(
			"STALE",
			pieces.assign,
			piece_id="PC-00004",
			assignee="ali",
			base_modified="2026-01-01T00:00:00+02:00",
		)
		self.login("kareem")
		self.refused("NOT_PERMITTED", pieces.assign, piece_id="PC-00004", assignee="kareem")

	def test_park_and_unpark_and_already_done(self):
		out = self.call(pieces.park, piece_id="PC-00004", reason="Waits for the new label", request_id="p1")
		assert_matches_shape(out, "pieces.park")
		self.assertEqual(out["parked"], "Waits for the new label")
		self.assertEqual((out["parked_by"]["key"]), "ali")
		self.assertIn("unpark", out["actions"])
		self.refused("ALREADY_DONE", pieces.park, piece_id="PC-00004", reason="again", request_id="p2")
		self.assertEqual(self.site.error["error"]["current"]["parked"], "Waits for the new label")
		back = self.call(pieces.unpark, piece_id="PC-00004", request_id="u1")
		assert_matches_shape(back, "pieces.unpark")
		self.assertIsNone(back["parked"])
		self.assertIsNone(back["parked_by"])
		self.refused("ALREADY_DONE", pieces.unpark, piece_id="PC-00004", request_id="u2")

	def test_park_needs_a_reason_and_a_lead(self):
		self.refused("VALIDATION", pieces.park, piece_id="PC-00004", reason="  ", request_id="p3")
		self.assertEqual(self.site.error["error"]["field"], "reason")
		self.login("kareem")
		self.refused("NOT_PERMITTED", pieces.park, piece_id="PC-00004", reason="x", request_id="p4")

	def test_park_replay_is_idempotent(self):
		first = self.call(pieces.park, piece_id="PC-00004", reason="Why", request_id="same")
		again = self.call(pieces.park, piece_id="PC-00004", reason="Why", request_id="same")
		self.assertEqual(first, again)
		self.assertIsNone(self.site.error)


class TestShadow(PieceTestCase):
	def test_every_write_is_refused_in_shadow(self):
		self.site.mode = "Shadow"
		for fn, kw in (
			(pieces.create, {"title": "T", "format": "reel", "request_id": "s1"}),
			(pieces.update, {"piece_id": "PC-00163", "fields": {"note": "x"}}),
			(pieces.assign, {"piece_id": "PC-00163", "assignee": "ali"}),
			(pieces.park, {"piece_id": "PC-00163", "reason": "x", "request_id": "s2"}),
			(pieces.unpark, {"piece_id": "PC-00002", "request_id": "s3"}),
		):
			self.refused("SHADOW_MODE", fn, **kw)
		self.assertIsNotNone(self.call(pieces.get, piece_id="PC-00163"))  # reads still work


if __name__ == "__main__":
	unittest.main()
