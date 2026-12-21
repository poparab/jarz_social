"""Bulk loaders: Studio rows to the contract's wire objects for the content group.

One ``Loader`` per request. It reads each table once for a whole list (no query per row), builds the lookups the
pure serializers in ``wire/`` need (people, media, flavours, verdicts, posts, ratings, comments) and returns wire
dicts. Business rules stay in ``derived.py``, ``versions.py`` and the other rule modules; nothing is written here.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import frappe

from jarz_social.services.studio import actor, approval, derived, lifecycle, lookups
from jarz_social.services.studio import verdicts as verdict_rules
from jarz_social.services.studio import versions as version_rules
from jarz_social.services.studio.lookups import bulk, child_rows
from jarz_social.services.studio.rules import get_rule
from jarz_social.services.studio.timefmt import _tz
from jarz_social.services.studio.wire import comment as comment_wire
from jarz_social.services.studio.wire import media as media_wire
from jarz_social.services.studio.wire import moments as moment_wire
from jarz_social.services.studio.wire import piece as piece_wire
from jarz_social.services.studio.wire import post as post_wire
from jarz_social.services.studio.wire import rating as rating_wire
from jarz_social.services.studio.wire import verdict as verdict_wire
from jarz_social.services.studio.wire import version as version_wire
from jarz_social.services.studio.wire._people import People
from jarz_social.services.studio.wire.flavours import flavour_ref

PERSON_FIELDS = [
	"name",
	"person_key",
	"full_name",
	"studio_role",
	"user",
	"must_rate",
	"enabled",
	"sort_order",
]
ASSET_FIELDS = ["name", "title", "kind", "media"]
PLANNED_STATUSES = ("Draft", "Checked", "Scheduled", "Publishing", "Failed")


def cairo_now() -> datetime:
	"""Now in Cairo wall time, naive (what Frappe stores)."""
	return datetime.now(_tz()).replace(tzinfo=None)


def get_all(doctype, filters=None, fields=None, order_by=None, **kw):
	"""``frappe.get_all`` with no row cap."""
	return frappe.get_all(
		doctype, filters=filters, fields=fields, order_by=order_by, limit_page_length=0, **kw
	)


class Loader:
	"""The caller (roles, person), the people list and a media cache, plus the bulk builders."""

	def __init__(self, roles=None, user=None, memo=False):
		"""``memo=True`` is for a request that only reads: rows of one kind asked for twice (by the thumbs, the versions
		and the posts of one page, say) are read once. A loader that reads, writes and reads again keeps it off."""
		self._memo: dict | None = {} if memo else None
		self._post_rows: dict[str, dict] = {}
		self.user = user or frappe.session.user
		self.roles = list(roles) if roles is not None else actor.user_roles(self.user)
		self.people = People(get_all("Studio Person", fields=PERSON_FIELDS + ["person_key"]))
		self.me = self.people.key_of_user(self.user)  # my person key, or None
		self.actor = {"user": self.user, "roles": self.roles, "person": self.me}  # the lifecycle's view of the caller
		self._media: dict[str, dict] = {}
		self.now = cairo_now()

	# ---- one read per kind (memo) --------------------------------------------------------------
	def _once(self, tag, names, fetch) -> dict:
		"""``{name: value}`` for ``names`` from ``fetch(missing names) -> {name: value}``. With ``memo`` a name is
		fetched once per request (a name with no value is remembered too); without it, this is just ``fetch``."""
		names = [n for n in dict.fromkeys(names) if n]
		if self._memo is None:
			return fetch(names) if names else {}
		store = self._memo.setdefault(tag, {})
		miss = [n for n in names if n not in store]
		if miss:
			got = fetch(miss)
			for n in miss:
				store[n] = got.get(n)
		return {n: store[n] for n in names if store[n] is not None}

	def bulk(self, doctype, names, fields) -> dict:
		"""``lookups.bulk`` with each row read once per request when ``memo`` is on."""
		fields = tuple(sorted(set(fields) | {"name"}))
		return self._once(("bulk", doctype, fields), names, lambda miss: bulk(doctype, miss, fields))

	def seed_bulk(self, doctype, fields, rows) -> None:
		"""Tell a memo loader about rows the caller already read with exactly ``fields`` (a name filter and nothing else),
		so ``bulk`` for the same names costs no query. No effect without ``memo``."""
		if self._memo is None:
			return
		key = ("bulk", doctype, tuple(sorted(set(fields) | {"name"})))
		store = self._memo.setdefault(key, {})
		for r in rows:
			store[r["name"]] = r

	def child(self, child_doctype, parent_doctype, parents, fields) -> dict:
		"""``lookups.child_rows`` with each parent's rows read once per request when ``memo`` is on."""
		fields = tuple(fields)
		return self._once(
			("child", child_doctype, fields),
			parents,
			lambda miss: child_rows(child_doctype, parent_doctype, miss, fields),
		)

	# ---- who -------------------------------------------------------------------------------
	def is_mine(self, piece_row) -> bool:
		"""A creator's own piece: assigned to them, assigned to the creators team, or made by their login."""
		if piece_row.get("owner") == self.user:
			return True
		if self.me and piece_row.get("assignee") == self.me:
			return True
		return bool(not piece_row.get("assignee") and piece_row.get("assignee_team") == "creators")

	# ---- media -----------------------------------------------------------------------------
	def media(self, names) -> dict[str, dict]:
		"""``Media`` objects of the given media names (cached for the request)."""
		want = [n for n in dict.fromkeys(names) if n and n not in self._media]
		for r in bulk("Studio Media", want, lookups.MEDIA_FIELDS).values():
			self._media[r["name"]] = media_wire.media(r)
		return {n: self._media[n] for n in names if n in self._media}

	# ---- flavours ----------------------------------------------------------------------------
	def flavour_refs(self, piece_names) -> dict[str, list]:
		kids = self.child("Studio Piece Flavour", "Studio Piece", piece_names, ["parent", "flavour", "idx"])
		rows = self.bulk(
			"Studio Flavour",
			[r["flavour"] for rs in kids.values() for r in rs],
			lookups.FLAVOUR_FIELDS,
		)
		return {
			p: [flavour_ref(rows[r["flavour"]]) for r in rs if r["flavour"] in rows] for p, rs in kids.items()
		}

	# ---- verdicts --------------------------------------------------------------------------
	def verdict_rows(self, piece_names=None, version_names=None) -> list[dict]:
		filters = {}
		if piece_names is not None:
			filters["piece"] = ["in", sorted({n for n in piece_names if n})]
		if version_names is not None:
			filters["version"] = ["in", sorted({n for n in version_names if n})]
		if not any(isinstance(v, list) and v[1] for v in filters.values()):
			return []
		if self._memo is not None and len(filters) == 1:  # one read per piece or version, grouped by it
			key = next(iter(filters))

			def fetch(miss):
				groups: dict[str, list] = {}
				for r in get_all("Studio Verdict", filters={key: ["in", sorted(miss)]}, fields=verdict_wire.VERDICT_FIELDS):
					groups.setdefault(r[key], []).append(r)
				return groups

			got = self._once(("verdicts", key), piece_names if key == "piece" else version_names, fetch)
			return [r for rows in got.values() for r in rows]
		return get_all("Studio Verdict", filters=filters, fields=verdict_wire.VERDICT_FIELDS)

	def load_verdicts(self, piece_names=(), version_names=()) -> None:
		"""Memo only: read the verdicts of these pieces and of these versions in ONE query, and answer ``verdict_rows`` for
		any of those names from memory. A verdict counts under its piece and under its version, as in the two reads."""
		if self._memo is None:
			return
		pieces, versions = sorted({n for n in piece_names if n}), sorted({n for n in version_names if n})
		ors = [["piece", "in", pieces]] if pieces else []
		if versions:
			ors.append(["version", "in", versions])
		if not ors:
			return
		rows = get_all("Studio Verdict", or_filters=ors, fields=verdict_wire.VERDICT_FIELDS)
		for key, names in (("piece", pieces), ("version", versions)):
			store = self._memo.setdefault(("verdicts", key), {})
			mine: dict[str, list] = {}
			for r in rows:
				if r.get(key) in names:
					mine.setdefault(r[key], []).append(r)
			for n in names:
				store[n] = mine.get(n)

	def newest_by(self, rows, key) -> dict:
		"""Newest verdict row per ``key`` (``piece`` or ``version``)."""
		groups: dict[str, list] = {}
		for r in rows:
			if r.get(key):
				groups.setdefault(r[key], []).append(r)
		return {k: verdict_rules.latest(v) for k, v in groups.items()}

	def verdict_with_fixes(self, rows) -> list[dict]:
		fixes = self.child(
			"Studio Verdict Fix", "Studio Verdict", [r["name"] for r in rows], ["parent", "fix", "idx"]
		)
		return [verdict_wire.verdict(r, [f["fix"] for f in fixes.get(r["name"], [])]) for r in rows]

	# ---- versions: files, frames, thumbs -----------------------------------------------------
	def version_media_rows(self, version_names) -> dict[str, list]:
		return self.child("Studio Version Media", "Studio Version", version_names, version_wire.MEDIA_ROW_FIELDS)

	def version_frame_rows(self, version_names) -> dict[str, list]:
		return self.child("Studio Version Frame", "Studio Version", version_names, version_wire.FRAME_ROW_FIELDS)

	def thumbs(self, version_rows) -> dict[str, dict | None]:
		"""``Media`` of the first file (or the first frame) of each version."""
		names = [v["name"] for v in version_rows]
		files = self.version_media_rows(names)
		frames = self.version_frame_rows([v["name"] for v in version_rows if v.get("kind") == "story"])
		assets = self.bulk("Studio Asset", [r["asset"] for rs in frames.values() for r in rs[:1]], ASSET_FIELDS)
		wanted = [rs[0]["media"] for rs in files.values() if rs] + [a.get("media") for a in assets.values()]
		media = self.media(wanted)
		out: dict[str, dict | None] = {}
		for v in version_rows:
			n = v["name"]
			if files.get(n):
				out[n] = media.get(files[n][0]["media"])
			elif frames.get(n):
				out[n] = media.get((assets.get(frames[n][0]["asset"]) or {}).get("media"))
			else:
				out[n] = None
		return out

	# ---- posts -----------------------------------------------------------------------------
	def posts_of_versions(self, version_names) -> dict[str, dict]:
		"""The post that carries each version: the earliest slot among its non-cancelled posts."""

		def fetch(names):
			rows = get_all(
				"Social Post",
				filters={"studio_version": ["in", sorted(names)], "status": ["!=", "Cancelled"]},
				fields=post_wire.POST_FIELDS,
				order_by="slot_time asc",
			)
			out: dict[str, dict] = {}
			for r in rows:
				cur = out.get(r["studio_version"])
				if cur is None or str(r.get("slot_time") or "9999") < str(cur.get("slot_time") or "9999"):
					out[r["studio_version"]] = r
			return out

		return self._once("post_of_version", version_names, fetch)

	def load_posts(self, piece_names=(), version_names=(), post_names=()) -> None:
		"""Memo only: read the posts of these pieces, of these versions and with these names in ONE query, and answer
		``posts_of_versions``, ``published_versions``, ``published_pieces``, ``bulk("Social Post", ...)`` and ``posts_of``
		for those names from memory (each answer is the filter its own read applied)."""
		if self._memo is None:
			return
		pieces, versions = sorted({n for n in piece_names if n}), sorted({n for n in version_names if n})
		names = sorted({n for n in post_names if n})
		ors = [[f, "in", v] for f, v in (("studio_piece", pieces), ("studio_version", versions), ("name", names)) if v]
		if not ors:
			return
		rows = get_all("Social Post", or_filters=ors, fields=post_wire.POST_FIELDS, order_by="slot_time asc")
		self._post_rows = {**self._post_rows, **{r["name"]: r for r in rows}}
		memo = self._memo
		earliest = memo.setdefault("post_of_version", {})
		pub_v = memo.setdefault("published_version", {})
		pub_p = memo.setdefault("published_piece", {})
		by_piece = memo.setdefault("posts_of_piece", {})
		by_name = memo.setdefault(("bulk", "Social Post", tuple(sorted(set(post_wire.POST_FIELDS) | {"name"}))), {})
		for v in versions:
			mine = [r for r in rows if r.get("studio_version") == v]
			cur = None
			for r in mine:
				if r.get("status") != "Cancelled" and (cur is None or str(r.get("slot_time") or "9999") < str(cur.get("slot_time") or "9999")):
					cur = r
			earliest[v] = cur
			pub_v[v] = True if any(r.get("status") == "Published" for r in mine) else None
		for p in pieces:
			mine = [r for r in rows if r.get("studio_piece") == p]
			pub_p[p] = True if any(r.get("status") == "Published" for r in mine) else None
			by_piece[p] = mine or None
		for r in rows:
			by_name[r["name"]] = r
		for n in names:
			by_name.setdefault(n, None)

	def posts_of(self, piece_name) -> list[dict]:
		"""The posts of one piece, earliest slot first (from ``load_posts`` when it covered the piece)."""
		return self._once(
			"posts_of_piece",
			[piece_name],
			lambda miss: {
				n: rows
				for n in miss
				if (rows := get_all("Social Post", filters={"studio_piece": n}, fields=post_wire.POST_FIELDS, order_by="slot_time asc"))
			},
		).get(piece_name, [])

	def loaded_posts(self) -> list[dict]:
		"""Every post ``load_posts`` has read, earliest slot first."""
		return sorted(self._post_rows.values(), key=lambda r: str(r.get("slot_time") or ""))

	def published_versions(self, version_names) -> set[str]:
		def fetch(names):
			rows = get_all(
				"Social Post",
				filters={"studio_version": ["in", sorted(names)], "status": "Published"},
				fields=["studio_version"],
			)
			return {r["studio_version"]: True for r in rows}

		return set(self._once("published_version", version_names, fetch))

	# ---- versions ----------------------------------------------------------------------------
	def versions(self, rows, piece_rows=None) -> list[dict]:
		"""``[Version]`` for Studio Version rows (as read with ``version_wire.VERSION_FIELDS``), in the order given."""
		if not rows:
			return []
		names = [r["name"] for r in rows]
		pieces = (
			piece_rows
			if piece_rows is not None
			else self.bulk("Studio Piece", [r["piece"] for r in rows], piece_wire.PIECE_FIELDS)
		)
		files = self.version_media_rows(names)
		frames = self.version_frame_rows([r["name"] for r in rows if r.get("kind") == "story"])
		assets = self.bulk("Studio Asset", [f["asset"] for fs in frames.values() for f in fs], ASSET_FIELDS)
		media = self.media(
			[f["media"] for fs in files.values() for f in fs] + [a.get("media") for a in assets.values()]
		)
		ratings = get_all(
			"Studio Rating", filters={"version": ["in", names]}, fields=rating_wire.RATING_FIELDS
		)
		by_version: dict[str, list] = {}
		for r in ratings:
			by_version.setdefault(r["version"], []).append(r)
		comments = get_all(
			"Comment",
			filters={
				"reference_doctype": "Studio Version",
				"reference_name": ["in", names],
				"comment_type": "Comment",
			},
			fields=["reference_name", "studio_frame"],
		)
		count: dict[str, int] = {}
		frame_count: dict[str, int] = {}
		for c in comments:
			count[c["reference_name"]] = count.get(c["reference_name"], 0) + 1
			if c.get("studio_frame"):
				frame_count[c["studio_frame"]] = frame_count.get(c["studio_frame"], 0) + 1
		finals = self.newest_by(
			[v for v in self.verdict_rows(version_names=names) if v.get("phase") == "final"], "version"
		)
		final_wire = dict(zip(finals, self.verdict_with_fixes(list(finals.values())), strict=False))
		posts = self.posts_of_versions(names)
		published = self.published_versions(names)
		group_members = self.variant_members([r.get("variant_group") for r in rows])
		out = []
		for r in rows:
			piece = pieces.get(r["piece"]) or {}
			awaiting = version_rules.awaiting_review(
				piece.get("stage"), r.get("is_current"), r.get("review_outcome")
			)
			mine = (
				next((x for x in by_version.get(r["name"], []) if x.get("person") == self.me), None)
				if self.me
				else None
			)
			post = posts.get(r["name"])
			out.append(
				version_wire.version(
					r,
					piece=version_wire.piece_ref(piece)
					if piece
					else {"id": r["piece"], "title": r["piece"], "format": "reel", "stage": "Idea"},
					files=version_wire.version_files(files.get(r["name"], []), media),
					frames=version_wire.story_frames(
						frames.get(r["name"], []), assets, media, frame_count, self.people
					),
					rating=rating_wire.stats(by_version.get(r["name"], []), self.people),
					my_rating=rating_wire.rating(mine, self.people) if mine else None,
					comments_count=count.get(r["name"], 0),
					verdict=final_wire.get(r["name"]),
					post=post_wire.post_brief(post, self.post_state_of(post, piece.get("stage") if piece else None)) if post else None,
					caption=(post or {}).get("caption"),
					people=self.people,
					awaiting_review=awaiting,
					roles=self.roles,
					siblings=[n for n in group_members.get(r.get("variant_group") or "", ()) if n != r["name"]],
					action_state={
						"_piece_stage": piece.get("stage"),
						"_mine": self.is_mine(piece) if piece else False,
						**self.review_state(piece, r, r["name"] in published),
					},
				)
			)
		return out

	def variant_members(self, groups) -> dict[str, list[str]]:
		"""``{variant_group: [version ids]}`` (oldest first) for the groups given; one read for all of them."""
		wanted = sorted({g for g in groups if g})
		if not wanted:
			return {}
		out: dict[str, list[str]] = {}
		for r in get_all("Studio Version", filters={"variant_group": ["in", wanted]}, fields=["name", "variant_group", "creation"]):
			out.setdefault(r["variant_group"], []).append(r)
		return {g: [m["name"] for m in sorted(ms, key=lambda m: (str(m.get("creation") or ""), m["name"]))] for g, ms in out.items()}

	def review_state(self, piece, version, published) -> dict:
		"""What the founder may do with a version now, from the approval rules (``approval.approve_state_problems``,
		``approval.fix_problems``): ``_can_approve``, ``_can_fix``, ``_can_clear``. The machine gate is not asked
		here: a failing gate shows on the piece (``gate``), not as a missing button."""
		none = {"_can_approve": False, "_can_fix": False, "_can_clear": False}
		if not piece or not actor.can_approve(self.roles, piece.get("format")) or published or not version.get("is_current"):
			return none
		outcome = version.get("review_outcome") or ""
		return {
			"_can_approve": outcome != "Approved" and not approval.approve_state_problems(piece, version),
			"_can_fix": outcome != "Fix" and not approval.fix_problems(piece, "reason", published),
			"_can_clear": bool(outcome),
		}

	def published_pieces(self, piece_names) -> set[str]:
		"""Pieces with a Published post (a piece that went out cannot be sent back to review)."""

		def fetch(names):
			rows = get_all(
				"Social Post", filters={"studio_piece": ["in", sorted(names)], "status": "Published"}, fields=["studio_piece"]
			)
			return {r["studio_piece"]: True for r in rows}

		return set(self._once("published_piece", piece_names, fetch))

	def piece_facts(self, row, published) -> dict:
		"""The few facts ``lifecycle.allowed_moves`` reads about a piece."""
		return {"posts": [{"status": "Published"}] if published else []}

	def allowed_moves(self, row, published) -> list[dict]:
		return lifecycle.allowed_moves(row, self.actor, self.piece_facts(row, published))

	def version_briefs(self, version_rows, piece_stage_of) -> dict[str, dict]:
		"""``VersionBrief`` per version name; ``piece_stage_of`` maps a piece name to its stage."""
		thumbs = self.thumbs(version_rows)
		return {
			v["name"]: version_wire.version_brief(
				v,
				version_rules.awaiting_review(
					piece_stage_of.get(v["piece"]), v.get("is_current"), v.get("review_outcome")
				),
				thumbs.get(v["name"]),
			)
			for v in version_rows
		}

	# ---- posts ---------------------------------------------------------------------------------
	def post_summaries(self, rows) -> list[dict]:
		"""``[PostSummary]`` for Social Post rows (``post_wire.POST_FIELDS``), in the order given."""
		if not rows:
			return []
		piece_names = [r.get("studio_piece") for r in rows]
		pieces = self.bulk("Studio Piece", piece_names, piece_wire.PIECE_FIELDS)
		versions = self.bulk(
			"Studio Version",
			[
				r.get("studio_version") or (pieces.get(r.get("studio_piece")) or {}).get("current_version")
				for r in rows
			],
			version_wire.VERSION_FIELDS,
		)
		thumbs = self.thumbs(list(versions.values()))
		files = self.version_media_rows(list(versions))
		finals = self.newest_by(
			[v for v in self.verdict_rows(version_names=list(versions)) if v.get("phase") == "final"],
			"version",
		)
		moments = self.bulk("Studio Moment", [r.get("moment") for r in rows], ["title", "kind", "effective_date"])
		lookahead = float(get_rule("slot_lookahead_h"))
		out = []
		for r in rows:
			piece = pieces.get(r.get("studio_piece"))
			vname = r.get("studio_version") or (piece or {}).get("current_version")
			version = versions.get(vname) or {}
			final = finals.get(vname)
			video_ok = bool(version.get("kind") == "video" and files.get(vname))
			run_ok = bool(final and final.get("verdict") == "RUN" and not final.get("stale"))
			blocker = derived.post_blocker(
				{
					"status": r.get("status"),
					"slot_time": r.get("slot_time"),
					"channel": r.get("studio_channel"),
					"posting_mode": r.get("posting_mode"),
					"preflight_ok": r.get("preflight_ok"),
					"preflight_report": r.get("preflight_report"),
				},
				piece,
				self.now,
				has_video_file=video_ok,
				final_run_ok=run_ok,
				lookahead_h=lookahead,
			)
			out.append(
				post_wire.post_summary(
					r,
					piece=version_wire.piece_ref(piece) if piece else None,
					thumb=thumbs.get(vname),
					moment=moment_wire.moment_ref(moments[r["moment"]])
					if r.get("moment") in moments
					else None,
					blocker=blocker,
					people=self.people,
					state=self.post_state_of(r, (piece or {}).get("stage")),
				)
			)
		return out

	def post_state_of(self, row, piece_stage) -> dict:
		"""``post_wire.state_fields`` of a post: its piece's stage, the clock of this loader and the missed grace rule."""
		if getattr(self, "_grace_h", None) is None:
			self._grace_h = float(get_rule("trial_grace_h"))  # read once per loader, not once per post
		return post_wire.state_fields(row, piece_stage, self.now, self._grace_h)

	def post_briefs_of_pieces(self, piece_rows) -> dict[str, dict | None]:
		"""``PostBrief`` of each piece's ``next_post``."""
		posts = self.bulk("Social Post", [p.get("next_post") for p in piece_rows], post_wire.POST_FIELDS)
		return {
			p["name"]: (
				post_wire.post_brief(posts[p["next_post"]], self.post_state_of(posts[p["next_post"]], p.get("stage")))
				if p.get("next_post") in posts
				else None
			)
			for p in piece_rows
		}

	# ---- pieces --------------------------------------------------------------------------------
	def piece_summaries(self, rows, with_paid=False) -> list[dict]:
		"""``[PieceSummary]`` for Studio Piece rows (``piece_wire.PIECE_FIELDS``), in the order given. ``with_paid`` adds
		``paid_result`` (contract 1.15: what the linked Meta ads did), for the reads that list it: three more flat queries."""
		if not rows:
			return []
		names = [r["name"] for r in rows]
		flavours = self.flavour_refs(names)
		cur = self.bulk("Studio Version", [r.get("current_version") for r in rows], version_wire.VERSION_FIELDS)
		briefs = self.version_briefs(list(cur.values()), {r["name"]: r.get("stage") for r in rows})
		newest = self.newest_by(self.verdict_rows(piece_names=names), "piece")
		finals = self.newest_by(
			[v for v in self.verdict_rows(version_names=list(cur)) if v.get("phase") == "final"], "version"
		)
		next_posts = self.bulk("Social Post", [r.get("next_post") for r in rows], post_wire.POST_FIELDS)
		published = self.published_pieces(names)
		cur_files = self.version_media_rows(list(cur))
		campaign_titles = {
			n: c.get("title")
			for n, c in self.bulk("Studio Campaign", [r.get("campaign") for r in rows], ["title"]).items()
		}
		lookahead = float(get_rule("slot_lookahead_h"))
		results = None
		if with_paid:
			from jarz_social.services.studio import paid_cycle

			results = paid_cycle.results_for(names)
		out = []
		for r in rows:
			brief = briefs.get(r.get("current_version"))
			post = next_posts.get(r.get("next_post"))
			final = finals.get(r.get("current_version"))
			blocker = (
				derived.post_blocker(
					{
						"status": post.get("status"),
						"slot_time": post.get("slot_time"),
						"channel": post.get("studio_channel"),
						"posting_mode": post.get("posting_mode"),
						"preflight_ok": post.get("preflight_ok"),
						"preflight_report": post.get("preflight_report"),
					},
					r,
					self.now,
					has_video_file=bool(
						cur.get(r.get("current_version"), {}).get("kind") == "video"
						and cur_files.get(r.get("current_version"))
					),
					final_run_ok=bool(final and final.get("verdict") == "RUN" and not final.get("stale")),
					lookahead_h=lookahead,
				)
				if post
				else None
			)
			out.append(
				piece_wire.summary(
					r,
					flavours=flavours.get(r["name"], []),
					assignee=self.people.key(r.get("assignee")),
					picture=(brief or {}).get("thumb"),
					verdict=verdict_wire.verdict_brief(newest.get(r["name"])),
					current_version=brief,
					next_post=post_wire.post_brief(post, self.post_state_of(post, r.get("stage"))) if post else None,
					blocked=derived.piece_blocked(blocker),
					waiting_for=derived.waiting_for(
						r.get("stage"), (cur.get(r.get("current_version")) or {}).get("review_outcome"), True,
						r.get("ad_decision"),
					),
					ad_decision=piece_wire.ad_decision_wire(r, self.people),
					campaign_title=campaign_titles.get(r.get("campaign")),
					**({"paid_result": results.get(r["name"])} if results is not None else {}),
					roles=self.roles,
					action_state={
						"_mine": self.is_mine(r),
						"_allowed": self.allowed_moves(r, r["name"] in published),
					},
				)
			)
		return out

	# ---- comments ------------------------------------------------------------------------------
	def comments(self, rows, version_name=None) -> list[dict]:
		frames = {}
		if version_name:
			frames = {
				f["name"]: i
				for i, f in enumerate(self.version_frame_rows([version_name]).get(version_name, []), 1)
			}
		return [comment_wire.comment(r, self.people, frames) for r in rows]
