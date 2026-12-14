"""The content serializers (piece, version, rating, comment, verdict, post) against the contract shapes and fixtures."""

from __future__ import annotations

import json
import unittest
from datetime import date, datetime

from jarz_social.services.studio.wire import actions as wa
from jarz_social.services.studio.wire import comment as comment_wire
from jarz_social.services.studio.wire import piece as piece_wire
from jarz_social.services.studio.wire import post as post_wire
from jarz_social.services.studio.wire import rating as rating_wire
from jarz_social.services.studio.wire import verdict as verdict_wire
from jarz_social.services.studio.wire import version as version_wire
from jarz_social.services.studio.wire._people import People
from jarz_social.tests.studio.contract import assert_matches_shape, load_fixture

PEOPLE = People(
	[
		{
			"person_key": "ali",
			"full_name": "Ali",
			"user": "ali@x.test",
			"must_rate": 1,
			"enabled": 1,
			"sort_order": 2,
		},
		{
			"person_key": "abdelrahman",
			"full_name": "Abdelrahman",
			"user": "a@x.test",
			"must_rate": 1,
			"enabled": 1,
			"sort_order": 1,
		},
		{
			"person_key": "reem",
			"full_name": "Reem",
			"user": "r@x.test",
			"must_rate": 0,
			"enabled": 1,
			"sort_order": 3,
		},
		{
			"person_key": "gone",
			"full_name": "Gone",
			"user": None,
			"must_rate": 1,
			"enabled": 0,
			"sort_order": 4,
		},
	]
)


class TestPeople(unittest.TestCase):
	def test_lookup_order_and_fallbacks(self):
		self.assertEqual(PEOPLE.key("ali"), {"key": "ali", "full_name": "Ali"})
		self.assertEqual(PEOPLE.key("claude"), {"key": "claude", "full_name": "Claude"})
		self.assertEqual(PEOPLE.key("stranger"), {"key": "stranger", "full_name": "stranger"})
		self.assertIsNone(PEOPLE.key(None))
		self.assertEqual(PEOPLE.user("r@x.test")["key"], "reem")
		self.assertEqual(PEOPLE.user("bot@x.test"), {"key": "bot@x.test", "full_name": "bot@x.test"})
		self.assertIsNone(PEOPLE.user(""))
		self.assertEqual(PEOPLE.must_rate, ["abdelrahman", "ali"])  # sorted, disabled people left out
		self.assertEqual(PEOPLE.key_of_user("ali@x.test"), "ali")
		self.assertIsNone(PEOPLE.key_of_user("bot@x.test"))
		self.assertEqual([PEOPLE.position(k) for k in ("abdelrahman", "ali", "nobody")], [0, 1, 4])


class TestRatingAndComment(unittest.TestCase):
	def test_rating_and_stats(self):
		row = {"score": 4, "comment": " ", "person": "ali", "rated_at": datetime(2026, 11, 24, 10)}
		out = rating_wire.rating(row, PEOPLE)
		assert_matches_shape(out, "Rating")
		self.assertEqual(
			(out["comment"], out["rated_at"], out["person"]["full_name"]),
			(None, "2026-11-24T10:00:00+02:00", "Ali"),
		)
		stats = rating_wire.stats([row], PEOPLE)
		assert_matches_shape(stats, "RatingStats")
		self.assertEqual(stats["waiting"], [{"key": "abdelrahman", "full_name": "Abdelrahman"}])

	def test_ratings_result_is_newest_first(self):
		rows = [
			{"name": "a", "score": 3, "person": "ali", "rated_at": datetime(2026, 11, 20)},
			{"name": "b", "score": 5, "person": "abdelrahman", "rated_at": datetime(2026, 11, 22)},
		]
		out = rating_wire.result(rows, PEOPLE)
		assert_matches_shape(out, "RatingsResult")
		self.assertEqual([r["score"] for r in out["items"]], [5, 3])

	def test_comment_strips_html_maps_target_frame_and_author(self):
		row = {"name": "C1", "reference_doctype": "Studio Version", "reference_name": "PC-1-v1", "content": "<p>Hi<br>there &amp; you</p>",
			"comment_email": "r@x.test", "studio_frame": "FR-9", "creation": datetime(2026, 11, 24, 12)}  # fmt: skip
		out = comment_wire.comment(row, PEOPLE, {"FR-9": 3})
		assert_matches_shape(out, "Comment")
		self.assertEqual(
			(out["body"], out["frame"], out["target_type"], out["person"]["key"]),
			("Hi\nthere & you", 3, "version", "reem"),
		)
		asset = comment_wire.comment(
			{**row, "reference_doctype": "Studio Asset", "studio_frame": None}, PEOPLE
		)
		self.assertEqual((asset["target_type"], asset["frame"]), ("asset", None))
		assert_matches_shape(comment_wire.comment_result(out, 4), "CommentResult")


