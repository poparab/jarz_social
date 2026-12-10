"""Controllers of the content group, run against the frappe stub (no site).

The stub Document is a bare attribute bag; ``build`` gives it the few methods a real Document has that
the controllers call (get, is_new, get_doc_before_save, as_dict).
"""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

import frappe

from jarz_social.jarz_studio.doctype.studio_asset.studio_asset import StudioAsset
from jarz_social.services.studio import flags as flags_rules
from jarz_social.jarz_studio.doctype.studio_gate_check.studio_gate_check import StudioGateCheck
from jarz_social.jarz_studio.doctype.studio_piece.studio_piece import StudioPiece
from jarz_social.jarz_studio.doctype.studio_rating.studio_rating import StudioRating
from jarz_social.jarz_studio.doctype.studio_verdict.studio_verdict import StudioVerdict
from jarz_social.jarz_studio.doctype.studio_version.studio_version import StudioVersion


class Row(dict):
	def __getattr__(self, k):
		return self.get(k)


def build(cls, *, new=True, before=None, **fields):
	class T(cls):
		def __getattr__(self, k):  # unset fields read as None, like a Document
			if k.startswith("__"):
				raise AttributeError(k)
			return None

		def get(self, k, default=None):
			v = self.__dict__.get(k)
			return default if v is None else v

		def is_new(self):
			return new

		def get_doc_before_save(self):
			return before

		def as_dict(self):
			return dict(self.__dict__)

	return T(**fields)


def before_doc(**fields):
	return build(StudioVersion, new=False, **fields)


class _Base(unittest.TestCase):
	def setUp(self):
		self._old_flags = getattr(frappe, "flags", None)
		frappe.flags = SimpleNamespace(in_import_studio=False, in_studio_service=False, in_uninstall=False)
		self.addCleanup(lambda: setattr(frappe, "flags", self._old_flags))

	def roles(self, *roles):
		p = patch.object(frappe, "get_roles", return_value=list(roles))
		p.start()
		self.addCleanup(p.stop)

	def db(self, count=0, value=None, published=False):
		self._published = patch.object(frappe.db, "exists", return_value=published)
		self._published.start()
		self.addCleanup(self._published.stop)
		p1 = patch.object(frappe.db, "count", return_value=count)
		p2 = patch.object(frappe.db, "get_value", return_value=value)
		p3 = patch.object(frappe, "get_all", return_value=[])
		for p in (p1, p2, p3):
			p.start()
			self.addCleanup(p.stop)


