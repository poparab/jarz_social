"""The longest URL an upload can produce fits the Studio Media columns.

A ~75-character filename once failed complete_upload: cdn_url (Data, default 140) could not hold the
CDN base + review/<date>-<purpose>-<hex>/<file>. This pins the column widths against the real key builder.
"""

import json
import os
import unittest

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services.studio import media_api

DOCTYPE_JSON = os.path.join(
	os.path.dirname(__file__), "..", "..", "jarz_studio", "doctype", "studio_media", "studio_media.json"
)
CDN = "https://d2kmxpqxfsin2u.cloudfront.net/"  # the production base; allow a longer one too
DEFAULT_DATA_LENGTH = 140


def _lengths() -> dict:
	with open(DOCTYPE_JSON, encoding="utf-8") as fh:
		fields = json.load(fh)["fields"]
	return {f["fieldname"]: int(f.get("length") or DEFAULT_DATA_LENGTH) for f in fields if f.get("fieldtype") == "Data"}


class TestMediaUrlLength(unittest.TestCase):
	def longest_key(self) -> str:
		name = media_api.safe_filename("x" * 300 + ".mp4", "video/mp4")
		return max((media_api.build_key(p, name, "2026-12-20", "a" * 12) for p in media_api.PURPOSES), key=len)

	def test_s3_key_fits(self):
		self.assertLessEqual(len(self.longest_key()), _lengths()["s3_key"])

	def test_url_fields_fit_with_room_for_a_longer_base(self):
		need = len(CDN) * 2 + len(self.longest_key()) + 40  # + derived suffixes (thumb/poster/feed)
		lengths = _lengths()
		for field in ("cdn_url", "thumb_url", "poster_url", "feed_url"):
			self.assertGreaterEqual(lengths[field], need, field)


if __name__ == "__main__":
	unittest.main()
