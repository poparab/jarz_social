"""The old POST paths: each one is translated onto the new service and answers in the old success shape."""

from __future__ import annotations

from datetime import date, datetime

from jarz_social.tests.studio.compat._base import CompatBase


class TestPostSet(CompatBase):
	def test_caption_and_note_change_the_post_and_answer_old_style(self):
		status, body = self.post(
			"st/post/set",
			{"id": "SP-2026-00218", "caption": "اتعاملي مع نفسك بلطف. #JarzEgypt", "note": "Tue"},
		)
		self.assertEqual(status, 200, body)
		self.assertEqual(body["id"], "SP-2026-00218")
		self.assertIn("rev", body)
		row = self.site.row("Social Post", "SP-2026-00218")
		self.assertEqual((row["caption"], row["studio_note"]), ("اتعاملي مع نفسك بلطف. #JarzEgypt", "Tue"))

	def test_date_and_time_set_the_slot(self):
		status, body = self.post(
			"st/post/set", {"id": "SP-2026-00218", "date": "2026-12-03", "time": "18:30"}
		)
		self.assertEqual(status, 200, body)
		self.assertEqual(
			self.site.row("Social Post", "SP-2026-00218")["slot_time"], datetime(2026, 12, 3, 18, 30)
		)

	def test_a_new_post_for_an_old_piece_id(self):
		status, body = self.post(
			"st/post/set",
			{"piece_id": "cx-188", "channel": "Feed reel", "date": "2026-12-05", "time": "20:00"},
		)
		self.assertEqual(status, 200, body)
		made = [r for r in self.site.rows("Social Post") if r.get("slot_time") == datetime(2026, 12, 5, 20)]
		self.assertEqual((len(made), made[0]["studio_piece"]), (1, "PC-00188"))

	def test_marking_posted_or_skipped_is_refused_with_the_new_way(self):
		for status_word in ("posted", "skipped"):
			status, body = self.post("st/post/set", {"id": "SP-2026-00218", "status": status_word})
			self.assertEqual(status, 403)
			self.assertIn("Studio app", body["error"])
		self.assertEqual(self.site.row("Social Post", "SP-2026-00218")["status"], "Draft")

	def test_unknown_post_is_404(self):
		self.assertEqual(self.post("st/post/set", {"id": "ev-0", "caption": "x"})[0], 404)

	def test_a_post_without_a_date_is_a_400(self):
		self.assertEqual(self.post("st/post/set", {"piece_id": "cx-188", "channel": "Feed reel"})[0], 400)

	def test_body_must_be_json_object(self):
		self.assertEqual(self.old("POST", "st/post/set", "not json")[0], 400)


class TestReadAndTasks(CompatBase):
	def test_ad_reads_are_refused(self):
		status, body = self.post("st/read/set", {"win": "d4", "ad_id": 1, "views": 10})
		self.assertEqual(status, 403)
		self.assertIn("Meta", body["error"])

	def test_task_create_goes_to_task_create(self):
		status, body = self.post(
			"st/task/set",
			{"text": "Rerun the Ad Library", "owner": "claude", "due": "2026-11-27", "time": "09:00"},
		)
		self.assertEqual(status, 200, body)
		row = self.site.row("Studio Task", body["id"])
		self.assertEqual(
			(row["text"], row["assignee_team"], row["kind"]), ("Rerun the Ad Library", "claude", "todo")
		)

	def test_task_update_and_story_tasks_are_refused(self):
		self.assertEqual(self.post("st/task/set", {"id": 70, "done": 1})[0], 403)
		self.assertEqual(
			self.post("st/task/set", {"kind": "story", "text": "x", "due": "2026-11-27"})[0], 403
		)
		self.assertEqual(self.post("st/task/media", {"id": 3, "media_id": "x"})[0], 403)


