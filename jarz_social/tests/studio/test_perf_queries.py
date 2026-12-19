"""Query counts of the eight read endpoints that used to grow with their rows, and their answers.

For each endpoint: the number of database reads is the SAME for a small data set and one five times larger (more
pieces, versions, ratings, posts, reads, ads), and stays under its target. A second test per world compares every
answer with ``perf_outputs.json``, captured from made-up data before the batching change (set ``JARZ_PERF_REGEN=1`` to
write it again; never edit it by hand). Reads are counted as ``QueryCounter`` does: ``get_all``, ``get_doc``,
``db.get_value``, ``db.count``, ``db.exists``. A fresh rule cache stands in for a new request.
"""

from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from unittest import mock

from jarz_social.api.studio import calendar, inbox, paid, pieces, results, today
from jarz_social.services.studio import requirements, rules, words
from jarz_social.tests.studio import _perf_world as world
from jarz_social.tests.studio._paid_world import PaidCase
from jarz_social.tests.studio._querycount import QueryCounter
from jarz_social.tests.studio._seed_shoots import CREATOR, FOUNDER, LEAD, STORY
from jarz_social.tests.studio._today_world import TodayBase
from jarz_social.tests.studio.contract import assert_matches_shape

SMALL, LARGE = 12, 60  # LARGE is five times SMALL; SMALL already holds every stage, format and kind of row
FIXTURE = Path(__file__).with_name("perf_outputs.json")
REGEN = bool(os.environ.get("JARZ_PERF_REGEN"))

# The ceilings are what the batching reached on this data (the original aim was 25 for the first three and 20 for the
# others); each is the number of distinct kinds of row the endpoint has to read, so a lower one would drop data.
CALLS = {  # name: (who, call, contract shape, ceiling)
	"inbox.to_approve": ("abdelrahman", lambda: inbox.to_approve(), "inbox.to_approve", 33),  # 1.15: the paid result of each piece (the linked ads) is 2 more flat reads; the requirement rows are 1 more
	"pieces.board": ("ali", lambda: pieces.board(), "pieces.board", 25),
	"pieces.get": ("ali", lambda: pieces.get(piece_id="PF-00001"), "pieces.get", 37),  # 1.15: the paid result and the variations of the piece are 3 more flat reads; the requirement rows are 1 more
	"pieces.get story": ("ali", lambda: pieces.get(piece_id="PF-00004"), "pieces.get", 39),  # 1.15: as pieces.get
	"paid.overview": ("abdelrahman", lambda: paid.overview(), "paid.overview", 20),
	"calendar.range": ("ali", lambda: calendar.range(from_date="2026-11-01", to_date="2026-12-31"), "calendar.range", 20),
	"results.by_piece": ("ali", lambda: results.by_piece(**{"from": "2026-11-01", "to": "2026-11-30"}), "results.by_piece", 20),
}  # fmt: skip

EXTRA = {  # answers only (not counted): paging, filters and the other branches the first calls do not reach
	"pieces.board limit 1": ("ali", lambda: pieces.board(limit_per_stage=1), "pieces.board"),
	"pieces.board search": ("ali", lambda: pieces.board(q="piece 1"), "pieces.board"),
	"pieces.board parked": ("ali", lambda: pieces.board(include_parked=True, format="static"), "pieces.board"),
	"pieces.board flavour": ("ali", lambda: pieces.board(flavour_id="mango-cheesecake"), "pieces.board"),
	"pieces.get reel": ("ali", lambda: pieces.get(piece_id="PF-00002"), "pieces.get"),
	"pieces.get world": ("ali", lambda: pieces.get(piece_id="PC-00163"), "pieces.get"),
	"inbox.to_approve first": ("abdelrahman", lambda: inbox.to_approve(limit=2), "inbox.to_approve"),
	"results.by_piece views": ("ali", lambda: results.by_piece(sort="views", limit=3, **{"from": "2026-11-01", "to": "2026-11-30"}), "results.by_piece"),
	"calendar.range since": ("ali", lambda: calendar.range(from_date="2026-11-20", to_date="2026-12-10", modified_since="2026-11-25 00:00:00"), "calendar.range"),
}  # fmt: skip


def _load() -> dict:
	return json.loads(FIXTURE.read_text("utf-8")) if FIXTURE.exists() else {}


def _store(part: dict):
	data = _load()
	data.update(part)
	FIXTURE.write_text(json.dumps(data, sort_keys=True, indent=1, default=str, ensure_ascii=False) + "\n", "utf-8")


def _plain(out) -> object:
	return json.loads(json.dumps(out, sort_keys=True, default=str))