class TestVersionController(_Base):
	PIECE = ("reel", "To edit", "Feed only")

	def version(self, new=True, before=None, **kw):
		f = dict(piece="PC-00001", version_no=1, kind="video", locked=0, review_outcome="", review_reason="",
		         media=[Row(media="MED-1", lang="")], frames=[], legacy_id="")
		f.update(kw)
		return build(StudioVersion, new=new, before=before, **f)

	def test_autoname_is_max_plus_one(self):
		self.db()
		with patch.object(frappe, "get_all", return_value=[1, 2]):
			doc = self.version()
			doc.autoname()
		self.assertEqual((doc.version_no, doc.name), (3, "PC-00001-v3"))

	def test_autoname_first_version(self):
		self.db()
		doc = self.version(version_no=None)
		doc.autoname()
		self.assertEqual(doc.name, "PC-00001-v1")

	def test_typed_number_is_ignored_outside_import(self):
		self.db()
		with patch.object(frappe, "get_all", return_value=[1]):
			doc = self.version(version_no=9)
			doc.autoname()
		self.assertEqual(doc.name, "PC-00001-v2")

	def test_import_keeps_its_number(self):
		self.db()
		frappe.flags.in_import_studio = True
		doc = self.version(version_no=7)
		doc.autoname()
		self.assertEqual(doc.name, "PC-00001-v7")

	def test_new_unrated_version_passes(self):
		self.roles("Studio Creator")
		self.db(value=self.PIECE)
		self.version().validate()

	def test_no_version_while_piece_is_a_script(self):
		self.roles("Studio Creator")
		self.db(value=("reel", "Script", "Feed only"))
		with self.assertRaises(frappe.ValidationError):
			self.version().validate()

	def test_locked_version_files_cannot_change(self):
		self.roles("Studio Creator")
		self.db(value=self.PIECE)
		before = before_doc(piece="PC-00001", version_no=2, kind="video", locked=1, review_outcome="",
		                    media=[Row(media="MED-1", lang="")], frames=[], rating_n=1)
		doc = self.version(new=False, before=before, version_no=2, locked=1, media=[Row(media="MED-2", lang="")])
		doc.name = "PC-00001-v2"
		with self.assertRaises(frappe.ValidationError):
			doc.validate()

	def test_rating_rows_lock_even_if_flag_missing(self):
		self.roles("Studio Creator")
		self.db(count=2, value=self.PIECE)
		before = before_doc(piece="PC-00001", version_no=2, kind="video", locked=0, review_outcome="",
		                    media=[Row(media="MED-1", lang="")], frames=[], rating_n=0)
		doc = self.version(new=False, before=before, version_no=2, media=[Row(media="MED-9", lang="")])
		doc.name = "PC-00001-v2"
		with self.assertRaises(frappe.ValidationError):
			doc.validate()

	def test_unrated_version_files_can_change(self):
		self.roles("Studio Creator")
		self.db(count=0, value=self.PIECE)
		before = before_doc(piece="PC-00001", version_no=2, kind="video", locked=0, review_outcome="",
		                    media=[Row(media="MED-1", lang="")], frames=[], rating_n=0)
		doc = self.version(new=False, before=before, version_no=2, media=[Row(media="MED-9", lang="")])
		doc.name = "PC-00001-v2"
		doc.validate()

	def test_lock_free_fields_still_editable(self):
		self.roles("Studio Creator")
		self.db(count=3, value=self.PIECE)
		media = [Row(media="MED-1", lang="")]
		before = before_doc(piece="PC-00001", version_no=2, kind="video", locked=1, review_outcome="",
		                    media=media, frames=[], rating_n=3, hidden=0)
		doc = self.version(new=False, before=before, version_no=2, locked=1, media=media, hidden=1, tags="x")
		doc.name = "PC-00001-v2"
		doc.validate()

	def test_founder_sets_outcome_and_it_locks(self):
		self.roles("Studio Founder")
		self.db(value=self.PIECE)
		before = before_doc(piece="PC-00001", version_no=1, kind="video", locked=0, review_outcome="",
		                    media=[Row(media="MED-1", lang="")], frames=[], rating_n=0)
		doc = self.version(new=False, before=before, review_outcome="Approved")
		doc.name = "PC-00001-v1"
		doc.validate()
		self.assertEqual(doc.locked, 1)
		self.assertEqual(doc.reviewed_by, "test@example.com")
		self.assertTrue(doc.reviewed_at)

	def test_service_cannot_set_outcome(self):
		self.roles("Studio Service")
		self.db(value=self.PIECE)
		before = before_doc(piece="PC-00001", version_no=1, kind="video", locked=0, review_outcome="",
		                    media=[Row(media="MED-1", lang="")], frames=[], rating_n=0)
		doc = self.version(new=False, before=before, review_outcome="Approved")
		doc.name = "PC-00001-v1"
		with self.assertRaises(frappe.ValidationError):
			doc.validate()

	def test_creator_cannot_create_with_outcome(self):
		self.roles("Studio Creator")
		self.db(value=self.PIECE)
		with self.assertRaises(frappe.ValidationError):
			self.version(review_outcome="Fix", review_reason="x").validate()

	def test_fix_without_reason_refused(self):
		self.roles("Studio Founder")
		self.db(value=self.PIECE)
		before = before_doc(piece="PC-00001", version_no=1, kind="video", locked=0, review_outcome="",
		                    media=[Row(media="MED-1", lang="")], frames=[], rating_n=0)
		doc = self.version(new=False, before=before, review_outcome="Fix")
		doc.name = "PC-00001-v1"
		with self.assertRaises(frappe.ValidationError):
			doc.validate()

	def _decided(self, outcome="Fix", reason="no"):
		return before_doc(piece="PC-00001", version_no=1, kind="video", locked=1, review_outcome=outcome,
		                  review_reason=reason, reviewed_by="old@example.com", reviewed_at="2026-11-01",
		                  media=[Row(media="MED-1", lang="")], frames=[], rating_n=0)

	def test_founder_can_flip_outcome_before_publishing_and_restamps(self):
		self.roles("Studio Founder")
		self.db(value=self.PIECE)
		doc = self.version(new=False, before=self._decided(), locked=1, review_outcome="Approved", review_reason="old text")
		doc.name = "PC-00001-v1"
		doc.validate()
		self.assertEqual(doc.review_reason, "")
		self.assertEqual(doc.reviewed_by, "test@example.com")
		self.assertNotEqual(doc.reviewed_at, "2026-11-01")

	def test_founder_can_clear_outcome_before_publishing(self):
		self.roles("Studio Founder")
		self.db(value=self.PIECE)
		doc = self.version(new=False, before=self._decided(), locked=1, review_outcome="", review_reason="no")
		doc.name = "PC-00001-v1"
		doc.validate()
		self.assertEqual(doc.review_reason, "")
		self.assertFalse(doc.reviewed_by)
		self.assertFalse(doc.reviewed_at)

	def test_outcome_locked_after_publish(self):
		self.roles("Studio Founder")
		self.db(value=self.PIECE, published=True)
		doc = self.version(new=False, before=self._decided("Approved", ""), locked=1, review_outcome="Fix", review_reason="x")
		doc.name = "PC-00001-v1"
		with self.assertRaises(frappe.ValidationError):
			doc.validate()

	def test_service_cannot_change_a_decided_outcome(self):
		self.roles("Studio Service")
		self.db(value=self.PIECE)
		doc = self.version(new=False, before=self._decided(), locked=1, review_outcome="Approved", review_reason="")
		doc.name = "PC-00001-v1"
		with self.assertRaises(frappe.ValidationError):
			doc.validate()

	def test_delete_refused_with_ratings(self):
		self.db(count=1)
		doc = self.version(new=False)
		doc.name = "PC-00001-v1"
		with self.assertRaises(frappe.ValidationError):
			doc.on_trash()

	def test_delete_refused_when_locked(self):
		self.db(count=0)
		with self.assertRaises(frappe.ValidationError):
			self.version(new=False, locked=1).on_trash()

	def test_delete_allowed_when_never_touched(self):
		self.db(count=0)
		self.version(new=False).on_trash()


