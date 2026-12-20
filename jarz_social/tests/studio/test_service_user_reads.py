"""Contract v1.1: the script user (role V) may call every READ endpoint except the personal ones, and no person write."""

from __future__ import annotations

import importlib
import unittest

from jarz_social.api.studio import roles
from jarz_social.services.studio import actor
from jarz_social.api.studio._endpoint import studio_endpoint
from jarz_social.tests.studio._stub import FakeSite
from jarz_social.tests.studio.contract import ENDPOINTS, assert_error_envelope, coverage

PERSONAL = {
	"today.get", "today.tasks", "inbox.counts", "inbox.to_approve", "inbox.to_rate", "notifications.list",
	"notifications.unread_count", "settings.my_notifications", "calendar.ready_to_post",
	"review.queue", "review.item",  # v1.14: the caller's own queues
}  # fmt: skip
OPEN_TO_ANYONE = {"session.me", "shoots.public_prep"}  # no role list: any signed-in user, or a guest link
V = actor.SERVICE
UPLOAD_WRITES = {"media.begin_upload", "media.complete_upload", "media.abort_upload"}  # v1.1: the bot uploads
ORIGIN_WRITES = {"pieces.variation_from", "references.remake"}  # 1.15: the bot makes variations and remakes (an Idea only)
CAMPAIGN_WRITES = {"campaigns.create", "campaigns.update"}  # 1.22: the bot opens and fills a campaign; close and reopen stay people's
JOB_WRITES = {"jobs.preview", "jobs.apply"}  # the bot runs registered data jobs; jobs.apply refuses it for a founder-only job


def endpoint(name):
	group, fn = name.split(".")
	return getattr(importlib.import_module(f"jarz_social.api.studio.{group}"), fn)


@studio_endpoint(roles=("Studio Founder",))
def a_read():
	return {"ok": 1}


@studio_endpoint(roles=("Studio Founder",), personal=True)
def a_personal_read():
	return {"ok": 1}


@studio_endpoint(roles=("Studio Founder",), write=True)
def a_person_write():
	return {"ok": 1}


class TestDecorator(unittest.TestCase):
	def test_the_script_user_reads_but_not_what_is_personal_and_never_writes(self):
		site = FakeSite(self).login("bot@x.test", [V], "Live")
		self.assertEqual(a_read(), {"ok": 1})
		for fn in (a_personal_read, a_person_write):
			site.response.clear()
			self.assertIsNone(fn())
			assert_error_envelope(site.error, "NOT_PERMITTED")


class TestServiceUserReads(unittest.TestCase):
	def test_every_endpoint_of_the_contract_is_walked(self):
		self.assertEqual(coverage.built(), set(ENDPOINTS))
		self.assertTrue(PERSONAL <= set(ENDPOINTS))

	def test_a_read_allows_the_script_user_unless_it_is_personal(self):
		for name in sorted(ENDPOINTS):
			fn = endpoint(name)
			if fn.studio_write or name in OPEN_TO_ANYONE:
				continue
			with self.subTest(name):
				if name in PERSONAL:
					self.assertNotIn(V, fn.studio_roles, "a personal read must refuse the script user")
				else:
					self.assertIn(V, fn.studio_roles, "a read must allow the script user")

	def test_a_person_write_refuses_the_script_user(self):
		for name in sorted(ENDPOINTS):
			fn = endpoint(name)
			if not fn.studio_write or name.startswith("service.") or name in UPLOAD_WRITES or name in JOB_WRITES or name in ORIGIN_WRITES or name in CAMPAIGN_WRITES:
				continue
			with self.subTest(name):
				self.assertNotIn(V, fn.studio_roles, "a person's write must refuse the script user")

	def test_the_script_user_may_run_data_jobs_but_the_lead_may_only_preview(self):
		for name in sorted(JOB_WRITES):
			self.assertIn(V, endpoint(name).studio_roles, name)
		self.assertNotIn("Studio Marketing Lead", endpoint("jobs.apply").studio_roles)

	def test_the_script_user_may_make_variations_and_remakes_but_not_decide_for_ads(self):
		for name in sorted(ORIGIN_WRITES):
			self.assertIn(V, endpoint(name).studio_roles, name)
		self.assertNotIn(V, endpoint("paid.creative_decide").studio_roles)
		self.assertNotIn("Studio Creator", endpoint("paid.creative_decide").studio_roles)
		self.assertIn("Studio Marketing Lead", endpoint("paid.creative_decide").studio_roles)

	def test_the_script_user_may_open_and_fill_a_campaign_but_not_close_or_reopen_it(self):
		for name in sorted(CAMPAIGN_WRITES):
			self.assertIn(V, endpoint(name).studio_roles, name)
		for name in ("campaigns.close", "campaigns.reopen"):
			self.assertNotIn(V, endpoint(name).studio_roles, name)
		self.assertNotIn("Studio Marketing Lead", endpoint("campaigns.reopen").studio_roles)

	def test_the_script_user_may_upload_and_nothing_more_of_media(self):
		for name in sorted(UPLOAD_WRITES):
			self.assertIn(V, endpoint(name).studio_roles, name)
		self.assertIn(V, endpoint("media.download_link").studio_roles)

	def test_the_service_group_is_for_the_script_user_alone(self):
		for name in sorted(ENDPOINTS):
			if name.startswith("service."):
				with self.subTest(name):
					self.assertIn(V, endpoint(name).studio_roles)
					self.assertTrue(endpoint(name).studio_write)

	def test_the_named_reads_of_the_brief_are_open(self):
		for name in (
			"calendar.range", "calendar.checks", "calendar.drift", "calendar.post_get", "results.summary", "results.by_piece",
			"results.scorecard", "paid.overview", "paid.round_get", "decisions.list", "decisions.get", "reports.list",
			"pieces.list", "pieces.get", "pieces.board", "versions.get", "versions.ratings", "versions.comments",
			"references.list", "shoots.list", "shoots.get", "assets.list", "assets.get", "settings.rules", "settings.flavours",
		):
			with self.subTest(name):
				self.assertIn(V, endpoint(name).studio_roles)

	def test_the_role_letters_still_say_what_they_say(self):
		self.assertEqual(roles.V, V)


if __name__ == "__main__":
	unittest.main()
