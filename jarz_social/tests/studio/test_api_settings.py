"""The ``settings`` endpoint group: every endpoint, happy path and refusals, each against its contract shape."""

from __future__ import annotations

import json
import unittest
from datetime import date, datetime
from unittest import mock

from jarz_social.api.studio import settings as api
from jarz_social.services.studio import flavours as flavour_service
from jarz_social.services.studio import rules as rule_service
from jarz_social.services.studio import settings_api
from jarz_social.tests.studio._stub import FakeSite
from jarz_social.tests.studio.contract import assert_error_envelope, assert_matches_shape

FOUNDER, LEAD, CREATOR, STORY, SERVICE, UPLOADER = (
	"Studio Founder", "Studio Marketing Lead", "Studio Creator", "Studio Story Lead", "Studio Service", "Studio Uploader",
)  # fmt: skip
PRICES = {"Blueberry Medium": 120, "Blueberry Large": 160}


class Base(unittest.TestCase):
	def setUp(self):
		self.site = FakeSite(self)
		self.site.login("abdelrahman@example.test", [FOUNDER])
		rule_service.clear_cache()
		p = mock.patch.object(flavour_service, "_lookup_erp_price", side_effect=lambda item: PRICES.get(item))
		p.start()
		self.addCleanup(p.stop)
		self.seed()

	def seed(self):
		s = self.site
		s.tables["Studio Rule"] = []  # these tests list the rules, so they start from an empty table
		s.add("Studio Rule", name="again_max_cpp", rule_key="again_max_cpp", unit="EGP", meaning="Highest cost per purchase.", default_value=185, source="Abdelrahman, 13 Nov 2026")
		s.add("Studio Rule", name="cbo_start", rule_key="cbo_start", unit="EGP", meaning="Daily budget the winners campaign starts at.", default_value=3000, source=None)
		s.add("Studio Rule Value", parent="again_max_cpp", parenttype="Studio Rule", idx=1, valid_from=date(2026, 11, 13), value=190, note=None, archived=0)
		s.add("Studio Flavour", name="blueberry-cheesecake", flavour_id="blueberry-cheesecake", flavour_name="Blueberry Cheesecake", status="live", item_code="Blueberry", name_keywords="blueberry cheesecake\nتوت", sort_order=1, archived=0, modified=datetime(2026, 11, 18, 10, 0))
		s.add("Studio Flavour", name="carrot-cake", flavour_id="carrot-cake", flavour_name="Carrot Cake", status="paused", item_code=None, name_keywords="", sort_order=2, archived=0, modified=datetime(2026, 11, 18, 10, 0))
		s.add("Studio Flavour", name="old", flavour_id="old", flavour_name="Old", status="paused", archived=1)
		for i, (cid, st) in enumerate([("a-claim", "APPROVED"), ("b-claim", "HOLD"), ("c-claim", "APPROVED")]):
			s.add("Studio Claim", name=cid, claim_id=cid, text_en=f"text {i}", text_ar=None if i else "نص", status=st, registry_ref="Registry", synced_at=datetime(2026, 11, 25, 6, 0))
		s.add("Studio Person", name="abdelrahman", person_key="abdelrahman", full_name="Abdelrahman", studio_role="Founder", user="abdelrahman@example.test", must_rate=1, enabled=1, sort_order=0, quiet_from=None, quiet_to=None, digest_enabled=0, digest_time=None)
		s.add("Studio Person", name="ali", person_key="ali", full_name="Ali", studio_role="Marketing Lead", user="ali@example.test", must_rate=1, enabled=1, sort_order=1, quiet_from="23:00:00", quiet_to="07:30:00", digest_enabled=1, digest_time="08:00:00")
		s.add("Studio Person", name="asmaa", person_key="asmaa", full_name="Asmaa", studio_role="Creator", user=None, must_rate=1, enabled=1, sort_order=2)
		s.add("User", name="new@example.test")
		s.add("Studio Moment", name="MOM-00027", kind="launch", title="Mango returns", date=date(2026, 11, 9), effective_date=date(2026, 11, 9), flavour="blueberry-cheesecake", assignee="abdelrahman", launch_stage="live", label="old", name_rule=1, reveal_time="12:00:00", archived=0, modified=datetime(2026, 11, 10, 10, 0))
		s.add("Studio Moment", name="MOM-00031", kind="budget_step", title="WIN step review", date=date(2026, 11, 28), effective_date=date(2026, 11, 28), assignee="abdelrahman", archived=0, modified=datetime(2026, 11, 10, 10, 0))
		s.add("Studio Moment", name="MOM-00040", kind="hero_window", title="December", date=date(2026, 12, 1), effective_date=date(2026, 12, 3), end_date=date(2026, 12, 20), parent_moment="MOM-00031", offset_days=5, archived=0, modified=datetime(2026, 11, 10, 10, 0))
		s.add("Studio Moment", name="MOM-00099", kind="budget_step", title="Archived", effective_date=date(2026, 11, 1), archived=1)
		s.add("Studio Approved Line", parent="MOM-00027", parenttype="Studio Moment", idx=1, line="Mango is back.")

	def rid(self):
		self._n = getattr(self, "_n", 0) + 1
		return f"req-{self._n}"

	def assertFails(self, code, status, field=None):
		self.assertEqual(self.site.response.get("http_status_code"), status)
		assert_error_envelope(self.site.error, code)
		if field:
			self.assertEqual(self.site.error["error"]["field"], field)


