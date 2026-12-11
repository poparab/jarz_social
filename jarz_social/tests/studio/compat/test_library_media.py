"""Library items (``admin/items``), rating windows (``admin/status``) and the replay of a retried write."""

from __future__ import annotations

from unittest import mock

from jarz_social.services.studio.compat import media_link, run, table
from jarz_social.tests.studio.compat._base import CompatBase

BASE = "https://cdn.test"
URL = f"{BASE}/review/kitchen-abc123/pass.jpg"
VIDEO_URL = f"{BASE}/review/cloudfront-9f/reel.mp4"


class MediaCase(CompatBase):
	def setUp(self):
		super().setUp()
		p = mock.patch.object(media_link, "get_settings", lambda: {"media_cdn_base": BASE})
		p.start()
		self.addCleanup(p.stop)

	def item(self, **kw):
		it = {
			"id": "lib-1", "title": "Kitchen pass", "kind": "image",
			"media": [{"a": URL, "k": "image", "w": 100, "h": 200}],
		}  # fmt: skip
		it.update(kw)
		return it

	def media_rows(self):
		return [r for r in self.site.rows("Studio Media") if str(r.get("s3_key") or "").startswith("review/")]

	def assets(self, legacy):
		return [a for a in self.site.rows("Studio Asset") if a.get("legacy_id") == legacy]


class TestKeyRules(MediaCase):
	def test_the_key_of_a_cdn_url(self):
		self.assertEqual(media_link.cdn_key(URL, BASE), "review/kitchen-abc123/pass.jpg")
		self.assertEqual(media_link.cdn_key(URL, BASE + "/"), "review/kitchen-abc123/pass.jpg")

	def test_other_hosts_and_bad_keys_have_no_key(self):
		for bad in (
			"https://elsewhere.test/review/a/b.jpg",
			f"{BASE}/other/a/b.jpg",
			f"{BASE}/review/",
			f"{BASE}/review/a/../b.jpg",
			f"{BASE}/review/a//b.jpg",
			f"{BASE}/review/a/b.jpg?x=1",
			f"{BASE}/review/a b.jpg",
			"",
		):
			self.assertIsNone(media_link.cdn_key(bad, BASE), bad)
		self.assertIsNone(media_link.cdn_key(URL, ""))


class TestLooseItems(MediaCase):
	def test_an_item_with_no_piece_and_no_group_becomes_an_asset_in_the_old_shape(self):
		status, body = self.post("admin/items", [self.item(lib="kitchen", tags=["flat lay"], note="n")])
		self.assertEqual((status, body), (200, {"ok": True, "count": 1}))
		media = self.media_rows()
		self.assertEqual(len(media), 1)
		self.assertEqual(
			(media[0]["s3_key"], media[0]["cdn_url"], media[0]["kind"]),
			("review/kitchen-abc123/pass.jpg", URL, "image"),
		)
		self.assertEqual(
			(media[0]["storage"], media[0]["source"], media[0]["width"], media[0]["height"]), ("s3", "upload", 100, 200)
		)
		asset = self.assets("lib-1")[0]
		self.assertEqual((asset["kind"], asset["title"], asset["media"]), ("Kitchen shot", "Kitchen pass", media[0]["name"]))

	def test_the_asset_kind_is_the_importers_mapping(self):
		for n, (extra, kind) in enumerate(
			((dict(lib="template"), "Template"), (dict(tags=["story"]), "Story frame"), (dict(), "Old creative"))
		):
			url = f"{BASE}/review/k{n}/a.jpg"
			status, _ = self.post("admin/items", [self.item(id=f"lib-k{n}", media=[{"a": url}], **extra)])
			self.assertEqual(status, 200)
			self.assertEqual(self.assets(f"lib-k{n}")[0]["kind"], kind)

	def test_a_group_equal_to_the_item_id_is_still_loose(self):
		self.assertEqual(self.post("admin/items", [self.item(group="lib-1")])[0], 200)
		self.assertTrue(self.assets("lib-1"))

	def test_posting_the_same_item_again_changes_nothing(self):
		self.post("admin/items", [self.item()])
		before = (len(self.site.rows("Studio Asset")), len(self.media_rows()))
		self.assertEqual(self.post("admin/items", [self.item(title="Kitchen pass again")])[0], 200)
		self.assertEqual((len(self.site.rows("Studio Asset")), len(self.media_rows())), before)

	def test_two_files_make_two_assets(self):
		it = self.item(media=[{"a": URL}, {"a": f"{BASE}/review/kitchen-abc123/two.jpg"}])
		self.assertEqual(self.post("admin/items", [it])[0], 200)
		got = sorted(a["legacy_id"] for a in self.site.rows("Studio Asset") if str(a.get("legacy_id") or "").startswith("lib-1"))
		self.assertEqual(got, ["lib-1", "lib-1#1"])

	def test_an_unknown_group_that_is_not_the_item_id_is_a_400(self):
		status, body = self.post("admin/items", [self.item(group="no-such-group")])
		self.assertEqual(status, 400)
		self.assertIn("piece_id", body["error"])
		self.assertEqual(self.media_rows(), [])

	def test_an_unknown_piece_id_is_a_400(self):
		self.assertEqual(self.post("admin/items", [self.item(piece_id="cx-99999")])[0], 400)

	def test_an_item_needs_an_id(self):
		self.assertEqual(self.post("admin/items", [self.item(id="")])[0], 400)


