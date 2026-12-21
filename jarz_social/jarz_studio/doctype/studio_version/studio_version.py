"""Controller for Studio Version (section 4.4, 4.6): immutable once rated or decided.

Rules are pure functions in ``services.studio.versions`` and ``services.studio.assets``; this file loads
what they need and throws. The review outcome (``review_outcome`` / ``review_reason`` / ``reviewed_by`` /
``reviewed_at``) is checked HERE against the caller's roles: only Studio Founder or System Manager may
set, change or clear it (until a post of the version is published), Studio Service never. The approve / fix endpoints (``approval.py``, later) save through this same
controller, so the check cannot be skipped.
"""

from __future__ import annotations

import frappe
from frappe.model.document import Document
from frappe.utils import now_datetime

from jarz_social.services.studio import campaigns, flags, lifecycle, rejected
from jarz_social.services.studio import assets, language, versions
from jarz_social.services.studio.common import blank, null_if_blank, refuse

EARLY_STAGES = ("Idea", "Script")


class StudioVersion(Document):
	# ------------------------------------------------------------------ naming
	def autoname(self):
		if blank(self.piece):
			frappe.throw("A version belongs to a piece.", frappe.ValidationError)
		importing = flags.importing()
		if not (importing and self.version_no):
			self.version_no = versions.next_version_no(
				frappe.get_all(versions.VERSION, filters={"piece": self.piece}, pluck="version_no")
			)
		self.name = versions.version_name(self.piece, self.version_no)

	def before_insert(self):
		if blank(self.get("round")) and not flags.importing():
			self.round = campaigns.round_for_piece(self.piece)  # the campaign's current round when the version is made

	# ------------------------------------------------------------------ validate
	def validate(self):
		importing = flags.importing()
		before = None if self.is_new() else self.get_doc_before_save()
		self.legacy_id = null_if_blank(self.legacy_id)
		self.langs = language.langs_of(r.get("lang") for r in self.get("media") or []) or None  # derived, never typed
		piece_format, piece_stage, piece_use = frappe.db.get_value(
			"Studio Piece", self.piece, ["format", "stage", "use"]
		) or (None, None, None)

		errors = [] if importing else versions.scope_errors(frappe.get_roles(), piece_format)
		errors += versions.kind_errors(
			piece_format, self.kind, len(self.get("media") or []), len(self.get("frames") or []), importing
		)
		if before is None and not importing and piece_stage in EARLY_STAGES and not flags.early_story_allowed(piece_format, piece_use):
			errors.append("A version can be added from To shoot on, not while the piece is still an idea or a script.")
		refuse(errors)

		if before is None or versions.review_changed(self._review_snapshot(before), self.review_outcome, self.review_reason):
			rejected.refuse_if_rejected(self.piece)  # no new version, no approval, fix or cleared review on a rejected piece
		self._check_review(before, importing, piece_format)
		if before is not None and not importing:  # a re-run may change a locked version's files: it is the same history
			self._check_immutability(before)
		self._check_placements(before, piece_use)

	def _check_review(self, before, importing: bool, piece_format=None) -> None:
		"""The permission check for the [L1] fields, in code (not only in the role table)."""
		b = self._review_snapshot(before) if before else None
		if not importing:
			self.review_outcome, self.review_reason = versions.review_normalise(self.review_outcome, self.review_reason)
			if versions.review_changed(b, self.review_outcome, self.review_reason):
				self.reviewed_by, self.reviewed_at = versions.review_stamp(
					self.review_outcome, frappe.session.user, now_datetime()
				)
		if not blank(self.review_outcome):
			self.locked = 1
		published = bool(before) and versions.is_published(self.name)
		refuse(versions.review_change_errors(b, self._review_snapshot(self), frappe.get_roles(), published, importing, piece_format))

	@staticmethod
	def _review_snapshot(doc) -> dict:
		return {f: doc.get(f) for f in versions.REVIEW_FIELDS}

	def _check_immutability(self, before) -> None:
		refuse(versions.immutable_always_errors(self._shape(before), self._shape(self)))
		ratings = frappe.db.count("Studio Rating", {"version": self.name})
		if versions.is_locked(before.locked, before.review_outcome, before.rating_n, ratings):
			refuse(versions.locked_change_errors(self._shape(before), self._shape(self)))

	@staticmethod
	def _shape(doc) -> dict:
		return {
			"piece": doc.get("piece"),
			"version_no": doc.get("version_no"),
			"kind": doc.get("kind"),
			"locked": doc.get("locked"),
			"media": [{"media": r.get("media"), "lang": r.get("lang")} for r in doc.get("media") or []],
			"frames": [{"asset": r.get("asset")} for r in doc.get("frames") or []],
		}

	def _check_placements(self, before, piece_use) -> None:
		"""Customer content may enter a version's files or frames only with the right consent (4.10)."""
		old_media = {r.get("media") for r in (before.get("media") if before else None) or []}
		old_frames = {r.get("asset") for r in (before.get("frames") if before else None) or []}
		errors: list[str] = []
		fields = ["name", "title", "kind", "consent_status", "consent_scope"]
		for row in self.get("media") or []:
			if row.media in old_media:
				continue
			for asset in frappe.get_all(
				"Studio Asset", filters={"media": row.media, "kind": assets.CUSTOMER}, fields=fields
			):
				errors += assets.placement_errors(asset, in_frame=False, piece_use=piece_use, importing=flags.importing())
		for row in self.get("frames") or []:
			if row.asset in old_frames:
				continue
			asset = frappe.db.get_value("Studio Asset", row.asset, fields, as_dict=True)
			if asset:
				errors += assets.placement_errors(asset, in_frame=True, piece_use=piece_use, importing=flags.importing())
		refuse(errors)

	# ------------------------------------------------------------------ after save
	def after_insert(self):
		campaigns.touch_for_piece(self.piece)
		versions.refresh_current(self.piece)
		lifecycle.fire(lifecycle.on_version_added, self)

	def on_update(self):
		if not self.flags.in_insert:
			versions.refresh_current(self.piece)
		self._review_effects()

	def _review_effects(self):
		"""A review outcome changed outside ``approval.py`` (a form edit, the REST API): the same effects run, so
		an outcome that moves away from Approved stops that version's unpublished posts at once."""
		if flags.importing() or self.flags.get("studio_review_handled"):
			return
		before = self.get_doc_before_save()
		was = (before.review_outcome if before else None) or ""
		if was == (self.review_outcome or ""):
			return
		from jarz_social.services.studio import approval

		approval.apply_effects(self.name, was, frappe.session.user)

	def on_trash(self):
		ratings = frappe.db.count("Studio Rating", {"version": self.name})
		refuse(versions.delete_errors(self.locked, self.review_outcome, ratings))

	def after_delete(self):
		versions.refresh_current(self.piece)
