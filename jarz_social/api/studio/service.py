"""Studio ``service`` endpoints (API_CONTRACT 3.18): the calls only Claude and scripts make.

Role V (``studio-bot``) only; ``version_add`` is also open to U (the Colab uploader), which may add files and
nothing else. A person calling any of these is refused (``NOT_PERMITTED``), and no function here approves, sends
back, answers, keeps, drops, rates or sets a stage or an ad's state: those live in other groups and refuse role V.
The one exception is ``piece_reject`` (1.20, founder decision 20 Dec 2026): Rejected, inside narrower rules than
``pieces.reject``; un-rejecting stays the founder's.
Every write takes a ``request_id``; the logic is in ``services/studio/service_*.py``.
"""

from __future__ import annotations

from datetime import date, datetime, time

from jarz_social.api.studio import roles
from jarz_social.api.studio._endpoint import Json, studio_endpoint
from jarz_social.services.studio import (
	service_bulk,
	service_content,
	service_plan,
	service_post,
	service_review,
	service_scorecard,
	service_story,
)
from jarz_social.services.studio import media_thumbs

BOT = (roles.V,)
BOT_AND_UPLOADER = (roles.V, roles.U)


@studio_endpoint(roles=BOT, write=True, idempotent=True)
def ideas_propose(ideas: Json = None, request_id: str = ""):
	return service_content.ideas_propose(ideas)


@studio_endpoint(roles=BOT, write=True, idempotent=True)
def piece_upsert(piece_id: str | None = None, source_key: str | None = None, fields: Json = None, request_id: str = ""):
	return service_content.piece_upsert(piece_id, source_key, fields)


@studio_endpoint(roles=BOT, write=True, idempotent=True)
def piece_reject(piece_id: str | None = None, reason: str | None = None, request_id: str = ""):
	"""1.20: the bot rejects a piece (soft, terminal; only the founder un-rejects). Reason required, stored as
	``Claude: <reason>``; refused on a Scheduled, Posted or Read piece or one with a live post."""
	return service_content.piece_reject(piece_id, reason)


@studio_endpoint(roles=BOT_AND_UPLOADER, write=True, idempotent=True)
def version_add(
	piece_id: str | None = None,
	kind: str | None = None,
	media_ids: Json = None,
	langs: Json = None,
	frames: Json = None,
	title: str | None = None,
	verdict: Json = None,
	gates: Json = None,
	reading: Json = None,
	caption: str | None = None,
	variant_group: str | None = None,
	lang: str | None = None,
	request_id: str = "",
):
	return service_review.version_add(piece_id, kind, media_ids, langs, frames, title, verdict, gates, reading, caption, variant_group, lang)


@studio_endpoint(roles=BOT, write=True, idempotent=True)
def verdict_add(
	piece_id: str | None = None,
	version_id: str | None = None,
	phase: str | None = None,
	verdict: str | None = None,
	sell: float | None = None,
	pct: float | None = None,
	conf: str | None = None,
	judged_on: date | None = None,
	why: str | None = None,
	stops: str | None = None,
	fixes: Json = None,
	batch: str | None = None,
	request_id: str = "",
):
	return service_review.verdict_add(piece_id, version_id, phase, verdict, sell, pct, conf, judged_on, why, stops, fixes, batch)


@studio_endpoint(roles=BOT, write=True, idempotent=True)
def gate_attest(
	piece_id: str | None = None,
	version_id: str | None = None,
	caption_hash: str | None = None,
	checks: Json = None,
	request_id: str = "",
):
	return service_review.gate_attest(piece_id, version_id, caption_hash, checks)


@studio_endpoint(roles=BOT, write=True, idempotent=True)
def creative_reading_set(
	version_id: str | None = None, asset_id: str | None = None, reading: Json = None, request_id: str = ""
):
	return service_review.creative_reading_set(version_id, asset_id, reading)


@studio_endpoint(roles=BOT, write=True, idempotent=True)
def post_set(
	post_id: str | None = None,
	piece_id: str | None = None,
	version_id: str | None = None,
	channel: str | None = None,
	slot_time: datetime | None = None,
	caption: str | None = None,
	posting_mode: str | None = None,
	post_how: str | None = None,
	assignee: str | None = None,
	assignee_team: str | None = None,
	note: str | None = None,
	base_modified: datetime | None = None,
	lang: str | None = None,
	caption_ar: str | None = None,
	caption_en: str | None = None,
	request_id: str = "",
):
	return service_post.post_set(
		post_id, piece_id, version_id, channel, slot_time, caption, posting_mode, post_how, assignee, assignee_team,
		note, base_modified, lang, caption_ar, caption_en,
	)  # fmt: skip


@studio_endpoint(roles=BOT, write=True, idempotent=True)
def references_upsert(items: Json = None, request_id: str = ""):
	return service_bulk.references_upsert(items)


@studio_endpoint(roles=BOT, write=True, idempotent=True)
def competitors_upsert(items: Json = None, request_id: str = ""):
	return service_bulk.competitors_upsert(items)


@studio_endpoint(roles=BOT, write=True, idempotent=True)
def signals_write(
	src: str | None = None, signal_date: date | None = None, section: str | None = None, lines: Json = None, request_id: str = ""
):
	return service_bulk.signals_write(src, signal_date, section, lines)


