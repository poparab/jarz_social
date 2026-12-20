"""The ``session`` and ``notifications`` endpoint groups, ``notify`` and the vendored contract helper."""

from __future__ import annotations

import json
import unittest
from datetime import datetime
from unittest import mock

import frappe

from jarz_social.api.studio import notifications as notif_api
from jarz_social.api.studio import session as session_api
from jarz_social.services.studio import notify
from jarz_social.tests.studio import contract
from jarz_social.tests.studio._stub import FakeSite
from jarz_social.tests.studio.contract import (
	assert_error_envelope,
	assert_matches_shape,
	load_fixture,
)

FOUNDER, LEAD, CREATOR, STORY, SERVICE, UPLOADER = (
	"Studio Founder", "Studio Marketing Lead", "Studio Creator", "Studio Story Lead", "Studio Service", "Studio Uploader",
)  # fmt: skip


class TestSession(unittest.TestCase):
	def setUp(self):
		self.site = FakeSite(self)
		s = self.site
		s.add("Studio Person", name="abdelrahman", person_key="abdelrahman", full_name="Abdelrahman", studio_role="Founder", user="a@x.test")
		s.add("Studio Person", name="ali", person_key="ali", full_name="Ali", studio_role="Marketing Lead", user="ali@x.test")
		s.add("Studio Person", name="kareem", person_key="kareem", full_name="Kareem", studio_role="Creator", user="k@x.test")
		s.add("Studio Person", name="reem", person_key="reem", full_name="Reem", studio_role="Story Lead", user="r@x.test")
		s.add("User", name="bot@x.test", full_name="studio-bot")

	def me_for(self, user, roles, mode="Live"):
		self.site.login(user, roles, mode)
		return session_api.me()

	def test_me_matches_the_contract_for_each_role_and_its_fixture_nav(self):
		cases = [
			("a@x.test", [FOUNDER, "Desk User"], "me.founder"),
			("ali@x.test", [LEAD], "me.lead"),
			("k@x.test", [CREATOR], "me.creator"),
			("r@x.test", [STORY], "me.story"),
		]
		for user, roles, fixture in cases:
			out = self.me_for(user, roles)
			assert_matches_shape(out, "session.me")
			want = load_fixture(fixture)
			strip = lambda nav: [(n["key"], n["label"], n["route"], n["in_bar"]) for n in nav]  # noqa: E731
			self.assertEqual(strip(out["nav"]), strip(want["nav"]), fixture)
			self.assertEqual((out["studio_role"], out["home_route"], out["roles"][0]), (want["studio_role"], "/today", want["roles"][0]))
			self.assertEqual(out["person"]["key"], want["person"]["key"])

	def test_old_fields_stay(self):
		out = self.me_for("a@x.test", [FOUNDER, CREATOR, "Guest"], mode="Shadow")
		self.assertEqual(out["roles"], [FOUNDER, CREATOR])
		self.assertTrue(out["is_founder"])
		self.assertEqual((out["user"], out["mode"], out["full_name"]), ("a@x.test", "Shadow", "Abdelrahman"))

	def test_bot_has_no_person_and_no_nav(self):
		out = self.me_for("bot@x.test", [SERVICE])
		assert_matches_shape(out, "session.me")
		self.assertEqual((out["person"], out["nav"], out["roles"], out["full_name"]), (None, [], [SERVICE], "studio-bot"))

	def test_moderator_and_roleless_get_empty_roles_not_an_error(self):
		out = self.me_for("a@x.test", ["Studio Moderator"])
		assert_matches_shape(out, "session.me")
		self.assertEqual((out["nav"], out["is_founder"]), ([], False))
		self.assertEqual(self.me_for("a@x.test", ["Desk User"])["roles"], [])

	def test_guest_is_unauthenticated(self):
		self.site.login("Guest", ["Guest"])
		self.assertIsNone(session_api.me())
		self.assertEqual(self.site.response["http_status_code"], 401)

	def test_me_has_the_csrf_token_of_a_cookie_session(self):
		self.site.login("ali@x.test", [LEAD])
		fake = mock.MagicMock()
		fake.get_csrf_token.return_value = "tok-123"
		with mock.patch.dict("sys.modules", {"frappe.sessions": fake}), mock.patch.object(frappe, "get_request_header", lambda key, default=None: None, create=True):
			out = session_api.me()
		self.assertEqual(out["csrf_token"], "tok-123")
		assert_matches_shape(out, "session.me")

	def test_csrf_token_is_null_for_an_api_key_request_and_for_guest(self):
		fake = mock.MagicMock()
		fake.get_csrf_token.return_value = "tok-123"
		self.site.login("ali@x.test", [LEAD])
		with mock.patch.dict("sys.modules", {"frappe.sessions": fake}), mock.patch.object(frappe, "get_request_header", lambda key, default=None: "token k:s", create=True):
			out = session_api.me()
			self.assertIsNone(out["csrf_token"])
			assert_matches_shape(out, "session.me")
			fake.get_csrf_token.assert_not_called()
			self.site.login("Guest", ["Guest"])
			from jarz_social.services.studio import session as svc

			self.assertIsNone(svc.csrf_token())
			fake.get_csrf_token.assert_not_called()

	def test_help_seen_remembers_and_dedupes(self):
		self.site.login("a@x.test", [FOUNDER])
		assert_matches_shape(session_api.help_seen(key="help_today"), "session.help_seen")
		session_api.help_seen(key="walkthrough_founder")
		out = session_api.help_seen(key="help_today")
		self.assertEqual(out, {"seen_help": ["help_today", "walkthrough_founder"]})
		self.assertEqual(session_api.me()["seen_help"], ["help_today", "walkthrough_founder"])
		self.site.login("ali@x.test", [LEAD])
		self.assertEqual(session_api.me()["seen_help"], [])

	def test_help_seen_refusals(self):
		self.site.login("a@x.test", [FOUNDER])
		for bad in ("", "Has Space", "x" * 65, "a-b"):
			self.site.response.clear()
			self.assertIsNone(session_api.help_seen(key=bad))
			assert_error_envelope(self.site.error, "VALIDATION")
			self.assertEqual(self.site.error["error"]["field"], "key")
		self.site.response.clear()
		self.site.login("bot@x.test", [SERVICE])
		self.assertIsNone(session_api.help_seen(key="help_today"))
		assert_error_envelope(self.site.error, "NOT_PERMITTED")
		self.site.response.clear()
		self.site.login("a@x.test", [FOUNDER], mode="Shadow")  # personal: allowed in Shadow (contract v1.5)
		self.assertEqual(session_api.help_seen(key="help_today"), {"seen_help": ["help_today"]})


