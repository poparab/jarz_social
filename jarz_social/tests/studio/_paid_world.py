"""A paid world for the paid.* endpoint tests: the content world plus rules, three rounds and ad helpers
(Wednesday 25 November 2026)."""

from __future__ import annotations

import json
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

from jarz_social.tests.studio._content_world import ROLES, USERS, World
from jarz_social.tests.studio.contract import assert_error_envelope

TODAY = date(2026, 11, 25)
SEED = json.loads((Path(__file__).resolve().parents[2] / "jarz_studio" / "seed" / "rules.json").read_text("utf-8"))


def seed_rules() -> dict:
	"""The seed value of every rule the call reads, as numbers."""
	from jarz_social.services.studio import paid_api

	return {r["rule_key"]: float(r["default_value"]) for r in SEED if r["rule_key"] in paid_api.RULE_KEYS}


class PaidCase(unittest.TestCase):
	def setUp(self):
		self.w = World(self)
		self.site = s = self.w.site
		for target, new in (
			("jarz_social.services.studio.paid_api.today_cairo", lambda: TODAY),
			("frappe.delete_doc", self._delete_doc),
		):
			p = mock.patch(target, new, create=True)
			p.start()
			self.addCleanup(p.stop)
		s.validators["Studio Round"] = self._name_round
		s.validators["Studio Ad"] = self._own_ad
		for r in SEED:
			s.add("Studio Rule", name=r["rule_key"], rule_key=r["rule_key"], unit=r["unit"], default_value=r["default_value"])
		self.rounds()
		self.login("abdelrahman")

	# ---- what the stub cannot do ------------------------------------------------------------------
	def _delete_doc(self, doctype, name, **kw):
		self.site.tables[doctype] = [r for r in self.site.rows(doctype) if r["name"] != name]

	def _name_round(self, doc):
		if doc.is_new():
			doc.name = doc.round_code
			doc.archived = doc.archived or 0

	def _own_ad(self, doc):
		if doc.is_new():  # what Frappe fills on insert
			doc.owner = doc.owner or self.site.user
			doc.archived = doc.archived or 0

	def login(self, who, mode="Live"):
		self.site.login(USERS[who], ROLES[who], mode)

	def call(self, fn, **kw):
		return self.w.call(fn, **kw)

	def refused(self, code, fn, **kw):
		self.assertIsNone(self.call(fn, **kw))
		assert_error_envelope(self.site.error, code)

	# ---- rows ---------------------------------------------------------------------------------------
	def rounds(self):
		for code, launch in (("R2b", date(2026, 11, 18)), ("R3", date(2026, 11, 21)), ("R4", date(2026, 11, 28))):
			self.site.add("Studio Round", name=code, round_code=code, title=f"Test round {code}", launch_date=launch,
				assignee="abdelrahman", archived=0, creation=datetime(2026, 11, 10), modified=datetime(2026, 11, 18, 9))  # fmt: skip

	def ad(self, name, state="Testing", round_="R2b", **kw):
		row = {"ad_name": name.lower(), "state": state, "round": round_, "archived": 0, "owner": USERS["abdelrahman"],
			"creation": datetime(2026, 11, 20), "modified": datetime(2026, 11, 24, 8)}  # fmt: skip
		row.update(kw)
		return self.site.add("Studio Ad", name=name, **row)

	def daily(self, social_ad, day, spend, purchases, impressions=1000, reach=800, clicks=20, plays=200):
		self.site.add("Social Ad Daily", social_ad=social_ad, date=day, spend=spend, purchases=purchases,
			purchase_value=purchases * 300, impressions=impressions, reach=reach, clicks=clicks, video_plays_3s=plays)  # fmt: skip

	def piece_version(self, n, ready=1, kind="static"):
		s = self.site
		piece, version = f"PC-9{n:04d}", f"PC-9{n:04d}-v1"
		s.add("Studio Piece", name=piece, title=f"Static {n}", format="static", use="Feed + paid", stage="Approved",
			archived=0, current_version=version, assignee="kareem", modified=datetime(2026, 11, 24))  # fmt: skip
		s.add("Studio Version", name=version, piece=piece, version_no=1, kind=kind, is_current=1, rating_open=1, hidden=0,
			locked=0, ready_for_ads=ready, owner=USERS["kareem"], creation=datetime(2026, 11, 22), modified=datetime(2026, 11, 24))  # fmt: skip
		return version

	def queued(self, n, rank, **kw):
		v = self.piece_version(n)
		return self.ad(f"AD-Q{n}", state="Queued", round_=None, version=v, piece=f"PC-9{n:04d}", queue_rank=rank, **kw)["name"]
