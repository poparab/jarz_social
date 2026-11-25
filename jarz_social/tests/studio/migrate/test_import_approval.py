"""An imported post the old Studio had approved and planned ends the import exactly as if the founder had approved it here.

Rows are invented. The stub has no Social Post controller, so the test installs a stand-in for the part that matters
(``site.validators["Social Post"]``): the same content hash and the same "changed after approval" decision as
``social_post.py`` (``social_post_logic``), including the import flag.
"""

import unittest

import frappe

from jarz_social.jarz_social.doctype.social_post import social_post_logic as logic
from jarz_social.services.studio import approval, post_rules
from jarz_social.tests.studio.migrate._export import _piece, _post, body
from jarz_social.tests.studio.migrate.test_import_run import Base

T = "2026-11-10T10:00:00+00:00"
REVIEWED = "2026-11-03T10:00:00+00:00"


def social_post_validate(doc):
	if not doc.workflow_state:
		doc.workflow_state = doc.status or "Draft"
	values = {n: doc.get(n) for n in logic.HASH_FIELDS}
	doc.content_hash = logic.compute_content_hash(values, [])
	state = doc.workflow_state
	if logic.is_approval_entry(doc.get_doc_before_save().workflow_state if doc.get_doc_before_save() else None, state):
		doc.approved_by, doc.approval_hash = frappe.session.user, doc.content_hash
	elif logic.needs_revert(state, doc.content_hash, doc.approval_hash, bool(getattr(frappe.flags, "in_import_studio", False))):
		doc.workflow_state = "Draft"
		doc.approved_by = doc.approved_at = doc.approval_hash = None
	doc.status = doc.workflow_state