class TestVerdict(unittest.TestCase):
	ROW = {"name": "VRD-1", "piece": "PC-1", "version": "PC-1-v1", "phase": "final", "verdict": "RUN", "sell": "4.2", "pct": 81,
		"conf": "", "judged_on": date(2026, 11, 24), "why": "", "stops": None, "stale": 0, "judged_by": None, "batch": "b"}  # fmt: skip

	def test_verdict_maps_names_and_blanks(self):
		out = verdict_wire.verdict(self.ROW, ["fix one", "", "fix two"])
		assert_matches_shape(out, "Verdict")
		self.assertEqual(
			(out["id"], out["piece_id"], out["version_id"], out["by"], out["sell"], out["conf"]),
			("VRD-1", "PC-1", "PC-1-v1", "claude", 4.2, None),
		)
		self.assertEqual((out["fixes"], out["why"], out["stale"]), (["fix one", "fix two"], None, False))

	def test_a_legacy_label_becomes_a_verdict(self):
		for old, new in (
			("Run", "RUN"),
			("Drop", "DROP"),
			("Edit", "FIX"),
			("Hold", "BLOCKED"),
			("Redo", "FIX"),
		):
			row = {**self.ROW, "verdict": None, "legacy_label": old}
			self.assertEqual(verdict_wire.verdict(row)["verdict"], new)
			self.assertEqual(verdict_wire.verdict_brief(row)["label"], new)

	def test_brief(self):
		out = verdict_wire.verdict_brief({**self.ROW, "stale": 1, "sell": None})
		assert_matches_shape(out, "VerdictBrief")
		self.assertEqual((out["stale"], out["sell"], out["pct"]), (True, None, 81.0))
		self.assertIsNone(verdict_wire.verdict_brief(None))


