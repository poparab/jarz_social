"""The one-off Task endpoints of ``today``: tasks, task_create, task_update, task_tick."""

from __future__ import annotations

from datetime import datetime
from unittest import mock

from jarz_social.api.studio import today as api
from jarz_social.services.studio import notify, tasks_api
from jarz_social.tests.studio._seed_shoots import CREATOR, FOUNDER, LEAD, SERVICE, STORY, UPLOADER, Base
from jarz_social.tests.studio.contract import assert_matches_shape


class TaskBase(Base):
	def setUp(self):
		super().setUp()
		p = mock.patch.object(notify, "notify", return_value=[])
		p.start()
		self.addCleanup(p.stop)
		q = mock.patch.object(tasks_api, "now_iso", return_value="2026-11-25T15:00:00+02:00")
		q.start()
		self.addCleanup(q.stop)

	def ids(self, out):
		return [i["id"] for i in out["items"]]


class TestTasks(TaskBase):
	def test_default_is_my_open_tasks(self):
		self.as_(LEAD)
		out = api.tasks()
		assert_matches_shape(out, "today.tasks")
		self.assertEqual(self.ids(out), ["TASK-000201"])
		self.assertEqual(out["items"][0]["assignee"], {"key": "ali", "full_name": "Ali"})
		self.assertEqual(out["items"][0]["actions"], ["tick", "skip", "edit"])

	def test_creator_also_sees_the_creators_tasks(self):
		self.as_(CREATOR)
		self.assertEqual(self.ids(api.tasks()), ["TASK-000202"])

	def test_story_lead_sees_own_only(self):
		self.as_(STORY)
		self.assertEqual(self.ids(api.tasks()), ["TASK-000203"])

	def test_all_for_lead_and_founder(self):
		self.as_(LEAD)
		got = self.ids(api.tasks(assignee="all"))
		self.assertEqual(got, ["TASK-000192", "TASK-000193", "TASK-000201", "TASK-000202", "TASK-000203"])
		self.as_(FOUNDER)
		self.assertEqual(self.ids(api.tasks(assignee="all")), got)

	def test_other_person_for_the_lead_and_refused_for_others(self):
		self.as_(LEAD)
		self.assertEqual(self.ids(api.tasks(assignee="reem")), ["TASK-000203"])
		self.assertIsNone(api.tasks(assignee="nobody"))
		self.assertFails("VALIDATION", 422, "assignee")
		self.as_(CREATOR)
		self.assertIsNone(api.tasks(assignee="all"))
		self.assertFails("NOT_PERMITTED", 403)
		self.assertIsNone(api.tasks(assignee="reem"))
		self.assertFails("NOT_PERMITTED", 403)
		self.assertEqual(api.tasks(assignee="kareem")["items"], [])

	def test_status_and_due_before(self):
		self.as_(LEAD)
		self.assertEqual(self.ids(api.tasks(status="done")), ["TASK-000204"])
		self.assertEqual(self.ids(api.tasks(status="all")), ["TASK-000201", "TASK-000204"])
		self.assertEqual(
			self.ids(api.tasks(assignee="all", due_before="2026-11-25")), ["TASK-000201", "TASK-000203"]
		)
		self.assertIsNone(api.tasks(status="weird"))
		self.assertFails("VALIDATION", 422, "status")
		self.assertIsNone(api.tasks(due_before="soon"))
		self.assertFails("VALIDATION", 422, "due_before")

	def test_paging(self):
		self.as_(LEAD)
		first = api.tasks(assignee="all", limit="2")
		self.assertEqual(self.ids(first), ["TASK-000192", "TASK-000193"])
		second = api.tasks(assignee="all", limit="2", after=first["next"])
		self.assertEqual(self.ids(second), ["TASK-000201", "TASK-000202"])
		third = api.tasks(assignee="all", limit="2", after=second["next"])
		self.assertEqual(self.ids(third), ["TASK-000203"])
		self.assertIsNone(third["next"])

	def test_service_and_uploader_refused(self):
		for role in (SERVICE, UPLOADER):
			self.as_(role)
			self.assertIsNone(api.tasks())
			self.assertFails("NOT_PERMITTED", 403)


