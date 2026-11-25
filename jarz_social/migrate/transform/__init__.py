"""The pure transforms: export rows in, plain DocType-shaped dicts out. No frappe import anywhere below this package.

Every module exposes functions ``(src, ctx) -> (docs, problems)``; a doc is a dict with ``doctype`` and ``legacy_id``;
a link to another migrated record is a ``common.Ref`` (the importer swaps it for the document name); child rows are
lists of dicts under the child table fieldname. Keys starting with ``_`` are for the importer / copy job only.
"""

from __future__ import annotations

from jarz_social.migrate.common import Problems
from jarz_social.migrate.source import Export
from jarz_social.migrate.transform import (
	catalog, context, history, media, paid, people, pieces, posts, ratings, references, shoots, stories, verdicts, versions,
)  # fmt: skip

# (group, function) in dependency order. A group is what ``import_sqlite.run(only=[...])`` selects.
GROUPS = [
	("people", people.build),
	("flavours", catalog.flavours),
	("claims", catalog.claims),
	("rules", catalog.rules),
	("moments", catalog.moments),
	("media", media.build),  # after every module that registers files; see build_all
	("pieces", pieces.build),
	("assets", versions.build_assets),
	("versions", versions.build_versions),
	("stories", stories.build),
	("ratings", ratings.build),
	("verdicts", verdicts.build_verdicts),
	("gates", verdicts.build_gates),
	("readings", verdicts.build_readings),
	("competitors", references.build_competitors),
	("references", references.build_references),
	("shoots", shoots.build_shoots),
	("shots", shoots.build_shots),
	("ref_links", references.build_ref_links),
	("posts", posts.build_posts),
	("results", posts.build_results),
	("publish_log", posts.build_publish_log),
	("actuals", posts.build_actuals),
	("rounds", paid.build_rounds),
	("ads", paid.build_ads),
	("tasks", paid.build_tasks),
]
GROUP_NAMES = [g for g, _ in GROUPS]

# The order documents are written in (dependencies first). Story pieces / versions / posts come out of the
# ``stories`` group but are written with their own DocType.
DOCTYPE_ORDER = [
	"Studio Person", "Studio Flavour", "Studio Claim", "Studio Rule", "Studio Moment", "Studio Media",
	"Studio Piece", "Studio Asset", "Studio Version", "Studio Rating", "Comment", "Studio Verdict",
	"Studio Gate Check", "Studio Creative Reading", "Studio Competitor", "Studio Reference", "Studio Shoot",
	"Studio Shot", "Studio Ref Link", "Social Post", "Post Results", "Publish Log", "Studio Actual",
	"Studio Round", "Studio Ad", "Studio Task", "Studio Report", "Studio Decision",
]  # fmt: skip

# Source tables that are deliberately not imported, with the reason (DATA_MODEL 14).
NOT_IMPORTED = {
	"st_history": "change log stays in the archived export (14)",
	"cxhist": "old change log (14)",
	"calhist": "old calendar change log (14)",
	"cxitem": "old cx layer, superseded by st_piece (14)",
	"cxshoot": "old cx layer; only its footage text is read (14)",
	"cxshot": "old cx layer, superseded by st_shot (14)",
	"cxmetric": "ad numbers come from Social Ad Daily (14)",
	"st_metric": "ad numbers come from Social Ad Daily (14); only meta_ad_id is read",
	"trialread": "merged into st_read, empty (14)",
	"prepitem": "prep tasks come from st_task (14)",
	"event": "calendar containers, mirrored into st_* (14)",
	"meta": "settings and counters (14)",
	"today": "Today is derived (14)",
	"todaytick": "Today is derived (14)",
	"refnote": "becomes Studio Report rows through migrate/import_seed.py (9.2)",
	"st_review": "only the outcome survives, on the Version (14)",
	"st_task_media": "frames move to Version Frame (14)",
	"st_version": "version links become Studio Version rows (13.3)",
	"st_shot_piece": "becomes Studio Shot Piece child rows",
	"st_script_line": "becomes Studio Script Line child rows",
	"st_piece_flavour": "becomes Studio Piece Flavour child rows",
	"st_launch": "merged into Studio Moment",
	"votes": "imported as Studio Rating (not a dropped table; listed for completeness)",
}


class Built:
	def __init__(self, ctx, by_group, problems, history=None):
		self.ctx, self.by_group, self.problems = ctx, by_group, problems
		self.history = history or []  # one row per old posted-pieces entry: how it was carried (history.py)

	def docs(self, only=None) -> list[dict]:
		"""Documents in write order (DOCTYPE_ORDER), optionally only those of the named groups."""
		groups = set(only) if only else set(self.by_group)
		flat = [d for g, ds in self.by_group.items() if g in groups for d in ds]
		rank = {dt: i for i, dt in enumerate(DOCTYPE_ORDER)}
		return sorted(flat, key=lambda d: rank.get(d["doctype"], 99))  # stable: group order kept inside a DocType

	def by_doctype(self) -> dict[str, list[dict]]:
		out: dict[str, list[dict]] = {}
		for d in self.docs():
			out.setdefault(d["doctype"], []).append(d)
		return out


def build_all(src: Export, legacy_media_prefix: str | None = None) -> Built:
	"""Run every transform. ``legacy_media_prefix`` (``review/legacy-<16 hex>``) plans the S3 key of server files."""
	ctx = context.Context(src, Problems(), legacy_media_prefix)
	problems: list[dict] = list(ctx.problems.items)
	n0 = len(problems)
	by_group: dict[str, list[dict]] = {}
	for name, fn in GROUPS:
		if name == "media":
			continue  # built last: versions register the "orig" files while they run
		docs, probs = fn(src, ctx)
		by_group[name] = docs
		problems += probs
	posts.demote_missed(by_group)  # a Scheduled piece whose only live slot was already missed at the export is Approved
	history_rows, probs = history.apply(src, ctx, by_group)  # historic posts, publish logs and used assets
	problems += probs
	posts.schedule_hand_posts(by_group)  # a planned hand post of an approved, scheduled piece is Scheduled, as advance leaves it
	docs, probs = media.build(src, ctx)
	by_group["media"] = docs
	problems += probs
	problems += ctx.problems.items[n0:]  # files registered while the transforms ran (originals)
	return Built(ctx, {g: by_group[g] for g in GROUP_NAMES if g in by_group}, problems, history_rows)