class Approved(Base):
	def setUp(self):
		super().setUp()
		self.site.emulate_frappe_saves()
		self.site.validators["Social Post"] = social_post_validate
		ex = self.ex
		# cx-5: Scheduled in the old Studio, its current version approved by the system, a system-posted reel planned
		ex.rows["st_piece"].append(_piece("cx-5", "Scheduled reel", "Scheduled", "reel", team="claude"))
		ex.rows["st_version"].append({"id": 6, "piece_id": "cx-5", "media_id": "i5", "ord": 0})
		ex.rows["st_review"].append({"id": 3, "piece_id": "cx-5", "mode": 1, "tier": "veto", "why": "[]", "sent_at": "2026-11-03 10:00", "veto_until": "",
		                             "outcome": "auto", "outcome_by": "claude", "outcome_at": REVIEWED, "note": "", "gate": '{"media_id": "i5"}'})
		ex.rows["st_post"].append(_post("ev-20", "cx-5", "Feed reel", "2026-12-20", "20:00", "planned", team="claude"))
		# a hand-posted static of a Scheduled piece, and a system post of a piece still In review
		ex.rows["st_piece"].append(_piece("cx-6", "Hand static", "Scheduled", "static", team="creators"))
		ex.rows["st_version"].append({"id": 7, "piece_id": "cx-6", "media_id": "i3", "ord": 0})
		ex.rows["st_post"].append(_post("ev-21", "cx-6", "Feed static", "2026-12-21", "20:00", "planned", team="creators"))
		ex.rows["st_post"].append(_post("ev-22", "cx-2", "Feed reel", "2026-12-22", "20:00", "planned", team="claude"))
		ex.write()

	def post(self, legacy="ev-20"):
		return self.row("Social Post", legacy)

	def snapshot(self):
		return {dt: [dict(r) for r in rows] for dt, rows in self.site.tables.items()}

	def test_a_fresh_import_stamps_the_approved_scheduled_post(self):
		rep = self.run_import()
		self.assertEqual(self.totals(rep, "failed"), 0, rep["failed"])
		p = self.post()
		self.assertEqual(p["status"], "Scheduled")
		self.assertTrue(p["content_hash"])
		self.assertEqual(p["approval_hash"], p["content_hash"])
		self.assertEqual(p["approved_by"], "importer@example.test")  # the old reviewer ("claude") has no login: the user the import runs as
		self.assertEqual(str(p["approved_at"]), "2026-11-03 12:00:00")  # the old review time, Cairo wall clock
		self.assertEqual((rep["approvals"]["stamped"], rep["approvals"]["hand_stamped"]), (3, 2))  # the system post, the hand static and a story

	def test_the_stamped_post_is_publishable_apart_from_mode(self):
		self.run_import()
		p, v = self.post(), self.row("Studio Version", "i5")
		piece = self.row("Studio Piece", "cx-5")
		facts = {"studio_live": True, "piece": piece, "version": v, "post_version": v}
		codes = {x["code"] for x in approval.publishable(p, facts) if x["code"] in ("changed_after_approval", "not_approved", "not_current", "no_version", "not_scheduled", "parked")}
		self.assertEqual(codes, set())

	def test_only_what_the_old_studio_approved_and_planned_is_stamped(self):
		self.run_import()
		for legacy in ("ev-22", "ev-10"):  # a post of a piece In review, a Draft
			p = self.post(legacy)
			self.assertNotEqual(p["status"], "Scheduled", legacy)
			self.assertFalse(p.get("approval_hash"), legacy)
			self.assertFalse(p.get("approved_by"), legacy)

	def test_a_hand_post_of_a_scheduled_piece_is_scheduled_and_stamped_as_advance_leaves_it(self):
		self.run_import()
		p = self.post("ev-21")
		self.assertEqual((p["status"], p["workflow_state"]), ("Scheduled", "Scheduled"))
		self.assertEqual(p["approval_hash"], p["content_hash"])
		self.assertTrue(p["approved_by"])
		self.assertTrue(post_rules.hand_post_ready(status=p["status"], posting_mode=p["posting_mode"], studio_channel=p["studio_channel"]))

	def test_a_hand_post_of_a_piece_not_yet_approved_stays_a_draft(self):
		self.ex.rows["st_piece"].append(_piece("cx-7", "Hand carousel in review", "In review", "carousel", team="creators"))
		self.ex.rows["st_version"].append({"id": 8, "piece_id": "cx-7", "media_id": "i3", "ord": 0})
		self.ex.rows["st_post"].append(_post("ev-23", "cx-7", "Feed carousel", "2026-12-23", "20:00", "planned", team="creators"))
		self.ex.write()
		self.run_import()
		p = self.post("ev-23")
		self.assertEqual((p["status"], p.get("approval_hash")), ("Draft", None))
		self.assertFalse(post_rules.hand_post_ready(status=p["status"], posting_mode=p["posting_mode"], studio_channel=p["studio_channel"]))

	def test_a_rerun_that_adds_the_version_and_changes_the_content_keeps_the_stamp(self):
		self.run_import()
		# the state an earlier run left: no version on the post, so another content hash and no stamp
		row = self.post()
		real_version = row["studio_version"]
		row.update({"studio_version": None, "approval_hash": None, "approved_by": None, "approved_at": None,
		            "content_hash": logic.compute_content_hash({n: (None if n == "studio_version" else row.get(n)) for n in logic.HASH_FIELDS}, [])})
		rep = self.run_import()
		self.assertEqual(self.totals(rep, "failed"), 0, rep["failed"])
		p = self.post()
		self.assertEqual((p["studio_version"], p["status"], p["workflow_state"]), (real_version, "Scheduled", "Scheduled"))
		self.assertEqual(p["approval_hash"], p["content_hash"])
		self.assertTrue(p["approved_by"])
		self.assertEqual(rep["approvals"]["stamped"], 1)

	def test_a_second_run_saves_nothing(self):
		self.run_import()
		state = self.snapshot()
		rep = self.run_import()
		self.assertEqual((self.totals(rep, "created"), self.totals(rep, "updated"), self.totals(rep, "failed")), (0, 0, 0))
		self.assertEqual((rep["approvals"]["stamped"], rep["approvals"]["already"]), (0, 3))
		self.assertEqual(self.snapshot(), state)

	def test_an_edit_by_a_person_still_withdraws_the_approval(self):
		self.run_import()
		self.flags.in_import_studio = False
		doc = frappe.get_doc("Social Post", self.post()["name"])
		doc.caption = "Edited by a person"
		doc.save()
		p = self.post()
		self.assertEqual((p["status"], p["approval_hash"]), ("Draft", None))
		self.assertFalse(p["approved_by"])

	def test_a_real_approve_still_stamps(self):
		self.run_import()
		self.site.set_value("Social Post", self.post()["name"], {"approval_hash": None, "approved_by": None})
		out = approval.stamp_posts(self.row("Studio Version", "i5")["name"], "founder@example.test")
		self.assertEqual(len(out["stamped"]), 1)
		self.assertEqual((self.post()["approved_by"], self.post()["approval_hash"]), ("founder@example.test", self.post()["content_hash"]))


