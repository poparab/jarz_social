"""The migration script that moves loose finished creatives into pieces (API_CONTRACT 1.13): the plan, not the writes."""

from __future__ import annotations

import unittest
from pathlib import Path

from jarz_social.scripts import creatives_into_pieces as mig


def a(name, lid, v=1, kind="Old creative", status="New", media=None, title="T", tags="", group=None):
	return {"name": name, "legacy_id": lid, "legacy_v": v, "kind": kind, "status": status, "media": media or f"M-{name}", "title": title,
		"tags": tags, "legacy_group": group, "archived": 0}  # fmt: skip


KINDS = {f"M-A{i}": ("video" if i in (20, 21) else "image") for i in range(1, 60)}


def plan(assets, **kw):
	kw.setdefault("linked_media", [])
	kw.setdefault("ad_assets", [])
	kw.setdefault("published_media", {})
	return mig.plan(assets, media_kind=KINDS, **kw)


class TestGrouping(unittest.TestCase):
	def test_versions_of_one_static_are_one_piece_in_order(self):
		out = plan([a(f"A{i}", "st-073" if i == 1 else f"st-073-v{i}", v=i, group="st-073", title=f"#73 v{i}") for i in range(1, 6)])
		self.assertEqual(len(out["groups"]), 1)
		g = out["groups"][0]
		self.assertEqual((g["key"], g["format"], g["title"], [v["legacy_v"] for v in g["versions"]]), ("st-073", "static", "#73 v5", [1, 2, 3, 4, 5]))

	def test_the_stem_of_the_legacy_id_groups_when_there_is_no_group(self):
		out = plan([a("A20", "reel-t08a"), a("A21", "reel-t08a-v2", v=2)])
		self.assertEqual([(g["key"], g["format"], len(g["versions"])) for g in out["groups"]], [("reel-t08a", "reel", 2)])

	def test_the_slides_of_a_carousel_are_the_files_of_one_version_in_slide_order(self):
		out = plan([a("A3", "car-x#2"), a("A1", "car-x"), a("A2", "car-x#1")])
		g = out["groups"][0]
		self.assertEqual((g["format"], len(g["versions"]), g["versions"][0]["assets"]), ("carousel", 1, ["A1", "A2", "A3"]))

	def test_a_photo_with_no_legacy_key_is_a_piece_of_its_own_and_raw_photos_stay(self):
		out = plan([a("A1", None, kind="Photo"), a("A2", None, kind="Photo"), a("A3", None, kind="Photo", tags="spoon\nraw")])
		self.assertEqual(sorted(g["key"] for g in out["groups"]), ["asset:A1", "asset:A2"])
		self.assertEqual({g["type"] for g in out["groups"]}, {"photo"})

	def test_assets_a_version_holds_and_assets_without_a_file_are_left_out(self):
		out = plan([a("A1", "st-1"), a("A2", "st-2"), a("A3", "st-3", media="M-NONE")], linked_media=["M-A1"])
		self.assertEqual([g["key"] for g in out["groups"]], ["st-2"])
		self.assertEqual([c["asset"] for c in out["cannot"]], ["A3"])

	def test_a_second_run_leaves_the_groups_that_are_already_pieces(self):
		out = plan([a("A1", "st-1"), a("A2", "st-2")], existing_keys=["st-1"])
		self.assertEqual(([g["key"] for g in out["groups"]], out["skipped_existing"]), (["st-2"], 1))


class TestStage(unittest.TestCase):
	def stage(self, items, **kw):
		g = plan(items, **kw)["groups"][0]
		return g["stage"], g["archived"]

	def test_ran_in_an_ad_or_a_published_post_is_posted_and_read_with_a_read(self):
		self.assertEqual(self.stage([a("A1", "st-1")], ad_assets=["A1"]), ("Posted", False))
		self.assertEqual(self.stage([a("A1", "st-1")], published_media={"M-A1": False}), ("Posted", False))
		self.assertEqual(self.stage([a("A1", "st-1")], published_media={"M-A1": True}), ("Read", False))

	def test_retired_is_rejected_skipped_and_unused_are_approved_but_archived(self):
		self.assertEqual(self.stage([a("A1", "st-1", status="Retired"), a("A2", "st-1-v2", v=2, status="Retired")]), ("Rejected", False))
		self.assertEqual(self.stage([a("A1", "st-1", status="Skipped")]), ("Approved", True))
		self.assertEqual(self.stage([a("A1", "st-1")]), ("Approved", True))
		self.assertEqual(self.stage([a("A1", "st-1", status="Retired"), a("A2", "st-1-v2", v=2)]), ("Approved", True))  # mixed
		self.assertEqual(self.stage([a("A1", "st-1", status="Retired")], ad_assets=["A1"]), ("Posted", False))  # it ran

	def test_the_report_names_counts_and_examples(self):
		text = mig.report(plan([a("A1", "st-1"), a("A20", "reel-9"), a("A3", None, kind="Photo")]))
		for needle in ("groups to create: 3", "by group type:", "by stage: Approved (archived) 3", "examples:", "st-1"):
			self.assertIn(needle, text)