class TestReads(Base):
	def test_options(self):
		out = api.options()
		assert_matches_shape(out, "settings.options")
		self.assertEqual(out["lists"]["layers"], ["Hero", "Hub", "Hygiene"])

	def test_rules_shape_values_and_current(self):
		out = api.rules()
		assert_matches_shape(out, "settings.rules")
		by = {r["key"]: r for r in out}
		self.assertEqual([r["key"] for r in out], ["again_max_cpp", "cbo_start"])
		self.assertEqual(by["again_max_cpp"]["value"], 190.0)
		self.assertEqual(by["again_max_cpp"]["value_since"], "2026-11-13")
		self.assertEqual(by["again_max_cpp"]["values"][0]["valid_from"], "2026-11-13")
		self.assertEqual(by["cbo_start"]["value"], 3000.0)
		self.assertIsNone(by["cbo_start"]["value_since"])
		self.assertEqual(by["cbo_start"]["actions"], ["set"])

	def test_rules_search_and_actions_by_role(self):
		self.assertEqual([r["key"] for r in api.rules(q="winners")], ["cbo_start"])
		self.assertEqual([r["key"] for r in api.rules(q="CPP")], ["again_max_cpp"])
		self.site.login("ali@example.test", [LEAD])
		self.assertEqual(api.rules()[0]["actions"], [])

	def test_flavours_shape_prices_and_hidden_archived(self):
		out = api.flavours()
		assert_matches_shape(out, "settings.flavours")
		self.assertEqual([f["id"] for f in out], ["blueberry-cheesecake", "carrot-cake"])
		self.assertEqual(out[0]["prices"], {"medium": 120, "large": 160})
		self.assertEqual(out[0]["keywords"], ["blueberry cheesecake", "توت"])
		self.assertIsNone(out[1]["prices"])
		self.assertEqual(out[0]["actions"], ["edit"])

	def test_claims_page_filter_and_cursor(self):
		first = api.claims(limit="2")
		assert_matches_shape(first, "settings.claims")
		self.assertEqual([c["id"] for c in first["items"]], ["a-claim", "b-claim"])
		self.assertIsNotNone(first["next"])
		second = api.claims(limit=2, after=first["next"])
		self.assertEqual([c["id"] for c in second["items"]], ["c-claim"])
		self.assertIsNone(second["next"])
		only = api.claims(status="APPROVED")
		self.assertEqual([c["id"] for c in only["items"]], ["a-claim", "c-claim"])
		self.assertEqual(only["items"][0]["text_ar"], "نص")
		self.assertIsNone(only["items"][1]["text_ar"])

	def test_claims_bad_status_and_cursor(self):
		self.assertIsNone(api.claims(status="MAYBE"))
		self.assertFails("VALIDATION", 422, "status")
		self.site.response.clear()
		self.assertIsNone(api.claims(after="junk"))
		self.assertFails("VALIDATION", 422, "after")

	def test_moments_shape_hydration_and_filters(self):
		out = api.moments()
		assert_matches_shape(out, "settings.moments")
		self.assertEqual([m["id"] for m in out], ["MOM-00027", "MOM-00031", "MOM-00040"])
		launch, step, hero = out
		self.assertEqual(launch["flavour"], {"id": "blueberry-cheesecake", "name": "Blueberry Cheesecake"})
		self.assertEqual(launch["assignee"], {"key": "abdelrahman", "full_name": "Abdelrahman"})
		self.assertEqual(launch["approved_lines"], ["Mango is back."])
		self.assertEqual(launch["reveal_time"], "12:00")
		self.assertEqual(launch["launch_stage"], "live")
		self.assertIsNone(step["launch_stage"])
		self.assertIsNone(step["name_rule"])
		self.assertEqual(hero["parent"]["id"], "MOM-00031")
		self.assertEqual(hero["offset_days"], 5)
		self.assertEqual(launch["actions"], ["edit", "move"])
		self.assertEqual([m["id"] for m in api.moments(kind="hero_window")], ["MOM-00040"])

	def test_moments_from_to_wire_names(self):
		out = api.moments(**{"from": "2026-11-20", "to": "2026-11-30"})
		self.assertEqual([m["id"] for m in out], ["MOM-00031"])
		self.assertIsNone(api.moments(kind="nope"))
		self.assertFails("VALIDATION", 422, "kind")

	def test_people(self):
		out = api.people()
		assert_matches_shape(out, "settings.people")
		self.assertEqual([p["key"] for p in out], ["abdelrahman", "ali", "asmaa"])
		self.assertTrue(out[0]["has_login"])
		self.assertFalse(out[2]["has_login"])
		self.assertEqual(out[1]["quiet_from"], "23:00")
		self.assertEqual(out[1]["digest_time"], "08:00")

	def test_reads_allowed_for_bot_refused_for_uploader(self):
		self.site.login("bot@example.test", [SERVICE])
		for fn in (api.options, api.rules, api.flavours, api.claims, api.moments, api.people):
			self.site.response.clear()
			self.assertIsNotNone(fn(), fn.__name__)
		self.site.login("robot@example.test", [UPLOADER])
		self.assertIsNone(api.rules())
		self.assertFails("NOT_PERMITTED", 403)


