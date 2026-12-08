"""Draft to Checked to Scheduled by itself (DATA_MODEL 12.3; SYSTEM_DESIGN 7).

After the founder approves a version, every dated Draft post of it moves on without a click:

1. the existing pre-flight runs (``services/preflight.py``; it probes media URLs over the network, so ``advance`` is
   never run inside a request: ``request`` enqueues it as a background job, one per post, a double enqueue is the
   same job);
2. it passes and the version is Approved (a hand-posted story needs no review): the post becomes Checked;
3. then Scheduled through the Social Post controller, which stamps ``approved_by``, ``approved_at`` and
   ``approval_hash`` (``approval.schedule_post``).

A failed pre-flight leaves the post a Draft with the problems stored on it (``preflight_ok`` 0 and the report);
``calendar.post_get.checks`` shows them and the piece owner is told. Nothing here ever approves: no approval, no move.

Callers: ``lifecycle.on_review_changed`` (approve) and ``lifecycle.on_post_changed`` (a slot was set), both through
``request``. Imported posts keep the status they came with and never come here (the import flag).
"""

from __future__ import annotations

import frappe

from jarz_social.services.studio import approval, flags, lifecycle_facts, notify, post_rules, words

POST, VERSION, PIECE = "Social Post", "Studio Version", "Studio Piece"
ADVANCEABLE = ("Draft", "Checked")
JOB = "jarz_social.services.studio.scheduling.advance"
POST_FIELDS = [
	"name", "status", "slot_time", "studio_piece", "studio_version", "studio_channel", "posting_mode", "preflight_ok",
]  # fmt: skip

# What advance answered, for tests and logs.
SKIPPED, WAITING, FAILED, SCHEDULED = "skipped", "waiting", "failed", "scheduled"


def job_id(post_name: str) -> str:
	return f"studio-advance-{post_name}"


def wants_advance(post: dict) -> bool:
	"""True for a dated Studio post still waiting to be checked or scheduled."""
	return bool(
		post.get("slot_time")
		and post.get("status") in ADVANCEABLE
		and post_rules.is_studio_post(post.get("studio_piece"), post.get("studio_version"), post.get("studio_channel"))
	)


def request(post_name: str) -> bool:
	"""Enqueue ``advance`` for one post (deduplicated). False when the post needs nothing or the import flag is set."""
	if not post_name or flags.importing():
		return False
	post = frappe.db.get_value(POST, post_name, POST_FIELDS, as_dict=True) or {}
	if not wants_advance(post):
		return False
	frappe.enqueue(
		JOB, queue="default", timeout=600, job_id=job_id(post_name), deduplicate=True, enqueue_after_commit=True,
		post_name=post_name,
	)  # fmt: skip
	return True


def request_for_version(version_name: str) -> list[str]:
	"""``request`` for every dated Draft or Checked post of a version (the founder approved it)."""
	names = frappe.get_all(
		POST, filters={"studio_version": version_name, "status": ["in", list(ADVANCEABLE)]}, pluck="name", limit_page_length=0
	)
	return [n for n in names if request(n)]


def problems_from_report(report: str | None) -> list[str]:
	"""The ``Must fix`` lines of a stored pre-flight report, as plain sentences (markdown marks removed)."""
	out, inside = [], False
	for line in (report or "").splitlines():
		if line.startswith("###"):
			inside = line.lower().startswith("### must fix")
		elif inside and line.startswith("- "):
			out.append(line[2:].replace("**", "").replace("*", "").strip())
	return out


def _review_ok(post: dict) -> bool:
	if not post_rules.review_required(post.get("posting_mode"), post.get("studio_channel")):
		return True
	if not post.get("studio_version"):
		return False
	return frappe.db.get_value(VERSION, post["studio_version"], "review_outcome") == "Approved"


def advance(post_name: str) -> str:
	"""Move one post forward as far as it can go now. Idempotent: a Scheduled, Published or other post is left alone."""
	if flags.importing():
		return SKIPPED
	post = frappe.db.get_value(POST, post_name, POST_FIELDS, as_dict=True) or {}
	if not wants_advance(post):
		return SKIPPED
	if not _review_ok(post):
		return WAITING  # the founder's Approve is what starts this
	doc = frappe.get_doc(POST, post_name)
	if post["status"] == "Draft" or not post.get("preflight_ok"):
		doc.flags.from_preflight = True
		doc._run_preflight()
		if not doc.preflight_ok:
			return _failed(doc, problems_from_report(doc.preflight_report))
		doc.flags.studio_preflight_done = True  # the controller must not probe the media a second time
		doc.workflow_state = "Checked"
		doc.flags.ignore_workflow = True
		try:
			doc.save(ignore_permissions=True)
		except frappe.ValidationError as exc:
			frappe.db.rollback()
			return _failed(doc, [str(exc)])
	approval.schedule_post(post_name, _approver(post))
	return SCHEDULED


SYSTEM_APPROVER = "Administrator"


def _approver(post: dict) -> str:
	"""Who the schedule step stamps as ``approved_by``. ``_review_ok`` has already found the founder's Approve on the
	version (or a hand-posted story, which needs none), and that is what stands in for the Social Approver check: never
	the user whose change enqueued this job, who is often the Studio service user and has no approver role (8 Dec 2026:
	every post the service moved stayed a Draft, the job refused with "Only a Social Approver can approve or schedule a
	post"). The version's reviewer; else the Studio Person the old Studio recorded as reviewer (an approval brought by
	the import has no reviewer); else the system, never the founder's name on an approval he did not give."""
	vname = post.get("studio_version")
	if vname:
		ver = frappe.db.get_value(VERSION, vname, ["reviewed_by", "legacy_reviewed_by"], as_dict=True) or {}
		if ver.get("reviewed_by"):
			return ver["reviewed_by"]
		key = ver.get("legacy_reviewed_by")
		user = frappe.db.get_value("Studio Person", {"person_key": key}, "user") if key else None
		if user:
			return user
	return SYSTEM_APPROVER


def _failed(doc, problems: list[str]) -> str:
	"""Leave the post a Draft with the problems stored, and tell the piece owner."""
	report = doc.preflight_report or "### Must fix\n" + "\n".join(f"- {p}" for p in problems)
	frappe.db.set_value(
		POST, doc.name,
		{"preflight_ok": 0, "preflight_report": report, "preflight_at": frappe.utils.now_datetime()},
		update_modified=False,
	)  # fmt: skip
	piece = frappe.db.get_value(PIECE, doc.get("studio_piece"), ["title", "assignee", "assignee_team"], as_dict=True) or {}
	notify.notify(
		"post_failed",
		lifecycle_facts.owner_users(dict(piece)),
		words.line("note.checks_stopped", title=piece.get("title") or doc.name),
		"; ".join(problems[:3]),
		(POST, doc.name),
		f"/calendar/post/{doc.name}",
	)
	return FAILED