class TestPieceWire(unittest.TestCase):
	ROW = {"name": "PC-1", "title": "T", "format": "reel", "stage": "Script", "level": 0, "no_flavour": 1, "modified": datetime(2026, 11, 25, 9),
		"creation": datetime(2026, 11, 1), "due_date": date(2026, 11, 30), "parked": "", "assignee_team": "claude"}  # fmt: skip

	def summary(self, row=None, roles=("Studio Marketing Lead",)):
		return piece_wire.summary(
			row or self.ROW, flavours=[], assignee=None, picture=None, verdict=None, current_version=None,
			next_post=None, blocked=None, roles=roles,
		)  # fmt: skip

	def test_summary_shape_and_blanks(self):
		out = self.summary()
		assert_matches_shape(out, "PieceSummary")
		self.assertEqual(
			(out["level"], out["parked"], out["due_date"], out["assignee_team"], out["no_flavour"]),
			(None, None, "2026-11-30", "claude", True),
		)
		fixture = load_fixture("pieces.list")["items"][0]
		self.assertEqual(set(out), set(fixture))

	def test_full_piece_has_every_fixture_key(self):
		base = {**self.summary(), "paid_result": None}  # pieces.get lists the paid result (1.15)
		out = piece_wire.piece(
			self.ROW, base=base, script_wire=piece_wire.script(self.ROW, []), launch=None, parked_by=None, versions=[],
			posts=[], reads=[], ads=[], shots=[], verdicts=[], gate=None, next_moves=[], history=[], history_total=0,
		)  # fmt: skip
		assert_matches_shape(out, "Piece")
		self.assertEqual(set(out), set(load_fixture("pieces.get")))

	def test_script_holds_and_lines(self):
		row = {"script_holds": json.dumps(["a", " ", "b"]), "script_len": "25 s"}
		lines = [
			{"lang": "en", "t": "3-6", "line": "B", "idx": 2},
			{"lang": "ar", "t": None, "line": "A", "idx": 1},
		]
		out = piece_wire.script(row, lines)
		assert_matches_shape(out, "Script")
		self.assertEqual(
			(out["holds"], out["length"], [ln["line"] for ln in out["lines"]]),
			(["a", "b"], "25 s", ["A", "B"]),
		)
		self.assertEqual(piece_wire.holds_of("one\ntwo"), ["one", "two"])
		self.assertEqual(piece_wire.holds_of('{"not": "a list"}'), ['{"not": "a list"}'])
		self.assertEqual(piece_wire.holds_of(None), [])

	def test_brief_shapes(self):
		assert_matches_shape(
			piece_wire.ad_brief({"name": "AD-1", "ad_name": "reel-e08", "round": "R3", "state": ""}, None),
			"AdBrief",
		)
		shot = piece_wire.shot_brief(
			{"name": "SHOT-1", "shoot": "SHOOT-1", "what": "Spoon", "done": 1},
			{"title": "Set", "shoot_date": date(2026, 11, 26)},
		)
		assert_matches_shape(shot, "ShotBrief")
		self.assertEqual((shot["done"], shot["shoot_date"]), (True, "2026-11-26"))
		assert_matches_shape(
			piece_wire.shot_brief({"name": "S", "shoot": "X", "what": None, "done": 0}, None), "ShotBrief"
		)

	def test_history_items_from_core_version_rows(self):
		rows = [
			{
				"creation": datetime(2026, 11, 20),
				"owner": "a@x.test",
				"data": json.dumps({"changed": [["stage", "Script", "To shoot"], ["modified", "a", "b"]]}),
			},
			{
				"creation": datetime(2026, 11, 22),
				"owner": "r@x.test",
				"data": json.dumps(
					{
						"changed": [
							["assignee", None, "ali"],
							["parked", None, "Why"],
							["note", "x", "y"],
							["due_date", None, "2026-12-01"],
						]
					}
				),
			},
			{"creation": datetime(2026, 11, 21), "owner": "r@x.test", "data": "not json"},
		]
		items = piece_wire.history_items(rows, PEOPLE)
		assert_matches_shape(items, "[HistoryItem]")
		self.assertEqual(
			[i["summary"] for i in items],
			[
				"Assigned to Ali",
				"Parked: Why",
				"Changed the note",
				"Due date set to 2026-12-01",
				"Moved from Script to To shoot",
			],
		)
		self.assertEqual(items[0]["by"]["key"], "reem")