class TestCloudfrontFiles(MediaCase):
	def test_a_version_of_a_named_piece_from_a_cdn_url_makes_the_media_row_and_the_version(self):
		before = len(self.site.rows("Studio Version"))
		it = {"id": "new-v1", "piece_id": "cx-188", "title": "t", "kind": "video", "media": [{"a": VIDEO_URL, "k": "video"}]}
		status, body = self.post("admin/items", [it])
		self.assertEqual((status, body), (200, {"ok": True, "count": 1}))
		media = [r for r in self.media_rows() if r["cdn_url"] == VIDEO_URL]
		self.assertEqual((len(media), media[0]["kind"]), (1, "video"))
		made = self.site.rows("Studio Version")
		self.assertEqual(len(made), before + 1)
		files = [m["media"] for m in self.site.rows("Studio Version Media") if m["parent"] == made[-1]["name"]]
		self.assertEqual(files, [media[0]["name"]])

	def test_a_row_that_exists_by_its_key_is_reused(self):
		self.site.add(
			"Studio Media", name="MED-K1", kind="image", storage="s3", s3_key="review/kitchen-abc123/pass.jpg", cdn_url=URL
		)
		self.assertEqual(self.post("admin/items", [self.item()])[0], 200)
		self.assertEqual(len(self.media_rows()), 1)
		self.assertEqual([a["media"] for a in self.assets("lib-1")], ["MED-K1"])

	def test_a_file_anywhere_else_is_refused_in_plain_words_and_nothing_is_written(self):
		for url in ("https://elsewhere.test/review/a/x.jpg", f"{BASE}/other/x.jpg", f"{BASE}/review/a/../x.jpg", "x.jpg"):
			status, body = self.post("admin/items", [self.item(id="ok-1"), self.item(id="bad-1", media=[{"a": url}])])
			self.assertEqual(status, 403, url)
			self.assertIn("bad-1", body["error"])
			self.assertIn("file", body["error"])
		self.assertEqual(self.media_rows(), [])
		self.assertEqual(self.assets("ok-1"), [])

	def test_a_thumb_elsewhere_is_refused(self):
		status, _ = self.post("admin/items", [self.item(media=[{"a": URL, "t": "https://elsewhere.test/t.jpg"}])])
		self.assertEqual(status, 403)

	def test_no_cdn_base_set_refuses_new_urls(self):
		with mock.patch.object(media_link, "get_settings", lambda: {}):
			self.assertEqual(self.post("admin/items", [self.item()])[0], 403)


