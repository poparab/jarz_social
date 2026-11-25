"""The serializers: DB-shaped rows in, contract shapes out (and the shared formatters)."""

from __future__ import annotations

import unittest
from datetime import date, datetime, time, timedelta

from jarz_social.services.studio import timefmt
from jarz_social.services.studio.wire import actions as wire_actions
from jarz_social.services.studio.wire import (
	claims,
	flavours,
	media,
	moments,
	notifications,
	person,
	rules,
)
from jarz_social.services.studio.wire._fmt import lines, money, text_or_none
from jarz_social.tests.studio._stub import FakeSite
from jarz_social.tests.studio.contract import assert_matches_shape, load_fixture


class TestTimeFormats(unittest.TestCase):
	def test_iso_dt_adds_the_cairo_offset_and_drops_microseconds(self):
		out = timefmt.iso_dt(datetime(2026, 11, 25, 14, 5, 7, 999))
		self.assertEqual(out, "2026-11-25T14:05:07+02:00")
		self.assertIsNone(timefmt.iso_dt(None))
		self.assertIsNone(timefmt.iso_dt(""))

	def test_iso_dt_from_strings_and_aware_values(self):
		self.assertEqual(timefmt.iso_dt("2026-11-25 14:05:00"), "2026-11-25T14:05:00+02:00")
		self.assertEqual(timefmt.iso_dt("2026-11-25T12:05:00+00:00"), "2026-11-25T14:05:00+02:00")

	def test_dates_and_times(self):
		self.assertEqual(timefmt.iso_date(datetime(2026, 11, 25, 1)), "2026-11-25")
		self.assertEqual(timefmt.iso_date("2026-11-25 10:00:00"), "2026-11-25")
		self.assertEqual(timefmt.hhmm(timedelta(hours=7, minutes=30)), "07:30")
		self.assertEqual(timefmt.hhmm(time(23, 0, 5)), "23:00")
		self.assertEqual(timefmt.hhmm("08:00:00"), "08:00")
		self.assertEqual(timefmt.hhmm("9:5"), "09:05")
		self.assertIsNone(timefmt.hhmm(None))

	def test_small_helpers(self):
		self.assertEqual(money(159.6), 160)
		self.assertIsNone(money(None))
		self.assertIsNone(text_or_none("  "))
		self.assertEqual(lines("a\n\n b \n"), ["a", "b"])


class TestMedia(unittest.TestCase):
	def test_video(self):
		out = media.media(
			{
				"name": "MED-000000107", "kind": "video", "thumb_url": "t", "poster_url": "p", "feed_url": None,
				"cdn_url": "https://cdn/x.mp4", "width": 1080, "height": 1920, "duration_s": 24.5,
			}
		)  # fmt: skip
		assert_matches_shape(out, "Media")
		self.assertEqual((out["id"], out["url"], out["feed_url"], out["duration_s"]), ("MED-000000107", "https://cdn/x.mp4", None, 24.5))

	def test_image_has_no_poster_or_duration_and_blank_sizes_are_null(self):
		out = media.media(
			{"name": "MED-1", "kind": "image", "thumb_url": "", "poster_url": "stale", "cdn_url": "u", "width": 0, "height": None, "duration_s": 3}
		)
		assert_matches_shape(out, "Media")
		self.assertEqual((out["thumb_url"], out["poster_url"], out["width"], out["height"], out["duration_s"]), (None, None, None, None, None))


