"""The Marketing Lead approves and sends back statics; every other format stays the founder's (21 Dec 2026)."""

import unittest

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services.studio import actor, lifecycle, review_api, versions

LEAD = ["Studio Marketing Lead", "Studio Creator"]
FOUNDER = ["Studio Founder"]
CREATOR = ["Studio Creator"]


class TestLeadApprovesStatics(unittest.TestCase):
	def test_can_approve_by_format(self):
		for fmt in ("reel", "trial", "static", "carousel", "story", None):
			self.assertTrue(actor.can_approve(FOUNDER, fmt), fmt)
			self.assertEqual(actor.can_approve(LEAD, fmt), fmt == "static", fmt)
			self.assertFalse(actor.can_approve(CREATOR, fmt), fmt)

	def test_review_fields_follow_the_same_rule(self):
		after = {"review_outcome": "Approved"}
		self.assertEqual(versions.review_change_errors({}, after, LEAD, False, piece_format="static"), [])
		self.assertTrue(versions.review_change_errors({}, after, LEAD, False, piece_format="reel"))
		self.assertTrue(versions.review_change_errors({}, after, LEAD, False))  # format unknown: founder only
		self.assertTrue(versions.review_change_errors({}, after, CREATOR, False, piece_format="static"))

	def test_approve_and_fix_moves(self):
		def moves(fmt, roles):
			piece = {"stage": "In review", "format": fmt, "use": "Feed only"}
			return {m["action"] for m in lifecycle.allowed_moves(piece, {"roles": roles})}
		self.assertTrue({"approve", "fix"} <= moves("static", LEAD))
		self.assertFalse({"approve", "fix"} & moves("reel", LEAD))
		self.assertTrue({"approve", "fix"} <= moves("reel", FOUNDER))

	def test_the_lead_sees_only_statics_in_the_approve_queue(self):
		self.assertEqual(review_api.approve_hidden(FOUNDER, ("story",)), ("story",))
		hidden = review_api.approve_hidden(LEAD)
		self.assertNotIn("static", hidden)
		self.assertTrue({"reel", "trial", "carousel", "story"} <= set(hidden))
		self.assertEqual(review_api._queue_name("approve", False, True), "approve")
		with self.assertRaises(Exception):
			review_api._queue_name("decisions", False, True)
		with self.assertRaises(Exception):
			review_api._queue_name("approve", False, False)


if __name__ == "__main__":
	unittest.main()