class TestRuleSet(Base):
	def test_adds_dated_value_and_returns_rule(self):
		out = api.rule_set(rule_key="again_max_cpp", value="200", valid_from="2026-11-20", note="raised", request_id="r1")
		assert_matches_shape(out, "settings.rule_set")
		self.assertEqual(out["value"], 200.0)
		self.assertEqual(out["value_since"], "2026-11-20")
		self.assertEqual([v["valid_from"] for v in out["values"]], ["2026-11-20", "2026-11-13"])
		self.assertEqual(out["values"][0]["note"], "raised")

	def test_replay_changes_nothing_second_time(self):
		args = dict(rule_key="cbo_start", value=3750, valid_from="2026-11-28", request_id="r2")
		first = api.rule_set(**args)
		again = api.rule_set(**args)
		self.assertEqual(first, again)
		self.assertEqual(len([r for r in self.site.rows("Studio Rule Value") if r["parent"] == "cbo_start"]), 1)

	def test_future_value_is_not_current_yet(self):
		out = api.rule_set(rule_key="cbo_start", value=3750, valid_from="2999-01-01", request_id="r3")
		self.assertEqual(out["value"], 3000.0)
		self.assertEqual(len(out["values"]), 1)

	def test_refusals(self):
		self.assertIsNone(api.rule_set(rule_key="nope", value=1, valid_from="2026-11-20", request_id="r4"))
		self.assertFails("NOT_FOUND", 404)
		for kwargs, field in (({"value": None, "valid_from": "2026-11-20"}, "value"), ({"value": 1, "valid_from": ""}, "valid_from"),
		                      ({"value": "abc", "valid_from": "2026-11-20"}, "value")):  # fmt: skip
			self.site.response.clear()
			self.assertIsNone(api.rule_set(rule_key="cbo_start", request_id="r5" + field, **kwargs))
			self.assertFails("VALIDATION", 422, field)

	def test_only_founder_and_not_in_shadow(self):
		self.site.login("ali@example.test", [LEAD])
		self.assertIsNone(api.rule_set(rule_key="cbo_start", value=1, valid_from="2026-11-20", request_id="r6"))
		self.assertFails("NOT_PERMITTED", 403)
		self.site.response.clear()
		self.site.login("abdelrahman@example.test", [FOUNDER], mode="Shadow")
		self.assertIsNone(api.rule_set(rule_key="cbo_start", value=1, valid_from="2026-11-20", request_id="r7"))
		self.assertFails("SHADOW_MODE", 423)

	def test_request_id_is_required(self):
		self.assertIsNone(api.rule_set(rule_key="cbo_start", value=1, valid_from="2026-11-20"))
		self.assertFails("VALIDATION", 422, "request_id")