class TestPieces(CompatBase):
	def test_piece_add_creates_an_idea(self):
		status, body = self.post(
			"st/piece/add",
			{
				"title": "Tiramisu night",
				"fmt": "reel",
				"persona": "Household",
				"layer": "Hub",
				"owner": "creators",
			},
		)
		self.assertEqual(status, 200, body)
		row = self.site.row("Studio Piece", body["id"])
		self.assertEqual(
			(row["title"], row["stage"], row["format"], row["assignee_team"]),
			("Tiramisu night", "Idea", "reel", "creators"),
		)

	def test_piece_set_maps_old_fields(self):
		status, body = self.post(
			"st/piece/set", {"id": "cx-163", "set": {"note": "Check the label", "level": 3, "flag": "x"}}
		)
		self.assertEqual(status, 200, body)
		row = self.site.row("Studio Piece", "PC-00163")
		self.assertEqual((row["note"], row["level"]), ("Check the label", 3))
		self.assertIn("flag", body["warnings"][0])

	def test_stage_by_hand_is_refused(self):
		status, body = self.post("st/piece/set", {"id": "cx-163", "set": {"stage": "Approved"}})
		self.assertEqual(status, 403)
		self.assertIn("by itself", body["error"])
		self.assertEqual(self.site.row("Studio Piece", "PC-00163")["stage"], "In review")

	def test_approve_is_refused_and_says_who(self):
		status, body = self.post("st/piece/approve", {"id": "cx-163"})
		self.assertEqual(status, 403)
		self.assertIn("Abdelrahman", body["error"])
		self.assertIsNone(self.site.row("Studio Version", "PC-00163-v2").get("review_outcome"))

	def test_version_of_the_same_piece_is_a_no_op_and_others_are_refused(self):
		self.assertEqual(self.post("st/piece/version", {"id": "cx-163", "media_id": "PC-00163-v2"})[0], 200)
		self.assertEqual(self.post("st/piece/version", {"id": "cx-163", "media_id": "PC-00188-v1"})[0], 403)
		self.assertEqual(
			self.post("st/piece/version", {"id": "cx-163", "media_id": "PC-00163-v2", "remove": True})[0], 403
		)


class TestVerdictShowsGate(CompatBase):
	def test_verdict_add_writes_a_verdict_for_the_named_file(self):
		judge = {
			"verdict": "run",
			"phase": "final",
			"sell": 4.4,
			"pct": 83,
			"conf": "high",
			"why": "Spoon opening",
			"stops": "",
			"fixes": [],
			"media_id": "PC-00188-v1",
			"at": "2026-11-25",
		}
		status, body = self.post("st/verdict/add", {"id": "cx-188", "judge": judge})
		self.assertEqual(status, 200, body)
		new = [v for v in self.site.rows("Studio Verdict") if v.get("judged_on") == date(2026, 11, 25)]
		self.assertEqual(
			(new[0]["piece"], new[0]["version"], new[0]["verdict"], new[0]["sell"]),
			("PC-00188", "PC-00188-v1", "RUN", 4.4),
		)

	def test_an_empty_judge_is_ignored_like_before(self):
		self.assertEqual(
			self.post("st/verdict/add", {"id": "cx-188", "judge": {}}),
			(200, {"rev": self.post("st/verdict/add", {"id": "cx-188", "judge": {}})[1]["rev"]}),
		)

	def test_shows_become_creative_readings(self):
		shows = {
			"text_ar": "شكراً",
			"text_en": "Thank you",
			"flavours_named": ["red-velvet-cheesecake"],
			"flavours_shown": [],
			"prices": [],
			"claims": [],
			"date_words": [],
			"label": "old",
			"tease": False,
		}
		status, body = self.post(
			"st/admin/shows", {"items": [{"piece_id": "cx-163", "media_id": "PC-00163-v2", "shows": shows}]}
		)
		self.assertEqual(status, 200, body)
		self.assertEqual(body["stored"], 1)
		self.assertTrue(
			[r for r in self.site.rows("Studio Creative Reading") if r.get("version") == "PC-00163-v2"]
		)

	def test_shows_for_an_unknown_file_are_a_400_and_store_nothing(self):
		status, body = self.post(
			"st/admin/shows", {"items": [{"piece_id": "cx-163", "media_id": "nope", "shows": {}}]}
		)
		self.assertEqual(status, 400)
		self.assertIn("nope", body["error"])

	def test_gate_attest_answers_the_old_gate(self):
		checks = [
			{"key": "voice_en", "ok": True, "detail": "passed"},
			{"key": "voice_ar", "ok": True, "detail": "passed"},
			{"key": "facts", "ok": True, "detail": "passed"},
		]
		status, body = self.post("admin/st/gate/attest", {"id": "cx-188", "checks": checks})
		self.assertEqual(status, 200, body)
		self.assertIn("checks", body["gate"])
		self.assertTrue(self.site.rows("Studio Gate Check"))