class TestNotificationsApi(unittest.TestCase):
	def setUp(self):
		self.site = FakeSite(self)
		self.site.login("a@x.test", [FOUNDER])
		s = self.site
		for i in range(5):
			s.add("Notification Log", name=f"nl{i}", for_user="a@x.test", studio_event="studio_version_waiting", subject=f"S{i}", email_content="body",
			      link=f"/inbox/approve/PC-{i}", document_type="Studio Version", document_name=f"PC-{i}", read=1 if i == 0 else 0,
			      creation=datetime(2026, 11, 25, 10, i))  # fmt: skip
		s.add("Notification Log", name="other-user", for_user="ali@x.test", studio_event="studio_digest", subject="x", read=0, creation=datetime(2026, 11, 25, 11))
		s.add("Notification Log", name="core", for_user="a@x.test", studio_event=None, subject="Core mention", read=0, creation=datetime(2026, 11, 25, 12))

	def test_list_newest_first_only_mine_and_only_studio(self):
		out = notif_api.list()
		assert_matches_shape(out, "notifications.list")
		self.assertEqual([i["id"] for i in out["items"]], ["nl4", "nl3", "nl2", "nl1", "nl0"])
		self.assertEqual(out["items"][0]["event"], "studio_version_waiting")
		self.assertEqual((out["items"][4]["read"], out["items"][0]["read"]), (True, False))

	def test_paging_and_unread_only(self):
		first = notif_api.list(limit="2")
		self.assertEqual([i["id"] for i in first["items"]], ["nl4", "nl3"])
		second = notif_api.list(limit=2, after=first["next"])
		self.assertEqual([i["id"] for i in second["items"]], ["nl2", "nl1"])
		third = notif_api.list(limit=2, after=second["next"])
		self.assertEqual(([i["id"] for i in third["items"]], third["next"]), (["nl0"], None))
		unread = notif_api.list(unread_only="true")
		self.assertEqual([i["id"] for i in unread["items"]], ["nl4", "nl3", "nl2", "nl1"])

	def test_unread_count(self):
		out = notif_api.unread_count()
		assert_matches_shape(out, "notifications.unread_count")
		self.assertEqual(out, {"unread": 4})

	def test_mark_read_ids_and_all(self):
		out = notif_api.mark_read(ids='["nl1", "nl2"]')
		assert_matches_shape(out, "notifications.mark_read")
		self.assertEqual(out, {"unread": 2})
		self.assertEqual(notif_api.mark_read(**{"all": "true"}), {"unread": 0})
		self.assertEqual(self.site.row("Notification Log", "other-user")["read"], 0)  # never someone else's
		self.assertEqual(self.site.row("Notification Log", "core")["read"], 0)  # never a core notification

	def test_mark_read_refusals(self):
		self.assertIsNone(notif_api.mark_read())
		assert_error_envelope(self.site.error, "VALIDATION")
		self.site.response.clear()
		self.assertIsNone(notif_api.mark_read(ids=["nl1", "other-user"]))
		assert_error_envelope(self.site.error, "NOT_FOUND")
		self.assertEqual(self.site.row("Notification Log", "nl1")["read"], 0)
		self.site.response.clear()
		self.assertIsNone(notif_api.mark_read(ids="oops"))
		self.assertEqual(self.site.error["error"]["field"], "ids")
		self.site.response.clear()
		self.site.login("a@x.test", [FOUNDER], mode="Shadow")
		self.assertEqual(notif_api.mark_read(ids=["nl1"]), {"unread": 3})  # personal: allowed in Shadow (contract v1.5)
		self.assertEqual(notif_api.unread_count(), {"unread": 3})

	def test_roles(self):
		self.site.login("bot@x.test", [SERVICE])
		for fn in (notif_api.list, notif_api.unread_count):
			self.site.response.clear()
			self.assertIsNone(fn())
			assert_error_envelope(self.site.error, "NOT_PERMITTED")
		for role in (LEAD, CREATOR, STORY):
			self.site.login("a@x.test", [role])
			self.site.response.clear()
			self.assertIsNotNone(notif_api.unread_count())


