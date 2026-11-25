"""The helpers behind the batched reads: ``rules.preload``, ``lifecycle_facts.load_facts_many`` and the memo ``Loader``.
Each must give the very same answer as the plain, one-at-a-time read it replaces."""

from __future__ import annotations

import json
from datetime import date

from jarz_social.services.studio import lifecycle_facts, rules
from jarz_social.services.studio.load import Loader
from jarz_social.services.studio.wire import piece as piece_wire
from jarz_social.services.studio.wire import post as post_wire
from jarz_social.services.studio.wire import version as version_wire
from jarz_social.tests.studio import _perf_world as world
from jarz_social.tests.studio._paid_world import PaidCase
from jarz_social.tests.studio._querycount import QueryCounter


def plain(x):
	return json.loads(json.dumps(x, sort_keys=True, default=str))


class TestPerfHelpers(PaidCase):
	def setUp(self):
		super().setUp()
		world.grow(self.site, 6)
		self.login("ali")

	# ---- rules.preload -----------------------------------------------------------------------
	def test_preload_answers_every_rule_on_every_day_without_a_query(self):
		self.site.add("Studio Rule Value", parent="winner_max_cpp", parenttype="Studio Rule", valid_from=date(2026, 11, 20), value=150, archived=0)
		keys = [r["name"] for r in self.site.rows("Studio Rule")]
		days = (date(2026, 11, 1), date(2026, 11, 25), date(2027, 1, 1))
		rules.clear_cache()
		single = {(k, d): rules.get_rule(k, d) for k in keys for d in days}  # the one-rule path
		rules.clear_cache()
		with QueryCounter() as q:
			rules.preload()
			rules.preload()  # a second call reads nothing
		self.assertEqual(q.n, 2)
		with QueryCounter() as q:
			got = {(k, d): rules.get_rule(k, d) for k in keys for d in days}
			many = rules.get_many(keys[:3], days[1])
		self.assertEqual(q.n, 0)
		self.assertEqual(got, single)
		self.assertEqual(many, {k: single[(k, days[1])] for k in keys[:3]})

	def test_preload_still_refuses_an_unknown_rule(self):
		rules.clear_cache()
		rules.preload()
		with self.assertRaises(Exception):
			rules.get_rule("no-such-rule")

	# ---- load_facts_many -----------------------------------------------------------------------
	def test_facts_for_a_list_equal_the_facts_one_by_one(self):
		names = [f"PF-{i:05d}" for i in range(1, 7)]
		together = lifecycle_facts.load_facts_many(names)
		self.assertEqual(list(together), names)
		for n in names:
			self.assertEqual(plain(lifecycle_facts.load_facts(n)), plain(together[n]), n)
		with_loader = lifecycle_facts.load_facts_many(names, reader=Loader(memo=True))
		self.assertEqual(plain(with_loader), plain(together))

	def test_facts_of_a_piece_that_does_not_exist(self):
		import frappe

		with self.assertRaises(frappe.DoesNotExistError):
			lifecycle_facts.load_facts_many(["PF-99999"])

	# ---- the memo loader -------------------------------------------------------------------------
	def rows(self, doctype, names, fields):
		return [self.site.row(doctype, n) and {f: self.site.row(doctype, n).get(f) for f in fields} for n in names]

	def test_memo_loader_gives_the_same_wires_as_the_plain_one(self):
		pieces = [r for r in self.rows("Studio Piece", [f"PF-{i:05d}" for i in range(1, 7)], piece_wire.PIECE_FIELDS)]
		versions = [self.site.row("Studio Version", f"PF-{i:05d}-v3") for i in range(1, 7)]
		versions = [{f: v.get(f) for f in version_wire.VERSION_FIELDS} for v in versions]
		posts = [{f: p.get(f) for f in post_wire.POST_FIELDS} for p in self.site.rows("Social Post")]
		a = Loader()
		b = Loader(memo=True)
		b.load_verdicts([p["name"] for p in pieces], [v["name"] for v in versions])
		b.load_posts([p["name"] for p in pieces], [v["name"] for v in versions], [p.get("next_post") for p in pieces])
		for name, call in (
			("piece_summaries", lambda ld: ld.piece_summaries(pieces)),
			("versions", lambda ld: ld.versions(versions)),
			("post_summaries", lambda ld: ld.post_summaries(posts)),
		):
			self.assertEqual(plain(call(a)), plain(call(b)), name)
		# the second time round the memo loader asks the database for nothing it read before (ratings and comments are not kept)
		with QueryCounter() as q:
			b.piece_summaries(pieces)
			b.versions(versions)
		self.assertEqual(q.by_doctype["get_all Studio Rating"] + q.by_doctype["get_all Comment"], q.n)
		self.assertEqual(q.n, 2)

	def test_a_loader_without_memo_reads_every_time(self):
		loader = Loader()
		names = [f"PF-{i:05d}-v3" for i in range(1, 4)]
		loader.version_media_rows(names)
		with QueryCounter() as q:
			loader.version_media_rows(names)
		self.assertEqual(q.n, 1)
		loader.load_posts(["PF-00001"], names, [])  # no effect without memo
		with QueryCounter() as q:
			loader.load_verdicts(["PF-00001"], names)
		self.assertEqual(q.n, 0)
