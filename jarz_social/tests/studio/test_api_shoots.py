"""The ``shoots`` endpoint group: every endpoint, happy path and refusals, each against its contract shape."""

from __future__ import annotations

from datetime import date, datetime
from unittest import mock

from jarz_social.services.studio import lifecycle
from jarz_social.api.studio import shoots as api
from jarz_social.services.studio import notify, shoots_api
from jarz_social.tests.studio._seed_shoots import (
	CREATOR,
	FOUNDER,
	LEAD,
	SERVICE,
	STORY,
	TOKEN,
	UPLOADER,
	Base,
)
from jarz_social.tests.studio.contract import assert_matches_shape

NOW = datetime(2026, 11, 25, 15, 0)


class ShootBase(Base):
	def setUp(self):
		super().setUp()
		for patcher in (
			mock.patch.object(shoots_api, "_now", return_value=NOW),
			mock.patch.object(shoots_api, "web_base", return_value="https://studio.example.test"),
			mock.patch.object(notify, "notify", return_value=[]),
		):
			patcher.start()
			self.addCleanup(patcher.stop)

	def shot(self, shot_id):
		return self.site.row("Studio Shot", shot_id)


class TestReads(ShootBase):
	def test_get_matches_shape_and_counts(self):
		out = api.get(shoot_id="SHOOT-0006")
		assert_matches_shape(out, "shoots.get")
		self.assertEqual((out["n_shots"], out["n_done"], out["n_no_ref"], out["n_pieces"]), (3, 1, 2, 2))
		self.assertEqual((out["prep_total"], out["prep_done"]), (3, 1))
		self.assertTrue(out["share_enabled"])
		self.assertEqual([s["id"] for s in out["shots"]], ["SHOT-00107", "SHOT-00108", "SHOT-00109"])
		first = out["shots"][0]
		self.assertTrue(first["ref_ok"])
		self.assertEqual(first["refs"][0]["reference"]["image"]["id"], "MED-000000310")
		self.assertEqual(first["done_by"], {"key": "kareem", "full_name": "Kareem"})
		self.assertEqual([p["id"] for p in out["shots"][1]["pieces"]], ["PC-00101", "PC-00188"])
		self.assertIn("A real reference on every shot card", out["needs"])
		self.assertEqual(out["actions"], ["edit", "share", "tick_shot", "add_shot"])

	def test_get_every_reader_and_refusals(self):
		for role in (LEAD, CREATOR, STORY, SERVICE):
			self.as_(role)
			assert_matches_shape(api.get(shoot_id="SHOOT-0006"), "shoots.get")
		for role in (UPLOADER,):
			self.as_(role)
			self.assertIsNone(api.get(shoot_id="SHOOT-0006"))
			self.assertFails("NOT_PERMITTED", 403)

	def test_get_actions_by_role(self):
		self.as_(CREATOR)
		self.assertEqual(api.get(shoot_id="SHOOT-0006")["actions"], ["tick_shot"])
		self.as_(STORY)
		self.assertEqual(api.get(shoot_id="SHOOT-0006")["actions"], [])

	def test_get_not_found_and_archived(self):
		self.assertIsNone(api.get(shoot_id="SHOOT-9999"))
		self.assertFails("NOT_FOUND", 404)
		self.site.add("Studio Shoot", name="SHOOT-0001", title="Old", status="Idea", archived=1)
		self.assertIsNone(api.get(shoot_id="SHOOT-0001"))
		self.assertFails("NOT_FOUND", 404)

	def test_list_shape_hides_done_by_default(self):
		self.site.add("Studio Shoot", name="SHOOT-0002", title="Finished", status="Done", archived=0)
		out = api.list()
		assert_matches_shape(out, "shoots.list")
		self.assertEqual([i["id"] for i in out["items"]], ["SHOOT-0006"])
		self.assertEqual(out["deleted"], [])
		both = api.list(include_done="true")
		self.assertEqual({i["id"] for i in both["items"]}, {"SHOOT-0006", "SHOOT-0002"})
		only = api.list(status="Done")
		self.assertEqual([i["id"] for i in only["items"]], ["SHOOT-0002"])

	def test_list_date_window_and_bad_status(self):
		self.assertEqual(api.list(**{"from": "2026-11-27"})["items"], [])
		self.assertEqual(len(api.list(**{"from": "2026-11-26", "to": "2026-11-26"})["items"]), 1)
		self.assertIsNone(api.list(status="Nope"))
		self.assertFails("VALIDATION", 422, "status")

	def test_list_paging_cursor(self):
		for i in range(3):
			self.site.add("Studio Shoot", name=f"SHOOT-1{i}", title=f"S{i}", status="Idea", archived=0)
		first = api.list(limit="2")
		self.assertEqual(len(first["items"]), 2)
		self.assertIsNotNone(first["next"])
		second = api.list(limit="2", after=first["next"])
		self.assertEqual(len(second["items"]), 2)
		self.assertIsNone(second["next"])
		self.assertEqual(len({i["id"] for i in first["items"] + second["items"]}), 4)

	def test_list_modified_since_returns_changes_and_deleted(self):
		self.site.add(
			"Studio Shoot",
			name="SHOOT-0003",
			title="Archived since",
			status="Idea",
			archived=1,
			modified=datetime(2026, 11, 25, 9, 0),
		)
		self.site.add(
			"Studio Shoot",
			name="SHOOT-0004",
			title="Changed",
			status="Done",
			archived=0,
			modified=datetime(2026, 11, 25, 9, 30),
		)
		out = api.list(modified_since="2026-11-25T08:00:00+02:00")
		assert_matches_shape(out, "shoots.list")
		self.assertEqual([i["id"] for i in out["items"]], ["SHOOT-0004"])  # changed, whatever its status
		self.assertEqual(out["deleted"], ["SHOOT-0003"])
		self.assertEqual(api.list(modified_since="2026-11-26T08:00:00+02:00")["items"], [])

	def test_sync_full_shoots(self):
		out = api.sync()
		assert_matches_shape(out, "shoots.sync")
		self.assertEqual(len(out["items"][0]["shots"]), 3)
		self.assertEqual(len(out["items"][0]["prep"]), 4)
		self.assertTrue(out["server_time"].endswith("+02:00"))

	def test_sync_first_read_skips_old_shoots_but_keeps_undated(self):
		self.site.add(
			"Studio Shoot",
			name="SHOOT-0005",
			title="Old",
			status="Done",
			shoot_date=date(2026, 9, 1),
			archived=0,
		)
		self.site.add("Studio Shoot", name="SHOOT-0007", title="No date", status="Idea", archived=0)
		ids = {i["id"] for i in api.sync()["items"]}
		self.assertEqual(ids, {"SHOOT-0006", "SHOOT-0007"})
		ids = {i["id"] for i in api.sync(**{"from": "2026-08-01"})["items"]}
		self.assertIn("SHOOT-0005", ids)

	def test_sync_modified_since_and_deleted(self):
		self.site.add(
			"Studio Shoot",
			name="SHOOT-0003",
			title="Gone",
			status="Idea",
			archived=1,
			modified=datetime(2026, 11, 25, 9, 0),
		)
		out = api.sync(modified_since="2026-11-24T12:00:00+02:00")
		assert_matches_shape(out, "shoots.sync")
		self.assertEqual(out["items"], [])
		self.assertEqual(out["deleted"], ["SHOOT-0003"])

	def test_sync_allows_service(self):
		self.as_(SERVICE)
		assert_matches_shape(api.sync(), "shoots.sync")  # v1.1: the script user reads