class TestPerson(unittest.TestCase):
	ROW = {
		"person_key": "ali", "full_name": "Ali", "studio_role": "Marketing Lead", "user": "ali@example.test", "must_rate": 1,
		"enabled": 1, "sort_order": None, "quiet_from": timedelta(hours=23), "quiet_to": "07:30:00", "digest_enabled": 0,
		"digest_time": None,
	}  # fmt: skip

	def test_person_and_ref(self):
		out = person.person(self.ROW, ["Studio Founder"])
		assert_matches_shape(out, "Person")
		self.assertEqual((out["has_login"], out["quiet_from"], out["quiet_to"], out["sort_order"], out["actions"]), (True, "23:00", "07:30", 0, ["edit"]))
		assert_matches_shape(person.person_ref(self.ROW), "PersonRef")
		assert_matches_shape(person.claude_ref(), "PersonRef")
		self.assertEqual(person.person({**self.ROW, "user": None}, [])["has_login"], False)
		self.assertEqual(person.person(self.ROW, ["Studio Creator"])["actions"], [])


class TestRule(unittest.TestCase):
	ROW = {"rule_key": "again_max_cpp", "unit": "EGP", "meaning": "m", "default_value": 185, "source": ""}

	def test_current_value_rules(self):
		rows = [
			{"valid_from": "2026-11-01", "value": 100, "archived": 0},
			{"valid_from": date(2026, 11, 13), "value": 190, "archived": 0},
			{"valid_from": "2026-11-20", "value": 999, "archived": 0},  # future
			{"valid_from": "2026-11-14", "value": 555, "archived": 1},  # archived never counts
		]
		self.assertEqual(rules.current(185, rows, "2026-11-15"), (190.0, "2026-11-13"))
		self.assertEqual(rules.current(185, rows, "2026-10-01"), (185.0, None))
		self.assertEqual(rules.current(185, [], "2026-11-15"), (185.0, None))

	def test_shape(self):
		rows = [
			{"valid_from": "2026-11-01", "value": 100, "note": "", "archived": 0},
			{"valid_from": "2026-11-13", "value": 190, "note": "n", "archived": 1},
		]
		out = rules.rule(self.ROW, rows, "2026-11-15", ["Studio Founder"])
		assert_matches_shape(out, "Rule")
		self.assertEqual([v["valid_from"] for v in out["values"]], ["2026-11-13", "2026-11-01"])
		self.assertEqual((out["value"], out["source"], out["actions"]), (100.0, None, ["set"]))


class TestFlavour(unittest.TestCase):
	ROW = {
		"flavour_id": "blueberry-cheesecake", "flavour_name": "Blueberry Cheesecake", "status": "live", "available_from": None,
		"available_to": date(2026, 12, 31), "item_code": "Blueberry", "note": "", "name_keywords": "a\nb", "sort_order": 3,
		"modified": datetime(2026, 11, 18, 10),
	}  # fmt: skip

	def test_shape_and_prices_read_through_price_for(self):
		asked = []

		def price_for(code, size):
			asked.append((code, size))
			return {"Medium": 120.0, "Large": None}[size]

		out = flavours.flavour(self.ROW, price_for, ["Studio Founder"])
		assert_matches_shape(out, "Flavour")
		self.assertEqual(out["prices"], {"medium": 120, "large": None})
		self.assertEqual(asked, [("Blueberry", "Medium"), ("Blueberry", "Large")])
		self.assertEqual((out["available_to"], out["keywords"], out["modified"]), ("2026-12-31", ["a", "b"], "2026-11-18T10:00:00+02:00"))

	def test_no_item_code_no_prices_and_no_price_lookup(self):
		out = flavours.flavour({**self.ROW, "item_code": None}, lambda *a: 1 / 0, [])
		self.assertIsNone(out["prices"])
		self.assertEqual(out["actions"], [])

	def test_ref(self):
		assert_matches_shape(flavours.flavour_ref(self.ROW), "FlavourRef")


class TestClaim(unittest.TestCase):
	def test_matches_fixture_rows(self):
		fx = load_fixture("settings.claims")["items"][0]
		row = {
			"claim_id": fx["id"], "text_en": fx["text_en"], "text_ar": fx["text_ar"], "status": fx["status"],
			"registry_ref": fx["registry_ref"], "synced_at": datetime(2026, 11, 25, 6),
		}  # fmt: skip
		self.assertEqual(claims.claim(row), fx)