class TestFlavourSet(Base):
	def call(self, **kw):
		kw.setdefault("request_id", self.rid())
		return api.flavour_set(**kw)

	def test_changes_status_dates_keywords(self):
		out = self.call(flavour_id="carrot-cake", status="coming", available_from="2026-12-15", keywords='["carrot", " جزر "]', note="back in Dec")
		assert_matches_shape(out, "settings.flavour_set")
		f = out["flavour"]
		self.assertEqual((f["status"], f["available_from"], f["note"]), ("coming", "2026-12-15", "back in Dec"))
		self.assertEqual(f["keywords"], ["carrot", "جزر"])
		self.assertEqual(out["warnings"], [])

	def test_null_clears_and_unsent_is_kept(self):
		self.call(flavour_id="blueberry-cheesecake", available_to="2026-12-31")
		out = self.call(flavour_id="blueberry-cheesecake", available_to=None, request_id="clear")
		self.assertIsNone(out["flavour"]["available_to"])
		self.assertEqual(out["flavour"]["status"], "live")
		self.assertEqual(out["flavour"]["item_code"], "Blueberry")

	def test_warnings_come_from_registered_providers(self):
		row = {"code": "R2", "severity": "block", "message": "Carrot Cake is paused: 2 planned posts name it.", "post_id": None,
		       "piece_id": "PC-00250", "date": "2026-12-03", "time": None, "channel": "Feed reel", "title": "Carrot day"}  # fmt: skip
		with mock.patch.dict(settings_api._WARNING_PROVIDERS, {"flavour": [lambda name: [row]], "moment": []}):
			out = self.call(flavour_id="carrot-cake", note="x")
		assert_matches_shape(out, "settings.flavour_set")
		self.assertEqual(out["warnings"], [row])

	def test_stale_returns_fresh_flavour(self):
		self.assertIsNone(self.call(flavour_id="carrot-cake", note="x", base_modified="2026-11-17T10:00:00+02:00"))
		self.assertFails("STALE", 409)
		assert_matches_shape(self.site.error["error"]["current"], "Flavour")
		self.site.response.clear()
		self.assertIsNotNone(self.call(flavour_id="carrot-cake", note="y", base_modified="2026-11-18T10:00:00+02:00"))

	def test_refusals(self):
		self.assertIsNone(self.call(flavour_id="nope", note="x"))
		self.assertFails("NOT_FOUND", 404)
		self.site.response.clear()
		self.assertIsNone(self.call(flavour_id="carrot-cake", status="maybe"))
		self.assertFails("VALIDATION", 422, "status")
		self.site.response.clear()
		self.assertIsNone(self.call(flavour_id="carrot-cake", keywords='"text"'))
		self.assertFails("VALIDATION", 422, "keywords")
		self.site.response.clear()
		self.site.login("ali@example.test", [LEAD])
		self.assertIsNone(self.call(flavour_id="carrot-cake", note="x"))
		self.assertFails("NOT_PERMITTED", 403)

	def test_controller_refusal_reaches_the_client_as_validation(self):
		def refuse(doc):
			import frappe

			frappe.throw("A flavour with a future 'Out from' date is not live yet.", frappe.ValidationError)

		self.site.validators["Studio Flavour"] = refuse
		self.assertIsNone(self.call(flavour_id="carrot-cake", status="live"))
		self.assertFails("VALIDATION", 422)


