"""A small Studio world for the job tests: a founder, a lead, two creators, their roles, in the fake site.

``World`` is a TestCase base: ``self.site`` is the FakeSite (Live by default; ``self.shadow()`` flips it),
``self.users(role)`` the logins, ``self.notes(event)`` the Notification Log rows of one event.
"""

from __future__ import annotations

import unittest
from datetime import datetime
from types import SimpleNamespace

import frappe

from jarz_social.services.studio import signals
from jarz_social.tests.studio._stub import FakeSite

NOW = datetime(2026, 11, 25, 14, 0)  # Wednesday, Cairo wall time (the FakeSite clock)

PEOPLE = (
	("abdelrahman", "Abdelrahman", "Founder", "a@x.test", "Studio Founder"),
	("ali", "Ali", "Marketing Lead", "ali@x.test", "Studio Marketing Lead"),
	("kareem", "Kareem", "Creator", "k@x.test", "Studio Creator"),
	("noor", "Noor", "Creator", "n@x.test", "Studio Creator"),
)


class World(unittest.TestCase):
	def setUp(self):
		self.site = FakeSite(self)
		self.site.login("system@x.test", ["System Manager"], "Live")
		frappe.flags = SimpleNamespace()
		self.addCleanup(lambda: delattr(frappe, "flags"))
		for key, name, role, user, frappe_role in PEOPLE:
			self.site.add("Studio Person", name=key, person_key=key, full_name=name, studio_role=role, user=user, enabled=1)
			self.site.add("User", name=user, enabled=1)
			self.site.add("Has Role", role=frappe_role, parenttype="User", parent=user)
		self.cache = self.site.cache
		# the DocType's naming rule: {signal_date}:{section}:{src}:{signal_key}
		self.site.validators["Studio Signal"] = lambda d: d._row.__setitem__(
			"name", signals.signal_name(d.signal_date, d.section, d.src, d.signal_key)
		)

	def shadow(self):
		self.site.mode = "Shadow"

	def users(self, role):
		return sorted(r["parent"] for r in self.site.rows("Has Role") if r["role"] == role)

	def notes(self, event=None):
		rows = self.site.rows("Notification Log")
		return [r for r in rows if event is None or r.get("studio_event") == "studio_" + event]

	def signals(self, src=None, resolved=None):
		rows = self.site.rows("Studio Signal")
		return [r for r in rows if (src is None or r.get("src") == src) and (resolved is None or bool(r.get("resolved")) == resolved)]
