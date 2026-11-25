"""The cross-table facts every transform needs, computed once from the export (pure, no frappe).

* which old items are piece Versions and which are Assets (13.3, 4.4, 4.10);
* version numbers per piece (13.3);
* the media registry: one Studio Media per distinct file, however many items point at it (``s3_key`` is unique);
* the story-task pieces (13.4).

Nothing here writes; the transform modules read it. A bad row is a problem entry, never an exception.
"""

from __future__ import annotations

from typing import Any

from jarz_social.migrate import media_keys
from jarz_social.migrate.common import Problems, Ref, blank, cint, jload, nn, num, stamps, text
from jarz_social.migrate.source import Export

IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic")
VIDEO_EXT = (".mp4", ".mov", ".m4v", ".webm")


def media_kind(k: Any, a: str) -> str:
	k = text(k).lower()
	if k in ("video", "image"):
		return k
	if k in ("photo", "static", "carousel"):
		return "image"
	return "video" if text(a).lower().endswith(VIDEO_EXT) else "image"


class MediaRegistry:
	"""One Studio Media record per distinct file. Entries that point at the same file share it."""

	def __init__(self, problems: Problems, prefix: str | None = None):
		self.problems = problems
		self.prefix = prefix
		self.docs: dict[str, dict] = {}  # canonical legacy id -> doc
		self.by_file: dict[str, str] = {}  # file key -> canonical legacy id
		self.alias: dict[str, str] = {}  # any entry legacy id -> canonical legacy id

	def add(self, legacy_id: str, a: Any, *, table: str, source: str, kind: Any = None, t: Any = None, p: Any = None,
	        w: Any = None, h: Any = None, lang: Any = None, extra: dict | None = None) -> str | None:  # fmt: skip
		"""Register one file entry; returns the canonical legacy id of its Studio Media (None when it has no file)."""
		try:
			loc = media_keys.locate(a, self.prefix)
		except ValueError as e:  # a '..' path or a bad prefix: a problem entry, never a crash
			self.problems.add(table, legacy_id, "media_path_refused", str(e))
			return None
		if loc is None:
			self.problems.add(table, legacy_id, "media_no_file", "a media entry has no file path")
			return None
		file_key = loc["s3_key"] or ("server:" + str(loc["server_rel"] or loc["cdn_url"]))
		if file_key in self.by_file:
			canon = self.by_file[file_key]
			self.alias[legacy_id] = canon
			doc = self.docs[canon]
			for f, v in (("thumb_url", media_keys.url_of(t)), ("poster_url", media_keys.url_of(p))):
				if v and not doc.get(f):
					doc[f] = v
			self.problems.add(table, legacy_id, "media_shared", f"same file as {canon}; one Studio Media is used for both")
			return canon
		doc = {
			"doctype": "Studio Media",
			"legacy_id": legacy_id,
			"kind": media_kind(kind, text(a)),
			"s3_key": loc["s3_key"],
			"cdn_url": loc["cdn_url"],
			"thumb_url": media_keys.url_of(t),
			"poster_url": media_keys.url_of(p),
			"width": cint(w) or None,
			"height": cint(h) or None,
			"lang": text(lang) if text(lang) in ("en", "ar") else None,
			"storage": "s3" if loc["storage"] == "s3" else "review_server",
			"source": source,
			"_server_path": loc["server_rel"],
			"_planned_s3_key": loc["planned_s3_key"],
		}
		if loc["storage"] == "external":
			self.problems.add(table, legacy_id, "media_external_url", f"file is outside S3 and the review server: {loc['cdn_url']}")
		if extra:
			doc.update({k: v for k, v in extra.items() if v is not None})
		self.docs[legacy_id] = doc
		self.by_file[file_key] = legacy_id
		self.alias[legacy_id] = legacy_id
		return legacy_id

	def ref(self, legacy_id: str | None) -> Ref | None:
		c = self.alias.get(legacy_id or "")
		return Ref("Studio Media", c) if c else None


