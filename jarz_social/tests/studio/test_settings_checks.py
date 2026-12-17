import json
import unittest
from datetime import date

from jarz_social.services.studio import settings_checks as c
from jarz_social.services.studio.common import blank_to_none


class TestPerson(unittest.TestCase):
	def test_key_format_and_immutable(self):
		self.assertEqual(c.check_person_key("abdelrahman"), [])
		self.assertTrue(c.check_person_key("Abdo Mamdouh"))
		self.assertTrue(c.check_person_key("ali", "ali-m"))
		self.assertEqual(c.check_person_key("ali", "ali"), [])

	def test_role_changes_founder(self):
		add, remove = c.role_changes("Founder", ["Studio Creator", "Social Editor", "Desk User"])
		self.assertEqual(add, ["Social Approver", "Studio Founder"])
		self.assertEqual(remove, ["Studio Creator"])

	def test_role_changes_creator_keeps_nothing_else_studio(self):
		add, remove = c.role_changes("Creator", ["Studio Founder", "Studio Service", "Studio Creator"])
		self.assertEqual(add, [])
		self.assertEqual(remove, ["Studio Founder", "Studio Service"])

	def test_role_changes_none_strips_all(self):
		self.assertEqual(c.role_changes(None, ["Studio Story Lead"]), ([], ["Studio Story Lead"]))

	def test_role_changes_also_lead_keeps_both_role_sets(self):
		add, remove = c.role_changes("Story Lead", ["Studio Story Lead"], also_lead=True)
		self.assertEqual((add, remove), (["Social Editor", "Studio Marketing Lead"], []))
		add, remove = c.role_changes("Creator", ["Studio Creator", "Studio Marketing Lead", "Social Editor", "Studio Founder"], also_lead=True)
		self.assertEqual((add, remove), ([], ["Studio Founder"]))

	def test_role_changes_without_also_lead_strips_the_lead_role(self):
		self.assertEqual(c.role_changes("Story Lead", ["Studio Story Lead", "Studio Marketing Lead"]), ([], ["Studio Marketing Lead"]))

	def test_role_changes_also_lead_is_nothing_new_for_founder_or_lead_or_no_role(self):
		self.assertEqual(c.role_changes("Marketing Lead", [], also_lead=True), c.role_changes("Marketing Lead", []))
		self.assertEqual(c.role_changes("Founder", [], also_lead=True), c.role_changes("Founder", []))
		self.assertEqual(c.role_changes(None, ["Studio Marketing Lead"], also_lead=True), ([], ["Studio Marketing Lead"]))

	def test_profile_changes_also_lead_carries_both_profiles(self):
		self.assertEqual(
			c.profile_changes("Creator", ["Jarz POS Manager"], also_lead=True),
			(["Studio Creator", "Studio Marketing Lead"], []),
		)
		self.assertEqual(c.profile_changes("Creator", ["Studio Creator", "Studio Marketing Lead"], also_lead=True), ([], []))
		self.assertEqual(c.profile_changes("Creator", ["Studio Creator", "Studio Marketing Lead"]), ([], ["Studio Marketing Lead"]))
		self.assertEqual(c.profile_changes("Founder", [], also_lead=True), (["Studio Founder"], []))

	def test_profile_changes_adds_the_studio_profile_beside_the_logins_own(self):
		# 8 Dec 2026: a login on "Jarz POS Manager" lost every role added straight to it.
		self.assertEqual(c.profile_changes("Story Lead", ["Jarz POS Manager"]), (["Studio Story Lead"], []))

	def test_profile_changes_swaps_the_studio_profile_and_never_touches_the_others(self):
		self.assertEqual(
			c.profile_changes("Marketing Lead", ["Jarz POS Manager", "Studio Creator"]),
			(["Studio Marketing Lead"], ["Studio Creator"]),
		)

	def test_profile_changes_nothing_to_do_when_already_right(self):
		self.assertEqual(c.profile_changes("Founder", ["Studio Founder", "Accounts"]), ([], []))

	def test_profile_changes_unlink_removes_only_studio_profiles(self):
		self.assertEqual(c.profile_changes(None, ["Jarz POS Manager", "Studio Story Lead"]), ([], ["Studio Story Lead"]))

	def test_every_studio_role_has_a_profile_name(self):
		self.assertEqual(sorted(c.STUDIO_PROFILES), sorted(f"Studio {r}" for r in c.ROLE_MAP))

	def test_founder_remains(self):
		self.assertTrue(c.founder_remains(0, True))
		self.assertTrue(c.founder_remains(1, False))
		self.assertFalse(c.founder_remains(0, False))

	def test_toggles_json(self):
		self.assertEqual(c.check_person_json(""), [])
		self.assertEqual(c.check_person_json(json.dumps({"post_failed": False})), [])
		self.assertTrue(c.check_person_json("{bad"))
		self.assertTrue(c.check_person_json("[1]"))
		self.assertTrue(c.check_person_json(json.dumps({"x": "yes"})))

	def test_digest_default(self):
		self.assertEqual(c.default_digest_time(1, None), "08:00:00")
		self.assertEqual(c.default_digest_time(1, "09:30:00"), "09:30:00")
		self.assertIsNone(c.default_digest_time(0, None))


