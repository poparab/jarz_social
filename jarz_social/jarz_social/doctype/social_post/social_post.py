"""Controller for Social Post.

The rules live in ``social_post_logic`` (pure functions, unit-tested without a site); this
file wires them to the document: content hash, the approval gate, approver-only transitions,
pre-flight on the way to Checked, and keeping ``status`` equal to ``workflow_state``.

Publishing itself (Published / Publishing / Failed) is set by ``services.publisher`` with
``db_set`` on both ``status`` and ``workflow_state``, so none of this runs for those writes.
"""

from __future__ import annotations

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, get_datetime, now_datetime

from jarz_social.jarz_social.doctype.social_post import social_post_logic as logic
from jarz_social.services.studio import flags, lifecycle, post_rules, rejected

DOCTYPE = "Social Post"
SETTINGS = "Social Account Settings"


class SocialPost(Document):
	def validate_workflow(self):
		"""Frappe checks a status change against the workflow's transitions for the user's roles (the Desk guard).
		A Studio service that sets ``status`` and ``workflow_state`` together has already checked who may do it
		(``studio_endpoint`` roles, ``post_rules``) and sets ``flags.ignore_workflow``: a story lead or creator has
		no Social Approver / Social Editor role, so the Desk transitions would refuse what the Studio allows."""
		if self.flags.ignore_workflow:
			return
		super().validate_workflow()

	# ------------------------------------------------------------------ validate
	def validate(self):
		before = self.get_doc_before_save()
		old_state = before.workflow_state if before else None
		old_hash = before.content_hash if before else None

		# workflow_state is the source of truth; status mirrors it.
		if not self.workflow_state:
			self.workflow_state = self.status or "Draft"
		new_state = self.workflow_state

		self._reconcile_caption(before)
		self._studio_prepare(before)
		self._normalise_options()
		self._order_assets()
		self._set_tracking()
		self.content_hash = self._compute_hash()

		errors = logic.transition_errors(
			old_state=old_state,
			new_state=new_state,
			roles=frappe.get_roles(),
			user=frappe.session.user,
			persona=self.persona,
			situation=self.situation,
			post_type=self.post_type,
			media_types=[a.media_type for a in self.get("assets") or []],
			preflight_ok=bool(self.preflight_ok),
			studio_approved_by=self.flags.get("studio_approved_by"),
			importing=flags.importing(),
			old_media_count=len(before.get("assets") or []) if before else None,
			media_changed=self._media_changed(before),
		)
		errors += self._studio_errors(old_state, new_state, before)
		if errors:
			frappe.throw("<br>".join(_(e) for e in errors), title=_("Cannot continue"))

		if logic.should_run_preflight(old_state, new_state) and not (
			self.flags.get("studio_preflight_done") and self.preflight_ok
		):  # scheduling.advance already probed the media in its own job
			self._run_preflight()
			if not self.preflight_ok:
				frappe.throw(
					_("Pre-flight checks did not pass, so this post cannot be marked Checked.")
					+ "<br><br>"
					+ frappe.utils.escape_html(self.preflight_report or "").replace("\n", "<br>"),
					title=_("Pre-flight failed"),
				)
			self.content_hash = self._compute_hash()  # pre-flight may have swapped urls
			self.flags.just_checked = not self.flags.get("studio_preflight_done")  # no "please approve" mail for an approved post

		if logic.is_approval_entry(old_state, new_state):
			self.approved_by = self.flags.get("studio_approved_by") or frappe.session.user
			self.approved_at = now_datetime()
			self.approval_hash = self.content_hash
		elif logic.needs_revert(new_state, self.content_hash, self.approval_hash, flags.importing()):
			self._send_back_to_draft("Changed after approval: sent back for approval")
		elif logic.checked_edit_reverts(
			old_state, new_state, old_hash, self.content_hash, bool(self.flags.get("from_preflight"))
		):
			self._send_back_to_draft(
				"Changed after the pre-flight checks: back to Draft, run the checks again", notify=False
			)
		elif new_state in logic.CLEAR_APPROVAL_STATES:
			self._clear_approval()

		self.status = self.workflow_state
		if self.status != "Failed":
			self.studio_fail_kind = None  # only a Failed post has a reason

	def on_update(self):
		before = self.get_doc_before_save()
		old_piece = before.get("studio_piece") if before else None
		lifecycle.fire(lifecycle.on_post_changed, self)
		if old_piece and old_piece != self.get("studio_piece"):
			lifecycle.fire(lifecycle.on_post_changed, {"name": None, "studio_piece": old_piece})  # the piece it left
		if self.flags.get("just_checked"):
			self.flags.just_checked = False
			self._notify_approvers(
				_("Social Post {0} is checked and waiting for approval").format(self.name),
				_("{0} ({1}, {2}) passed the pre-flight checks. Open it and Approve to schedule it.").format(
					self.title, self.post_type, self.slot_time
				),
			)

	# ------------------------------------------------------------------ studio
	def _studio_prepare(self, before):
		"""Studio fields (DATA_MODEL 5.1, 5.2). Does nothing for a post with no Studio piece,
		version or channel, so posts that existed before the Studio module are untouched."""
		if not self.get("legacy_id"):
			self.legacy_id = None  # a unique index ignores NULL, never ""
		if self.get("studio_version") and not self.get("studio_piece"):
			self.studio_piece = frappe.db.get_value("Studio Version", self.get("studio_version"), "piece")
		fields = post_rules.channel_fields(self.get("studio_channel"))
		if fields:
			old_channel = before.get("studio_channel") if before else None
			given_tiktok = self.get("post_to_tiktok")
			for name, value in fields.items():
				if name == "graduation_flag":
					# Only touch the flag when the channel itself changed: graduation owns it afterwards.
					if old_channel != self.get("studio_channel"):
						self.graduation_flag = value
					continue
				self.set(name, value)
			_apply_tiktok_part(self, before, given_tiktok)
		if self.get("studio_version"):
			old_version = before.get("studio_version") if before else None
			old_lang = (before.get("studio_lang") or "") if before else ""
			if (
				self.is_new()
				or old_version != self.get("studio_version")
				or not self.get("assets")
				or old_lang != (self.get("studio_lang") or "")
			):
				self._rebuild_assets_from_version()
		forced = post_rules.story_mode_guard(
			self.get("studio_channel"), self.get("posting_mode"), [a.media_type for a in self.get("assets") or []]
		)
		if forced:
			self.posting_mode = forced  # a story with a photo frame is posted by hand, never by the system
		if self.get("studio_piece"):
			self._labels_from_piece()

	def _reconcile_caption(self, before):
		"""Keep ``caption`` (what goes out) and ``caption_ar`` / ``caption_en`` in step (restructure C, drop 3)."""
		from jarz_social.services.studio import language

		keys = ("caption", "caption_ar", "caption_en", "lang")
		fresh = {k: self.get(k) for k in keys}
		old = {k: before.get(k) for k in keys} if before else None
		for field, value in language.reconcile_caption(old, fresh).items():
			self.set(field, value)

	def _labels_from_piece(self):
		"""Persona and situation come from the piece when the post has them empty (a story post made before its piece
		was labelled kept them empty and failed pre-flight). Imported history is left as it came."""
		if not self.get("studio_piece") or flags.importing():
			return
		if all(str(self.get(f) or "").strip() for f in post_rules.LABEL_FIELDS):
			return
		piece = frappe.db.get_value("Studio Piece", self.get("studio_piece"), list(post_rules.LABEL_FIELDS), as_dict=True)
		for field, value in post_rules.labels_from_piece({f: self.get(f) for f in post_rules.LABEL_FIELDS}, piece).items():
			self.set(field, value)

	def _rebuild_assets_from_version(self):
		"""Post Asset rows from the version's media in order; a story post takes the frames' media. A version holding
		the static in English and Arabic sends one language: the post's ``studio_lang``, Arabic when blank."""
		version_rows = frappe.get_all(
			"Studio Version Media", filters={"parent": self.get("studio_version")}, fields=["media", "lang"], order_by="idx"
		)
		for row in version_rows:
			if row.get("media") and not row.get("lang"):
				row["lang"] = frappe.db.get_value("Studio Media", row["media"], "lang")  # the row copy may be blank
		media_names = post_rules.media_for_lang(version_rows, self.get("studio_lang"))
		if not media_names:
			asset_names = frappe.get_all(
				"Studio Version Frame", filters={"parent": self.get("studio_version")}, pluck="asset", order_by="idx"
			)
			media_names = [
				frappe.db.get_value("Studio Asset", a, "media") for a in asset_names if a
			]
		medias = []
		for name in media_names:
			if not name:
				continue
			row = frappe.db.get_value(
				"Studio Media",
				name,
				["name", "kind", "feed_url", "cdn_url", "width", "height", "duration_s", "bytes"],
				as_dict=True,
			)
			if row:
				medias.append(row)
		rows = post_rules.asset_rows_from_media(medias)
		if rows:  # a version with no usable file never wipes the files already on the post
			old = [
				{k: a.get(k) for k in ("studio_media", "baked_media", "bake_key")}
				for a in (self.get("assets") or [])
				if a.get("baked_media")
			]
			self.set("assets", [])
			for row in rows:
				kept = next((o for o in old if o["studio_media"] and o["studio_media"] == row.get("studio_media")), None)
				if kept:  # the same source file keeps its rendered clip (a changed line makes the key stale, never the clip current)
					old.remove(kept)
					row = {**row, "baked_media": kept["baked_media"], "bake_key": kept["bake_key"]}
				self.append("assets", row)

	def _media_changed(self, before) -> bool:
		"""A new post, or a save that changes the post type or the media (files or their order)."""
		if not before:
			return True
		if (before.get("post_type") or "") != (self.get("post_type") or ""):
			return True
		def files(doc):
			return [(a.get("url") if isinstance(a, dict) else getattr(a, "url", None)) for a in doc.get("assets") or []]
		return files(before) != files(self)

	def _what_it_is_changed(self, before, old_state, new_state) -> bool:
		"""Rules about what a post is (its channel fits its piece) run for a new post, a save that changes the channel
		or the piece, and a post entering Checked or Scheduled; never on closing it (Cancelled)."""
		if new_state == "Cancelled":
			return False
		if not before:
			return True
		if new_state in logic.CHECKED_PLUS and old_state != new_state:
			return True
		return any((before.get(k) or "") != (self.get(k) or "") for k in ("studio_channel", "studio_piece"))

	def _studio_errors(self, old_state, new_state, before=None) -> list[str]:
		rejected_errors = _rejected_errors(self, before)
		if rejected_errors:
			return rejected_errors
		if not post_rules.is_studio_post(self.get("studio_piece"), self.get("studio_version"), self.get("studio_channel")):
			return []
		errors = []
		version = {}
		if self.get("studio_version"):
			version = (
				frappe.db.get_value("Studio Version", self.get("studio_version"), ["piece", "review_outcome"], as_dict=True)
				or {}
			)
		for err in (
			post_rules.channel_required_error(self.get("studio_piece"), self.get("studio_version"), self.get("studio_channel")),
			post_rules.version_link_error(self.get("studio_piece"), self.get("studio_version"), version.get("piece")),
		):
			if err:
				errors.append(err)
		importing = flags.importing()
		# History is imported as it happened: which channel a piece may use, who posts by hand, the reason a post was
		# skipped and "approved before scheduled" are rules for now, not for what already went out or was planned.
		if (
			self.get("studio_piece")
			and self.get("studio_channel")
			and not importing
			and self._what_it_is_changed(before, old_state, new_state)
		):
			piece = frappe.db.get_value("Studio Piece", self.get("studio_piece"), ["format", "use"], as_dict=True) or {}
			err = post_rules.channel_format_error(self.get("studio_channel"), piece.get("format"), piece.get("use"))
			if err:
				errors.append(err)
		if importing:
			return errors
		errors += post_rules.approval_errors(
			old_state=old_state,
			new_state=new_state,
			posting_mode=self.get("posting_mode"),
			studio_channel=self.get("studio_channel"),
			studio_piece=self.get("studio_piece"),
			studio_version=self.get("studio_version"),
			review_outcome=version.get("review_outcome"),
			posted_how=self.get("posted_how"),
		)
		if before is None or any(before.get(f) != self.get(f) for f in ("posting_mode", "assignee_team")):
			# A new post, or one whose poster or way of going out changes. A stored post whose team and mode stay as they
			# were is not refused for an edit to something else (a caption, a slot).
			errors += post_rules.hand_posting_errors(self.get("assignee_team"), self.get("posting_mode"))
		if before is None or any(before.get(f) != self.get(f) for f in ("posting_mode", "studio_channel")):
			errors += post_rules.video_by_hand_errors(
				self.get("studio_channel"), self.get("posting_mode"), self.get("post_how"), self.get("studio_note")
			)  # videos are By system
		errors += post_rules.named_poster_errors(
			old_state, new_state, self.get("studio_channel"), self.get("posting_mode"), self.get("assignee"),
			self.get("post_how"), self.get("studio_note"),
		)  # a By hand static or carousel is not scheduled without a named person
		err = post_rules.cancel_error(old_state, new_state, self.get("skip_reason"), True)
		if err:
			errors.append(err)
		return errors

	# ------------------------------------------------------------------ helpers
	def _compute_hash(self) -> str:
		values = {name: self.get(name) for name in logic.HASH_FIELDS}
		if self.slot_time:
			values["slot_time"] = get_datetime(self.slot_time)
		if self.get("post_type") == "Story":
			from jarz_social.services.studio.publish import story_bake

			values["story_lines"] = story_bake.lines_digest(self.get("studio_version"))  # a line edited after approval is a change
		return logic.compute_content_hash(values, [a.url for a in self.get("assets") or []])

	def _normalise_options(self):
		if self.post_type != "Reel":
			self.trial_reel = 0
		if self.post_type == "Story":
			self.post_to_facebook = 0  # Facebook stories are not published by this app.
		# History is imported as it happened (one old story set has more than 20 frames); the cap is for new posts, and an
		# old post over it may be saved while it gets no more media (logic.cap_error, the one rule for every cap check).
		before = self.get_doc_before_save()
		old_count = len(before.get("assets") or []) if before else None
		too_many = logic.cap_error(len(self.get("assets") or []), old_count, flags.importing())
		if too_many:
			frappe.throw(_(too_many))

	def _set_tracking(self):
		"""Tracking fields are not in HASH_FIELDS, so editing them never un-approves a post."""
		from jarz_social.services.attribution import apply_tracking_defaults

		apply_tracking_defaults(self)

	def _order_assets(self):
		for i, row in enumerate(self.get("assets") or [], start=1):
			row.idx = i

	def _run_preflight(self):
		"""Call W3's run_preflight(doc); it fills asset probe fields, we store the verdict."""
		from jarz_social.services.preflight import run_preflight

		self._labels_from_piece()  # scheduling.advance runs the checks on the stored post before any save
		try:
			ok, report = run_preflight(self)
		except Exception as exc:  # network / probe crash must not look like a pass
			ok, report = False, f"- ERROR: the pre-flight checks crashed ({type(exc).__name__}: {exc}). Try again."
			try:
				frappe.log_error(title="Social Post pre-flight crashed", message=frappe.get_traceback())
			except Exception:
				pass
		self.preflight_ok = 1 if ok else 0
		self.preflight_report = report
		self.preflight_at = now_datetime()

	def _clear_approval(self):
		self.approved_by = None
		self.approved_at = None
		self.approval_hash = None

	def _send_back_to_draft(self, comment: str, notify: bool = True):
		self.workflow_state = "Draft"
		self.status = "Draft"
		self.flags.ignore_workflow = True  # the system's own move (an edit withdrew the approval), not a person's transition
		self.preflight_ok = 0
		self._clear_approval()
		if not self.is_new():
			try:
				self.add_comment("Comment", comment)
			except Exception:
				pass
		frappe.msgprint(_(comment), alert=True, indicator="orange")
		if notify:
			self._notify_approvers(
				_("Social Post {0}: {1}").format(self.name or self.title, _(comment)),
				_("{0} was edited after it was approved, so it is back in Draft and needs approval again.").format(
					self.title
				),
			)

	def _notify_approvers(self, subject: str, message: str):
		"""Email every enabled Social Approver. Never raises: a mail failure must not block a save."""
		try:
			users = frappe.get_all(
				"Has Role", filters={"role": logic.APPROVER_ROLE, "parenttype": "User"}, pluck="parent"
			)
			recipients = []
			if users:
				recipients = frappe.get_all(
					"User",
					filters={"name": ["in", users], "enabled": 1, "user_type": "System User"},
					pluck="email",
				)
			recipients = [r for r in recipients if r]
			if recipients:
				frappe.sendmail(
					recipients=recipients,
					subject=subject,
					message=message,
					reference_doctype=DOCTYPE,
					reference_name=self.name,
				)
		except Exception:
			try:
				frappe.log_error(title="Social Post approver notification failed", message=frappe.get_traceback())
			except Exception:
				pass


