"""The old GET paths: the old JSON shape, old ids (``legacy_id``) where there is one, new names where there is none."""

from __future__ import annotations

from datetime import date, datetime

from jarz_social.tests.studio.compat._base import CompatBase


class TestPieces(CompatBase):
	def test_list_keeps_the_old_id_and_falls_back_to_the_name(self):
		status, body = self.get("st/pieces")
		self.assertEqual(status, 200)
		ids = {p["id"] for p in body["pieces"]}
		self.assertIn("cx-163", ids)  # legacy id
		self.assertIn("PC-00001", ids)  # no legacy id: the new name
		self.assertEqual(set(body), {"pieces", "stages", "auto", "rev", "live"})

	def test_piece_row_uses_the_old_field_names(self):
		row = next(p for p in self.get("st/pieces")[1]["pieces"] if p["id"] == "cx-163")
		self.assertEqual(row["fmt"], "static")
		self.assertEqual(row["flavours"], ["red-velvet-cheesecake"])
		self.assertEqual(row["owner"], "kareem")
		self.assertEqual(row["verdict"]["verdict"], "RUN")
		self.assertEqual(row["next_post"]["id"], "SP-2026-00218")
		self.assertEqual(row["next_post"]["status"], "planned")

	def test_team_owned_piece_has_the_team_as_owner(self):
		row = next(p for p in self.get("st/pieces")[1]["pieces"] if p["id"] == "PC-00001")
		self.assertEqual((row["owner"], row["team"], row["ownerName"]), ("claude", "claude", "Claude"))

	def test_one_piece_by_its_old_id(self):
		status, body = self.get("st/piece", id="cx-163")
		self.assertEqual(status, 200)
		p = body["piece"]
		self.assertEqual(p["id"], "cx-163")
		self.assertEqual(p["script_lines"], [{"lang": "ar", "t": "0-3", "line": "شكراً"}])
		self.assertEqual([v["id"] for v in p["verdicts"]], ["VRD-000489"])
		self.assertEqual(p["verdicts"][0]["fixes"], ["12-15 s: cut the closing line"])
		self.assertEqual([v["id"] for v in p["versions"]], ["PC-00163-v1", "PC-00163-v2"])
		self.assertEqual(p["posts"][0]["id"], "SP-2026-00218")

	def test_unknown_piece_is_the_old_404(self):
		self.assertEqual(self.get("st/piece", id="cx-999"), (404, {"error": "Piece not found."}))


class TestCalendar(CompatBase):
	def test_posts_in_the_window_with_old_status_date_and_time(self):
		status, body = self.get("st/calendar", **{"from": "2026-11-25", "to": "2026-12-05"})
		self.assertEqual(status, 200)
		posts = {p["id"]: p for p in body["posts"]}
		p = posts["SP-2026-00218"]
		self.assertEqual(
			(p["date"], p["time"], p["status"], p["channel"]),
			("2026-12-01", "13:00", "planned", "Feed static"),
		)
		self.assertEqual(p["piece_id"], "cx-163")
		self.assertFalse(p["caption_missing"])
		self.assertEqual(
			set(body)
			>= {"from", "to", "posts", "shoots", "rounds", "moments", "tasks", "paid", "rev", "live"},
			True,
		)

	def test_window_is_respected(self):
		_s, body = self.get("st/calendar", **{"from": "2026-11-26", "to": "2026-11-28"})
		self.assertEqual([p["id"] for p in body["posts"]], ["SP-2026-00224"])

	def test_tasks_carry_old_owner_and_numeric_ids(self):
		self.site.add("Studio Task", name="TSK-1", legacy_id="70", kind="todo", text="Ad Library rerun", assignee_team="claude",
		              due=date(2026, 11, 26), due_time="09:00:00", done=0, skipped=0, archived=0)  # fmt: skip
		_s, body = self.get("st/calendar", **{"from": "2026-11-25", "to": "2026-11-30"})
		t = body["tasks"][0]
		self.assertEqual(
			(t["id"], t["owner"], t["team"], t["due"], t["time"]),
			(70, "claude", "claude", "2026-11-26", "09:00"),
		)

	def test_posts_missing_filter(self):
		self.site.add("Social Post", name="SP-X", studio_piece="PC-00188", studio_channel="Feed reel", slot_time=datetime(2026, 11, 26, 9),
		              status="Draft", caption=None, modified=datetime(2026, 11, 24))  # fmt: skip
		_s, body = self.get("st/posts", missing="1", all="1")
		self.assertEqual([p["id"] for p in body["posts"]], ["SP-X"])

	def test_posted_pieces(self):
		self.site.add("Social Post", name="SP-DONE", studio_piece="PC-00188", studio_version="PC-00188-v1", studio_channel="Feed reel",
		              slot_time=datetime(2026, 11, 20, 20), status="Published", published_at=datetime(2026, 11, 20, 20, 5),
		              ig_permalink="https://www.instagram.com/p/abc/", modified=datetime(2026, 11, 20))  # fmt: skip
		_s, body = self.get("st/posted-pieces")
		self.assertEqual(body["posted"][0]["where"], "feed")
		self.assertEqual(body["posted"][0]["piece"], "PC-00188-v1")
		self.assertEqual(body["posted"][0]["link"], "https://www.instagram.com/p/abc/")