class TestStatus(MediaCase):
	def test_closing_and_opening_a_version(self):
		self.assertEqual(self.post("admin/status", {"item": "PC-00188-v1", "status": "closed"}), (200, {"ok": True}))
		self.assertEqual(self.site.row("Studio Version", "PC-00188-v1")["rating_open"], 0)
		self.assertEqual(self.post("admin/status", {"item": "PC-00188-v1", "status": "open"}), (200, {"ok": True}))
		self.assertEqual(self.site.row("Studio Version", "PC-00188-v1")["rating_open"], 1)

	def test_a_locked_version_can_still_be_closed(self):
		self.site.row("Studio Version", "PC-00188-v1")["locked"] = 1
		self.assertEqual(self.post("admin/status", {"item": "PC-00188-v1", "status": "closed"})[0], 200)
		self.assertEqual(self.site.row("Studio Version", "PC-00188-v1")["rating_open"], 0)

	def test_a_library_asset_by_its_old_id(self):
		self.post("admin/items", [self.item()])
		self.assertEqual(self.post("admin/status", {"item": "lib-1", "status": "closed"}), (200, {"ok": True}))
		self.assertEqual([a["rating_open"] for a in self.assets("lib-1")], [0])

	def test_other_statuses_unknown_items_and_bodies(self):
		self.assertEqual(
			self.post("admin/status", {"item": "PC-00188-v1", "status": "hidden"}),
			(400, {"error": "status must be open or closed"}),
		)
		self.assertEqual(self.post("admin/status", {"item": "nope", "status": "closed"})[0], 404)
		self.assertEqual(self.old("POST", "admin/status", [1])[0], 400)

	def test_shadow_mode_refuses_the_write(self):
		self.shadow()
		self.assertEqual(self.post("admin/status", {"item": "PC-00188-v1", "status": "closed"})[0], 423)


class TestReplay(MediaCase):
	PIECE = {"title": "Tiramisu night", "fmt": "reel", "use": "Feed only", "persona": "Household", "layer": "Hub", "owner": "creators"}

	def pieces(self, title="Tiramisu night"):
		return [p for p in self.site.rows("Studio Piece") if p.get("title") == title]

	def test_the_same_body_twice_runs_once_and_answers_the_first_answer(self):
		first = self.post("st/piece/add", dict(self.PIECE))
		again = self.post("st/piece/add", dict(self.PIECE))
		self.assertEqual(first[0], 200)
		self.assertEqual(again, first)
		self.assertEqual(len(self.pieces()), 1)

	def test_a_different_body_is_a_new_write(self):
		self.post("st/piece/add", dict(self.PIECE))
		self.post("st/piece/add", dict(self.PIECE, title="Tiramisu night 2"))
		self.assertEqual((len(self.pieces()), len(self.pieces("Tiramisu night 2"))), (1, 1))

	def test_key_order_in_the_body_does_not_matter(self):
		self.post("st/piece/add", dict(self.PIECE))
		self.post("st/piece/add", dict(reversed(list(self.PIECE.items()))))
		self.assertEqual(len(self.pieces()), 1)

	def test_the_key_names_token_path_and_body_and_never_holds_the_token(self):
		a = run.replay_key("tok", "st/piece/add", {"x": 1})
		self.assertNotIn("tok", a)
		self.assertNotEqual(a, run.replay_key("other", "st/piece/add", {"x": 1}))
		self.assertNotEqual(a, run.replay_key("tok", "cx/item/add", {"x": 1}))
		self.assertNotEqual(a, run.replay_key("tok", "st/piece/add", {"x": 2}))

	def test_a_failure_is_not_kept_so_a_fixed_retry_runs(self):
		self.assertEqual(self.post("st/piece/add", {"fmt": "reel"})[0], 400)
		self.assertEqual(self.post("st/piece/add", {"fmt": "reel"})[0], 400)
		self.assertEqual(self.post("st/piece/add", dict(self.PIECE))[0], 200)

	def test_the_window_is_ten_minutes(self):
		self.assertEqual(run.REPLAY_SECONDS, 600)

	def test_which_paths_replay(self):
		for path in ("st/post/set", "st/piece/set", "ref/add", "ref/update", "cx/item/update", "admin/ref/upsert", "admin/today", "admin/patch", "admin/status"):
			self.assertFalse(table.lookup("POST", path).replay, path)
		for path in ("st/piece/add", "cx/item/add", "cx/shoot/add", "cx/shot/add", "cx/prep/add", "st/verdict/add", "st/read/set", "admin/items", "admin/st/gate/attest"):
			self.assertTrue(table.lookup("POST", path).replay, path)

	def test_a_read_is_answered_fresh_every_time(self):
		self.assertEqual(self.get("st/pieces")[0], 200)
		self.assertFalse(table.lookup("GET", "st/pieces").replay)