class TestMomentSet(Base):
	def call(self, **kw):
		kw.setdefault("request_id", self.rid())
		return api.moment_set(**kw)

	def test_create(self):
		out = self.call(kind="launch", title="Mango Kunafa", date="2026-12-05", flavour_id="blueberry-cheesecake", assignee="ali",
		                approved_lines='["Line one", "Line two"]', reveal_time="12:00", name_rule=True)  # fmt: skip
		assert_matches_shape(out, "settings.moment_set")
		m = out["moment"]
		self.assertTrue(m["id"].startswith("MOM-"))
		self.assertEqual(m["approved_lines"], ["Line one", "Line two"])
		self.assertEqual(m["flavour"]["id"], "blueberry-cheesecake")
		self.assertEqual(m["assignee"]["key"], "ali")
		self.assertEqual(m["reveal_time"], "12:00")
		self.assertTrue(m["name_rule"])

	def test_move_changes_date_and_parent(self):
		out = self.call(moment_id="MOM-00031", date="2026-11-30", note="moved")
		assert_matches_shape(out, "settings.moment_set")
		self.assertEqual(out["moment"]["date"], "2026-11-30")
		self.assertEqual(out["moment"]["note"], "moved")
		pinned = self.call(moment_id="MOM-00027", parent_moment_id="MOM-00031", offset_days="2")
		self.assertEqual(pinned["moment"]["parent"]["id"], "MOM-00031")
		self.assertEqual(pinned["moment"]["offset_days"], 2)

	def test_warnings_from_providers(self):
		row = {"code": "R9", "severity": "warn", "message": "Moved past a post.", "post_id": None, "piece_id": None,
		       "date": None, "time": None, "channel": None, "title": None}  # fmt: skip
		with mock.patch.dict(settings_api._WARNING_PROVIDERS, {"flavour": [], "moment": [lambda name: [row]]}):
			out = self.call(moment_id="MOM-00031", note="again")
		self.assertEqual(out["warnings"], [row])
		assert_matches_shape(out, "settings.moment_set")

	def test_lead_may_founder_may_creator_may_not(self):
		self.site.login("ali@example.test", [LEAD])
		self.assertIsNotNone(self.call(moment_id="MOM-00031", note="lead"))
		self.site.login("k@example.test", [CREATOR])
		self.site.response.clear()
		self.assertIsNone(self.call(moment_id="MOM-00031", note="creator"))
		self.assertFails("NOT_PERMITTED", 403)

	def test_refusals(self):
		self.assertIsNone(self.call(moment_id="MOM-99999", note="x"))
		self.assertFails("NOT_FOUND", 404)
		for kw, field in (({"title": "x"}, "kind"), ({"kind": "launch"}, "title"), ({"kind": "party", "title": "x"}, "kind"),
		                  ({"kind": "launch", "title": "x", "flavour_id": "ghost"}, "flavour_id"),
		                  ({"moment_id": "MOM-00031", "parent_moment_id": "ghost"}, "parent_moment_id"),
		                  ({"moment_id": "MOM-00031", "approved_lines": "[1]"}, "approved_lines")):  # fmt: skip
			self.site.response.clear()
			self.assertIsNone(self.call(**kw), kw)
			self.assertFails("VALIDATION", 422, field)

	def test_stale_returns_fresh_moment(self):
		self.assertIsNone(self.call(moment_id="MOM-00031", note="x", base_modified="2026-11-01T10:00:00+02:00"))
		self.assertFails("STALE", 409)
		assert_matches_shape(self.site.error["error"]["current"], "Moment")

	def test_shadow(self):
		self.site.login("abdelrahman@example.test", [FOUNDER], mode="Shadow")
		self.assertIsNone(self.call(moment_id="MOM-00031", note="x"))
		self.assertFails("SHADOW_MODE", 423)


