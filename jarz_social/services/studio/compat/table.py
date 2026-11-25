"""The path table: every old path a script really calls, its method, the handler and whether it writes.

``group`` is the inventory group (read / write / admin) the README lists. A path that is not here answers the old
404. Old paths nobody calls are not carried (README, "Not carried").
"""

from __future__ import annotations

from collections.abc import Callable
from typing import NamedTuple

from jarz_social.services.studio.compat import reads as R
from jarz_social.services.studio.compat import writes as W


class Route(NamedTuple):
	fn: Callable
	write: bool
	group: str
	replay: bool = False  # a repeat of the same body inside the replay window answers the first answer (run.py)


def _get(fn, group="read"):
	return Route(fn, False, group)


def _post(fn, group="write", replay=False):
	return Route(fn, True, group, replay)


ROUTES: dict[tuple[str, str], Route] = {
	# reads
	("GET", "st/pieces"): _get(R.st_pieces),
	("GET", "st/piece"): _get(R.st_piece),
	("GET", "st/gate"): _get(R.st_gate),
	("GET", "st/calendar"): _get(R.st_calendar),
	("GET", "st/posts"): _get(R.st_posts),
	("GET", "st/posted-pieces"): _get(R.st_posted_pieces),
	("GET", "st/match-candidates"): _get(R.st_match_candidates),
	("GET", "st/checks"): _get(R.st_checks),
	("GET", "st/drift"): _get(R.st_drift),
	("GET", "st/launches"): _get(R.st_launches),
	("GET", "st/paid"): _get(R.st_paid),
	("GET", "st/shows"): _get(R.st_shows),
	("GET", "ref"): _get(R.ref),
	("GET", "cx/rules"): _get(R.cx_rules),
	("GET", "cx/state"): _get(R.cx_state),
	("GET", "state"): _get(R.state),
	("GET", "prep"): _get(R.prep),
	("GET", "story"): _get(R.story),
	# admin reads
	("GET", "admin/export"): _get(R.admin_export, "admin"),
	("GET", "admin/cx/export"): _get(R.admin_cx_export, "admin"),
	("GET", "admin/calkeep"): _get(R.admin_calkeep, "admin"),
	("GET", "admin/cx/launch-guard"): _get(R.admin_cx_launch_guard, "admin"),
	("GET", "admin/st/report"): _get(R.admin_st_report, "admin"),
	# writes
	("POST", "st/post/set"): _post(W.st_post_set),
	("POST", "st/read/set"): _post(W.st_read_set, replay=True),
	("POST", "st/task/set"): _post(W.st_task_set),
	("POST", "st/task/media"): _post(W.st_task_media),
	("POST", "st/piece/add"): _post(W.st_piece_add, replay=True),
	("POST", "st/piece/set"): _post(W.st_piece_set),
	("POST", "st/piece/approve"): _post(W.st_piece_approve),
	("POST", "st/piece/version"): _post(W.st_piece_version),
	("POST", "st/verdict/add"): _post(W.st_verdict_add, replay=True),
	("POST", "ref/add"): _post(W.ref_add),
	("POST", "ref/update"): _post(W.ref_update),
	("POST", "story/update"): _post(W.story_update),
	("POST", "cal/update"): _post(W.cal_update),
	("POST", "cx/item/add"): _post(W.cx_item_add, replay=True),
	("POST", "cx/item/update"): _post(W.cx_item_update),
	("POST", "cx/shoot/add"): _post(W.cx_shoot_add, replay=True),
	("POST", "cx/shoot/update"): _post(W.cx_shoot_update),
	("POST", "cx/shoot/archive"): _post(W.cx_shoot_archive),
	("POST", "cx/shot/add"): _post(W.cx_shot_add, replay=True),
	("POST", "cx/shot/update"): _post(W.cx_shot_update),
	("POST", "cx/prep/add"): _post(W.cx_prep_add, replay=True),
	("POST", "cx/rule/add"): _post(W.cx_rule_add),
	("POST", "cx/rule/archive"): _post(W.cx_rule_archive),
	("POST", "cx/event/update"): _post(W.cx_event_refuse),
	("POST", "cx/event/archive"): _post(W.cx_event_refuse),
	# admin writes
	("POST", "st/admin/shows"): _post(W.st_admin_shows, "admin"),
	("POST", "admin/st/gate/attest"): _post(W.st_gate_attest, "admin", replay=True),
	("POST", "admin/st/build"): _post(W.admin_st_build, "admin"),
	("POST", "admin/st/review/tick"): _post(W.admin_st_review_tick, "admin"),
	("POST", "admin/today"): _post(W.admin_today, "admin"),
	("POST", "admin/ref/upsert"): _post(W.admin_ref_upsert, "admin"),
	("POST", "admin/ref/note"): _post(W.admin_ref_note, "admin"),
	("POST", "admin/ref/delete"): _post(W.admin_ref_delete, "admin"),
	("POST", "admin/items"): _post(W.admin_items, "admin", replay=True),
	("POST", "admin/patch"): _post(W.admin_patch, "admin"),
	("POST", "admin/status"): _post(W.admin_status, "admin"),
	("POST", "admin/delete"): _post(W.admin_delete, "admin"),
	("POST", "admin/cx/items"): _post(W.admin_cx_items, "admin"),
	("POST", "admin/cx/shoots"): _post(W.admin_cx_shoots, "admin"),
	("POST", "admin/cx/metrics"): _post(W.admin_cx_metrics, "admin"),
	("POST", "admin/cx/ref/feas"): _post(W.admin_cx_ref_feas, "admin"),
}

# Paths that only answer "do this in the app". They change nothing, so they answer even in Shadow mode: a script
# learns what to do instead of "Shadow mode".
REFUSALS = {
	W.st_task_media, W.st_piece_approve, W.admin_st_build, W.admin_st_review_tick, W.admin_ref_note, W.admin_ref_delete,
	W.admin_delete, W.admin_cx_metrics, W.cal_update, W.cx_event_refuse, W.cx_rule_archive,
}  # fmt: skip


def lookup(method: str, path: str) -> Route | None:
	return ROUTES.get((method.upper(), path))
