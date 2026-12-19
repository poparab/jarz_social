"""settings.requirements, settings.requirement_set and service.requirement_set, the seed, and the controller."""

from __future__ import annotations

import unittest
from datetime import date

from jarz_social.api.studio import service
from jarz_social.api.studio import settings as api
from jarz_social.services.studio import requirements
from jarz_social.tests.studio._service_common import ServiceBase
from jarz_social.tests.studio.contract import assert_matches_shape
from jarz_social.tests.studio.test_api_settings import CREATOR, FOUNDER, LEAD, SERVICE, Base


class Rows(Base):
	def setUp(self):
		super().setUp()
		requirements.clear_cache()
		self.addCleanup(requirements.clear_cache)

	def new(self, **kw):
		args = {"from_stage": "Script", "field": "title_ar", "mode": "Block", "valid_from": "2026-12-20", "request_id": self.rid()}
		args.update(kw)
		return api.requirement_set(**args)


class TestRequirements(Rows):
	def test_the_lead_and_the_bot_read_but_a_creator_does_not(self):
		self.new()
		self.site.login("ali@example.test", [LEAD])
		out = api.requirements()
		assert_matches_shape(out, "settings.requirements")
		self.assertEqual([(r["from_stage"], r["field"], r["mode"], r["archived"]) for r in out], [("Script", "title_ar", "Block", False)])
		self.site.login("bot@example.test", [SERVICE])
		self.assertEqual(len(api.requirements()), 1)
		self.site.login("kareem@example.test", [CREATOR])
		self.assertIsNone(api.requirements())
		self.assertFails("NOT_PERMITTED", 403)

	def test_the_founder_adds_a_row_and_never_deletes_one(self):
		out = self.new(format="reel", use="Feed only", note="Ali asked")
		assert_matches_shape(out, "settings.requirement_set")
		self.assertEqual((out["format"], out["use"], out["valid_from"], out["note"]), ("reel", "Feed only", "2026-12-20", "Ali asked"))
		again = self.new(mode="Warn", field="script")
		self.assertEqual(again["mode"], "Warn")
		self.assertEqual(len(api.requirements()), 2)

	def test_scope_defaults_to_cumulative_and_can_be_entering_only(self):
		self.assertEqual(self.new()["scope"], "From this stage on")
		out = self.new(field="script", scope="Only entering this stage")
		assert_matches_shape(out, "settings.requirement_set")
		self.assertEqual(out["scope"], "Only entering this stage")
		self.assertIsNone(self.new(field="layer", scope="Sometimes"))
		self.assertFails("VALIDATION", 422)

	def test_archive_and_unarchive_by_id_only_and_a_saved_row_is_not_rewritten(self):
		rid = self.new()["id"]
		out = api.requirement_set(requirement_id=rid, archived=True, request_id=self.rid())
		self.assertTrue(out["archived"])
		self.assertEqual(self.site.row("Studio Requirement", rid)["archived"], 1)
		self.assertFalse(api.requirement_set(requirement_id=rid, archived=False, request_id=self.rid())["archived"])
		self.assertEqual(api.requirement_set(requirement_id=rid, note="why", request_id=self.rid())["note"], "why")
		self.assertIsNone(api.requirement_set(requirement_id=rid, mode="Warn", request_id=self.rid()))
		self.assertFails("VALIDATION", 422)
		self.assertEqual(self.site.row("Studio Requirement", rid)["mode"], "Block")
		self.assertIsNone(api.requirement_set(requirement_id=rid, request_id=self.rid()))
		self.assertFails("VALIDATION", 422)
		self.assertIsNone(api.requirement_set(requirement_id="REQ-NOPE", archived=True, request_id=self.rid()))
		self.assertFails("NOT_FOUND", 404)

	def test_refusals(self):
		for kw in ({"from_stage": "Nowhere"}, {"field": "colour"}, {"mode": "Maybe"}, {"format": "gif"}, {"use": "Always"}):
			self.site.response.clear()
			self.assertIsNone(self.new(**kw), kw)
			self.assertFails("VALIDATION", 422)
		for missing in ("from_stage", "field", "mode", "valid_from"):
			self.site.response.clear()
			self.assertIsNone(self.new(**{missing: None}), missing)
			self.assertFails("VALIDATION", 422, missing)
		self.new()
		self.site.response.clear()
		self.assertIsNone(self.new())  # a second active row for the same stage, format, use and field
		self.assertFails("VALIDATION", 422)

	def test_only_the_founder_writes_through_settings_and_not_in_shadow(self):
		self.site.login("ali@example.test", [LEAD])
		self.assertIsNone(self.new())
		self.assertFails("NOT_PERMITTED", 403)
		self.site.response.clear()
		self.site.login("abdelrahman@example.test", [FOUNDER], mode="Shadow")
		self.assertIsNone(self.new())
		self.assertFails("SHADOW_MODE", 423)