class TestCreateUpdate(ShootBase):
	def test_create(self):
		out = api.create(
			title="Mango day",
			shoot_date="2026-12-02",
			shoot_time="09:30",
			assignee="ali",
			assignee_team="creators",
			request_id=self.rid(),
		)
		assert_matches_shape(out, "shoots.create")
		self.assertEqual(
			(out["title"], out["status"], out["shoot_time"], out["assignee"]["key"]),
			("Mango day", "Idea", "09:30", "ali"),
		)
		self.assertEqual(out["shots"], [])
		self.assertEqual(self.site.count("Studio Shoot"), 2)
		notify.notify.assert_called_once()
		self.assertEqual(notify.notify.call_args.args[0], "assigned")

	def test_create_replay_does_not_duplicate(self):
		rid = self.rid()
		first = api.create(title="Once", request_id=rid)
		again = api.create(title="Once", request_id=rid)
		self.assertEqual(first, again)
		self.assertEqual(self.site.count("Studio Shoot"), 2)
		self.assertIsNone(api.create(title="Different", request_id=rid))
		self.assertFails("VALIDATION", 422, "request_id")

	def test_create_validation(self):
		self.assertIsNone(api.create(title="  ", request_id=self.rid()))
		self.assertFails("VALIDATION", 422, "title")
		self.assertIsNone(api.create(title="X", assignee="nobody", request_id=self.rid()))
		self.assertFails("VALIDATION", 422, "assignee")
		self.assertIsNone(api.create(title="X", assignee_team="aliens", request_id=self.rid()))
		self.assertFails("VALIDATION", 422, "assignee_team")
		self.assertIsNone(api.create(title="X", shoot_time="noon", request_id=self.rid()))
		self.assertFails("VALIDATION", 422, "shoot_time")
		self.assertIsNone(api.create(title="X"))
		self.assertFails("VALIDATION", 422, "request_id")

	def test_create_update_roles_and_shadow(self):
		for role in (CREATOR, STORY, SERVICE):
			self.as_(role)
			self.assertIsNone(api.create(title="X", request_id=self.rid()))
			self.assertFails("NOT_PERMITTED", 403)
			self.assertIsNone(api.update(shoot_id="SHOOT-0006", fields={"title": "Y"}))
			self.assertFails("NOT_PERMITTED", 403)
		self.as_(LEAD)
		assert_matches_shape(api.create(title="Lead may", request_id=self.rid()), "shoots.create")
		self.site.login("abdelrahman@example.test", [FOUNDER], mode="Shadow")
		self.assertIsNone(api.create(title="X", request_id=self.rid()))
		self.assertFails("SHADOW_MODE", 423)
		self.assertIsNone(api.update(shoot_id="SHOOT-0006", fields={"title": "Y"}))
		self.assertFails("SHADOW_MODE", 423)

	def test_update(self):
		out = api.update(
			shoot_id="SHOOT-0006",
			fields={
				"title": "New title",
				"place": "",
				"shoot_time": "12:15",
				"assignee": "ali",
				"kit": "Tripod",
			},
		)
		assert_matches_shape(out, "shoots.update")
		self.assertEqual(
			(out["title"], out["place"], out["shoot_time"], out["assignee"]["key"], out["kit"]),
			("New title", None, "12:15", "ali", "Tripod"),
		)
		notify.notify.assert_called_once()

	def test_update_ready_needs_date_and_briefs(self):
		self.site.add(
			"Studio Shot", name="SHOT-00110", shoot="SHOOT-0006", sort_order=10, what="", done=0, archived=0
		)
		self.assertIsNone(api.update(shoot_id="SHOOT-0006", fields={"status": "Ready"}))
		self.assertFails("VALIDATION", 422, "status")
		self.assertIn("brief", self.site.error["error"]["message"])
		self.site.row("Studio Shoot", "SHOOT-0006")["shoot_date"] = None
		self.assertIsNone(api.update(shoot_id="SHOOT-0006", fields={"status": "Ready"}))
		self.assertIn("date", self.site.error["error"]["message"])

	def test_update_ready_passes_with_date_and_briefs(self):
		self.site.row("Studio Shot", "SHOT-00109")["brief_why"] = "x"
		out = api.update(shoot_id="SHOOT-0006", fields={"status": "Ready"})
		self.assertEqual(out["status"], "Ready")

	def test_update_stale_returns_fresh_copy(self):
		self.assertIsNone(
			api.update(
				shoot_id="SHOOT-0006", fields={"title": "Mine"}, base_modified="2026-11-24T10:00:00+02:00"
			)
		)
		self.assertFails("STALE", 409)
		self.assertEqual(self.site.error["error"]["current"]["id"], "SHOOT-0006")
		assert_matches_shape(self.site.error["error"]["current"], "Shoot")
		out = api.update(
			shoot_id="SHOOT-0006", fields={"title": "Mine"}, base_modified="2026-11-24T11:00:00+02:00"
		)
		self.assertEqual(out["title"], "Mine")

	def test_update_not_found_and_bad_fields(self):
		self.assertIsNone(api.update(shoot_id="SHOOT-9999", fields={"title": "x"}))
		self.assertFails("NOT_FOUND", 404)
		self.assertIsNone(api.update(shoot_id="SHOOT-0006", fields={"share_token": "x"}))
		self.assertFails("VALIDATION", 422, "fields")
		self.assertIsNone(api.update(shoot_id="SHOOT-0006", fields={"status": "Wrapped"}))
		self.assertFails("VALIDATION", 422, "status")
		self.assertIsNone(api.update(shoot_id="SHOOT-0006", fields={}))
		self.assertFails("VALIDATION", 422, "fields")
		self.assertIsNone(api.update(shoot_id="SHOOT-0006", fields='{"shoot_date": "tomorrow"}'))
		self.assertFails("VALIDATION", 422, "shoot_date")