class TestVersionAndPostWire(unittest.TestCase):
	def test_version_fixture_keys(self):
		row = {"name": "PC-1-v1", "piece": "PC-1", "version_no": 1, "kind": "static", "is_current": 1, "creation": datetime(2026, 11, 22),
			"modified": datetime(2026, 11, 22), "owner": "ali@x.test", "tags": None}  # fmt: skip
		out = version_wire.version(
			row, piece={"id": "PC-1", "title": "T", "format": "static", "stage": "In review"}, files=[], frames=[],
			rating=rating_wire.stats([], PEOPLE), my_rating=None, comments_count=0, verdict=None, post=None, caption="",
			people=PEOPLE, awaiting_review=True, roles=["Studio Founder"], action_state={"_piece_stage": "In review", "_can_approve": True, "_can_fix": True},
		)  # fmt: skip
		assert_matches_shape(out, "Version")
		self.assertEqual(set(out), set(load_fixture("versions.get")))
		self.assertEqual(
			(out["caption"], out["created_by"]["key"], out["tags"], out["actions"][:2]),
			(None, "ali", [], ["approve", "fix"]),
		)

	def test_legacy_reviewer_is_a_person_key(self):
		row = {
			"name": "v",
			"piece": "p",
			"version_no": 1,
			"kind": "static",
			"review_outcome": "Approved",
			"legacy_reviewed_by": "reem",
		}
		out = version_wire.version(row, piece={"id": "p", "title": "t", "format": "static", "stage": "Approved"}, files=[], frames=[],
			rating=rating_wire.stats([], PEOPLE), my_rating=None, comments_count=0, verdict=None, post=None, caption=None, people=PEOPLE,
			awaiting_review=False)  # fmt: skip
		self.assertEqual(out["reviewed_by"]["key"], "reem")

	def test_files_skip_missing_media_and_frames_count_comments(self):
		media = {"m1": {"id": "m1"}, "m2": {"id": "m2"}}
		files = version_wire.version_files(
			[
				{"media": "m2", "lang": "", "idx": 2},
				{"media": "gone", "idx": 1},
				{"media": "m1", "lang": "en", "idx": 3},
			],
			media,
		)
		self.assertEqual(
			[(f["position"], f["media"]["id"], f["lang"]) for f in files], [(2, "m2", None), (3, "m1", "en")]
		)  # positions are the rows' own, a gone file leaves a gap
		frames = version_wire.story_frames(
			[{"name": "F1", "asset": "A1", "idx": 1, "status": "posted", "set_by": "reem"}, {"name": "F2", "asset": "gone", "idx": 2}],
			{"A1": {"name": "A1", "title": "t", "kind": "Story frame", "media": "m1"}}, media, {"F1": 2}, PEOPLE,
		)  # fmt: skip
		self.assertEqual(
			[(f["position"], f["comments_count"], f["set_by"]["key"]) for f in frames], [(1, 2, "reem")]
		)

	def test_post_shapes_and_reads(self):
		row = {"name": "SP-1", "title": "", "studio_piece": "PC-1", "studio_version": "PC-1-v1", "studio_channel": "Feed reel",
			"slot_time": datetime(2026, 11, 27, 20), "status": "Draft", "posting_mode": "By system", "modified": datetime(2026, 11, 24),
			"caption": "x", "moment": None, "moment_offset_days": 3, "ig_permalink": "", "fb_permalink": "https://fb.test/1"}  # fmt: skip
		state = post_wire.state_fields(row, "Script", datetime(2026, 11, 25, 12))
		assert_matches_shape(post_wire.post_brief(row, state), "PostBrief")
		summary = post_wire.post_summary(row, state=state, piece={"id": "PC-1", "title": "Piece", "format": "reel", "stage": "Script"}, thumb=None,
			moment=None, blocker={"waits_on": "ali", "reason": "r", "level": "warn"}, people=PEOPLE)  # fmt: skip
		assert_matches_shape(summary, "PostSummary")
		self.assertEqual(
			(summary["title"], summary["permalink"], summary["waits_on"], summary["level"]),
			("Piece", "https://fb.test/1", "ali", "warn"),
		)
		full = post_wire.post(
			row,
			summary=summary,
			files=[],
			frames=[],
			version_brief=None,
			checks=[],
			caption_problems=[],
			reads=[],
			roles=["Studio Marketing Lead"],
		)
		assert_matches_shape(full, "Post")
		self.assertIsNone(full["moment_offset_days"])  # a post not pinned to a moment has no offset
		self.assertEqual(set(full), set(load_fixture("calendar.post_get")))

	def test_read_shape(self):
		post = {"name": "SP-1", "studio_piece": "PC-1"}
		assert_matches_shape(post_wire.read(post, None, "2026-11-23", True), "Read")
		filed = post_wire.read(
			post,
			{
				"reach": "10",
				"avg_watch_time_ms": 1500,
				"total_watch_time_ms": 9000,
				"hold3_pct": 40,
				"sends": 0,
			},
			"2026-11-23",
			True,
		)
		assert_matches_shape(filed, "Read")
		self.assertEqual(
			(
				filed["filed"],
				filed["due"],
				filed["avg_watch_s"],
				filed["total_watch_s"],
				filed["sends"],
				filed["missing"],
			),
			(True, False, 1.5, 9.0, 0, []),
		)