class TestNotify(unittest.TestCase):
	def setUp(self):
		self.site = FakeSite(self)

	def rows(self):
		return self.site.rows("Notification Log")

	def test_writes_a_row_per_user_with_event_and_route(self):
		names = notify.notify("version_waiting", ["a@x.test", "ali@x.test"], "Ready for your approval", "Pick one", ("Studio Version", "PC-1-v1"), "/inbox/approve/PC-1-v1")
		self.assertEqual(len(names), 2)
		row = self.rows()[0]
		self.assertEqual((row["studio_event"], row["link"], row["for_user"], row["subject"], row["email_content"]),
		                 ("studio_version_waiting", "/inbox/approve/PC-1-v1", "a@x.test", "Ready for your approval", "Pick one"))  # fmt: skip
		self.assertEqual((row["document_type"], row["document_name"]), ("Studio Version", "PC-1-v1"))

	def test_item_written_by_notify_matches_the_contract(self):
		notify.notify("decision_waiting", "a@x.test", "A decision is waiting", "Raise the step?", ("Studio Decision", "DEC-7"), "/inbox/decisions/DEC-7")
		fields = ["name", "studio_event", "subject", "email_content", "link", "document_type", "document_name", "read", "creation"]
		from jarz_social.services.studio.wire import notifications as wire

		item = wire.notification_item(frappe.get_all("Notification Log", fields=fields)[0])
		assert_matches_shape(item, "NotificationItem")
		self.assertEqual((item["event"], item["route"], item["docname"]), ("studio_decision_waiting", "/inbox/decisions/DEC-7", "DEC-7"))

	def test_deduped_per_user_document_event_and_day(self):
		args = ("a@x.test", "T", "B", ("Studio Version", "PC-1-v1"), "/r")
		notify.notify("version_waiting", *args)
		self.assertEqual(notify.notify("version_waiting", *args), [])
		self.assertEqual(len(self.rows()), 1)
		self.assertEqual(len(notify.notify("version_waiting", "ali@x.test", "T", "B", ("Studio Version", "PC-1-v1"), "/r")), 1)
		self.assertEqual(len(notify.notify("version_waiting", "a@x.test", "T", "B", ("Studio Version", "PC-2-v1"), "/r")), 1)
		self.assertEqual(len(notify.notify("sent_back", "a@x.test", "T", "B", ("Studio Version", "PC-1-v1"), "/r")), 1)
		self.site.clock = datetime(2026, 11, 26, 9, 0)  # next day
		self.assertEqual(len(notify.notify("version_waiting", *args)), 1)
		self.assertEqual(len(self.rows()), 5)

	def test_without_a_document(self):
		self.assertEqual(len(notify.notify("digest", "a@x.test", "Digest", "x", None, "/today")), 1)
		self.assertEqual(notify.notify("digest", "a@x.test", "Digest", "x", None, "/today"), [])
		self.assertIsNone(self.rows()[0]["document_type"])

	def test_accepts_legacy_and_prefixed_names_and_dedupes_across_them(self):
		notify.notify(notify.APPROVE_WAITING, "a@x.test", "T", "", ("D", "n"), "/r")
		self.assertEqual(self.rows()[0]["studio_event"], "studio_version_waiting")
		self.assertEqual(notify.notify("studio_version_waiting", "a@x.test", "T", "", ("D", "n"), "/r"), [])

	def test_blank_and_duplicate_users_are_skipped(self):
		self.assertEqual(len(notify.notify("digest", ["a@x.test", "", None, "a@x.test"], "T")), 1)
		self.assertEqual(notify.notify("digest", None, "T"), [])

	def test_never_raises_into_the_caller(self):
		self.assertEqual(notify.notify("not_an_event", "a@x.test", "T"), [])
		with mock.patch.object(frappe, "get_doc", side_effect=RuntimeError("db down")):
			self.assertEqual(notify.notify("digest", ["a@x.test", "b@x.test"], "T"), [])
		self.assertTrue(frappe.log_error.called)
		with mock.patch.object(frappe.db, "exists", side_effect=RuntimeError("boom")):
			self.assertEqual(notify.notify("digest", "a@x.test", "T"), [])

	def test_one_failing_user_does_not_stop_the_others(self):
		real = frappe.get_doc

		def flaky(arg, *a):
			if isinstance(arg, dict) and arg.get("for_user") == "bad@x.test":
				raise RuntimeError("no")
			return real(arg, *a)

		with mock.patch.object(frappe, "get_doc", side_effect=flaky):
			names = notify.notify("digest", ["bad@x.test", "ok@x.test"], "T")
		self.assertEqual(len(names), 1)
		self.assertEqual(self.rows()[0]["for_user"], "ok@x.test")

	def test_every_contract_event_is_known_and_has_a_label(self):
		for code in ("version_waiting", "decision_waiting", "sent_back", "rated", "commented", "assigned", "shoot_tomorrow", "ready_to_post",
		             "post_published", "post_failed", "post_blocked", "job_failed", "paid_due", "read_due", "waited_too_long", "digest"):  # fmt: skip
			self.assertEqual(notify.wire_event(code), "studio_" + code)
			self.assertTrue(notify.CONTRACT_EVENTS[code][0])
		push_events = {ex["event"] for ex in load_fixture("push.payloads")}
		self.assertTrue(push_events <= {"studio_" + c for c in notify.CONTRACT_EVENTS} | {c for c in notify.CONTRACT_EVENTS}, push_events)