class TestRatingController(_Base):
	def rating(self, **kw):
		f = dict(version="PC-00001-v1", asset=None, person="ali", score=4, rated_at="2026-11-25 10:00:00", legacy_id="")
		f.update(kw)
		return build(StudioRating, **f)

	def test_name(self):
		doc = self.rating()
		doc.autoname()
		self.assertEqual(doc.name, "PC-00001-v1::ali")

	def test_both_targets_refused_at_naming(self):
		with self.assertRaises(frappe.ValidationError):
			self.rating(asset="AST-1").autoname()

	def test_must_be_own_rating(self):
		self.db(value=1)
		with patch("jarz_social.services.studio.ratings.caller_person", return_value="reem"):
			with self.assertRaises(frappe.ValidationError):
				self.rating().validate()

	def test_own_rating_passes(self):
		self.db(value=1)
		with patch("jarz_social.services.studio.ratings.caller_person", return_value="ali"):
			self.rating().validate()

	def test_new_rating_needs_open_target(self):
		self.db(value=0)
		with patch("jarz_social.services.studio.ratings.caller_person", return_value="ali"):
			with self.assertRaises(frappe.ValidationError):
				self.rating().validate()

	def test_score_out_of_range(self):
		self.db(value=1)
		with patch("jarz_social.services.studio.ratings.caller_person", return_value="ali"):
			with self.assertRaises(frappe.ValidationError):
				self.rating(score=6).validate()

	def test_nobody_deletes_a_rating(self):
		with self.assertRaises(frappe.ValidationError):
			self.rating().on_trash()

	def test_first_rating_locks_the_version(self):
		with patch("jarz_social.services.studio.versions.lock") as lock:
			self.rating().after_insert()
		lock.assert_called_once_with("PC-00001-v1")


