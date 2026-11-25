"""Shared setup for the ``service`` endpoint group tests (no bench needed).

``ServiceBase`` is the content world (pieces, versions, posts, assets) with the bot, the uploader and a
Founder to log in as, the lifecycle hooks replaced by recorders (so each test can say how often a hook fired),
and small helpers: ``bot()``, ``call``, ``assertFails``. Nothing here edits the shared stubs.
"""

from __future__ import annotations

import unittest
from datetime import date
from unittest import mock

import frappe

from jarz_social.services.studio import gate_checks, lifecycle, readings, signals, verdicts
from jarz_social.services.studio.common import refuse
from jarz_social.tests.studio._content_world import ROLES, USERS, World
from jarz_social.tests.studio._stub import FakeDoc
from jarz_social.tests.studio.contract import assert_error_envelope

BOT_USER, ROBOT_USER = "studio-bot@jarz.test", "colab-robot@jarz.test"
SERVICE, UPLOADER = "Studio Service", "Studio Uploader"
HOOKS = ("on_version_added", "on_verdict_added", "on_gate_check_added", "on_read_filed", "on_post_changed", "restage")


# DocTypes named by a field (``autoname: field:...``): the stub names a new row by counting, the controller does not.
AUTONAME = {
	"Studio Reference": lambda d: d.reference_id,
	"Studio Competitor": lambda d: d.competitor_key,
	"Studio Claim": lambda d: d.claim_id,
	"Studio Rule": lambda d: d.rule_key,
	"Studio Round": lambda d: d.round_code,
	"Studio Signal": lambda d: signals.signal_name(d.signal_date, d.section, d.src, d.signal_key),
}
CHILDREN = {
	"Studio Reference": {"links": "Studio Reference URL", "made": "Studio Reference Made", "notes": "Studio Note Row"},
	"Studio Competitor": {"notes": "Studio Note Row"},
	"Studio Shot": {"pieces": "Studio Shot Piece"},
}


class ServiceBase(unittest.TestCase):
	def setUp(self):
		self.w = World(self)
		self.site = self.w.site
		self.site.children["Studio Verdict"] = {"fixes": "Studio Verdict Fix"}
		self.site.children["Studio Decision"] = {"options": "Studio Decision Option"}
		self.site.children["Studio Idea"] = {"flavours": "Studio Flavour Ref"}
		self.site.children["Studio Creative Reading"] = {
			"flavours_named": "Studio Flavour Ref", "flavours_shown": "Studio Flavour Ref",
		}  # fmt: skip
		self.site.validators["Studio Verdict"] = self._verdict_rules
		self.site.validators["Studio Gate Check"] = self._gate_rules
		self.site.validators["Studio Creative Reading"] = self._reading_rules
		# ``Document.update`` (a dict of values), which the stub document does not have
		p = mock.patch.object(FakeDoc, "update", lambda doc, values: [doc.set(k, v) for k, v in values.items()] and None, create=True)
		p.start()
		self.addCleanup(p.stop)
		for doctype, make in AUTONAME.items():
			self.site.validators[doctype] = lambda doc, make=make: None if doc.name else setattr(doc, "name", make(doc))
		self.site.children.update(CHILDREN)
		self.hooks = {}
		for name in HOOKS:
			p = mock.patch.object(lifecycle, name, return_value=None)
			self.hooks[name] = p.start()
			self.addCleanup(p.stop)
		flags = getattr(frappe, "flags", None)
		from types import SimpleNamespace

		frappe.flags = SimpleNamespace()
		self.addCleanup(lambda: setattr(frappe, "flags", flags))
		self._n = 0
		self.bot()

	# ---- what the real controllers do (the stub runs none) -------------------------------------
	def _verdict_rules(self, doc):
		if not doc.is_new():
			return
		flat = {k: v for k, v in doc.as_dict().items() if not isinstance(v, (list, tuple))}
		flat["fixes"] = tuple((r.get("fix") or "") for r in doc.get("fixes") or [])
		of = frappe.db.get_value("Studio Version", doc.version, "piece") if doc.version else None
		refuse(verdicts.verdict_errors(flat, of))

	def _gate_rules(self, doc):
		refuse(gate_checks.gate_check_errors(doc.as_dict()))

	def _reading_rules(self, doc):
		if doc.is_new() and not doc.name:
			doc.name = readings.reading_name(doc.version, doc.asset)
		refuse(readings.reading_errors(doc.as_dict()))

	# ---- who is calling -------------------------------------------------------------------------
	def bot(self):
		self.site.login(BOT_USER, [SERVICE, "Desk User"])
		return self

	def robot(self):
		self.site.login(ROBOT_USER, [UPLOADER, "Desk User"])
		return self

	def person(self, who):
		self.site.login(USERS[who], ROLES[who])
		return self

	def shadow(self):
		self.site.login(BOT_USER, [SERVICE], mode="Shadow")
		return self

	def rid(self):
		self._n += 1
		return f"svc-{self._n}"

	def call(self, fn, **kw):
		self.site.response.clear()
		kw.setdefault("request_id", self.rid())
		return fn(**kw)

	def assertFails(self, code, status=None, field=None):
		assert_error_envelope(self.site.error, code)
		if status:
			self.assertEqual(self.site.response.get("http_status_code"), status)
		if field:
			self.assertEqual(self.site.error["error"]["field"], field)

	def fired(self, name):
		return self.hooks[name].call_count

	def reset_hooks(self):
		for h in self.hooks.values():
			h.reset_mock()

	def rows(self, doctype, **filters):
		return [r for r in self.site.rows(doctype) if all(r.get(k) == v for k, v in filters.items())]


TODAY = date(2026, 11, 25)
