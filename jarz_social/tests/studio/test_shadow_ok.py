"""Personal settings work in Shadow mode (contract v1.5); content writes stay refused."""

from __future__ import annotations

import unittest

from jarz_social.api.studio import notifications as notif_api
from jarz_social.api.studio import session as session_api
from jarz_social.api.studio import settings as settings_api
from jarz_social.tests.studio._stub import FakeSite
from jarz_social.tests.studio.contract import assert_error_envelope

FOUNDER, LEAD, SERVICE = "Studio Founder", "Studio Marketing Lead", "Studio Service"

# Every write that is allowed while the Studio is in Shadow. Adding to this list is a contract decision.
SHADOW_OK = {
	"session.help_seen",
	"settings.set_my_notifications",
	"notifications.mark_read",
}


class TestShadowOk(unittest.TestCase):
	def setUp(self):
		self.site = FakeSite(self)
		self.site.add("Studio Person", name="ali", person_key="ali", full_name="Ali", studio_role="Marketing Lead", user="ali@x.test")

	def test_the_flagged_endpoints_are_exactly_the_list(self):
		groups = {"session": session_api, "settings": settings_api, "notifications": notif_api}
		found = set()
		for group, mod in groups.items():
			for name in dir(mod):
				fn = getattr(mod, name)
				if getattr(fn, "studio_shadow_ok", False):
					found.add(f"{group}.{name}")
		self.assertEqual(found, SHADOW_OK)

	def test_help_seen_runs_in_shadow_and_is_role_checked(self):
		self.site.login("ali@x.test", [LEAD], "Shadow")
		self.assertEqual(session_api.help_seen(key="help_today"), {"seen_help": ["help_today"]})
		self.site.response.clear()
		self.site.login("bot@x.test", [SERVICE], "Shadow")
		self.assertIsNone(session_api.help_seen(key="help_today"))
		assert_error_envelope(self.site.error, "NOT_PERMITTED")

	def test_set_my_notifications_runs_in_shadow_and_is_role_checked(self):
		self.site.login("ali@x.test", [LEAD], "Shadow")
		out = settings_api.set_my_notifications(lang="ar")
		self.assertIsNotNone(out)
		self.assertFalse(self.site.response.get("error"))
		self.site.response.clear()
		self.site.login("bot@x.test", [SERVICE], "Shadow")
		self.assertIsNone(settings_api.set_my_notifications(lang="ar"))
		assert_error_envelope(self.site.error, "NOT_PERMITTED")

	def test_mark_read_runs_in_shadow_and_is_role_checked(self):
		self.site.login("ali@x.test", [LEAD], "Shadow")
		self.assertIsNotNone(notif_api.mark_read(all=True))
		self.site.response.clear()
		self.site.login("bot@x.test", [SERVICE], "Shadow")
		self.assertIsNone(notif_api.mark_read(all=True))
		assert_error_envelope(self.site.error, "NOT_PERMITTED")

	def test_a_content_write_is_still_refused_in_shadow(self):
		self.site.login("a@x.test", [FOUNDER], "Shadow")
		self.assertIsNone(settings_api.rule_set(rule_key="x", value=1, valid_from="2026-11-26", request_id="r1"))
		assert_error_envelope(self.site.error, "SHADOW_MODE")


if __name__ == "__main__":
	unittest.main()