class TestContractHelper(unittest.TestCase):
	def test_version_stamp(self):
		self.assertEqual(contract.CONTRACT_VERSION, "1.19")

	def test_every_vendored_fixture_matches_its_shape(self):
		names = sorted(p.stem for p in contract.FIXTURES.glob("*.json"))
		self.assertGreater(len(names), 20)
		for stem in names:
			if stem in ("errors", "push.payloads"):
				continue
			key = stem if stem in contract.ENDPOINTS else ".".join(stem.split(".")[:2])
			typ = {"me": "Me"}.get(stem.split(".")[0]) or contract.VARIANT_TYPES.get(stem) or key
			assert_matches_shape(load_fixture(stem), typ)

	def test_catches_missing_unknown_wrong_type_enum_and_null(self):
		good = load_fixture("settings.people")[0]
		assert_matches_shape(good, "Person")
		for label, mutate in (
			("missing key", lambda d: d.pop("key")),
			("unknown key", lambda d: d.update(extra=1)),
			("wrong type", lambda d: d.update(sort_order="0")),
			("bad enum", lambda d: d.update(studio_role="Boss")),
			("bad null", lambda d: d.update(full_name=None)),
			("bad time", lambda d: d.update(quiet_from="7:30am")),
			("bool as int", lambda d: d.update(enabled=1)),
		):
			bad = json.loads(json.dumps(good))
			mutate(bad)
			with self.assertRaises(AssertionError, msg=label):
				assert_matches_shape(bad, "Person")

	def test_page_and_list_types_and_envelope(self):
		assert_matches_shape({"items": [], "next": None}, "Page<Claim>")
		with self.assertRaises(AssertionError):
			assert_matches_shape({"items": []}, "Page<Claim>")
		assert_matches_shape([], "[Rule]")
		with self.assertRaises(AssertionError):
			assert_error_envelope({"error": {"code": "VALIDATION", "message": "m", "field": None, "problems": None, "current": None}}, "STALE")


if __name__ == "__main__":
	unittest.main()