class TestOtherReads(CompatBase):
	def test_shows_from_creative_readings(self):
		self.site.children["Studio Creative Reading"] = {
			"flavours_named": "Studio Flavour Ref",
			"flavours_shown": "Studio Flavour Ref",
		}
		self.site.add("Studio Creative Reading", name="R1", version="PC-00163-v2", text_ar="شكراً", text_en="Thank you",
		              prices_json="[160]", claims_json="[]", date_words_json="[]", label="old", tease=0, read_by="claude")  # fmt: skip
		_s, body = self.get("st/shows")
		row = body["shows"][0]
		self.assertEqual(
			(row["piece_id"], row["media_id"], row["text_en"], row["prices"], row["label"]),
			("cx-163", "PC-00163-v2", "Thank you", [160], "old"),
		)
		self.assertEqual(self.get("st/shows", piece_id="cx-188")[1], {"shows": []})
		missing = self.get("st/shows", missing="1")[1]["missing"]
		self.assertIn({"piece_id": "cx-188", "media_id": "PC-00188-v1"}, missing)

	def test_references_and_competitors(self):
		self.site.add("Studio Competitor", name="crumbl", competitor_key="crumbl", competitor_name="Crumbl", competitor_group="oom",
		              market="US", tier="A", ig_handle="crumbl", followers=10, competitor_status="Active", modified=datetime(2026, 11, 24))  # fmt: skip
		self.site.add("Studio Reference", name="ad-1", reference_id="ad-1", title="Taste what is new", brand="Crumbl", competitor="crumbl",
		              status="Shortlisted", src_type="meta_ad", media_type="reel", url="https://x.test/1", format_no=3, modified=datetime(2026, 11, 24),
		              metrics_json='{"days": 91}', locked=0)  # fmt: skip
		_s, body = self.get("ref")
		ref, comp = body["refs"][0], body["comps"][0]
		self.assertEqual(
			(ref["id"], ref["comp"], ref["status"], ref["media"], ref["format"], ref["metrics"]),
			("ad-1", "crumbl", "short", "reel", 3, {"days": 91}),
		)
		self.assertEqual(
			(comp["k"], comp["name"], comp["group"], comp["ig"], comp["stats"]["followers"]),
			("crumbl", "Crumbl", "oom", "crumbl", 10),
		)
		self.assertEqual(set(body), {"refs", "comps", "notes", "rev"})

	def test_rules_map_and_rows(self):
		_s, body = self.get("cx/rules")
		self.assertEqual(body["rules"]["winner_min_purchases"], 7)
		self.assertIsInstance(body["rule_rows"], list)

	def test_launches(self):
		self.site.add("Studio Moment", name="ev-270", legacy_id="ev-270", kind="launch", title="Mango returns", date=date(2026, 11, 9),
		              effective_date=date(2026, 11, 9), launch_stage="live", label="old", name_rule=1, reveal_time="12:00:00", flavour="mango-cheesecake")  # fmt: skip
		_s, body = self.get("st/launches")
		self.assertEqual(
			(body["launches"][0]["id"], body["launches"][0]["stage"], body["launches"][0]["date"]),
			("ev-270", "live", "2026-11-09"),
		)
		self.assertEqual(body["labels"], ["old", "new"])

	def test_story_inbox(self):
		self.site.add("Studio Asset", name="ST-9", legacy_id="st-9", title="Kitchen photo", kind="Story photo", media="MED-000000121",
		              category="kitchen", status="New", archived=0, uploaded_by="reem", creation=datetime(2026, 11, 20))  # fmt: skip
		_s, body = self.get("story", status="new", cat="kitchen")
		self.assertEqual(
			[(i["id"], i["kind"], i["cat"], i["by"], i["status"]) for i in body["items"]],
			[("st-9", "photo", "kitchen", "reem", "new")],
		)
		self.assertEqual(self.get("story", status="used")[1]["items"], [])

	def test_state_and_export_carry_versions_as_items(self):
		_s, state = self.get("state")
		ids = {i["id"] for i in state["items"]}
		self.assertTrue({"PC-00163-v1", "PC-00163-v2", "AST-1"} <= ids)
		self.assertEqual(self.get("admin/export")[1]["items"], state["items"])

	def test_cx_state_has_the_old_keys(self):
		_s, body = self.get("cx/state")
		self.assertTrue({"items", "events", "shoots", "shots", "prep"} <= set(body))
		self.assertIn("cx-163", {i["id"] for i in body["items"]})

	def test_gate_of_a_piece(self):
		status, body = self.get("st/gate", id="cx-188")
		self.assertEqual(status, 200)
		self.assertIn("checks", body["gate"])
		self.assertEqual(body["tier"], "hard")

	def test_admin_report_says_the_migration_is_finished(self):
		self.assertEqual(self.get("admin/st/report")[0], 400)
