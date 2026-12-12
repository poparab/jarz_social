"""A multi-clip story: which clips are already out, and what a retry may do with the next one.

A story post with several video clips is published clip by clip, each clip its own story item, in frame order. The
state of each clip is stored on its Post Asset row (``ig_container_id``, ``ig_media_id``, ``ig_posted_url``), committed
the moment Instagram answers, so a retry never posts a clip twice. Pure functions only: the Graph calls are in
``publisher._publish_story_frames``.
"""

from __future__ import annotations

from jarz_social.services.studio.publish import resume

GAP_SECONDS = 3  # a short pause between two story items

DONE = "done"  # the clip is live and its id is known
SAFE = "safe"  # nothing went out for this clip (or Instagram refused it): it may be tried
UNSAFE = "unsafe"  # the publish call was started and its answer was never logged: the clip may be live

_NETWORK = ("timeout", "network")


def step(idx_1based: int, what: str) -> str:
	"""Publish Log step of one clip: ``story_create_2``, ``story_poll_2``, ``story_publish_2``."""
	return f"story_{what}_{idx_1based}"


def label(i: int, n: int) -> str:
	return f"Clip {i} of {n}"


def frame_done(asset) -> bool:
	"""The clip was published for the file it holds now (an edited url is a different clip)."""
	get = (lambda k: asset.get(k)) if isinstance(asset, dict) else (lambda k: getattr(asset, k, None))
	return bool(get("ig_media_id") and get("ig_posted_url") and get("ig_posted_url") == get("url"))


def frame_publish_state(i: int, rows) -> tuple[str, str | None]:
	"""``(state, media_id)`` for clip ``i`` (1-based) from its Publish Log rows (oldest first; dicts with ``step``, ``ok``,
	``response``, ``error_code``, ``http_status``). Used when the clip has no stored media id: the id may still be in the
	log (a crash between Instagram's answer and the save), or the publish call may have started with no answer."""
	publish, started = step(i, "publish"), resume.started_step(step(i, "publish"))
	state, media = SAFE, None
	for r in rows or ():
		name = r.get("step")
		if name == started:
			state = UNSAFE
		elif name == publish:
			if r.get("ok"):
				media = resume.media_id_from_response(r.get("response"))
				return (DONE, media) if media else (UNSAFE, None)
			code = str(r.get("error_code") or "")
			http = int(r.get("http_status") or 0)
			state = UNSAFE if (code in _NETWORK or not code or http >= 500) else SAFE  # Meta refused it: nothing went out
	return state, media


def unsafe_message(i: int, n: int) -> str:
	return (
		f"{label(i, n)}: Instagram was asked to publish it and its answer was never logged, so it may already be live. "
		"Check the account, then post the rest by hand."
	)
