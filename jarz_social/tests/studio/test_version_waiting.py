"""Only the current version of a piece In review can be "waiting for review"; an older one never is."""

from __future__ import annotations

import unittest

from jarz_social.services.studio import versions


class TestAwaitingReview(unittest.TestCase):
	def test_only_the_current_version_without_an_outcome_waits(self):
		self.assertTrue(versions.awaiting_review("In review", 1, None))
		self.assertFalse(versions.awaiting_review("In review", 0, None))  # a superseded version
		self.assertFalse(versions.awaiting_review("In review", 1, "Fix"))
		self.assertFalse(versions.awaiting_review("To edit", 1, None))


if __name__ == "__main__":
	unittest.main()
