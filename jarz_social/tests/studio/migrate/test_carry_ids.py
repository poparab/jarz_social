"""The importer carries the platform ids of what the old Studio posted onto the imported Social Posts, so the actuals
job links the account's posts by id and the founder does not match history by hand."""

import unittest

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.migrate import transform
from jarz_social.migrate.source import Export
from jarz_social.services.studio.jobs import actuals_pull as ap
from jarz_social.tests.studio.migrate._export import PREFIX, Synth, _post
from jarz_social.tests.studio.migrate.test_import_run import Base as RunBase

T = "2026-11-10T10:00:00+00:00"


def actual(aid, ext, kind="reel", platform="instagram", post_id=None, match="", link=""):
	return {"id": aid, "platform": platform, "kind": kind, "ext_id": ext, "permalink": link, "posted_at": "2026-11-13T18:49:00+02:00", "caption": "", "thumb_url": "", "ad_name": "", "campaign": "", "adset": "", "post_id": post_id, "match": match, "score": None, "at": T}  # fmt: skip


class Base(unittest.TestCase):
	def setUp(self):
		self.ex = Synth(self)
		self.ex.ledgers["story_posted.json"] = {"2": {"media_id": "st-777", "permalink": "https://www.instagram.com/stories/jarzegypt/9/", "posted_at": "2026-11-10 20:20", "frame": "sty-1"}}
		self.ex.ledgers["tt_posted.json"] = {"ev-11": {"share_id": "tt-55", "posted_at": "2026-11-13 16:50"}}
		self.ex.add("st_actual", actual(2, "9001", post_id="ev-11", link="https://www.instagram.com/reel/H1/"))
		self.ex.add("st_actual", actual(3, "9003", post_id="ev-10", link="https://www.instagram.com/reel/PLANNED/"))  # a planned post: not posted
		self.ex.add("st_actual", actual(4, "9004", platform="facebook", kind="feed", post_id="ev-11"))
		self.ex.write()
		self.built = transform.build_all(Export(self.ex.dir), PREFIX)
		self.posts = {d["legacy_id"]: d for d in self.built.by_doctype()["Social Post"]}


class TestCarry(Base):
	def test_the_ledger_id_is_on_the_post(self):
		p = self.posts["ev-11"]
		self.assertEqual((p["ig_media_id"], p["status"]), ("1789", "Published"))

	def test_the_story_ledger_is_keyed_by_task_id(self):
		p = self.posts["task:2"]
		self.assertEqual((p["ig_media_id"], p["status"]), ("st-777", "Published"))

	def test_the_tiktok_ledger_gives_the_publish_id(self):
		self.assertEqual(self.posts["ev-11"]["tiktok_publish_id"], "tt-55")

	def test_a_historic_post_takes_the_id_of_its_link_and_a_shared_id_goes_to_one_post_only(self):
		hist = self.posts["hist:ev-11:i1@cx-4"]
		self.assertEqual(hist["ig_permalink"], "https://www.instagram.com/reel/H1/")
		self.assertEqual(hist["ig_media_id"], "9001")  # the old actual with that link; the ledger's id stays on ev-11
		ids = [d["ig_media_id"] for d in self.posts.values() if d.get("ig_media_id")]
		self.assertEqual(len(ids), len(set(ids)))

	def test_a_matched_actual_gives_its_post_the_facebook_id(self):
		self.assertEqual(self.posts["ev-11"].get("fb_post_id"), "9004")

	def test_a_post_that_is_not_published_is_never_given_an_id_or_a_state(self):
		p = self.posts["ev-10"]
		self.assertNotEqual(p["status"], "Published")
		self.assertFalse(p.get("ig_media_id"))

	def test_status_and_time_are_the_same_with_and_without_the_carry(self):
		from jarz_social.migrate.transform import history

		keep = history.carry_ids
		history.carry_ids = lambda s, c, b: []
		try:
			plain = transform.build_all(Export(self.ex.dir), PREFIX)
		finally:
			history.carry_ids = keep
		strip = lambda d: {k: v for k, v in d.items() if k not in ("ig_media_id", "fb_post_id", "tiktok_publish_id")}  # noqa: E731
		self.assertEqual([strip(d) for d in plain.by_doctype()["Social Post"]], [strip(d) for d in self.built.by_doctype()["Social Post"]])


class TestMatchedByIdAfterTheImport(Base):
	def test_match_actuals_links_the_open_actuals_by_id(self):
		posts = [
			{"name": n, "status": d["status"], "ig_media_id": d.get("ig_media_id"), "fb_post_id": d.get("fb_post_id"), "studio_channel": d.get("studio_channel"), "post_to_tiktok": d.get("post_to_tiktok"), "published_at": d.get("published_at"), "caption": ""}  # fmt: skip
			for n, d in self.posts.items()
		]
		opens = [
			{"name": "instagram:st-777", "platform": "instagram", "kind": "story", "ext_id": "st-777", "posted_at": None, "caption": "", "post": None, "match": ""},
			{"name": "instagram:9001", "platform": "instagram", "kind": "reel", "ext_id": "9001", "posted_at": None, "caption": "", "post": None, "match": ""},
		]
		got = {m["actual"]: (m["post"], m["how"]) for m in ap.match_actuals(opens, posts)}
		self.assertEqual(got, {"instagram:st-777": ("task:2", "id"), "instagram:9001": ("hist:ev-11:i1@cx-4", "id")})


class TestImportIsIdempotent(RunBase):
	def test_the_second_run_changes_nothing(self):
		self.ex.ledgers["story_posted.json"] = {"2": {"media_id": "st-777", "permalink": "https://www.instagram.com/stories/jarzegypt/9/", "posted_at": "2026-11-10 20:20"}}
		self.ex.add("st_actual", actual(2, "9001", post_id="ev-11", link="https://www.instagram.com/reel/H1/"))
		self.ex.write()
		first = self.run_import()
		self.assertEqual(self.totals(first, "failed"), 0, first["failed"])
		self.assertEqual(self.row("Social Post", "task:2").get("ig_media_id"), "st-777")
		self.assertEqual(self.row("Social Post", "hist:ev-11:i1@cx-4").get("ig_media_id"), "9001")
		second = self.run_import()
		self.assertEqual((self.totals(second, "created"), self.totals(second, "updated"), self.totals(second, "failed")), (0, 0, 0))


if __name__ == "__main__":
	unittest.main()