class TestVerdictController(_Base):
	def test_saved_verdict_cannot_be_edited(self):
		before = build(StudioVerdict, new=False, piece="PC-1", phase="script", verdict="RUN", stale=0, fixes=[])
		doc = build(StudioVerdict, new=False, before=before, piece="PC-1", phase="script", verdict="DROP",
		            stale=0, fixes=[])
		with self.assertRaises(frappe.ValidationError):
			doc.validate()

	def test_stale_can_be_set(self):
		before = build(StudioVerdict, new=False, piece="PC-1", phase="script", verdict="RUN", stale=0, fixes=[])
		doc = build(StudioVerdict, new=False, before=before, piece="PC-1", phase="script", verdict="RUN",
		            stale=1, fixes=[])
		doc.validate()

	def test_never_deleted(self):
		with self.assertRaises(frappe.ValidationError):
			build(StudioVerdict, piece="PC-1").on_trash()

	def test_new_final_without_version_refused(self):
		self.db()
		doc = build(StudioVerdict, piece="PC-1", phase="final", verdict="RUN", judged_on="2026-11-25", fixes=[])
		with self.assertRaises(frappe.ValidationError):
			doc.validate()


class TestGateCheckController(_Base):
	def test_no_edit(self):
		doc = build(StudioGateCheck, new=False, piece="PC-1", kind="attest", check_key="facts", ok=1)
		with self.assertRaises(frappe.ValidationError):
			doc.validate()

	def test_new_attestation_defaults(self):
		doc = build(StudioGateCheck, piece="PC-1", kind="attest", check_key="facts", ok=1)
		doc.validate()
		self.assertTrue(doc.at)
		self.assertEqual(doc.checked_by, "test@example.com")

	def test_no_delete(self):
		with self.assertRaises(frappe.ValidationError):
			build(StudioGateCheck, piece="PC-1").on_trash()


class TestPieceController(_Base):
	def piece(self, new=True, before=None, **kw):
		f = dict(title="T", format="reel", use="Feed only", stage="Idea", flavours=[], legacy_id="", level=0)
		f.update(kw)
		return build(StudioPiece, new=new, before=before, **f)

	def test_new_piece_passes(self):
		self.db()
		self.piece().validate()

	def test_stage_outside_the_nine_refused(self):
		self.db()
		with self.assertRaises(frappe.ValidationError):
			self.piece(stage="Parked").validate()

	def test_stage_cannot_be_typed(self):
		self.db()
		before = build(StudioPiece, new=False, stage="Idea", legacy_gate_waived=0, flavours=[])
		with self.assertRaises(frappe.ValidationError):
			self.piece(new=False, before=before, stage="Approved").validate()

	def test_service_may_move_the_stage(self):
		self.db()
		frappe.flags.in_studio_service = True
		before = build(StudioPiece, new=False, stage="Idea", legacy_gate_waived=0, flavours=[])
		self.piece(new=False, before=before, stage="Script").validate()

	def test_use_conflict_refused(self):
		self.db()
		with self.assertRaises(frappe.ValidationError):
			self.piece(format="reel", use="Paid only").validate()

	def test_empty_legacy_id_becomes_null(self):
		self.db()
		doc = self.piece(legacy_id="")
		doc.validate()
		self.assertIsNone(doc.legacy_id)

	def test_launch_must_be_root_launch(self):
		self.db(value=("hero_window", None))
		with self.assertRaises(frappe.ValidationError):
			self.piece(launch="MOM-1").validate()

	def test_duplicate_flavour_rows_refused(self):
		self.db()
		with self.assertRaises(frappe.ValidationError):
			self.piece(flavours=[Row(flavour="mango"), Row(flavour="mango")]).validate()


