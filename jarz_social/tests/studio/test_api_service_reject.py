"""``service.piece_reject`` (API_CONTRACT 1.20) and the bot's edit path (``service.piece_upsert`` with a piece_id).

Founder decision, 20 Dec 2026: Claude (studio-bot, role V) may edit piece data and reject pieces through the API, inside
rules the server holds for it too. Reject is soft and terminal; only the founder un-rejects.
"""

from __future__ import annotations

import unittest
from datetime import datetime

from jarz_social.api.studio import pieces, service
from jarz_social.tests.studio._service_common import ServiceBase
from jarz_social.tests.studio.contract import assert_matches_shape

WHY = "Off-brand duplicate; the founder asked for it to go (20 Dec 2026)"


class TestBotReject(ServiceBase):
	def test_the_bot_rejects_with_a_reason_marked_as_claude(self):
		out = self.call(service.piece_reject, piece_id="PC-00163", reason=WHY)
		self.assertIsNotNone(out, self.site.error)
		assert_matches_shape(out, "service.piece_reject")
		self.assertEqual(out["stage"], "Rejected")
		self.assertEqual(out["rejected"], "Claude: " + WHY)
		row = self.site.row("Studio Piece", "PC-00163")
		self.assertEqual(row["rejected_by"], "studio-bot@jarz.test")
		self.assertIn("Rejected: Claude: " + WHY, row["note"])

	def test_a_reason_already_marked_is_not_marked_twice(self):
		out = self.call(service.piece_reject, piece_id="PC-00001", reason="claude: not for us")
		self.assertEqual(out["rejected"], "claude: not for us")

	def test_unpublished_posts_are_cancelled_and_nothing_is_deleted(self):
		self.call(service.piece_reject, piece_id="PC-00163", reason=WHY)
		post = self.site.row("Social Post", "SP-2026-00218")
		self.assertEqual(post["status"], "Cancelled")
		self.assertIsNotNone(self.site.row("Studio Piece", "PC-00163"))
		self.assertIsNotNone(self.site.row("Studio Version", "PC-00163-v2"))

	def test_a_reason_is_required(self):
		self.assertIsNone(self.call(service.piece_reject, piece_id="PC-00163", reason="  "))
		self.assertFails("VALIDATION", field="reason")
		self.assertEqual(self.site.row("Studio Piece", "PC-00163")["stage"], "In review")

	def test_never_a_piece_going_out_or_gone_out(self):
		for stage in ("Scheduled", "Posted", "Read"):
			self.site.row("Studio Piece", "PC-00001")["stage"] = stage
			self.assertIsNone(self.call(service.piece_reject, piece_id="PC-00001", reason=WHY))
			self.assertFails("NOT_PERMITTED")
			self.assertEqual(self.site.row("Studio Piece", "PC-00001")["stage"], stage)

	def test_never_a_piece_with_a_live_post(self):
		for state in ("Scheduled", "Publishing", "Published"):
			post = self.site.row("Social Post", "SP-2026-00218")
			post["status"] = post["workflow_state"] = state
			self.assertIsNone(self.call(service.piece_reject, piece_id="PC-00163", reason=WHY))
			self.assertFails("NOT_PERMITTED")
			self.assertEqual(self.site.row("Studio Piece", "PC-00163")["stage"], "In review")

	def test_twice_is_already_done_and_unknown_is_not_found(self):
		self.call(service.piece_reject, piece_id="PC-00163", reason=WHY)
		self.assertIsNone(self.call(service.piece_reject, piece_id="PC-00163", reason="again"))
		self.assertFails("ALREADY_DONE")
		self.assertIsNone(self.call(service.piece_reject, piece_id="PC-99999", reason=WHY))
		self.assertFails("NOT_FOUND")

	def test_a_person_cannot_call_it(self):
		for who in ("abdelrahman", "ali", "kareem"):
			self.person(who)
			self.assertIsNone(self.call(service.piece_reject, piece_id="PC-00163", reason=WHY))
			self.assertFails("NOT_PERMITTED")

	def test_the_bot_still_cannot_use_the_people_calls_and_only_the_founder_unrejects(self):
		self.assertIsNone(self.call(pieces.reject, piece_id="PC-00163", reason=WHY))
		self.assertFails("NOT_PERMITTED")
		self.call(service.piece_reject, piece_id="PC-00163", reason=WHY)
		self.assertIsNone(self.call(pieces.unreject, piece_id="PC-00163", reason="back"))
		self.assertFails("NOT_PERMITTED")
		self.person("ali")
		self.assertIsNone(self.call(pieces.unreject, piece_id="PC-00163", reason="back"))
		self.assertFails("NOT_PERMITTED")
		self.person("abdelrahman")
		out = self.call(pieces.unreject, piece_id="PC-00163", reason="Back for January")
		self.assertEqual(out["stage"], "In review")

	def test_a_rejected_piece_refuses_the_bots_edits(self):
		self.call(service.piece_reject, piece_id="PC-00163", reason=WHY)
		self.assertIsNone(self.call(service.piece_upsert, piece_id="PC-00163", fields={"ad_copy": "x"}))


class TestBotEdit(ServiceBase):
	"""The bot edits piece fields with ``service.piece_upsert`` + ``piece_id``: the same ``pieces_api.update`` (checks,
	requirements, stale script verdict) as ``pieces.update``, which stays people-only."""

	def test_the_bot_sets_ad_copy_through_upsert(self):
		out = self.call(service.piece_upsert, piece_id="PC-00163", fields={"ad_copy": "Jars for the house, delivered."})
		self.assertIsNotNone(out, self.site.error)
		self.assertEqual(self.site.row("Studio Piece", "PC-00163")["ad_copy"], "Jars for the house, delivered.")

	def test_pieces_update_stays_people_only(self):
		self.assertIsNone(self.call(pieces.update, piece_id="PC-00163", fields={"ad_copy": "x"}))
		self.assertFails("NOT_PERMITTED")


if __name__ == "__main__":
	unittest.main()