class TestActionRules(unittest.TestCase):
	F, L, C, S, V = (
		["Studio Founder"],
		["Studio Marketing Lead"],
		["Studio Creator"],
		["Studio Story Lead"],
		["Studio Service"],
	)

	def allowed(self, roles, person="p1", **piece):
		from jarz_social.services.studio import lifecycle

		return lifecycle.allowed_moves(piece, {"roles": roles, "person": person}, piece.pop("_facts", None))

	def test_piece_actions(self):
		def a(roles, **o):
			state = {k: v for k, v in o.items() if k != "_facts"}
			state["_allowed"] = self.allowed(roles, **{k: v for k, v in o.items() if not k.startswith("_")})
			return wa.actions_for("Piece", roles, state)

		row = {"stage": "To edit", "format": "reel", "_mine": True, "assignee": "p1"}
		self.assertEqual(a(self.F, **row), ["edit", "assign", "move", "park", "add_version", "reject"])
		self.assertEqual(a(self.C, **row), ["edit", "add_version"])  # To edit to In review is a reviewer's move
		self.assertEqual(a(self.C, **{**row, "stage": "Idea"}), ["edit", "move"])  # Idea to Script: the owner's
		self.assertEqual(a(self.C, **{**row, "_mine": False, "assignee": "p2"}), [])
		self.assertEqual(a(self.S, **row), [])
		self.assertEqual(a(self.S, **{**row, "format": "story"}), ["add_version"])
		self.assertEqual(a(self.V, **row), [])
		self.assertEqual(a(self.L, **{**row, "parked": "Why"}), ["edit", "assign", "unpark", "add_version", "reject"])
		self.assertEqual(a(self.L, **{**row, "stage": "Script"}), ["edit", "assign", "move", "park", "reject"])
		self.assertEqual(a(["System Manager"], **row), ["edit", "assign", "move", "park", "add_version", "reject"])
		self.assertEqual(a(self.F, **{**row, "stage": "Rejected"}), ["unreject"])  # terminal: only the founder brings it back
		self.assertEqual(a(self.L, **{**row, "stage": "Rejected"}), [])
		self.assertEqual(a([], **row), [])

	def test_piece_actions_agree_with_the_lifecycle(self):
		from jarz_social.services.studio import lifecycle
		from jarz_social.services.studio.content import STAGES

		for roles in (self.F, self.L, self.C, self.S, self.V, []):
			for stage in STAGES:
				for parked in ("", "Why"):
					for facts in (None, {"posts": [{"status": "Published"}]}):
						piece = {"stage": stage, "format": "story", "use": "Stories only", "parked": parked, "assignee": "p1"}
						actor = {"roles": roles, "person": "p1"}
						moves = lifecycle.allowed_moves(piece, actor, facts)
						acts = wa.actions_for("Piece", roles, {**piece, "_mine": True, "_allowed": moves})
						names = {m["action"] for m in moves}
						callers = bool(set(roles) & set(wa.MOVE_CALLERS))  # pieces.move is F, L and C only
						self.assertEqual("move" in acts, "move" in names and callers, (roles, stage, parked, facts))
						self.assertEqual("park" in acts, "park" in names, (roles, stage, parked, facts))
						self.assertEqual("unpark" in acts, "unpark" in names, (roles, stage, parked, facts))

	def test_version_actions(self):
		a = lambda roles, **o: wa.actions_for("Version", roles, o)  # noqa: E731
		waiting = {"is_current": 1, "awaiting_review": True, "_piece_stage": "In review", "rating_open": 1, "_can_approve": True, "_can_fix": True}
		self.assertEqual(a(self.F, **waiting), ["approve", "fix", "rate", "comment", "edit_meta"])
		self.assertEqual(a(self.C, **{**waiting, "_can_approve": False, "_can_fix": False}), ["rate", "comment"])
		self.assertEqual(a(self.V, **{**waiting, "_can_approve": False, "_can_fix": False}), [])
		self.assertEqual(
			a(self.F, **{**waiting, "rating_open": 0}), ["approve", "fix", "comment", "edit_meta"]
		)
		self.assertEqual(a(self.L, **{**waiting, "_piece_stage": "Script", "_can_approve": False, "_can_fix": False}), ["comment", "edit_meta"])
		approved = {
			"is_current": 1,
			"review_outcome": "Approved",
			"_piece_stage": "Approved",
			"rating_open": 1,
			"_can_fix": True,
			"_can_clear": True,
		}
		self.assertEqual(a(self.F, **approved), ["fix", "clear_review", "rate", "comment", "edit_meta"])
		fixed = {"is_current": 1, "review_outcome": "Fix", "_piece_stage": "To edit", "rating_open": 0, "_can_approve": True, "_can_clear": True}
		self.assertEqual(a(self.F, **fixed), ["approve", "clear_review", "comment", "edit_meta"])
		self.assertEqual(a(self.F, **{**waiting, "is_current": 0, "_can_approve": False, "_can_fix": False}), ["comment", "edit_meta"])

	def test_post_actions(self):
		a = lambda roles, **o: wa.actions_for("Post", roles, o)  # noqa: E731
		self.assertEqual(
			a(self.L, status="Draft", studio_channel="Feed reel"),
			["edit", "move", "wont_post", "set_caption"],
		)
		hand = {"status": "Scheduled", "posting_mode": "By hand", "studio_channel": "Feed static"}
		self.assertEqual(a(self.L, **hand), ["edit", "move", "wont_post", "mark_posted", "set_caption"])
		self.assertEqual(
			a(self.L, status="Failed", studio_channel="Feed reel"),
			["edit", "move", "wont_post", "retry", "set_caption"],
		)
		self.assertEqual(
			a(self.F, status="Cancelled", studio_channel="Feed reel"), ["edit", "reopen", "set_caption"]
		)
		self.assertEqual(a(self.L, status="Cancelled", studio_channel="Feed reel"), ["edit", "set_caption"])
		self.assertEqual(a(self.L, status="Published", studio_channel="Feed reel"), ["edit"])
		self.assertEqual(
			a(self.S, status="Scheduled", posting_mode="By hand", studio_channel="Story"),
			["wont_post", "mark_posted", "frame_set"],
		)
		self.assertEqual(
			a(self.S, status="Published", posting_mode="By hand", studio_channel="Story"),
			[],
		)
		self.assertEqual(
			a(self.S, status="Scheduled", posting_mode="By system", studio_channel="Story"),
			["wont_post"],
		)
		self.assertEqual(
			a(self.S, status="Failed", posting_mode="By system", studio_channel="Story"),
			["wont_post"],
		)
		self.assertEqual(
			a(self.L, status="Scheduled", posting_mode="By system", studio_channel="Story"),
			["edit", "move", "wont_post", "set_caption"],
		)
		self.assertEqual(a(self.S, **hand), [])
		self.assertEqual(a(self.C, **hand), [])
		self.assertEqual(a(self.V, **hand), [])


if __name__ == "__main__":
	unittest.main()
