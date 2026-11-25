"""Shared setup for the ideas, references, reports and decisions endpoint tests (no bench needed).

``Base`` gives a ``FakeSite`` with the people, flavours and child-table wiring those groups read, plus helpers
for roles, request ids and error assertions. Nothing here edits the shared ``_stub``: the one operator it lacks
(``like``) and the child-table map are added per test instance.
"""

from __future__ import annotations

import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest import mock

import frappe

from jarz_social.services.studio import notify  # noqa: F401  (imported so the module is loaded under the stub)
from jarz_social.tests.studio import _stub
from jarz_social.tests.studio._stub import FakeSite
from jarz_social.tests.studio.contract import assert_error_envelope

FOUNDER, LEAD, CREATOR, STORY, SERVICE, UPLOADER = (
	"Studio Founder", "Studio Marketing Lead", "Studio Creator", "Studio Story Lead", "Studio Service", "Studio Uploader",
)  # fmt: skip
MODERATOR = "Studio Moderator"

CHILDREN = {
	"Studio Idea": {"flavours": "Studio Flavour Ref"},
	"Studio Piece": {"flavours": "Studio Piece Flavour"},
	"Studio Reference": {"links": "Studio Reference URL", "made": "Studio Reference Made", "notes": "Studio Note Row"},
	"Studio Competitor": {"notes": "Studio Note Row"},
	"Studio Decision": {"options": "Studio Decision Option"},
}

# ``_stub._OPS`` lacks ``like`` (the reference and competitor ``q`` search uses it): a plain substring match,
# with the SQL ``%`` wildcards at both ends and ``\_`` as a literal underscore.
_stub._OPS.setdefault(
	"like",
	lambda a, b: a is not None and str(b).strip("%").replace("\\_", "_").lower() in str(a).lower(),
)

PEOPLE = (
	("abdelrahman", "Abdelrahman", "Founder", "abdelrahman@example.test"),
	("ali", "Ali", "Marketing Lead", "ali@example.test"),
	("kareem", "Kareem", "Creator", "kareem@example.test"),
	("reem", "Reem", "Story Lead", "reem@example.test"),
)
USER_ROLE = {
	"abdelrahman@example.test": FOUNDER,
	"ali@example.test": LEAD,
	"kareem@example.test": CREATOR,
	"reem@example.test": STORY,
	"bot@example.test": SERVICE,
	"robot@example.test": UPLOADER,
	"mod@example.test": MODERATOR,
}
ALL_USERS = tuple(USER_ROLE)
FOUNDER_USER, LEAD_USER, CREATOR_USER, STORY_USER = (
	"abdelrahman@example.test", "ali@example.test", "kareem@example.test", "reem@example.test",
)  # fmt: skip
BOT_USER, ROBOT_USER, MOD_USER = "bot@example.test", "robot@example.test", "mod@example.test"


class Base(unittest.TestCase):
	def setUp(self):
		self.site = FakeSite(self)
		self.site.children.update(CHILDREN)
		flags = getattr(frappe, "flags", None)
		frappe.flags = SimpleNamespace()
		self.addCleanup(lambda: setattr(frappe, "flags", flags))
		self._n = 0
		self.as_("abdelrahman@example.test")
		s = self.site
		for key, name, role, user in PEOPLE:
			s.add("Studio Person", name=key, person_key=key, full_name=name, studio_role=role, user=user, enabled=1)
		s.add("Studio Person", name="gone", person_key="gone", full_name="Gone", studio_role="Creator", user=None, enabled=0)
		s.add("Studio Flavour", name="tiramisu", flavour_id="tiramisu", flavour_name="Tiramisu", status="live")
		s.add("Studio Flavour", name="mango-cheesecake", flavour_id="mango-cheesecake", flavour_name="Mango Cheesecake", status="live")
		s.add("User", name="abdelrahman@example.test", full_name="Abdelrahman")
		self.seed()

	def seed(self):
		"""Each test module adds its own rows."""

	def as_(self, user, mode="Live"):
		roles = [USER_ROLE[user], "Desk User"] if user in USER_ROLE else []
		self.site.login(user, roles, mode)
		return self

	def rid(self):
		self._n += 1
		return f"req-{self._n}"

	def patch(self, target, name, **kw):
		p = mock.patch.object(target, name, **kw)
		self.addCleanup(p.stop)
		return p.start()

	def assertFails(self, code, status, field=None):
		self.assertEqual(self.site.response.get("http_status_code"), status)
		assert_error_envelope(self.site.error, code)
		if field:
			self.assertEqual(self.site.error["error"]["field"], field)

	def assertRefused(self, call, *args, **kw):
		"""Every role that is not allowed gets NOT_PERMITTED (403) and the function returns None."""
		self.assertIsNone(call(*args, **kw))
		self.assertFails("NOT_PERMITTED", 403)

	def assertShadow(self, call, *args, **kw):
		self.as_("abdelrahman@example.test", mode="Shadow")
		self.assertIsNone(call(*args, **kw))
		self.assertFails("SHADOW_MODE", 423)

	def reset_response(self):
		frappe.local.response.clear()


T0 = datetime(2026, 11, 25, 9, 12, 0)