class TestPatchMeta(MediaCase):
	def ver(self):
		return self.site.row("Studio Version", "PC-00188-v1")

	def test_the_replace_step_of_post_batch_sets_hide_tags_and_xnote_on_a_locked_version(self):
		self.ver()["locked"] = 1
		sets = {"hide": True, "tags": ["Ad pick", "Old version"], "xnote": "Replaced by version 2 on 2026-11-25."}
		status, body = self.post("admin/patch", {"items": [{"id": "PC-00188-v1", "set": sets}]})
		self.assertEqual((status, body["patched"], body["ok"]), (200, 1, True))
		v = self.ver()
		self.assertEqual((v["hidden"], v["team_note"]), (1, "Replaced by version 2 on 2026-11-25."))
		self.assertEqual(v["tags"], "Ad pick\nOld version")

	def test_note_theme_and_route_map_to_prompt_theme_and_ad_route(self):
		sets = {"note": "Rate the colour", "theme": "Kitchen", "route": "ads", "hide": 0}
		self.assertEqual(self.post("admin/patch", {"items": [{"id": "PC-00188-v1", "set": sets}]})[0], 200)
		v = self.ver()
		self.assertEqual((v["rate_prompt"], v["theme"], v["ad_route"], v["hidden"]), ("Rate the colour", "Kitchen", "ads + feed", 0))
		self.post("admin/patch", {"items": [{"id": "PC-00188-v1", "set": {"route": "library"}}]})
		self.assertIsNone(self.ver()["ad_route"])

	def test_meta_and_verdict_in_one_patch(self):
		sets = {"verdict": "Run", "verdictWhy": "Spoon opening", "sell": 4.0, "pct": 78, "tags": ["x"]}
		self.assertEqual(self.post("admin/patch", {"items": [{"id": "PC-00188-v1", "set": sets}]})[0], 200)
		self.assertEqual(self.ver()["tags"], "x")
		self.assertTrue([v for v in self.site.rows("Studio Verdict") if v.get("why") == "Spoon opening"])

	def test_anything_about_review_rating_or_stage_stays_a_403_and_changes_nothing(self):
		before = dict(self.ver())
		for field in ("status", "review_outcome", "stage", "outcome", "approved", "locked", "media", "title", "group", "v", "ord", "s", "votes"):
			status, body = self.post("admin/patch", {"items": [{"id": "PC-00188-v1", "set": {"tags": ["z"], field: 1}}]})
			self.assertEqual(status, 403, field)
			self.assertIn("Studio app", body["error"])
		self.assertEqual(self.ver(), before)

	def test_a_library_asset_takes_hide_tags_and_theme_only(self):
		self.post("admin/items", [self.item()])
		ok = self.post("admin/patch", {"items": [{"id": "lib-1", "set": {"hide": 1, "tags": ["a", "b"], "theme": "T"}}]})
		self.assertEqual(ok[0], 200)
		a = self.assets("lib-1")[0]
		self.assertEqual((a["hidden"], a["tags"], a["theme"]), (1, "a\nb", "T"))
		for field in ("xnote", "verdict", "shows"):
			self.assertEqual(self.post("admin/patch", {"items": [{"id": "lib-1", "set": {field: "x"}}]})[0], 403, field)

	def test_unknown_item_is_404(self):
		self.assertEqual(self.post("admin/patch", {"items": [{"id": "nope", "set": {"hide": 1}}]})[0], 404)
