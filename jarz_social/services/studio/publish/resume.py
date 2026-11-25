"""Exactly once: what a retry may do with a post that was claimed earlier, decided from what was stored.

The risky moment is the one network call that makes a post public. Before it, a ``<step>_started`` row is
written to Publish Log; after it, Meta's answer is logged. A retry reads those rows plus the ids stored on the
post, and never posts again when it cannot be sure the first attempt did not go out.
"""

from __future__ import annotations

import json

import frappe

LOG = "Publish Log"

# (channel, step that makes the post public). The marker row of a step is "<step>_started".
FINAL_STEPS = (("Instagram", "publish"), ("Facebook", "fb_publish"), ("Facebook", "fb_reel_finish"))

FRESH = "fresh"  # nothing went out; carry on from the start
RESUME = "resume"  # ids are stored; the publisher resumes from the saved step
RECOVER = "recover"  # the post is live and its id is in the log: store it, never post again
NEEDS_PERSON = "needs_person"  # it may be live: a person checks the account


def started_step(step: str) -> str:
	return f"{step}_started"


def media_id_from_response(response) -> str | None:
	"""The ``id`` in a logged Graph response, or None."""
	if isinstance(response, dict):
		data = response
	else:
		try:
			data = json.loads(response or "")
		except (TypeError, ValueError):
			return None
	value = data.get("id") if isinstance(data, dict) else None
	return str(value) if value else None


def decide(ig_media_id, ig_container_id, rows) -> dict:
	"""``rows``: Publish Log rows of the post as dicts (channel, step, ok, response, ext_id).

	Returns ``{"action": ..., "media_id": ..., "reason": ...}``.
	"""
	rows = list(rows or [])
	if ig_media_id:
		return {"action": RESUME, "media_id": ig_media_id, "reason": "The post id is stored."}
	steps = {(r.get("channel"), r.get("step")): r for r in rows if r.get("ok")}
	ig_done = steps.get(("Instagram", "publish"))
	if ig_done:
		media = ig_done.get("ext_id") or media_id_from_response(ig_done.get("response"))
		if media:
			return {"action": RECOVER, "media_id": media, "reason": "Instagram answered; the id is taken from the log."}
		return {"action": NEEDS_PERSON, "media_id": None, "reason": "Instagram accepted the post but no id was kept."}
	last: dict = {}
	for r in rows:  # oldest first: the last event of a step says where its latest attempt stopped
		key = (r.get("channel"), r.get("step"))
		for channel, step in FINAL_STEPS:
			if key == (channel, step):
				last[(channel, step)] = "answered"
			elif key == (channel, started_step(step)):
				last[(channel, step)] = "started"
	for (channel, step), state in last.items():
		if state == "started":
			return {
				"action": NEEDS_PERSON,
				"media_id": None,
				"reason": f"{channel} was asked to publish ({step}) and the answer was never logged. It may be live.",
			}
	if ig_container_id:
		return {"action": RESUME, "media_id": None, "reason": "A container exists; it is polled, not recreated."}
	return {"action": FRESH, "media_id": None, "reason": "Nothing was sent."}


def load_rows(post_name: str) -> list[dict]:
	return list(
		frappe.get_all(
			LOG,
			filters={"social_post": post_name, "step": ["in", _all_steps()]},
			fields=["channel", "step", "ok", "response", "ext_id"],
			order_by="creation asc",
			limit_page_length=0,
		)
		or []
	)


def _all_steps() -> list[str]:
	out = []
	for _channel, step in FINAL_STEPS:
		out += [step, started_step(step)]
	return out


def write_log(post_name, channel, step, ok, attempt=None, response=None, error_code=None, ext_id=None, permalink=None, strict=False) -> None:
	"""One Publish Log row, committed at once. Raises only when ``strict``."""
	try:
		frappe.get_doc(
			{
				"doctype": LOG,
				"social_post": post_name,
				"channel": channel,
				"step": step,
				"ok": 1 if ok else 0,
				"attempt": attempt,
				"response": (response if isinstance(response, str) else json.dumps(response, ensure_ascii=False, default=str))[:5000]
				if response is not None
				else None,
				"error_code": str(error_code) if error_code else None,
				"ext_id": ext_id,
				"permalink": permalink,
			}
		).insert(ignore_permissions=True)
		frappe.db.commit()
	except Exception:
		if strict:
			raise
		try:
			frappe.logger("jarz_social").warning("Publish Log write failed")
		except Exception:
			pass


def mark_started(post_name, channel, step, attempt=None) -> None:
	"""Written and committed immediately before the call that makes the post public. Raises when it cannot be
	written: a post that cannot be protected is not sent."""
	write_log(post_name, channel, started_step(step), True, attempt=attempt, response="about to publish", strict=True)