class TestSignalsAndReferences(CompatBase):
	def test_today_lines_become_signals(self):
		lines = [
			{
				"key": "k1",
				"level": "warn",
				"text": "Spend is high",
				"owner": "Abdelrahman",
				"ids": ["ev-1"],
				"link": "x",
			}
		]
		status, body = self.post(
			"admin/today",
			{"date": "2026-11-25", "section": "paid", "src": "paid-daily", "lines": lines, "replace": True},
		)
		self.assertEqual(status, 200, body)
		self.assertEqual(body["written"], 1)

	def test_ref_upsert_translates_old_keys_and_counts_old_style(self):
		body_in = {
			"comps": [
				{
					"k": "crumbl",
					"name": "Crumbl",
					"group": "oom",
					"market": "US",
					"ig": "crumbl",
					"stats": {"followers": 5},
				}
			],
			"refs": [
				{
					"id": "ad-1",
					"title": "Taste",
					"brand": "Crumbl",
					"comp": "crumbl",
					"media": "reel",
					"src_type": "meta_ad",
					"format": 3,
					"hist": [],
					"status": "new",
				}
			],
		}
		status, body = self.post("admin/ref/upsert", body_in)
		self.assertEqual(status, 200, body)
		self.assertEqual((body["added"], body["updated"], body["comps"]), (1, 0, 1))
		ref = self.site.row("Studio Reference", "ad-1")
		self.assertEqual((ref["media_type"], ref["format_no"], ref["competitor"]), ("reel", 3, "crumbl"))
		self.assertEqual(self.site.row("Studio Competitor", "crumbl")["ig_handle"], "crumbl")
		again = self.post("admin/ref/upsert", body_in)[1]
		self.assertEqual((again["added"], again["updated"]), (0, 1))

	def test_ref_add_makes_one_reference_from_a_url(self):
		status, body = self.post("ref/add", {"url": "https://x.test/p/1", "brand": "Acme", "title": "A post"})
		self.assertEqual(status, 200, body)
		self.assertEqual(self.site.row("Studio Reference", body["ref"]["id"])["brand"], "Acme")

	def test_ref_update_status_note_made_are_refused_and_fields_are_set(self):
		self.site.add(
			"Studio Reference",
			name="ad-2",
			reference_id="ad-2",
			title="t",
			status="New",
			locked=0,
			modified=datetime(2026, 11, 24),
		)
		self.assertEqual(self.post("ref/update", {"id": "ad-2", "status": "queued"})[0], 403)
		self.assertEqual(self.post("ref/update", {"id": "ad-2", "made": ["st-1"]})[0], 403)
		self.assertEqual(self.post("ref/update", {"id": "ad-2", "set": {"title": "better"}})[0], 200)
		self.assertEqual(self.site.row("Studio Reference", "ad-2")["title"], "better")


class TestLibrary(CompatBase):
	def test_items_whose_files_are_not_in_the_studio_are_refused(self):
		status, body = self.post(
			"admin/items",
			[
				{
					"id": "new-v1",
					"title": "t",
					"kind": "video",
					"group": "reel-q1",
					"media": [{"a": "https://cdn.test/x.mp4"}],
				}
			],
		)
		self.assertEqual(status, 400)  # no piece for the group
		status, body = self.post(
			"admin/items",
			[
				{
					"id": "new-v1",
					"piece_id": "cx-188",
					"title": "t",
					"kind": "video",
					"media": [{"a": "https://cdn.test/x.mp4"}],
				}
			],
		)
		self.assertEqual(status, 403)
		self.assertIn("media", body["error"])

	def test_items_needs_a_list(self):
		self.assertEqual(self.post("admin/items", {"x": 1})[0], 400)

	def test_patch_with_a_verdict_adds_a_verdict(self):
		status, body = self.post(
			"admin/patch",
			{
				"items": [
					{
						"id": "PC-00188-v1",
						"set": {"verdict": "Run", "verdictWhy": "Opens on the spoon", "sell": 4.0, "pct": 78},
					}
				]
			},
		)
		self.assertEqual(status, 200, body)
		self.assertTrue([v for v in self.site.rows("Studio Verdict") if v.get("why") == "Opens on the spoon"])

	def test_patch_of_a_field_outside_the_meta_list_is_refused_and_nothing_is_applied(self):
		status, body = self.post(
			"admin/patch",
			{"items": [{"id": "PC-00188-v1", "set": {"verdict": "Run", "tags": ["x"], "status": "closed"}}]},
		)
		self.assertEqual(status, 403)
		self.assertIn("status", body["error"])
		self.assertEqual(self.site.row("Studio Version", "PC-00188-v1").get("tags"), None)
		self.assertFalse(
			[
				v
				for v in self.site.rows("Studio Verdict")
				if v.get("piece") == "PC-00188" and v.get("judged_on") == date(2026, 11, 25)
			]
		)

	def test_delete_is_refused(self):
		self.assertEqual(self.post("admin/delete", {"ids": ["x"]})[0], 403)

	def test_story_update_changes_the_fields_and_refuses_status(self):
		self.site.add(
			"Studio Asset",
			name="ST-1",
			legacy_id="st-1",
			title="p",
			kind="Story photo",
			media="MED-000000121",
			status="New",
			archived=0,
			modified=datetime(2026, 11, 24),
			creation=datetime(2026, 11, 24),
		)
		self.assertEqual(self.post("story/update", {"id": "st-1", "status": "used"})[0], 403)
		status, body = self.post("story/update", {"id": "st-1", "cat": "kitchen", "note": "Steam"})
		self.assertEqual(status, 200, body)
		self.assertEqual(
			(
				self.site.row("Studio Asset", "ST-1")["category"],
				self.site.row("Studio Asset", "ST-1")["note"],
			),
			("kitchen", "Steam"),
		)