class TestShotSet(ShootBase):
	def test_create_a_shot(self):
		out = api.shot_set(
			shoot_id="SHOOT-0006", what="Doorbell rings", setup="Hall", len_s="12",
			brief='{"why": "Reaction", "takes": "3"}', piece_ids='["PC-00188"]', request_id=self.rid(),
		)  # fmt: skip
		assert_matches_shape(out, "shoots.shot_set")
		self.assertEqual(
			(out["what"], out["setup"], out["len_s"], out["sort_order"]),
			("Doorbell rings", "Hall", 12.0, 10.0),
		)
		self.assertEqual(
			(out["brief"]["why"], out["brief"]["takes"], out["brief"]["frame"]), ("Reaction", "3", None)
		)
		self.assertEqual([p["id"] for p in out["pieces"]], ["PC-00188"])
		self.assertEqual(out["shoot_id"], "SHOOT-0006")

	def test_edit_changes_only_what_was_sent_and_null_clears(self):
		out = api.shot_set(
			shoot_id="SHOOT-0006",
			shot_id="SHOT-00108",
			setup=None,
			brief={"why": None},
			piece_ids=[],
			request_id=self.rid(),
		)
		self.assertIsNone(out["setup"])
		self.assertIsNone(out["brief"]["why"])
		self.assertEqual(out["brief"]["frame"], "Vertical 9:16")  # not sent, so kept
		self.assertEqual(out["what"], "Four jars land on the table")
		self.assertEqual(out["pieces"], [])

	def test_archive(self):
		out = api.shot_set(
			shoot_id="SHOOT-0006", shot_id="SHOT-00109", archived="true", request_id=self.rid()
		)
		self.assertEqual(self.shot("SHOT-00109")["archived"], 1)
		self.assertNotIn("SHOT-00109", [s["id"] for s in api.get(shoot_id="SHOOT-0006")["shots"]])
		assert_matches_shape(out, "shoots.shot_set")

	def test_validation(self):
		cases = [
			(dict(), "what"),
			(dict(what="x", brief='{"nope": "1"}'), "brief"),
			(dict(what="x", piece_ids='["PC-404"]'), "piece_ids"),
			(dict(what="x", piece_ids='["PC-00101", "PC-00101"]'), "piece_ids"),
			(dict(what="x", len_s="-1"), "len_s"),
		]
		for kw, field in cases:
			self.assertIsNone(api.shot_set(shoot_id="SHOOT-0006", request_id=self.rid(), **kw))
			self.assertFails("VALIDATION", 422, field)

	def test_not_found(self):
		self.assertIsNone(api.shot_set(shoot_id="SHOOT-9999", what="x", request_id=self.rid()))
		self.assertFails("NOT_FOUND", 404)
		self.assertIsNone(
			api.shot_set(shoot_id="SHOOT-0006", shot_id="SHOT-404", what="x", request_id=self.rid())
		)
		self.assertFails("NOT_FOUND", 404)
		self.site.add("Studio Shoot", name="SHOOT-0002", title="Other", status="Idea", archived=0)
		self.assertIsNone(
			api.shot_set(shoot_id="SHOOT-0002", shot_id="SHOT-00108", what="x", request_id=self.rid())
		)
		self.assertFails("NOT_FOUND", 404)

	def test_stale(self):
		self.assertIsNone(
			api.shot_set(
				shoot_id="SHOOT-0006",
				shot_id="SHOT-00108",
				what="Mine",
				base_modified="2026-11-24T10:00:00+02:00",
				request_id=self.rid(),
			)
		)
		self.assertFails("STALE", 409)
		assert_matches_shape(self.site.error["error"]["current"], "Shot")

	def test_roles_shadow_and_replay(self):
		for role in (CREATOR, STORY, SERVICE):
			self.as_(role)
			self.assertIsNone(api.shot_set(shoot_id="SHOOT-0006", what="x", request_id=self.rid()))
			self.assertFails("NOT_PERMITTED", 403)
		self.as_(LEAD)
		rid = self.rid()
		first = api.shot_set(shoot_id="SHOOT-0006", what="Once", request_id=rid)
		again = api.shot_set(shoot_id="SHOOT-0006", what="Once", request_id=rid)
		self.assertEqual(first, again)
		self.assertEqual(self.site.count("Studio Shot", {"what": "Once"}), 1)
		self.site.login("ali@example.test", [LEAD], mode="Shadow")
		self.assertIsNone(api.shot_set(shoot_id="SHOOT-0006", what="x", request_id=self.rid()))
		self.assertFails("SHADOW_MODE", 423)