class TestPersonSet(Base):
	def call(self, **kw):
		kw.setdefault("request_id", self.rid())
		return api.person_set(**kw)

	def test_changes_fields(self):
		out = self.call(person_key="asmaa", fields='{"full_name": "Asmaa M", "user": "new@example.test", "enabled": false, "sort_order": "5", "must_rate": false}')
		assert_matches_shape(out, "settings.person_set")
		self.assertEqual((out["full_name"], out["user"], out["has_login"], out["enabled"], out["sort_order"], out["must_rate"]),
		                 ("Asmaa M", "new@example.test", True, False, 5, False))  # fmt: skip
		self.assertEqual(out["actions"], ["edit"])

	def test_real_object_fields_and_clearing_user(self):
		out = self.call(person_key="ali", fields={"user": None, "studio_role": "Creator"})
		self.assertIsNone(out["user"])
		self.assertEqual(out["studio_role"], "Creator")

	def test_refusals(self):
		cases = [({"person_key": "ghost", "fields": {"enabled": 1}}, "NOT_FOUND", 404, None),
		         ({"person_key": "ali", "fields": {"quiet_from": "01:00"}}, "VALIDATION", 422, "fields"),
		         ({"person_key": "ali", "fields": {}}, "VALIDATION", 422, "fields"),
		         ({"person_key": "ali", "fields": {"studio_role": "Boss"}}, "VALIDATION", 422, "fields"),
		         ({"person_key": "ali", "fields": {"user": "ghost@example.test"}}, "VALIDATION", 422, "fields"),
		         ({"person_key": "ali", "fields": "[1]"}, "VALIDATION", 422, "fields")]  # fmt: skip
		for kw, code, status, field in cases:
			self.site.response.clear()
			self.assertIsNone(self.call(**kw), kw)
			self.assertFails(code, status, field)

	def test_founder_only(self):
		self.site.login("ali@example.test", [LEAD])
		self.assertIsNone(self.call(person_key="ali", fields={"enabled": 1}))
		self.assertFails("NOT_PERMITTED", 403)


class TestMyNotifications(Base):
	def test_read_for_person_with_events(self):
		self.site.login("ali@example.test", [LEAD])
		out = api.my_notifications()
		assert_matches_shape(out, "settings.my_notifications")
		self.assertEqual((out["quiet_from"], out["quiet_to"], out["digest_enabled"], out["digest_time"]), ("23:00", "07:30", True, "08:00"))
		self.assertIn("post_failed", [e["event"] for e in out["events"]])
		self.assertNotIn("version_waiting", [e["event"] for e in out["events"]])

	def test_founder_hears_about_versions(self):
		self.assertIn("version_waiting", [e["event"] for e in api.my_notifications()["events"]])

	def test_login_without_person_gets_empty_prefs(self):
		self.site.login("nobody@example.test", [CREATOR])
		out = api.my_notifications()
		assert_matches_shape(out, "settings.my_notifications")
		self.assertEqual((out["quiet_from"], out["digest_enabled"], out["events"]), (None, False, []))

	def test_set_and_clear(self):
		self.site.login("ali@example.test", [LEAD])
		out = api.set_my_notifications(quiet_from="22:00", quiet_to="06:30", digest_enabled="false")
		assert_matches_shape(out, "settings.set_my_notifications")
		self.assertEqual((out["quiet_from"], out["quiet_to"], out["digest_enabled"]), ("22:00", "06:30", False))
		self.assertEqual(out["digest_time"], "08:00")  # untouched
		cleared = api.set_my_notifications(quiet_from=None, quiet_to=None)
		self.assertEqual((cleared["quiet_from"], cleared["quiet_to"]), (None, None))

	def test_digest_on_gets_default_time(self):
		self.site.login("abdelrahman@example.test", [FOUNDER])
		out = api.set_my_notifications(digest_enabled=True)
		self.assertEqual((out["digest_enabled"], out["digest_time"]), (True, "08:00"))
		out = api.set_my_notifications(digest_time="09:15")
		self.assertEqual(out["digest_time"], "09:15")

	def test_refusals(self):
		self.site.login("ali@example.test", [LEAD])
		self.assertIsNone(api.set_my_notifications(quiet_from="22:00", quiet_to=None))
		self.assertFails("VALIDATION", 422, "quiet_to")
		self.site.response.clear()
		self.assertIsNone(api.set_my_notifications(quiet_from="late"))
		self.assertFails("VALIDATION", 422, "quiet_from")
		self.site.response.clear()
		self.site.login("nobody@example.test", [CREATOR])
		self.assertIsNone(api.set_my_notifications(digest_enabled=True))
		self.assertFails("VALIDATION", 422)
		self.site.response.clear()
		self.site.login("bot@example.test", [SERVICE])
		self.assertIsNone(api.my_notifications())
		self.assertFails("NOT_PERMITTED", 403)
		self.site.response.clear()
		self.site.login("ali@example.test", [LEAD], mode="Shadow")  # personal: allowed in Shadow (contract v1.5)
		self.assertTrue(api.set_my_notifications(digest_enabled=True)["digest_enabled"])


if __name__ == "__main__":
	unittest.main()