class TestMoment(unittest.TestCase):
	ROW = {
		"name": "MOM-00040", "kind": "hero_window", "title": "December", "date": date(2026, 12, 1), "end_date": None,
		"effective_date": date(2026, 12, 3), "offset_days": 5, "note": None, "reveal_time": None, "launch_stage": "teasing",
		"label": "old", "name_rule": 1, "approved_lines": [{"line": "x"}, {"line": ""}], "modified": datetime(2026, 11, 10, 10),
	}  # fmt: skip

	def test_non_launch_hides_launch_fields_and_offset_needs_a_parent(self):
		out = moments.moment(self.ROW, parent=None, roles=["Studio Marketing Lead"])
		assert_matches_shape(out, "Moment")
		self.assertEqual((out["launch_stage"], out["label"], out["name_rule"], out["offset_days"]), (None, None, None, None))
		self.assertEqual((out["approved_lines"], out["actions"]), (["x"], ["edit", "move"]))

	def test_launch_and_parent(self):
		parent = {"name": "MOM-00031", "title": "WIN", "kind": "budget_step", "effective_date": "2026-11-28"}
		out = moments.moment(
			{**self.ROW, "kind": "launch"}, parent=parent, flavour={"id": "f", "name": "F"}, assignee={"key": "a", "full_name": "A"}
		)
		assert_matches_shape(out, "Moment")
		self.assertEqual((out["launch_stage"], out["name_rule"], out["offset_days"], out["parent"]["id"]), ("teasing", True, 5, "MOM-00031"))
		assert_matches_shape(moments.moment_ref(parent), "MomentRef")


class TestNotificationItem(unittest.TestCase):
	def test_matches_fixture(self):
		fx = load_fixture("notifications.list")["items"][0]
		row = {
			"name": "nl0000001", "studio_event": "studio_version_waiting", "subject": "Ready for your approval",
			"email_content": "Pick one: Mango or Pistachio", "link": "/inbox/approve/PC-00188-v1", "document_type": "Studio Version",
			"document_name": "PC-00188-v1", "read": 0, "creation": datetime(2026, 11, 25, 13, 50),
		}  # fmt: skip
		self.assertEqual(notifications.notification_item(row), fx)

	def test_blank_body_doc_and_route_default(self):
		out = notifications.notification_item(
			{"name": "n", "studio_event": "studio_digest", "subject": "s", "email_content": " ", "link": None, "read": 1, "creation": datetime(2026, 11, 25, 8)}
		)
		assert_matches_shape(out, "NotificationItem")
		self.assertEqual((out["body"], out["doctype"], out["docname"], out["route"], out["read"]), (None, None, None, "/today", True))


class TestActions(unittest.TestCase):
	def test_registry_by_role(self):
		F, L, C = ["Studio Founder"], ["Studio Marketing Lead"], ["Studio Creator"]
		self.assertEqual(wire_actions.actions_for("Rule", F), ["set"])
		self.assertEqual(wire_actions.actions_for("Rule", L), [])
		self.assertEqual(wire_actions.actions_for("Flavour", ["System Manager"]), ["edit"])
		self.assertEqual(wire_actions.actions_for("Moment", L), ["edit", "move"])
		self.assertEqual(wire_actions.actions_for("Moment", C), [])
		self.assertEqual(wire_actions.actions_for("Person", F, {}), ["edit"])

	def test_unknown_kind_is_empty_and_groups_can_register(self):
		self.assertEqual(wire_actions.actions_for("Nope", ["Studio Founder"]), [])

		@wire_actions.register("TestKind")
		def _b(roles, obj):
			return ["tick"] if obj.get("open") else []

		try:
			self.assertEqual(wire_actions.actions_for("TestKind", [], {"open": True}), ["tick"])
			self.assertEqual(wire_actions.actions_for("TestKind", [], {}), [])
		finally:
			wire_actions._BUILDERS.pop("TestKind")


if __name__ == "__main__":
	unittest.main()