class TestShotTick(ShootBase):
	def tick(self, *ticks):
		return api.shot_tick(ticks=list(ticks))

	def test_tick_done(self):
		self.as_(CREATOR)
		out = self.tick(
			{
				"shot_id": "SHOT-00108",
				"done": True,
				"at": "2026-11-25T14:05:00+02:00",
				"request_id": self.rid(),
			}
		)
		assert_matches_shape(out, "shoots.shot_tick")
		self.assertEqual(out["results"], [{"shot_id": "SHOT-00108", "ok": True, "error": None}])
		shot = out["shots"][0]
		self.assertEqual(
			(shot["id"], shot["done"], shot["done_by"]["key"], shot["done_at"]),
			("SHOT-00108", True, "kareem", "2026-11-25T14:05:00+02:00"),
		)
		self.assertEqual(out["pieces_moved"], [])

	def test_untick(self):
		out = self.tick({"shot_id": "SHOT-00107", "done": False, "at": "2026-11-25T14:05:00+02:00"})
		self.assertFalse(out["shots"][0]["done"])
		self.assertIsNone(out["shots"][0]["done_by"])

	def test_merge_last_write_wins_by_at(self):
		out = self.tick(
			{"shot_id": "SHOT-00108", "done": True, "at": "2026-11-25T14:10:00+02:00"},
			{
				"shot_id": "SHOT-00108",
				"done": False,
				"at": "2026-11-25T14:05:00+02:00",
			},  # older: must not undo the later tick
		)
		self.assertTrue(all(r["ok"] for r in out["results"]))
		self.assertTrue(out["shots"][0]["done"])
		out = self.tick(
			{"shot_id": "SHOT-00108", "done": False, "at": "2026-11-25T14:20:00+02:00"}
		)  # newer: wins
		self.assertFalse(out["shots"][0]["done"])
		out = self.tick(
			{"shot_id": "SHOT-00108", "done": True, "at": "2026-11-25T14:15:00+02:00"}
		)  # older than the un-tick
		self.assertFalse(out["shots"][0]["done"])

	def test_same_state_keeps_first_person(self):
		self.as_(LEAD)
		out = self.tick({"shot_id": "SHOT-00107", "done": True, "at": "2026-11-25T14:00:00+02:00"})
		self.assertEqual(out["shots"][0]["done_by"]["key"], "kareem")

	def test_future_at_is_held_to_server_time(self):
		out = self.tick({"shot_id": "SHOT-00108", "done": True, "at": "2026-12-31T10:00:00+02:00"})
		self.assertEqual(out["shots"][0]["done_at"], "2026-11-25T15:00:00+02:00")

	def test_item_request_id_replay_is_harmless(self):
		rid = self.rid()
		self.tick(
			{"shot_id": "SHOT-00108", "done": True, "at": "2026-11-25T14:00:00+02:00", "request_id": rid}
		)
		self.site.row("Studio Shot", "SHOT-00108")["done"] = 0  # someone un-ticked by hand since
		out = self.tick(
			{"shot_id": "SHOT-00108", "done": True, "at": "2026-11-25T14:01:00+02:00", "request_id": rid}
		)
		self.assertTrue(out["results"][0]["ok"])
		self.assertFalse(out["shots"][0]["done"])  # replay changed nothing

	def test_per_item_errors_do_not_lose_the_others(self):
		out = self.tick(
			{"shot_id": "SHOT-404", "done": True},
			{"shot_id": "SHOT-00108", "done": "maybe"},
			{"shot_id": "SHOT-00108", "done": True, "at": "yesterday"},
			{"shot_id": "SHOT-OLD", "done": True},
			{"shot_id": "SHOT-00109", "done": True, "at": "2026-11-25T14:00:00+02:00"},
		)
		assert_matches_shape(out, "shoots.shot_tick")
		self.assertEqual([r["ok"] for r in out["results"]], [False, False, False, False, True])
		self.assertEqual(
			[r["error"]["code"] for r in out["results"][:4]],
			["not_found", "bad_tick", "bad_time", "not_found"],
		)
		self.assertEqual([s["id"] for s in out["shots"]], ["SHOT-00109"])

	def test_a_login_without_a_person_cannot_tick_done(self):
		self.site.login("stranger@example.test", [CREATOR])
		out = self.tick({"shot_id": "SHOT-00108", "done": True})
		self.assertEqual(out["results"][0]["error"]["code"], "no_person")

	def test_validation_of_the_list(self):
		for bad in (None, [], '"x"'):
			self.assertIsNone(api.shot_tick(ticks=bad))
			self.assertFails("VALIDATION", 422, "ticks")

	def test_roles_and_shadow(self):
		for role in (STORY, SERVICE, UPLOADER):
			self.as_(role)
			self.assertIsNone(self.tick({"shot_id": "SHOT-00108", "done": True}))
			self.assertFails("NOT_PERMITTED", 403)
		self.as_(CREATOR)
		self.site.mode = "Shadow"
		self.site.login("kareem@example.test", [CREATOR], mode="Shadow")
		self.assertIsNone(self.tick({"shot_id": "SHOT-00108", "done": True}))
		self.assertFails("SHADOW_MODE", 423)

	def _install_lifecycle(self, hook):
		patcher = mock.patch.object(lifecycle, "on_shot_ticked", hook)
		patcher.start()
		self.addCleanup(patcher.stop)

	def test_lifecycle_hook_is_called_once_per_changed_shot_and_moves_are_reported(self):
		calls = []

		def hook(shot):
			calls.append(shot.name)
			return ["PC-00101"]

		self._install_lifecycle(hook)
		out = self.tick(
			{"shot_id": "SHOT-00108", "done": True, "at": "2026-11-25T14:00:00+02:00"},
			{
				"shot_id": "SHOT-00107",
				"done": True,
				"at": "2026-11-25T14:00:00+02:00",
			},  # already done: no change, no hook
		)
		self.assertEqual(calls, ["SHOT-00108"])
		self.assertEqual([p["id"] for p in out["pieces_moved"]], ["PC-00101"])
		assert_matches_shape(out, "shoots.shot_tick")

	def test_lifecycle_hook_failure_keeps_the_tick(self):
		def hook(shot):
			raise RuntimeError("restaging broke")

		self._install_lifecycle(hook)
		out = self.tick({"shot_id": "SHOT-00108", "done": True, "at": "2026-11-25T14:00:00+02:00"})
		self.assertTrue(out["results"][0]["ok"])
		self.assertTrue(out["shots"][0]["done"])
		self.assertEqual(out["pieces_moved"], [])

	def test_the_real_lifecycle_runs_on_a_tick(self):
		out = self.tick({"shot_id": "SHOT-00108", "done": True, "at": "2026-11-25T14:00:00+02:00"})
		self.assertTrue(out["results"][0]["ok"])


