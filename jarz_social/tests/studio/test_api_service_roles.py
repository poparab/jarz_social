"""``service`` group: who may call it, Shadow mode, and what the bot can never do (API_CONTRACT 3.18)."""

from __future__ import annotations

import unittest

from jarz_social.api.studio import decisions, ideas, service, settings
from jarz_social.tests.studio._service_common import ServiceBase
from jarz_social.tests.studio.contract import ENDPOINTS

SERVICE_FUNCTIONS = sorted(k.split(".", 1)[1] for k in ENDPOINTS if k.startswith("service."))
PEOPLE = ("abdelrahman", "ali", "kareem", "reem")


class TestRoles(ServiceBase):
	def test_the_group_has_all_19_contract_functions(self):
		self.assertEqual(len(SERVICE_FUNCTIONS), 19)
		for name in SERVICE_FUNCTIONS:
			self.assertTrue(callable(getattr(service, name)), name)

	def test_every_person_is_refused_every_function(self):
		for who in PEOPLE:
			self.person(who)
			for name in SERVICE_FUNCTIONS:
				with self.subTest(who=who, fn=name):
					self.site.response.clear()
					self.assertIsNone(getattr(service, name)(request_id="x"))
					self.assertFails("NOT_PERMITTED", 403)

	def test_a_moderator_and_a_guest_are_refused(self):
		self.site.login("mod@jarz.test", ["Studio Moderator"])
		self.assertIsNone(service.task_create(text="x", request_id="x"))
		self.assertFails("NOT_PERMITTED", 403)
		self.site.login("Guest", [])
		self.site.response.clear()
		self.assertIsNone(service.task_create(text="x", request_id="x"))
		self.assertFails("UNAUTHENTICATED", 401)

	def test_the_uploader_may_only_call_version_add(self):
		self.robot()
		for name in SERVICE_FUNCTIONS:
			if name == "version_add":
				continue
			with self.subTest(fn=name):
				self.site.response.clear()
				self.assertIsNone(getattr(service, name)(request_id="x"))
				self.assertFails("NOT_PERMITTED", 403)

	def test_every_write_is_refused_in_shadow_mode(self):
		self.shadow()
		for name in SERVICE_FUNCTIONS:
			with self.subTest(fn=name):
				self.site.response.clear()
				self.assertIsNone(getattr(service, name)(request_id="x"))
				self.assertFails("SHADOW_MODE", 423)

	def test_every_function_needs_a_request_id_but_claims_sync(self):
		for name in SERVICE_FUNCTIONS:
			if name == "claims_sync":
				continue
			with self.subTest(fn=name):
				self.site.response.clear()
				self.assertIsNone(getattr(service, name)())
				self.assertFails("VALIDATION", 422, "request_id")

	def test_the_same_request_id_with_other_values_is_refused(self):
		first = service.task_create(text="Ring the printer", request_id="same")
		self.assertIsNotNone(first)
		self.site.response.clear()
		self.assertIsNone(service.task_create(text="Another ask", request_id="same"))
		self.assertFails("VALIDATION", 422, "request_id")


class TestTheBotCannotDecide(ServiceBase):
	"""The founder's acts, tried as the bot, through the other groups and through this one."""

	def test_the_bot_cannot_answer_keep_drop_or_set_a_rule_in_the_app_groups(self):
		for fn, kw in (
			(decisions.answer, {"decision_id": "DEC-1", "option_index": 1}),
			(ideas.keep, {"idea_id": "IDEA-1"}),
			(ideas.drop, {"idea_id": "IDEA-1", "reason": "no"}),
			(settings.rule_set, {"rule_key": "again_max_cpp", "value": 1, "valid_from": "2026-12-01"}),
		):
			with self.subTest(fn=fn.__name__):
				self.site.response.clear()
				self.assertIsNone(fn(request_id="x", **kw))
				self.assertFails("NOT_PERMITTED", 403)

	def test_the_approval_and_ad_state_functions_refuse_the_bot_where_they_exist(self):
		import importlib

		def module(group):
			try:
				return importlib.import_module(f"jarz_social.api.studio.{group}")
			except ImportError:  # the group is built by another package
				return None

		tried = 0
		for group, name in (
			("versions", "approve"), ("versions", "fix"), ("versions", "clear_review"), ("versions", "rate"),
			("paid", "ad_set_state"),
		):
			fn = getattr(module(group), name, None)
			if fn is None:  # built by another package, covered there and on staging
				continue
			tried += 1
			self.site.response.clear()
			self.assertIsNone(fn(request_id="x"))
			self.assertFails("NOT_PERMITTED", 403)
		self.assertGreaterEqual(tried, 1)

	def test_no_service_function_takes_a_decision_or_a_state_argument(self):
		import inspect

		forbidden = {"picked_idx", "option_index", "pick_note", "state", "stage", "review_outcome", "approve", "outcome", "status"}
		for name in SERVICE_FUNCTIONS:
			params = set(inspect.signature(getattr(service, name)).parameters)
			self.assertFalse(params & forbidden, f"{name} takes {params & forbidden}")


if __name__ == "__main__":
	unittest.main()