# ---------------------------------------------------------------------- whitelisted
@frappe.whitelist()
def _rejected_errors(post, before) -> list[str]:
	"""A post of a rejected piece is never created, moved, given a slot or put back to planned (API_CONTRACT 1.13)."""
	if flags.importing() or not rejected.piece_is_rejected(post.get("studio_piece")):
		return []
	return rejected.post_errors(before is None, before.as_dict() if before else None, post.as_dict())


def run_preflight_for(name: str) -> dict:
	"""Run the pre-flight checks on a saved post and store the verdict. Used by the form button."""
	doc = frappe.get_doc(DOCTYPE, name)
	doc.check_permission("write")
	if doc.workflow_state not in ("Draft", "Checked", "Failed"):
		frappe.throw(_("Send the post back to Draft before running the checks again."))
	doc.flags.from_preflight = True
	doc._run_preflight()
	doc.save()
	return {
		"ok": bool(doc.preflight_ok),
		"report": doc.preflight_report,
		"preflight_at": str(doc.preflight_at),
	}


@frappe.whitelist()
def get_new_post_defaults() -> dict:
	"""Defaults for a new post, from Social Account Settings (the form JS applies them)."""
	settings = frappe.get_cached_doc(SETTINGS)
	return {
		"trial_reel": 1 if settings.default_trial_reel else 0,
		"post_to_facebook": 1 if settings.default_post_to_facebook else 0,
	}


def _apply_tiktok_part(self, before, given):
	"""Every Instagram post except a story also goes to TikTok, once per piece (the first post of the piece keeps it, a
	later one, such as a trial graduating to the feed, does not). A published or closed post, and an imported one, keep
	what they had: history is not rewritten."""
	channel = self.get("studio_channel")
	if channel not in post_rules.IG_TIKTOK_CHANNELS:
		return
	if flags.importing() or self.get("status") in ("Published", "Cancelled"):
		self.post_to_tiktok = cint(before.get("post_to_tiktok")) if before else cint(given)
		return
	claimed = False
	if self.get("studio_piece"):
		claimed = bool(
			frappe.db.exists(
				"Social Post",
				{
					"studio_piece": self.get("studio_piece"),
					"name": ["!=", self.get("name")],
					"post_to_tiktok": 1,
					"status": ["!=", "Cancelled"],
				},
			)
		)
	self.post_to_tiktok = post_rules.tiktok_part_wanted(channel, claimed)
	self.tiktok_status = post_rules.tiktok_status_for(channel, self.post_to_tiktok, self.get("tiktok_status"))
