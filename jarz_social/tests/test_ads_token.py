from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services import ads_token, health  # noqa: E402
NOW_EPOCH = 1792584000.0

CAPI_SECRET = "CAPI-secret-ads-token-777"


class Doc(dict):
	def __init__(self, passwords=None, **kw):
		super().__init__(**kw)
		self._pw = passwords or {}

	def __getattr__(self, k):
		return self.get(k)

	def get_password(self, field, raise_exception=True):
		return self._pw.get(field, "")


def social(own="", account="act_123"):
	return Doc({"ads_access_token": own}, ad_account_id=account)


def capi(token=CAPI_SECRET, account="123"):
	return Doc({"ads_access_token": token}, ads_account_id=account)


class AdsReadToken(unittest.TestCase):
	def setUp(self):
		self.fr = MagicMock()
		self.fr.db.exists.return_value = True
		patch.object(ads_token, "frappe", self.fr).start()
		self.addCleanup(patch.stopall)

	def use(self, doc):
		self.fr.get_single.return_value = doc

	def test_own_token_wins(self):
		self.use(capi())
		self.assertEqual(ads_token.ads_read_token(social(own="OWN")), ("OWN", "social"))
		self.fr.get_single.assert_not_called()

	def test_fallback_with_and_without_prefix(self):
		for ours, theirs in (("act_123", "123"), ("123", "act_123"), (" act_123 ", "act_123"), ("123", "123")):
			self.use(capi(account=theirs))
			self.assertEqual(
				ads_token.ads_read_token(social(account=ours)), (CAPI_SECRET, "meta_capi"), (ours, theirs)
			)

	def test_no_fallback_when_accounts_differ(self):
		self.use(capi(account="999"))
		self.assertEqual(ads_token.ads_read_token(social()), ("", ""))

	def test_no_fallback_when_account_empty(self):
		self.use(capi(account=""))
		self.assertEqual(ads_token.ads_read_token(social(account="")), ("", ""))
		self.assertEqual(ads_token.ads_read_token(social(account="act_123")), ("", ""))

	def test_no_fallback_when_doctype_missing(self):
		self.fr.db.exists.return_value = False
		self.use(capi())
		self.assertEqual(ads_token.ads_read_token(social()), ("", ""))

	def test_no_fallback_when_capi_token_empty(self):
		self.use(capi(token=""))
		self.assertEqual(ads_token.ads_read_token(social()), ("", ""))


class HealthSource(unittest.TestCase):
	def run_ads(self, source, token):
		s = social()
		s["ads_sync_enabled"] = 1
		with (
			patch.object(health, "ads_read_token", return_value=(token, source)),
			patch.object(health, "_debug_ads", return_value={"is_valid": True, "scopes": ["ads_read"], "expires_at": 0}),
			patch.object(health, "meta_client") as mc,
		):
			mc.graph_get.return_value = {"name": "Ads", "account_status": 1}
			mc.redact = lambda v: v
			return health._check_ads(s, NOW_EPOCH)

	def test_source_shown_never_token(self):
		out = self.run_ads("meta_capi", CAPI_SECRET)
		self.assertIn("Meta CAPI Settings", repr(out))
		self.assertNotIn(CAPI_SECRET, repr(out))

	def test_own_source_has_no_note(self):
		out = self.run_ads("social", "OWN-secret")
		self.assertNotIn("Meta CAPI", repr(out))
		self.assertNotIn("OWN-secret", repr(out))

	def test_no_token_fails(self):
		out = self.run_ads("", "")
		self.assertEqual(out[0]["status"], "fail")


if __name__ == "__main__":
	unittest.main()
