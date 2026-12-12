"""The ``rename_flavour`` data job: give a flavour its new customer-facing name (Abdelrahman, 12 Dec 2026).

Params: ``flavour_id`` (the flavour's id), ``new_name``, ``replace_titles`` (default false). The flavour keeps its id and
its links: it is renamed, never copied. A preview lists every place that still shows the old name: version titles, piece
titles and script lines. Apply renames the flavour and, only when ``replace_titles`` is true, replaces the old name in
the version titles; each version item carries its ``changes`` (was and now). Piece titles and script lines are listed as
mentions only (``kind``), never written here.

The old name is matched whole ("Lotus Cheesecake"); when old and new share the closing words, the leading words alone are
matched too ("Lotus" becomes "Speculoos"). A new name that Lotus or another flavour already carries is refused.
"""

from __future__ import annotations

import re

import frappe

from jarz_social.services.studio import label_job
from jarz_social.services.studio.errors import StudioNotFoundError, StudioValidationError

FLAVOUR = "Studio Flavour"
PIECE = "Studio Piece"
VERSION = "Studio Version"
SCRIPT = "Studio Script Line"
BLOCKED_NEW = re.compile(r"lotus|لوتس", re.IGNORECASE)


def _patterns(old: str, new: str):
	"""``[(regex, replacement)]``: the whole old name, then the differing leading words when the endings match."""
	ow, nw = old.split(), new.split()
	k = 0
	while k < min(len(ow), len(nw)) and ow[-1 - k].lower() == nw[-1 - k].lower():
		k += 1
	out = [(re.compile(re.escape(old), re.IGNORECASE), new)]
	if k and len(ow) > k and len(nw) > k:
		lead_o, lead_n = " ".join(ow[:-k]), " ".join(nw[:-k])
		if lead_o.lower() != lead_n.lower():
			out.append((re.compile(r"(?<![\w])" + re.escape(lead_o) + r"(?![\w])", re.IGNORECASE), lead_n))
	return out


def _swap(text, patterns):
	new = text or ""
	for rx, rep in patterns:
		new = rx.sub(rep, new)
	return new


def _find_flavour(flavour_id):
	fid = str(flavour_id or "").strip()
	for key in ("name", "flavour_id"):
		rows = frappe.get_all(
			FLAVOUR, filters={key: fid}, fields=["name", "flavour_id", "flavour_name", "archived"], limit_page_length=1
		)
		if rows:
			return rows[0]
	raise StudioNotFoundError(f"There is no flavour {fid!r}.")


def run(dry_run: bool, flavour_id=None, new_name=None, replace_titles=False, **_params) -> dict:
	new = " ".join(str(new_name or "").split())
	if not new:
		raise StudioValidationError("new_name is needed.", field="params")
	if BLOCKED_NEW.search(new):
		raise StudioValidationError("The new name cannot be or contain Lotus.", field="params")
	fl = _find_flavour(flavour_id)
	old = fl.get("flavour_name") or ""
	if old == new:
		raise StudioValidationError("The flavour already has that name.", field="params")
	for other in frappe.get_all(FLAVOUR, fields=["name", "flavour_name"], limit_page_length=0):
		if other["name"] != fl["name"] and (other.get("flavour_name") or "").lower() == new.lower():
			raise StudioValidationError("Another flavour already has that name.", field="params")
	patterns = _patterns(old, new) if old else []
	pieces = {
		r["name"]: r
		for r in frappe.get_all(PIECE, fields=["name", "title", "current_version"], limit_page_length=0)
	}
	items = [
		{
			"id": fl["name"], "kind": "flavour", "flavour_id": fl.get("flavour_id") or fl["name"], "title": new,
			"thumb": None, "changes": [{"field": "flavour_name", "label": "Name", "was": old, "now": new}],
		}
	]  # fmt: skip
	version_items, mentions = [], {"versions": 0, "pieces": 0, "script_lines": 0}
	for v in frappe.get_all(VERSION, fields=["name", "piece", "title"], limit_page_length=0):
		now = _swap(v.get("title"), patterns)
		if now == (v.get("title") or ""):
			continue
		mentions["versions"] += 1
		version_items.append(
			{
				"id": v["name"], "kind": "version_title", "piece_id": v.get("piece"), "title": v.get("title"), "thumb": None,
				"changes": [{"field": "title", "label": "Version title", "was": v.get("title"), "now": now}] if replace_titles else [],
				"_now": now,
			}
		)  # fmt: skip
	for p in pieces.values():
		now = _swap(p.get("title"), patterns)
		if now != (p.get("title") or ""):
			mentions["pieces"] += 1
			items.append({"id": p["name"], "kind": "piece_title", "piece_id": p["name"], "title": p.get("title"), "thumb": None, "changes": [], "mention": now})
	for s in frappe.get_all(SCRIPT, filters={"parenttype": PIECE}, fields=["name", "parent", "line"], limit_page_length=0):
		if _swap(s.get("line"), patterns) != (s.get("line") or ""):
			mentions["script_lines"] += 1
			items.append({"id": s["name"], "kind": "script_line", "piece_id": s.get("parent"), "title": s.get("line"), "thumb": None, "changes": [], "mention": _swap(s.get("line"), patterns)})
	items = items[:1] + version_items + items[1:]
	thumbs = label_job.item_thumbs({it["piece_id"]: pieces[it["piece_id"]] for it in items if it.get("piece_id") in pieces}) if len(items) > 1 else {}
	for it in items:
		it["thumb"] = thumbs.get(it.get("piece_id"))
	if not dry_run:
		doc = frappe.get_doc(FLAVOUR, fl["name"])
		doc.set("flavour_name", new)
		doc.save(ignore_permissions=True)
		done = [items[0]]
		if replace_titles:
			for it in version_items:
				d = frappe.get_doc(VERSION, it["id"])
				d.set("title", it["_now"])
				d.save(ignore_permissions=True)
				done.append(it)
		items = done
	for it in items:
		it.pop("_now", None)
	return {
		"counts": {
			"flavour": fl["name"], "was": old, "now": new, "replace_titles": bool(replace_titles),
			"changed": 1 + (len(version_items) if replace_titles else 0),
			"mentions_versions": mentions["versions"], "mentions_pieces": mentions["pieces"],
			"mentions_script_lines": mentions["script_lines"],
		},
		"items": items,
	}  # fmt: skip