class TestScope(unittest.TestCase):
	"""Option A: some groups become pieces, some stay raw, the cal groups follow the decisions file."""

	ASSETS = [a("A1", "st-1"), a("A2", "kit-1"), a("A3", "kit-2", status="Used"), a("A4", None, kind="Photo"), a("A20", "reel-1"),
		a("A5", "cal-a"), a("A6", "cal-b"), a("A7", "cal-c"), a("A8", "ks-1")]  # fmt: skip

	def go(self, **kw):
		return plan(self.ASSETS, **kw)

	def test_include_prefixes_limits_the_pieces_and_counts_what_is_left(self):
		out = self.go(include_prefixes=["st", "reel"])
		self.assertEqual([g["key"] for g in out["groups"]], ["reel-1", "st-1"])
		self.assertEqual(out["left"]["cal"], 3)
		self.assertEqual(out["left"]["kit"], 2)

	def test_raw_prefixes_stay_raw_with_the_raw_kind(self):
		out = self.go(include_prefixes=["st"], raw_prefixes=["kit", "ks", "photo"])
		self.assertEqual([g["key"] for g in out["groups"]], ["st-1"])
		kinds = {x["name"]: x["kind_to"] for r in out["raw"] for x in r["assets"]}
		self.assertEqual(kinds, {"A2": "Kitchen shot", "A3": "Kitchen shot", "A4": "Photo", "A8": "Kitchen shot"})

	def test_a_raw_video_becomes_a_clip_and_a_raw_cal_image_a_photo(self):
		self.assertEqual(mig.raw_kind("kit", "Old creative", "video"), "Clip")
		self.assertEqual(mig.raw_kind("cal", "Old creative", "image"), "Photo")
		self.assertEqual(mig.raw_kind("photo", "Photo", "image"), "Photo")

	def test_cal_decisions_rule_the_cal_groups(self):
		dec = {"cal-a": {"decision": "finished", "reason": "x"}, "cal-b": "sketch"}
		out = self.go(include_prefixes=["st"], cal_decisions=dec)
		self.assertEqual([g["key"] for g in out["groups"]], ["cal-a", "st-1"])
		self.assertEqual([r["key"] for r in out["raw"]], ["cal-b"])
		self.assertEqual(out["undecided"], ["cal-c"])

	def test_a_duplicate_cal_group_is_left_alone_and_raw_is_a_sketch(self):
		out = self.go(include_prefixes=["st"], cal_decisions={"cal-a": {"decision": "duplicate"}, "cal-b": "raw", "cal-c": "finished"})
		self.assertEqual([g["key"] for g in out["groups"]], ["cal-c", "st-1"])
		self.assertEqual([r["key"] for r in out["raw"]], ["cal-b"])
		self.assertEqual(out["left"].get("cal (duplicate files)"), 1)

	def test_without_flags_everything_is_a_piece_as_before(self):
		out = self.go()
		self.assertEqual(len(out["groups"]), 9)
		self.assertEqual((out["raw"], out["left"]), ([], {}))

	def test_a_second_run_finds_nothing_to_tag_once_the_kind_and_tag_are_set(self):
		done = [a("A2", "kit-1", kind="Kitchen shot", tags="raw"), a("A4", None, kind="Photo", tags="raw")]
		out = plan(done, raw_prefixes=["kit", "photo"])
		self.assertEqual((out["groups"], out["raw"]), ([], []))

	def test_retired_no_file_assets_are_not_reported_as_cannot(self):
		out = plan([a("A1", "cal-a", status="Retired", media="M-NONE"), a("A2", "cal-a", media="M-NONE")], cal_decisions={"cal-a": "finished"})
		self.assertEqual([c["asset"] for c in out["cannot"]], ["A2"])

	def test_with_raw_adds_the_tag_once(self):
		self.assertEqual(mig.with_raw("spoon, jar").splitlines(), ["spoon", "jar", "raw"])
		self.assertEqual(mig.with_raw("raw"), "raw")
		self.assertEqual(mig.with_raw(None), "raw")

	def test_the_retire_list_is_the_no_file_assets_that_are_not_retired(self):
		data = {"assets": [], "linked": set(), "kinds": {}, "ad_assets": set(), "published": {}, "existing": set(), "empty": [{"name": "A9", "kind": "Old creative"}]}
		self.assertEqual(mig.run(data, retire_empty=True)["retire"], [{"name": "A9", "kind": "Old creative"}])
		self.assertNotIn("retire", mig.run(data))
		self.assertIn("assets with no file to retire: 1", mig.report(mig.run(data, retire_empty=True)))


class TestNotAPatch(unittest.TestCase):
	def test_it_is_not_in_patches_txt_and_defaults_to_a_dry_run(self):
		root = Path(mig.__file__).resolve().parents[1]
		self.assertNotIn("creatives_into_pieces", (root / "patches.txt").read_text(encoding="utf-8"))
		with self.assertRaises(SystemExit):
			mig.main(["--dry-run", "--apply"])
		with self.assertRaises(SystemExit):
			mig.main([])  # needs a scratch folder or a site