class TestShotNoteAndPrep(ShootBase):
	def test_note_replaces_and_clears(self):
		self.as_(CREATOR)
		out = api.shot_note(shot_id="SHOT-00108", note="Use the left window", request_id=self.rid())
		assert_matches_shape(out, "shoots.shot_note")
		self.assertEqual(out["note"], "Use the left window")
		self.assertIsNone(api.shot_note(shot_id="SHOT-00108", note="", request_id=self.rid())["note"])

	def test_note_stale_and_not_found(self):
		self.assertIsNone(
			api.shot_note(
				shot_id="SHOT-00108",
				note="x",
				base_modified="2026-11-24T10:00:00+02:00",
				request_id=self.rid(),
			)
		)
		self.assertFails("STALE", 409)
		self.assertEqual(self.site.error["error"]["current"]["id"], "SHOT-00108")
		self.assertIsNone(api.shot_note(shot_id="SHOT-404", note="x", request_id=self.rid()))
		self.assertFails("NOT_FOUND", 404)

	def test_note_roles_shadow_replay(self):
		for role in (STORY, SERVICE):
			self.as_(role)
			self.assertIsNone(api.shot_note(shot_id="SHOT-00108", note="x", request_id=self.rid()))
			self.assertFails("NOT_PERMITTED", 403)
		self.as_(LEAD)
		rid = self.rid()
		self.assertEqual(
			api.shot_note(shot_id="SHOT-00108", note="a", request_id=rid),
			api.shot_note(shot_id="SHOT-00108", note="a", request_id=rid),
		)
		self.site.login("ali@example.test", [LEAD], mode="Shadow")
		self.assertIsNone(api.shot_note(shot_id="SHOT-00108", note="b", request_id=self.rid()))
		self.assertFails("SHADOW_MODE", 423)

	def test_prep_tick(self):
		self.as_(CREATOR)
		out = api.prep_tick(task_id="TASK-000192", request_id=self.rid())
		assert_matches_shape(out, "shoots.prep_tick")
		self.assertTrue(out["done"])
		self.assertEqual(out["done_by"]["key"], "kareem")
		back = api.prep_tick(task_id="TASK-000192", done="false", request_id=self.rid())
		self.assertFalse(back["done"])
		self.assertIsNone(back["done_by"])

	def test_prep_tick_same_state_is_quiet_and_other_kinds_are_not_found(self):
		self.assertTrue(api.prep_tick(task_id="TASK-000191", request_id=self.rid())["done"])
		self.assertIsNone(
			api.prep_tick(task_id="TASK-000201", request_id=self.rid())
		)  # a todo, not a prep line
		self.assertFails("NOT_FOUND", 404)
		self.assertIsNone(api.prep_tick(task_id="TASK-404", request_id=self.rid()))
		self.assertFails("NOT_FOUND", 404)

	def test_prep_tick_roles_and_shadow(self):
		self.as_(STORY)
		self.assertIsNone(api.prep_tick(task_id="TASK-000192", request_id=self.rid()))
		self.assertFails("NOT_PERMITTED", 403)
		self.site.login("kareem@example.test", [CREATOR], mode="Shadow")
		self.assertIsNone(api.prep_tick(task_id="TASK-000192", request_id=self.rid()))
		self.assertFails("SHADOW_MODE", 423)


