"""CampaignRow, Campaign, CampaignPiece and the small shapes inside them (contract 1.22). DB: Studio Campaign with the
child ``shoots`` (Studio Campaign Shoot).

Pure: ``campaigns_api`` reads everything first (pieces, versions, flags, thumbs) and passes it in.
"""

from __future__ import annotations

from jarz_social.services.studio.wire._fmt import iso_date, iso_dt, text_or_none

CAMPAIGN_FIELDS = [
	"name", "title", "topic", "kind", "month", "flavour", "launch", "campaign_owner", "drive_folder", "note",
	"current_round", "round_bumped_at", "closed", "closed_on", "closed_by", "last_activity", "legacy_batch",
	"creation", "modified",
]  # fmt: skip

TOTAL_KEYS = ("pieces", "approved", "waiting", "posted", "in_ads", "not_used", "idea_groups")


def empty_totals() -> dict:
	return {k: 0 for k in TOTAL_KEYS}


def row(c, *, status: str, no_date: bool, totals: dict, flavour, launch, launch_date, owner, cover_thumb) -> dict:
	"""``CampaignRow``. ``flavour``: ``FlavourRef``; ``launch``: ``MomentRef``; ``owner``: ``PersonRef``; ``cover_thumb``:
	``Media`` (each or None)."""
	return {
		"id": c.get("name"),
		"title": c.get("title"),
		"topic": c.get("topic"),
		"kind": c.get("kind"),
		"month": iso_date(c.get("month")),
		"flavour": flavour,
		"launch": launch,
		"launch_date": iso_date(launch_date),
		"no_date": bool(no_date),
		"status": status,
		"closed": bool(c.get("closed")),
		"owner": owner,
		"drive_folder": text_or_none(c.get("drive_folder")),
		"current_round": int(c.get("current_round") or 1),
		"last_activity": iso_dt(c.get("last_activity")),
		"totals": {k: int(totals.get(k) or 0) for k in TOTAL_KEYS},
		"cover_thumb": cover_thumb,
	}


def shoot_ref(r) -> dict:
	return {"id": r.get("name"), "title": r.get("title") or "", "shoot_date": iso_date(r.get("shoot_date"))}


def campaign(row_wire: dict, *, c, shoots: list, pieces: list) -> dict:
	"""``Campaign``: the row, plus the note, the shoots, the rounds ``[1..n]`` and the pieces."""
	out = dict(row_wire)
	out.update(
		{
			"note": text_or_none(c.get("note")),
			"shoots": shoots,
			"rounds": list(range(1, int(c.get("current_round") or 1) + 1)),
			"pieces": pieces,
		}
	)
	return out


def piece(summary: dict, *, waiting: bool, posted: bool, in_ads: bool) -> dict:
	"""``CampaignPiece`` from a ``PieceSummary`` (the app's own piece wire) plus the three flags the campaign reads."""
	brief = summary.get("current_version")
	verdict = summary.get("verdict")
	flavours = summary.get("flavours") or []
	return {
		"id": summary["id"],
		"title": summary.get("title"),
		"format": summary.get("format"),
		"flavour": flavours[0] if flavours else None,
		"idea_group": summary.get("idea_group"),
		"hook": summary.get("hook_no"),  # h1, h2, h3 (the piece's own ``hook`` is the hook-type label)
		"stage": summary.get("stage"),
		"use": summary.get("use"),
		"parked": summary.get("parked"),
		"rejected": summary.get("rejected"),
		"current_version": (
			{
				"id": brief["id"],
				"number": brief["version_no"],
				"round": brief.get("round"),
				"thumb": brief.get("thumb"),
				"outcome": brief.get("review_outcome"),
			}
			if brief
			else None
		),
		"waiting": bool(waiting),
		"posted": bool(posted),
		"in_ads": bool(in_ads),
		"sell": {"score": verdict.get("sell"), "verdict": verdict.get("label")} if verdict else None,
	}