@studio_endpoint(roles=BOT, write=True, idempotent=True)
def report_add(
	title: str | None = None,
	kind: str | None = None,
	report_date: date | None = None,
	summary: str | None = None,
	url: str | None = None,
	data: Json = None,
	decisions: Json = None,
	request_id: str = "",
):
	return service_plan.report_add(title, kind, report_date, summary, url, data, decisions)


@studio_endpoint(roles=BOT, write=True, idempotent=True)
def decision_ask(
	dedupe_key: str | None = None,
	question: str | None = None,
	context: str | None = None,
	options: Json = None,
	report_id: str | None = None,
	answer_kind: str | None = None,
	request_id: str = "",
):
	return service_plan.decision_ask(dedupe_key, question, context, options, report_id, answer_kind)


# The contract gives claims_sync no request_id: the call sends the whole registry, so a repeat changes nothing.
# A request_id is still accepted (and ignored) so every service call can send one.
@studio_endpoint(roles=BOT, write=True)
def claims_sync(claims: Json = None, request_id: str = ""):
	return service_bulk.claims_sync(claims)


@studio_endpoint(roles=BOT, write=True, idempotent=True)
def read_file(
	post_id: str | None = None,
	bucket: str | None = None,
	hold3_pct: float | None = None,
	views: int | None = None,
	reach: int | None = None,
	sends: int | None = None,
	shares: int | None = None,
	likes: int | None = None,
	comments_count: int | None = None,
	saves: int | None = None,
	avg_watch_s: float | None = None,
	reel_len_s: float | None = None,
	request_id: str = "",
):
	sent = {
		"hold3_pct": hold3_pct, "views": views, "reach": reach, "sends": sends, "shares": shares, "likes": likes,
		"comments_count": comments_count, "saves": saves, "avg_watch_s": avg_watch_s, "reel_len_s": reel_len_s,
	}  # fmt: skip
	return service_post.read_file(post_id, bucket, sent)


@studio_endpoint(roles=BOT, write=True, idempotent=True)
def ad_plan_set(
	ad_name: str | None = None,
	piece_id: str | None = None,
	version_id: str | None = None,
	round_code: str | None = None,
	adset: str | None = None,
	meta_ad_id: str | None = None,
	headline_ar: str | None = None,
	headline_en: str | None = None,
	primary_text: str | None = None,
	note: str | None = None,
	request_id: str = "",
):
	return service_plan.ad_plan_set(
		ad_name, piece_id, version_id, round_code, adset, meta_ad_id, headline_ar, headline_en, primary_text, note
	)


@studio_endpoint(roles=BOT, write=True, idempotent=True)
def rule_set(
	rule_key: str | None = None,
	value: float | None = None,
	valid_from: date | None = None,
	note: str | None = None,
	request_id: str = "",
):
	return service_plan.rule_set(rule_key, value, valid_from, note)


@studio_endpoint(roles=BOT, write=True, idempotent=True)
def requirement_set(
	requirement_id: str | None = None,
	from_stage: str | None = None,
	format: str | None = None,
	use: str | None = None,
	field: str | None = None,
	mode: str | None = None,
	valid_from: date | None = None,
	note: str | None = None,
	archived: bool | None = None,
	scope: str | None = None,
	request_id: str = "",
):
	return service_plan.requirement_set(requirement_id, from_stage, format, use, field, mode, valid_from, note, archived, scope)


@studio_endpoint(roles=BOT, write=True, idempotent=True)
def shoot_upsert(
	source_key: str | None = None,
	shoot_id: str | None = None,
	fields: Json = None,
	shots: Json = None,
	request_id: str = "",
):
	return service_plan.shoot_upsert(shoot_id, source_key, fields, shots)


@studio_endpoint(roles=BOT, write=True, idempotent=True)
def assets_upsert(items: Json = None, request_id: str = ""):
	return service_bulk.assets_upsert(items)


@studio_endpoint(roles=BOT, write=True, idempotent=True)
def task_create(
	text: str | None = None,
	assignee: str | None = None,
	assignee_team: str | None = None,
	due: date | None = None,
	due_time: time | None = None,
	piece_id: str | None = None,
	shoot_id: str | None = None,
	post_id: str | None = None,
	note: str | None = None,
	request_id: str = "",
):
	return service_plan.task_create(text, assignee, assignee_team, due, due_time, piece_id, shoot_id, post_id, note)


@studio_endpoint(roles=BOT, write=True, idempotent=True)
def scorecard_set(week_start: date | None = None, values: Json = None, request_id: str = ""):
	return service_scorecard.scorecard_set(week_start, values)


@studio_endpoint(roles=BOT, write=True, idempotent=True)
def story_frame_overlay_set(
	post_id: str | None = None, position: int | None = None, overlay_text: str | None = None, overlay_small: str | None = None, request_id: str = ""
):
	return service_story.overlay_set(post_id, position, overlay_text, overlay_small)


@studio_endpoint(roles=BOT, write=True, idempotent=True)
def story_frame_bake_set(
	post_id: str | None = None, position: int | None = None, media_id: str | None = None, bake_key: str | None = None, request_id: str = ""
):
	return service_story.bake_set(post_id, position, media_id, bake_key)


@studio_endpoint(roles=BOT, write=True, idempotent=True)
def media_thumb_set(
	media_id: str | None = None, thumb_media_id: str | None = None, poster_media_id: str | None = None, request_id: str = ""
):
	return media_thumbs.thumb_set(media_id, thumb_media_id, poster_media_id)