class TestShare(ShootBase):
	def test_share_link(self):
		out = api.share_link(shoot_id="SHOOT-0006")
		assert_matches_shape(out, "shoots.share_link")
		self.assertEqual(out["token"], TOKEN)
		self.assertEqual(out["url"], f"https://studio.example.test/prep/{TOKEN}")
		self.assertFalse(out["regenerated"])
		self.assertIn("*Home lifestyle set*", out["message"])
		self.assertIn("Thu 26 Nov, 11:00", out["message"])
		self.assertTrue(out["whatsapp_url"].startswith("https://wa.me/?text="))
		self.assertNotIn(" ", out["whatsapp_url"])

	def test_share_link_makes_a_token_when_there_is_none(self):
		self.site.row("Studio Shoot", "SHOOT-0006")["share_token"] = None
		out = api.share_link(shoot_id="SHOOT-0006")
		self.assertEqual(len(out["token"]), 32)
		self.assertEqual(self.site.row("Studio Shoot", "SHOOT-0006")["share_token"], out["token"])

	def test_regenerate_is_founder_only(self):
		self.as_(LEAD)
		self.assertIsNone(api.share_link(shoot_id="SHOOT-0006", regenerate="true"))
		self.assertFails("NOT_PERMITTED", 403)
		self.assertEqual(self.site.row("Studio Shoot", "SHOOT-0006")["share_token"], TOKEN)
		self.assertEqual(
			api.share_link(shoot_id="SHOOT-0006")["token"], TOKEN
		)  # the Lead may still read the link
		self.as_(FOUNDER)
		out = api.share_link(shoot_id="SHOOT-0006", regenerate="true")
		self.assertTrue(out["regenerated"])
		self.assertNotEqual(out["token"], TOKEN)
		self.assertEqual(self.site.row("Studio Shoot", "SHOOT-0006")["share_token"], out["token"])

	def test_roles_not_found_shadow(self):
		for role in (CREATOR, STORY, SERVICE):
			self.as_(role)
			self.assertIsNone(api.share_link(shoot_id="SHOOT-0006"))
			self.assertFails("NOT_PERMITTED", 403)
		self.as_(FOUNDER)
		self.assertIsNone(api.share_link(shoot_id="SHOOT-9999"))
		self.assertFails("NOT_FOUND", 404)
		self.site.login("abdelrahman@example.test", [FOUNDER], mode="Shadow")
		self.assertIsNone(api.share_link(shoot_id="SHOOT-0006"))
		self.assertFails("SHADOW_MODE", 423)