class HandPredicates(unittest.TestCase):
	def ready(self, **kw):
		base = dict(status="Scheduled", posting_mode="By hand", studio_channel="Feed static", review_outcome=None)
		return post_rules.hand_post_ready(**{**base, **kw})

	def test_the_four_hand_cases(self):
		self.assertTrue(self.ready(status="Scheduled"))  # what advance leaves a hand post at
		self.assertTrue(self.ready(status="Checked", review_outcome="Approved"))
		self.assertFalse(self.ready(status="Checked", review_outcome=None))  # checked, not approved
		self.assertTrue(self.ready(status="Checked", studio_channel="Story"))  # a hand story needs no review outcome
		for status in ("Draft", "Failed", "Published", "Cancelled", "Publishing"):
			self.assertFalse(self.ready(status=status, review_outcome="Approved"), status)

	def test_only_a_hand_post_of_a_hand_channel(self):
		self.assertFalse(self.ready(posting_mode="By system"))
		self.assertFalse(self.ready(studio_channel="Feed reel"))
		self.assertFalse(self.ready(studio_channel=None))

	OK = dict(status="Scheduled", posting_mode="By hand", studio_channel="Feed carousel", studio_version="v1", version_name="v1",
	          review_outcome="Approved", is_current=1, piece_stage="Scheduled")

	def test_the_import_wants_a_stamp_for_an_approved_hand_post_of_a_scheduled_piece(self):
		self.assertTrue(post_rules.imported_hand_ready_wanted(**self.OK))
		self.assertTrue(post_rules.imported_hand_ready_wanted(**{**self.OK, "studio_channel": "Story", "review_outcome": None}))
		self.assertFalse(post_rules.imported_approval_wanted(**self.OK))  # the system-post predicate stays the system's

	def test_every_other_hand_case_is_refused(self):
		for change in ({"status": "Draft"}, {"posting_mode": "By system"}, {"review_outcome": None}, {"review_outcome": "Fix"}, {"is_current": 0},
		               {"piece_stage": "Approved"}, {"studio_version": None}, {"version_name": "v0"}, {"parked": "by Ali"}, {"archived": 1},
		               {"studio_channel": "Feed reel"}):
			self.assertFalse(post_rules.imported_hand_ready_wanted(**{**self.OK, **change}), change)


class Predicate(unittest.TestCase):
	OK = dict(status="Scheduled", posting_mode="By system", studio_channel="Feed reel", studio_version="v1", version_name="v1",
	          review_outcome="Approved", is_current=1, piece_stage="Scheduled")

	def test_the_one_case(self):
		self.assertTrue(post_rules.imported_approval_wanted(**self.OK))

	def test_every_other_case_is_refused(self):
		for change in ({"status": "Draft"}, {"status": "Published"}, {"posting_mode": "By hand"}, {"review_outcome": ""}, {"review_outcome": "Fix"},
		               {"is_current": 0}, {"piece_stage": "Approved"}, {"piece_stage": "In review"}, {"studio_version": None}, {"version_name": "v0"},
		               {"parked": "by Ali"}, {"archived": 1}, {"studio_channel": ""}):
			self.assertFalse(post_rules.imported_approval_wanted(**{**self.OK, **change}), change)