class TestSeed(Rows):
	def test_seed_adds_the_ten_rows_once_and_never_touches_an_existing_one(self):
		labels = ["persona", "situation", "layer", "level", "flavours"]
		out = requirements.seed_requirements()
		self.assertEqual(out["created"], labels + labels)
		rows = self.site.rows("Studio Requirement")
		self.assertEqual(
			{(r["stage"], r["mode"], r["scope"], r["valid_from"]) for r in rows},
			{("Script", "Block", "Only entering this stage", date(2026, 12, 19)), ("To shoot", "Warn", "From this stage on", date(2026, 12, 19))},
		)
		self.site.row("Studio Requirement", rows[0]["name"])["archived"] = 1  # the founder archived one
		again = requirements.seed_requirements()
		self.assertEqual((again["created"], len(self.site.rows("Studio Requirement"))), ([], 10))

	def test_an_empty_table_means_the_seed_rows_and_archived_rows_mean_no_requirement(self):
		self.assertEqual(requirements.rows_or_default(), list(requirements.DEFAULT_ROWS))
		self.new(field="persona")
		requirements.clear_cache()
		self.assertEqual([r["field"] for r in requirements.rows_or_default()], ["persona"])


class TestServiceRequirementSet(ServiceBase):
	def call(self, **kw):
		args = {"from_stage": "Script", "field": "script", "mode": "Warn", "valid_from": date(2026, 12, 20), "request_id": f"rq-{self._n}"}
		self._n += 1
		args.update(kw)
		return service.requirement_set(**args)

	def test_the_bot_adds_and_archives_and_a_repeat_is_not_a_second_row(self):
		out = self.call()
		assert_matches_shape(out, "service.requirement_set")
		self.assertEqual((out["field"], out["mode"]), ("script", "Warn"))
		again = self.call()
		self.assertEqual(again["id"], out["id"])
		self.assertEqual(len(self.site.rows("Studio Requirement")), 1)
		done = self.call(requirement_id=out["id"], archived=True, from_stage=None, field=None, mode=None, valid_from=None)
		self.assertTrue(done["archived"])
		self.assertEqual(len(self.site.rows("Studio Requirement")), 1)  # archived, never deleted

	def test_a_person_cannot_call_it_and_a_bad_row_is_refused(self):
		self.assertIsNone(self.call(mode="Maybe"))
		self.assertFails("VALIDATION", 422)
		self.site.login("abdelrahman@example.test", [FOUNDER])
		self.assertIsNone(self.call())
		self.assertFails("NOT_PERMITTED", 403)


class TestController(unittest.TestCase):
	def test_a_requirement_is_never_deleted(self):
		import frappe

		from jarz_social.tests.studio import test_settings_controllers as t  # noqa: F401  (loads the controller stubs)
		from jarz_social.jarz_studio.doctype.studio_requirement.studio_requirement import StudioRequirement

		with self.assertRaises(frappe.ValidationError):
			StudioRequirement.on_trash(object.__new__(StudioRequirement))


if __name__ == "__main__":
	unittest.main()