class TestContentSystem(CompatBase):
	def test_item_update_and_add(self):
		self.assertEqual(self.post("cx/item/update", {"id": "cx-163", "set": {"note": "n2"}})[0], 200)
		self.assertEqual(self.site.row("Studio Piece", "PC-00163")["note"], "n2")
		status, body = self.post("cx/item/add", {"set": {"title": "New item", "fmt": "static"}})
		self.assertEqual(status, 200, body)
		self.assertTrue(self.site.row("Studio Piece", body["item"]["id"]))

	def test_items_by_key(self):
		status, body = self.post(
			"admin/cx/items", {"items": [{"key": "work:a-1", "title": "A one", "fmt": "reel"}]}
		)
		self.assertEqual(status, 200, body)
		self.assertEqual(body["items"][0]["key"], "work:a-1")
		again = self.post(
			"admin/cx/items", {"items": [{"key": "work:a-1", "title": "A one", "fmt": "reel"}]}
		)[1]
		self.assertEqual(again["items"][0]["id"], body["items"][0]["id"])

	def test_shoot_shot_and_prep(self):
		status, body = self.post(
			"cx/shoot/add",
			{"set": {"title": "Mango shoot", "date": "2026-11-30", "time": "10:00", "place": "Kitchen"}},
		)
		self.assertEqual(status, 200, body)
		shoot = body["shoot"]["id"]
		self.assertEqual(self.site.rows("Studio Shoot")[0]["title"], "Mango shoot")
		status, body = self.post(
			"cx/shot/add",
			{"shoot_id": shoot, "text": "Spoon through the layers", "setup": "Overhead", "item_id": "cx-188"},
		)
		self.assertEqual(status, 200, body)
		shot = body["shot"]["id"]
		self.assertEqual([r["what"] for r in self.site.rows("Studio Shot")], ["Spoon through the layers"])
		self.assertEqual(self.post("cx/shot/update", {"id": shot, "set": {"en": "Slowly"}})[0], 200)
		self.assertEqual(self.post("cx/shot/update", {"id": shot, "set": {"note": "Slow"}})[0], 403)
		self.assertEqual(
			[r["en"] for r in self.site.rows("Studio Shot") if r["what"] == "Spoon through the layers"],
			["Slowly"],
		)
		self.assertEqual(
			self.post("cx/prep/add", {"shoot_id": shoot, "text": "Charge the light", "own": "ali"})[0], 200
		)
		self.assertEqual([t["kind"] for t in self.site.rows("Studio Task")], ["prep"])
		self.assertEqual(self.post("cx/shoot/archive", {"id": shoot})[0], 200)
		self.assertEqual(self.site.rows("Studio Shoot")[0]["status"], "Skipped")

	def test_a_shot_cannot_be_ticked_from_a_script(self):
		self.site.add("Studio Shot", name="SHT-1", shoot="SHO-1", what="x", archived=0)
		self.assertEqual(self.post("cx/shot/update", {"id": "SHT-1", "set": {"done": 1}})[0], 403)

	def test_rule_add_sets_a_dated_rule_value(self):
		status, body = self.post(
			"cx/rule/add",
			{"set": {"key": "winner_min_purchases", "value": 8, "valid_from": "2026-11-26", "note": "test"}},
		)
		self.assertEqual(status, 200, body)

	def test_things_the_new_system_keeps_are_refused_with_a_plain_message(self):
		for path, body in (
			("cx/rule/archive", {"id": 1}),
			("cx/event/update", {"id": "ev-1", "set": {}}),
			("cx/event/archive", {"id": "ev-1"}),
			("cal/update", {"id": "cal-1", "set": {"status": "posted"}}),
			("admin/cx/metrics", {"rows": []}),
			("admin/st/build", {}),
			("admin/st/review/tick", {}),
			("admin/ref/delete", {"ids": ["x"]}),
			("admin/ref/note", {"k": "winrates", "body": "x"}),
		):
			status, out = self.post(path, body)
			self.assertEqual(status, 403, path)
			self.assertTrue(out["error"].endswith(".") and len(out["error"]) > 30, path)

	def test_feasibility_goes_through_the_reference_upsert(self):
		self.site.add(
			"Studio Reference",
			name="ad-3",
			reference_id="ad-3",
			title="t",
			status="New",
			locked=0,
			modified=datetime(2026, 11, 24),
		)
		status, body = self.post(
			"admin/cx/ref/feas", {"items": [{"id": "ad-3", "feas": "can", "feas_make": "we can film it"}]}
		)
		self.assertEqual((status, body["updated"]), (200, 1), body)
		self.assertEqual(self.site.row("Studio Reference", "ad-3")["feasibility"], "can")