class TestAssetController(_Base):
	def asset(self, **kw):
		f = dict(title="x", kind="Customer content", legacy_id="")
		f.update(kw)
		return build(StudioAsset, **f)

	def test_customer_content_without_status_refused(self):
		self.roles("Studio Creator")
		with self.assertRaises(frappe.ValidationError):
			self.asset().validate()

	def test_given_needs_proof(self):
		self.roles("Studio Creator")
		with self.assertRaises(frappe.ValidationError):
			self.asset(consent_status="Given", consent_who="Sara", consent_date="2026-11-20",
			           consent_scope="Organic only").validate()

	def test_service_cannot_write_consent(self):
		self.roles("Studio Service")
		with self.assertRaises(frappe.ValidationError):
			self.asset(consent_status="Asked").validate()

	def test_creator_records_consent(self):
		self.roles("Studio Creator")
		self.asset(consent_status="Asked").validate()

	def as_user(self, user, *roles):
		self.roles(*roles)
		old = getattr(frappe, "session", None)
		frappe.session = SimpleNamespace(user=user)
		self.addCleanup(lambda: setattr(frappe, "session", old))

	def test_bot_cannot_file_a_finished_creative_as_a_library_file(self):
		for login, roles in (("studio-bot@jarz.test", ("Studio Service",)), ("marketing-claude@jarz.test", ("Studio Creator",))):
			self.as_user(login, *roles)
			for kind in ("Photo", "Template", "Old creative"):
				with self.assertRaises(frappe.ValidationError):
					self.asset(kind=kind, tags="spoon").validate()

	def test_bot_may_file_raw_material_and_other_kinds(self):
		self.as_user("marketing-claude@jarz.test", "Studio Creator")
		self.asset(kind="Photo", tags="spoon,raw").validate()
		self.asset(kind="Clip", tags="").validate()

	def test_no_login_but_the_founder_files_a_finished_creative(self):
		"""API_CONTRACT 1.13: a Photo not tagged raw and an Old creative go in as version media, or the founder files them."""
		for login, roles in (("reem@jarz.test", ("Studio Creator",)), ("ali@jarz.test", ("Studio Marketing Lead",))):
			self.as_user(login, *roles)
			for kind, tags in (("Photo", ""), ("Old creative", ""), ("Old creative", "raw")):
				with self.assertRaises(frappe.ValidationError):
					self.asset(kind=kind, tags=tags).validate()
			self.asset(kind="Photo", tags="raw").validate()  # raw material is fine
			self.asset(kind="Template", tags="").validate()  # a story template stays in the Library
			self.asset(kind="Clip", tags="").validate()

	def test_the_founder_may_file_a_finished_creative(self):
		self.as_user("abdelrahman@jarz.test", "Studio Founder")
		self.asset(kind="Photo", tags="").validate()
		self.asset(kind="Old creative", tags="").validate()

	def test_versions_add_may_file_a_finished_creative(self):
		self.as_user("reem@jarz.test", "Studio Creator")
		with flags_rules.version_add():
			self.asset(kind="Photo", tags="").validate()
		with self.assertRaises(frappe.ValidationError):
			self.asset(kind="Photo", tags="").validate()  # and only there

	def test_the_importer_is_not_affected(self):
		self.as_user("studio-bot@jarz.test", "Studio Service")
		frappe.flags.in_import_studio = True
		self.asset(kind="Old creative", tags="").validate()


if __name__ == "__main__":
	unittest.main()