class Context:
	def __init__(self, src: Export, problems: Problems | None = None, legacy_media_prefix: str | None = None):
		self.src = src
		self.problems = problems or Problems()
		P = self.problems
		self.people = {r["k"] for r in src.rows("people") if r.get("k")}
		self.flavours = {r["id"] for r in src.rows("flavour") if r.get("id")}
		self.piece_rows = {r["id"]: r for r in src.rows("st_piece")}
		self.item_rows = {r["id"]: r for r in src.rows("items")}
		self.item_body: dict[str, dict] = {}
		for iid, r in self.item_rows.items():
			b = jload(r.get("body"), None)
			if not isinstance(b, dict):
				P.add("items", iid, "body_not_json", "item body is missing or not a JSON object; imported with an empty body")
				b = {}
			self.item_body[iid] = b

		self.legacy_media_prefix = legacy_media_prefix
		self.media = MediaRegistry(P, legacy_media_prefix)
		self.item_media: dict[str, list[tuple[str | None, str | None]]] = {}  # item -> [(entry legacy id, lang)]
		self._register_item_media()
		self.story_media: dict[str, str | None] = {}
		self._register_story_media()
		self.ref_image: dict[str, str | None] = {}
		self.comp_image: dict[str, str | None] = {}
		self._register_image_media()

		self._number_versions()
		self.asset_of_item: dict[str, str] = {}  # old item id -> Studio Asset legacy id (items that are not versions)
		for iid in self.item_rows:
			if iid not in self.version_of_item:
				self.asset_of_item[iid] = iid
		self.story_asset = {r["id"]: r["id"] for r in src.rows("story")}
		self.story_tasks = {r["id"]: r for r in src.rows("st_task") if r.get("kind") == "story" and not cint(r.get("archived"))}
		self.post_rows = {r["id"]: r for r in src.rows("st_post") if not cint(r.get("archived"))}
		self.live_post_ids = set(self.post_rows) | {f"task:{i}" for i in self.story_tasks}

	# ------------------------------------------------------------------ media

	def _register_item_media(self) -> None:
		for iid, b in self.item_body.items():
			entries = b.get("media") if isinstance(b.get("media"), list) else []
			out = []
			for i, m in enumerate(entries):
				if not isinstance(m, dict):
					self.problems.add("items", iid, "media_entry_bad", f"media entry {i} is not an object")
					continue
				lid = f"{iid}#{i}"
				ok = self.media.add(lid, m.get("a"), table="items", source="legacy_item", kind=m.get("k"), t=m.get("t"),
				                    p=m.get("p"), w=m.get("w"), h=m.get("h"), lang=m.get("l"))  # fmt: skip
				if ok:
					out.append((lid, text(m.get("l")) or None))
			self.item_media[iid] = out

	def _register_story_media(self) -> None:
		for r in self.src.rows("story"):
			b = jload(r.get("body"), {}) or {}
			extra = {"sha256": nn(b.get("sha") or r.get("sha")), "bytes": cint(b.get("bytes")) or None,
			         "duration_s": num(b.get("dur"))}  # fmt: skip
			if text(b.get("kind")) != "video":
				extra["duration_s"] = None  # the old inbox stored a fake duration on photos
			lid = f"story:{r['id']}"
			ok = self.media.add(lid, b.get("a"), table="story", source="legacy_story", kind=b.get("kind"), t=b.get("t"),
			                    w=b.get("w"), h=b.get("h"), extra=extra)  # fmt: skip
			self.story_media[r["id"]] = ok

	def _register_image_media(self) -> None:
		for r in self.src.rows("ref"):
			img = (jload(r.get("body"), {}) or {}).get("img")
			if isinstance(img, dict) and img.get("a"):
				self.ref_image[r["id"]] = self.media.add(f"ref:{r['id']}", img.get("a"), table="ref",
				                                         source="legacy_reference", t=img.get("t"), w=img.get("w"), h=img.get("h"))  # fmt: skip
		for r in self.src.rows("comp"):
			img = (jload(r.get("body"), {}) or {}).get("img")
			if isinstance(img, dict) and img.get("a"):
				self.comp_image[r["k"]] = self.media.add(f"comp:{r['k']}", img.get("a"), table="comp",
				                                         source="legacy_reference", t=img.get("t"), w=img.get("w"), h=img.get("h"))  # fmt: skip

	# ------------------------------------------------------------------ versions (13.3)

	def _number_versions(self) -> None:
		P = self.problems
		links = sorted(self.src.rows("st_version"), key=lambda r: r.get("id") or 0)
		self.version_of_item: dict[str, str] = {}  # item id -> version legacy id of its first piece
		self.versions: dict[str, dict] = {}  # version legacy id -> {piece, item, no}
		by_piece: dict[str, list[dict]] = {}
		for r in links:
			pid, iid = r.get("piece_id"), r.get("media_id")
			if pid not in self.piece_rows:
				P.add("st_version", r.get("id"), "version_piece_missing", f"piece {pid} does not exist; link skipped")
				continue
			if iid not in self.item_rows:
				P.add("st_version", r.get("id"), "version_item_missing", f"item {iid} does not exist; link skipped")
				continue
			if iid in self.version_of_item:
				lid = f"{iid}@{pid}"
				P.add("st_version", r.get("id"), "item_in_many_pieces",
				      f"item {iid} is a version of more than one piece; the extra link becomes {lid}")  # fmt: skip
			else:
				lid = iid
				self.version_of_item[iid] = lid
			by_piece.setdefault(pid, []).append({"lid": lid, "item": iid, "ord": r.get("ord") or 0})
		for pid, rows in by_piece.items():
			def key(x):
				b = self.item_body.get(x["item"], {})
				v = num(b.get("v"))
				return (v if v is not None else 1.0, x["ord"], self.item_rows[x["item"]].get("ord") or 0)

			for n, x in enumerate(sorted(rows, key=key), 1):
				self.versions[x["lid"]] = {"piece": pid, "item": x["item"], "no": n}

	def item_created(self, item_id: str) -> str:
		from jarz_social.migrate.common import cairo_dt

		b = self.item_body.get(item_id, {})
		return cairo_dt(b.get("created")) or cairo_dt(self.item_rows.get(item_id, {}).get("updated")) or ""

	def piece_versions(self, pid: str) -> list[tuple[int, str, str]]:
		"""``[(version_no, version legacy id, item created)]`` of a piece, by version_no."""
		return sorted((v["no"], lid, self.item_created(v["item"])) for lid, v in self.versions.items() if v["piece"] == pid)

	def verdict_version(self, row: dict) -> str | None:
		"""Version legacy id for a final verdict (4.7): the newest version created not after the verdict, else the newest."""
		from jarz_social.migrate.common import cairo_dt

		vs = self.piece_versions(row.get("piece_id"))
		if not vs:
			return None
		at = cairo_dt(row.get("created")) or ""
		ok = [v for v in vs if v[2] and v[2] <= at]
		return (max(ok, key=lambda v: (v[2], v[0])) if ok else vs[-1])[1]

	def version_ref(self, item_id: str) -> Ref | None:
		lid = self.version_of_item.get(item_id)
		return Ref("Studio Version", lid) if lid else None

	def item_target(self, item_id: str) -> tuple[str, Ref] | None:
		"""``('version'|'asset', Ref)`` for an old item id, or None when the item does not exist."""
		if item_id in self.version_of_item:
			return "version", Ref("Studio Version", self.version_of_item[item_id])
		if item_id in self.asset_of_item:
			return "asset", Ref("Studio Asset", self.asset_of_item[item_id])
		if item_id in self.story_asset:
			return "asset", Ref("Studio Asset", self.story_asset[item_id])
		return None


def piece_stamps(r: dict) -> dict:
	return stamps(r)


__all__ = ["Context", "MediaRegistry", "blank"]