class TestTaskCreate(TaskBase):
	def create(self, **kw):
		return api.task_create(request_id=self.rid(), **kw)

	def test_create_matches_shape_and_notifies_the_assignee(self):
		self.as_(LEAD)
		out = self.create(
			text="Order ribbons",
			assignee="kareem",
			due="2026-11-28",
			due_time="10:00",
			piece_id="PC-00101",
			note="Pink",
		)
		assert_matches_shape(out, "today.task_create")
		self.assertEqual(
			(out["kind"], out["assignee"]["key"], out["due"], out["due_time"], out["piece_id"], out["note"]),
			("todo", "kareem", "2026-11-28", "10:00", "PC-00101", "Pink"),
		)
		self.assertEqual((out["done"], out["skipped"]), (False, False))
		self.assertEqual(out["sort_order"], 205.0)
		notify.notify.assert_called_once()
		self.assertEqual(notify.notify.call_args.kwargs["route"], f"/today?task={out['id']}")

	def test_creating_for_yourself_does_not_notify(self):
		self.as_(LEAD)
		self.create(text="Mine", assignee="ali")
		notify.notify.assert_not_called()

	def test_prep_needs_a_shoot(self):
		self.assertIsNone(self.create(text="Spoons", kind="prep"))
		self.assertFails("VALIDATION", 422, "shoot_id")
		out = self.create(text="Spoons", kind="prep", shoot_id="SHOOT-0006", assignee_team="creators")
		self.assertEqual(
			(out["kind"], out["shoot_id"], out["assignee_team"]), ("prep", "SHOOT-0006", "creators")
		)

	def test_validation_and_not_found(self):
		for kw, code, status, field in (
			(dict(text=" "), "VALIDATION", 422, "text"),
			(dict(text="x", kind="story"), "VALIDATION", 422, "kind"),
			(dict(text="x", assignee="nobody"), "VALIDATION", 422, "assignee"),
			(dict(text="x", assignee_team="aliens"), "VALIDATION", 422, "assignee_team"),
			(dict(text="x", shoot_id="SHOOT-9999"), "NOT_FOUND", 404, None),
			(dict(text="x", piece_id="PC-9999"), "NOT_FOUND", 404, None),
			(dict(text="x", post_id="SP-9999"), "NOT_FOUND", 404, None),
			(dict(text="x", due_time="late"), "VALIDATION", 422, "due_time"),
		):
			self.assertIsNone(self.create(**kw), kw)
			self.assertFails(code, status, field)

	def test_replay_does_not_duplicate(self):
		rid = self.rid()
		first = api.task_create(text="Once", request_id=rid)
		again = api.task_create(text="Once", request_id=rid)
		self.assertEqual(first, again)
		self.assertEqual(self.site.count("Studio Task", {"text": "Once"}), 1)

	def test_roles_and_shadow(self):
		for role in (CREATOR, STORY, SERVICE):
			self.as_(role)
			self.assertIsNone(self.create(text="x"))
			self.assertFails("NOT_PERMITTED", 403)
		self.site.login("ali@example.test", [LEAD], mode="Shadow")
		self.assertIsNone(self.create(text="x"))
		self.assertFails("SHADOW_MODE", 423)


class TestTaskUpdate(TaskBase):
	def test_update(self):
		out = api.task_update(
			task_id="TASK-000201",
			fields={
				"text": "Send the counts",
				"assignee": "kareem",
				"due": "2026-11-29",
				"due_time": None,
				"note": "Thursday",
				"sort_order": 5,
				"post_id": None,
			},
		)
		assert_matches_shape(out, "today.task_update")
		self.assertEqual(
			(
				out["text"],
				out["assignee"]["key"],
				out["due"],
				out["due_time"],
				out["note"],
				out["sort_order"],
			),
			("Send the counts", "kareem", "2026-11-29", None, "Thursday", 5.0),
		)
		notify.notify.assert_called_once()

	def test_stale(self):
		self.assertIsNone(
			api.task_update(
				task_id="TASK-000201", fields={"text": "x"}, base_modified="2026-11-24T10:00:00+02:00"
			)
		)
		self.assertFails("STALE", 409)
		assert_matches_shape(self.site.error["error"]["current"], "Task")
		self.assertEqual(
			api.task_update(
				task_id="TASK-000201", fields={"text": "ok"}, base_modified="2026-11-24T12:00:00+02:00"
			)["text"],
			"ok",
		)

	def test_validation_and_not_found(self):
		self.assertIsNone(api.task_update(task_id="TASK-9", fields={"text": "x"}))
		self.assertFails("NOT_FOUND", 404)
		self.assertIsNone(api.task_update(task_id="TASK-000201", fields={"done": True}))
		self.assertFails("VALIDATION", 422, "fields")
		self.assertIsNone(api.task_update(task_id="TASK-000201", fields={"text": ""}))
		self.assertFails("VALIDATION", 422, "text")
		self.assertIsNone(api.task_update(task_id="TASK-000201", fields={"due": "never"}))
		self.assertFails("VALIDATION", 422, "due")
		self.assertIsNone(api.task_update(task_id="TASK-000201", fields={"piece_id": "PC-404"}))
		self.assertFails("NOT_FOUND", 404)
		self.assertIsNone(api.task_update(task_id="TASK-000192", fields={"shoot_id": None}))
		self.assertFails("VALIDATION", 422, "shoot_id")
		self.assertIsNone(api.task_update(task_id="TASK-000201", fields={}))
		self.assertFails("VALIDATION", 422, "fields")

	def test_roles_and_shadow(self):
		for role in (CREATOR, STORY, SERVICE):
			self.as_(role)
			self.assertIsNone(api.task_update(task_id="TASK-000201", fields={"text": "x"}))
			self.assertFails("NOT_PERMITTED", 403)
		self.site.login("ali@example.test", [LEAD], mode="Shadow")
		self.assertIsNone(api.task_update(task_id="TASK-000201", fields={"text": "x"}))
		self.assertFails("SHADOW_MODE", 423)