class TestContentReads(PaidCase):
	def setUp(self):
		super().setUp()
		p = mock.patch("jarz_social.services.studio.calendar_api.now_iso", return_value="2026-11-25T14:00:00+02:00")
		p.start()
		self.addCleanup(p.stop)
		world.grow(self.site, SMALL)
		for name in ("PF-00005", "PF-00006"):  # parked pieces (the board counts them apart)
			self.site.row("Studio Piece", name)["parked"] = "Waits for the label"

	def run_call(self, name):
		who, fn, shape, _ = (CALLS.get(name) or EXTRA[name] + (0,))[:4]
		self.login(who)
		rules.clear_cache()  # a new request starts with no rules read
		requirements.clear_cache()  # ... and no requirement rows
		words.caller_lang()  # ... and finds the person's language in the site cache (not a query of the read)
		self.site.response.clear()
		with QueryCounter() as q:
			out = fn()
		self.assertIsNone(self.site.error, name)
		assert_matches_shape(out, shape)
		return out, q.n

	def assert_flat(self, name, grow):
		_, small = self.run_call(name)
		grow()
		_, large = self.run_call(name)
		print(f"[{name} queries] small={small} large={large}")
		self.assertEqual(small, large, name)
		self.assertLessEqual(large, CALLS[name][3], name)

	def grow_pieces(self):
		world.grow(self.site, LARGE - SMALL, start=SMALL)

	def test_inbox_to_approve(self):
		self.assert_flat("inbox.to_approve", self.grow_pieces)

	def test_pieces_board(self):
		self.assert_flat("pieces.board", self.grow_pieces)

	def test_pieces_get(self):
		self.assert_flat("pieces.get", lambda: world.more_versions(self.site, "PF-00001", 12))

	def test_pieces_get_story(self):
		self.assert_flat("pieces.get story", lambda: world.more_versions(self.site, "PF-00004", 12))

	def test_paid_overview(self):
		self.assert_flat("paid.overview", self.grow_pieces)

	def test_calendar_range(self):
		self.assert_flat("calendar.range", self.grow_pieces)

	def test_results_by_piece(self):
		self.assert_flat("results.by_piece", self.grow_pieces)

	def test_answers_are_unchanged(self):
		got = {name: _plain(self.run_call(name)[0]) for name in [*CALLS, *EXTRA]}
		self.login("abdelrahman")
		first = self.call(lambda: inbox.to_approve(limit=2))
		got["inbox.to_approve second"] = _plain(self.call(lambda: inbox.to_approve(limit=2, after=first["next"])))
		self.login("ali")
		page = self.call(lambda: results.by_piece(sort="views", limit=3, **{"from": "2026-11-01", "to": "2026-11-30"}))
		got["results.by_piece next"] = _plain(self.call(lambda: results.by_piece(sort="views", limit=3, after=page["next"], **{"from": "2026-11-01", "to": "2026-11-30"})))
		if REGEN:
			_store({"content": got})
		self.assertEqual(got, _load()["content"])


class TestTodayRead(TodayBase):
	ROLES = {"founder": FOUNDER, "lead": LEAD, "creator": CREATOR, "story": STORY}
	CEILING = 47  # v1.14: 12 more for library_snapshot and pipeline_counts (a fixed cost); 35 before; 27 plus the thumbs (one read per kind of row a line points at); the original aim was 20; see the note on CALLS (v1.4: one more read for the rule changes of the Founder and Lead)

	def seed(self):
		super().seed()
		for fid, name in (("red-velvet-cheesecake", "Red Velvet Cheesecake"), ("mango-cheesecake", "Mango Cheesecake")):
			self.site.add("Studio Flavour", name=fid, flavour_id=fid, flavour_name=name, status="live")
		world.grow(self.site, 12)
		# a story post of a piece that is already Posted: the story lead's list has to look that piece up
		self.site.add("Social Post", name="SP-F-STORY", title="Story of a posted piece", studio_piece="PF-00011", studio_version="PF-00011-v3", studio_channel="Story", status="Scheduled", posting_mode="By hand", slot_time=world.DAY.replace(hour=16), assignee="reem", caption_ready=1, caption="x")  # fmt: skip

	def count(self, role):
		self.as_(role)
		rules.clear_cache()
		words.caller_lang()  # the language is in the site cache when a request starts
		with QueryCounter() as q:
			out = today.get()
		assert_matches_shape(out, "today.get")
		return out, q.n

	def test_today_get_is_flat(self):
		small = {k: self.count(r)[1] for k, r in self.ROLES.items()}
		world.grow(self.site, 48, start=12)
		for i in range(8):  # more waiting versions
			self.site.add("Studio Piece", name=f"PC-8{i}", title=f"W{i}", format="static", stage="In review", current_version=f"PC-8{i}-v1", archived=0, modified=world.DAY)  # fmt: skip
			self.site.add("Studio Version", name=f"PC-8{i}-v1", piece=f"PC-8{i}", kind="static", is_current=1)
		large = {k: self.count(r)[1] for k, r in self.ROLES.items()}
		print(f"[today.get queries] small={small} large={large}")
		self.assertEqual(small, large)
		self.assertLessEqual(max(large.values()), self.CEILING)

	def test_answers_are_unchanged(self):
		got = {k: _plain(self.count(r)[0]) for k, r in self.ROLES.items()}
		if REGEN:
			_store({"today": got})
		self.assertEqual(got, _load()["today"])


if __name__ == "__main__":
	unittest.main()
