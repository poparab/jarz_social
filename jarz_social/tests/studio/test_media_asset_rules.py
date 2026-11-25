"""Studio Media and Studio Asset rules."""

import unittest

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services.studio import assets, media
from jarz_social.services.studio.common import null_if_blank

CDN = "https://d2kmxpqxfsin2u.cloudfront.net/"
SHA = "a" * 64


class TestMedia(unittest.TestCase):
	def ok(self, **kw):
		d = {"kind": "video", "storage": "s3", "source": "upload", "s3_key": "review/x.mp4",
		     "cdn_url": CDN + "review/x.mp4"}
		d.update(kw)
		return d

	def test_valid(self):
		self.assertEqual(media.media_errors(self.ok(), CDN), [])

	def test_s3_needs_key(self):
		self.assertTrue(media.media_errors(self.ok(s3_key=None), CDN))

	def test_review_server_needs_no_key_and_keeps_its_url(self):
		d = self.ok(storage="review_server", s3_key=None, cdn_url="https://erp.orderjarz.com/review/media/x.jpg")
		self.assertEqual(media.media_errors(d, CDN), [])

	def test_s3_url_must_use_cdn_base(self):
		self.assertTrue(media.media_errors(self.ok(cdn_url="https://elsewhere.test/x.mp4"), CDN))
		self.assertEqual(media.media_errors(self.ok(cdn_url="https://elsewhere.test/x.mp4"), None), [])

	def test_sha256(self):
		self.assertEqual(media.media_errors(self.ok(sha256=SHA), CDN), [])
		self.assertTrue(media.media_errors(self.ok(sha256="abc"), CDN))
		self.assertTrue(media.media_errors(self.ok(sha256="g" * 64), CDN))

	def test_enums(self):
		self.assertEqual(media.media_errors(self.ok(kind="audio"), CDN), [])
		self.assertTrue(media.media_errors(self.ok(kind="document"), CDN))
		self.assertTrue(media.media_errors(self.ok(storage="local"), CDN))

	def test_kind_never_changes(self):
		self.assertTrue(media.change_errors({"kind": "image"}, {"kind": "video"}))

	def test_write_once_fields(self):
		b = {"kind": "image", "s3_key": "k1", "sha256": SHA, "bytes": 10}
		self.assertTrue(media.change_errors(b, {**b, "s3_key": "k2"}))
		self.assertTrue(media.change_errors(b, {**b, "sha256": "b" * 64}))
		self.assertTrue(media.change_errors(b, {**b, "bytes": 11}))
		self.assertEqual(media.change_errors(b, dict(b)), [])

	def test_write_once_allows_first_value(self):
		b = {"kind": "image", "s3_key": None, "sha256": "", "bytes": 0}
		self.assertEqual(media.change_errors(b, {**b, "s3_key": "k1", "sha256": SHA, "bytes": 5}), [])

	def test_in_use(self):
		self.assertEqual(media.in_use_errors({"Studio Asset.media": 0}), [])
		self.assertTrue(media.in_use_errors({"Studio Asset.media": 1, "Post Asset.studio_media": 0}))

	def test_null_not_empty_string(self):
		self.assertIsNone(null_if_blank(""))
		self.assertIsNone(null_if_blank("  "))
		self.assertEqual(null_if_blank("k"), "k")


class TestAssetConsent(unittest.TestCase):
	def given(self, **kw):
		d = {"kind": "Customer content", "consent_status": "Given", "consent_who": "@sara", "consent_date": "2026-11-20",
		     "consent_scope": "Organic and paid", "consent_proof": "MED-000000001"}
		d.update(kw)
		return d

	def test_customer_content_needs_status(self):
		self.assertTrue(assets.consent_errors({"kind": "Customer content"}))
		self.assertEqual(assets.consent_errors({"kind": "Clip"}), [])

	def test_given_needs_four_fields(self):
		self.assertEqual(assets.consent_errors(self.given()), [])
		for f in ("consent_who", "consent_date", "consent_scope", "consent_proof"):
			self.assertTrue(assets.consent_errors(self.given(**{f: ""})), f)

	def test_asked_needs_nothing_more(self):
		self.assertEqual(assets.consent_errors({"kind": "Customer content", "consent_status": "Asked"}), [])

	def test_service_cannot_write_consent(self):
		b = {"consent_status": "Asked"}
		self.assertTrue(assets.consent_change_errors(b, {"consent_status": "Given"}, False))
		self.assertEqual(assets.consent_change_errors(b, {"consent_status": "Given"}, True), [])
		self.assertEqual(assets.consent_change_errors(b, dict(b), False), [])

	def test_placement_needs_given(self):
		a = self.given(consent_status="Asked")
		self.assertTrue(assets.placement_errors(a, in_frame=False, piece_use="Feed only"))
		self.assertEqual(assets.placement_errors(self.given(), in_frame=False, piece_use="Feed only"), [])

	def test_placement_paid_needs_paid_scope(self):
		a = self.given(consent_scope="Organic only")
		self.assertTrue(assets.placement_errors(a, in_frame=False, piece_use="Feed + paid"))
		self.assertTrue(assets.placement_errors(a, in_frame=False, piece_use="Paid only"))
		self.assertEqual(assets.placement_errors(a, in_frame=False, piece_use="Feed only"), [])
		self.assertEqual(assets.placement_errors(self.given(), in_frame=False, piece_use="Paid only"), [])

	def test_frame_kinds(self):
		for kind in ("Story frame", "Story photo", "Clip", "Photo", "Kitchen shot"):
			self.assertEqual(assets.placement_errors({"kind": kind}, in_frame=True, piece_use="Stories only"), [])
		for kind in ("Template", "Old creative", "Customer content"):
			self.assertTrue(assets.placement_errors(self.given(kind=kind), in_frame=True, piece_use="Stories only"), kind)

	def test_non_customer_asset_in_files_is_fine(self):
		self.assertEqual(assets.placement_errors({"kind": "Photo"}, in_frame=False, piece_use="Paid only"), [])


if __name__ == "__main__":
	unittest.main()