class TestTaskTick(TaskBase):
	def tick(self, task_id, **kw):
		return api.task_tick(task_id=task_id, request_id=self.rid(), **kw)

	def test_lead_ticks_any_task(self):
		self.as_(LEAD)
		out = self.tick("TASK-000203")
		assert_matches_shape(out, "today.task_tick")
		self.assertEqual(
			(out["done"], out["done_by"]["key"], out["done_at"]), (True, "ali", "2026-11-25T15:00:00+02:00")
		)

	def test_creator_ticks_own_and_creators_tasks_only(self):
		self.as_(CREATOR)
		self.assertTrue(self.tick("TASK-000202")["done"])
		self.assertIsNone(self.tick("TASK-000201"))
		self.assertFails("NOT_PERMITTED", 403)
		self.site.add(
			"Studio Task",
			name="TASK-000300",
			kind="todo",
			text="Kareem's",
			assignee="kareem",
			done=0,
			skipped=0,
			sort_order=300,
			archived=0,
			modified=datetime(2026, 11, 24),
		)
		self.assertTrue(self.tick("TASK-000300")["done"])

	def test_story_lead_ticks_own_only(self):
		self.as_(STORY)
		self.assertTrue(self.tick("TASK-000203")["done"])
		self.assertIsNone(self.tick("TASK-000202"))  # a creators task is not the Story Lead's
		self.assertFails("NOT_PERMITTED", 403)

	def test_untick_and_skip(self):
		self.as_(LEAD)
		self.assertTrue(self.tick("TASK-000201")["done"])
		back = self.tick("TASK-000201", done="false")
		self.assertEqual((back["done"], back["done_by"]), (False, None))
		skipped = self.tick("TASK-000201", skipped="true")
		self.assertEqual((skipped["done"], skipped["skipped"]), (False, True))
		self.assertEqual(self.tick("TASK-000201", done="false")["skipped"], False)

	def test_already_done_carries_the_current_task(self):
		self.as_(LEAD)
		self.assertIsNone(self.tick("TASK-000204"))
		self.assertFails("ALREADY_DONE", 409)
		assert_matches_shape(self.site.error["error"]["current"], "Task")
		self.assertTrue(self.site.error["error"]["current"]["done"])
		self.assertIsNone(self.tick("TASK-000201", done="false"))  # nothing to un-tick
		self.assertFails("ALREADY_DONE", 409)

	def test_not_found_replay_roles_shadow(self):
		self.as_(LEAD)
		self.assertIsNone(self.tick("TASK-404"))
		self.assertFails("NOT_FOUND", 404)
		rid = self.rid()
		first = api.task_tick(task_id="TASK-000201", request_id=rid)
		self.assertEqual(
			first, api.task_tick(task_id="TASK-000201", request_id=rid)
		)  # replay: no ALREADY_DONE
		for role in (SERVICE, UPLOADER):
			self.as_(role)
			self.assertIsNone(self.tick("TASK-000203"))
			self.assertFails("NOT_PERMITTED", 403)
		self.site.login("ali@example.test", [LEAD], mode="Shadow")
		self.assertIsNone(self.tick("TASK-000203"))
		self.assertFails("SHADOW_MODE", 423)