class TestFlavour(unittest.TestCase):
	T = date(2026, 11, 25)

	def test_ok(self):
		self.assertEqual(c.check_flavour("blueberry-cheesecake", "live", "2026-01-01", None, self.T), [])

	def test_to_before_from(self):
		self.assertTrue(c.check_flavour("a", "seasonal", "2026-12-01", "2026-11-01", self.T))

	def test_live_with_future_from_refused(self):
		errs = c.check_flavour("a", "live", "2026-12-01", None, self.T)
		self.assertTrue(any("coming" in e for e in errs))
		self.assertEqual(c.check_flavour("a", "coming", "2026-12-01", None, self.T), [])

	def test_bad_id_and_status(self):
		self.assertTrue(c.check_flavour("Blue Berry", "live", None, None, self.T))
		self.assertTrue(c.check_flavour("a", "gone", None, None, self.T))


class TestMoment(unittest.TestCase):
	def test_effective_date(self):
		self.assertEqual(c.effective_date("2026-11-01", "2026-12-01", 3), date(2026, 12, 4))
		self.assertEqual(c.effective_date("2026-11-01", "2026-12-01", -2), date(2026, 11, 29))
		self.assertEqual(c.effective_date("2026-11-01", None, 3), date(2026, 11, 1))
		self.assertEqual(c.effective_date("2026-11-01", "2026-12-01", None), date(2026, 11, 1))
		self.assertIsNone(c.effective_date(None, None, None))

	def test_cycle(self):
		parents = {"a": "b", "b": "c", "c": "a"}
		self.assertIsNotNone(c.find_cycle("a", parents.get))
		self.assertIsNone(c.find_cycle("a", {"a": "b", "b": None}.get))
		self.assertIsNotNone(c.find_cycle("a", {"a": "a"}.get))

	def test_launch_needs_flavour_and_date(self):
		self.assertTrue(c.check_moment("launch", "2026-12-01", None, None, []))
		self.assertTrue(c.check_moment("launch", None, None, "mango", []))
		self.assertEqual(c.check_moment("launch", "2026-12-01", None, "mango", []), [])

	def test_one_launch_per_flavour(self):
		self.assertTrue(c.check_moment("launch", "2026-12-01", None, "mango", ["MOM-00001"]))
		self.assertEqual(c.check_moment("launch", "2026-12-01", None, "mango", ["MOM-00001"], archived=True), [])

	def test_hero_window_end(self):
		self.assertTrue(c.check_moment("hero_window", "2026-12-10", "2026-12-01", None, []))
		self.assertEqual(c.check_moment("hero_window", "2026-12-10", "2026-12-12", None, []), [])
		self.assertEqual(c.check_moment("hero_window", "2026-12-10", None, None, []), [])

	def test_kind(self):
		self.assertTrue(c.check_moment("party", None, None, None, []))


class TestClaim(unittest.TestCase):
	def test_ok(self):
		self.assertEqual(c.check_claim("low-sugar", "APPROVED", json.dumps(["low sugar", "سكر قليل"])), [])

	def test_bad(self):
		self.assertTrue(c.check_claim("Low Sugar", "APPROVED", None))
		self.assertTrue(c.check_claim("low-sugar", "MAYBE", None))
		self.assertTrue(c.check_claim("low-sugar", "HOLD", "{x"))
		self.assertTrue(c.check_claim("low-sugar", "HOLD", json.dumps({"a": 1})))
		self.assertTrue(c.check_claim("low-sugar", "HOLD", json.dumps([1])))


class TestMisc(unittest.TestCase):
	def test_blank_to_none(self):
		self.assertIsNone(blank_to_none(""))
		self.assertIsNone(blank_to_none("  "))
		self.assertIsNone(blank_to_none(None))
		self.assertEqual(blank_to_none("cx-203"), "cx-203")
		self.assertEqual(blank_to_none(15), "15")


if __name__ == "__main__":
	unittest.main()