class TestPublicPrep(ShootBase):
	def setUp(self):
		super().setUp()
		self.site.login("Guest", [])

	def test_good_token(self):
		out = api.public_prep(token=TOKEN)
		assert_matches_shape(out, "shoots.public_prep")
		self.assertEqual(out["title"], "Home lifestyle set")
		self.assertEqual(
			[i["text"] for i in out["items"]],
			["Blueberry Cheesecake, Large x2", "Strawberry Cheesecake, Large x2", "Clean spoons, 6"],
		)
		self.assertEqual(
			[i["done"] for i in out["items"]], [True, False, False]
		)  # the skipped line is not shown

	def test_it_exposes_only_what_the_contract_lists(self):
		out = api.public_prep(token=TOKEN)
		self.assertEqual(set(out), {"title", "shoot_date", "shoot_time", "place", "kit", "items"})
		self.assertTrue(all(set(i) == {"text", "done"} for i in out["items"]))
		text = repr(out)
		for hidden in (
			"SHOOT-0006",
			"SHOT-",
			"TASK-",
			"asmaa",
			"kareem",
			"abdelrahman",
			"PC-00101",
			"MED-",
			"Abdelrahman films",
		):
			self.assertNotIn(hidden, text)

	def test_wrong_token(self):
		for bad in ("f" * 32, "short", "x" * 33, "", None, "../etc/passwd" + "0" * 19):
			self.assertIsNone(api.public_prep(token=bad))
			self.assertFails("NOT_FOUND", 404)

	def test_regenerated_token_kills_the_old_link(self):
		self.as_(FOUNDER)
		new = api.share_link(shoot_id="SHOOT-0006", regenerate="true")["token"]
		self.site.login("Guest", [])
		self.assertIsNone(api.public_prep(token=TOKEN))
		self.assertFails("NOT_FOUND", 404)
		self.assertEqual(api.public_prep(token=new)["title"], "Home lifestyle set")

	def test_archived_shoot_is_gone(self):
		self.site.row("Studio Shoot", "SHOOT-0006")["archived"] = 1
		self.assertIsNone(api.public_prep(token=TOKEN))
		self.assertFails("NOT_FOUND", 404)

	def test_rate_limited_per_address(self):
		for _ in range(shoots_api.PREP_PER_IP):
			self.assertIsNotNone(api.public_prep(token=TOKEN))
		self.assertIsNone(api.public_prep(token=TOKEN))
		self.assertFails("RATE_LIMITED", 429)

	def test_a_guest_cannot_use_other_endpoints(self):
		self.assertIsNone(api.get(shoot_id="SHOOT-0006"))
		self.assertFails("UNAUTHENTICATED", 401)
