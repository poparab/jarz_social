"""The ``references`` endpoint group: references, notes, links and competitors, each against its contract shape."""

from __future__ import annotations

import json
import unittest
from datetime import datetime

import frappe

from jarz_social.api.studio import references as api
from jarz_social.tests.studio._inbox_common import (
	BOT_USER,
	CREATOR_USER,
	FOUNDER_USER,
	LEAD_USER,
	MOD_USER,
	ROBOT_USER,
	STORY_USER,
	Base,
)
from jarz_social.tests.studio.contract import assert_matches_shape

NOT_ALLOWED = (ROBOT_USER, MOD_USER)
AD = "ad-1114412864248331"


def child(site, doctype, parent, parenttype, idx, **row):
	return site.add(doctype, parent=parent, parenttype=parenttype, idx=idx, **row)


class RefBase(Base):
	def seed(self):
		s = self.site
		s.add("Studio Media", name="MED-1", kind="image", thumb_url="https://cdn.example.test/t1.jpg", feed_url="https://cdn.example.test/f1.jpg", cdn_url="https://cdn.example.test/o1.jpg", width=607, height=1080)
		s.add("Studio Media", name="MED-2", kind="image", thumb_url="https://cdn.example.test/t2.jpg", cdn_url="https://cdn.example.test/o2.jpg", width=100, height=100)
		s.add("Studio Competitor", name="crumbl", competitor_key="crumbl", competitor_name="Crumbl", competitor_group="oom", market="OTHER", tier="A", ig_handle="crumbl", site="https://crumbl.example.test", summary="Weekly menu", followers=1000000, live_ads=12, outliers=3, survivors=2, image="MED-2", competitor_status="Active", modified=datetime(2026, 11, 24, 5, 39))
		s.add("Studio Competitor", name="1980-coffee", competitor_key="1980-coffee", competitor_name="1980 Coffee", competitor_group="eg-cafe", market="EG", competitor_status="Active")
		s.add("Studio Competitor", name="old-co", competitor_key="old-co", competitor_name="Old Co", competitor_group="eg-dessert", market="EG", competitor_status="Removed", removed_why="Closed")
		child(s, "Studio Note Row", "crumbl", "Studio Competitor", 1, author_key="claude", author_name="Claude", at=datetime(2026, 11, 20, 8, 0), text="Watch the weekly drops")
		s.add("Studio Reference", name=AD, reference_id=AD, title="Crumbl: new menu every week", brand="Crumbl", competitor="crumbl", status="Shortlisted", src="competitor-daily", src_type="meta_ad", media_type="reel", url="https://ads.example.test/1", text="Taste what is new", why="Weekly ritual", take="Open Gathering Box", remake="ok", market="OTHER", format_no=4, hook_no=7, aware=2, persona="household", situation="house", layer="hub", kind="Product", feasibility="can", image="MED-1", metrics_json=json.dumps({"reach": 900, "rank": 7, "copies": 2}), locked=0, added_by="claude")
		s.add("Studio Reference", name="rm-late-shift", reference_id="rm-late-shift", title="Late shift jar", status="New", market="EG", media_type="static", remake="learn", metrics_json=json.dumps({"reach": 5000, "rank": 2}), added_by="ali")
		s.add("Studio Reference", name="ig-abc", reference_id="ig-abc", title="An old post", status="Dropped", competitor="1980-coffee", src_type="ig_post", metrics_json=None)
		s.add("Studio Reference", name="rm-made", reference_id="rm-made", title="Already remade", status="Remade", metrics_json="{}")
		child(s, "Studio Reference URL", AD, "Studio Reference", 1, label="Ad Library", url="https://ads.example.test/1")
		child(s, "Studio Note Row", AD, "Studio Reference", 1, author_key="claude", author_name="Claude", at=datetime(2026, 11, 24, 5, 39), text="Intake from competitor-daily.")
		child(s, "Studio Reference Made", "rm-made", "Studio Reference", 1, version="PC-00001-v1")
		s.add("Studio Version", name="PC-00001-v1", title="Late shift reel v1")
		s.add("Studio Shot", name="SHOT-00107")
		s.add("Studio Shot", name="SHOT-00108")
		s.add("Studio Piece", name="PC-00001", title="A piece")
		s.add("Studio Ref Link", name="RL-00107", reference=AD, shot="SHOT-00107", piece=None, grade="strong", real=1)
		s.validators["Studio Reference"] = self._name_it

	def _name_it(self, doc):
		if doc.is_new():
			doc.name = doc.reference_id

	def ids(self, out):
		return [i["id"] for i in out["items"]]


class TestList(RefBase):
	def test_default_order_newest_first_matches_shape(self):
		out = api.list()
		assert_matches_shape(out, "references.list")
		self.assertEqual(self.ids(out), ["rm-made", "ig-abc", "rm-late-shift", AD])

	def test_the_full_object(self):
		ad = next(i for i in api.list()["items"] if i["id"] == AD)
		self.assertEqual(ad["competitor"], {"key": "crumbl", "name": "Crumbl"})
		self.assertEqual((ad["look"], ad["metrics"], ad["format_no"]), ("Product", {"reach": 900.0, "rank": 7.0, "copies": 2.0}, 4))
		self.assertEqual(ad["image"]["id"], "MED-1")
		self.assertEqual(ad["links"], [{"label": "Ad Library", "url": "https://ads.example.test/1"}])
		self.assertEqual(ad["notes"][0]["author"], {"key": "claude", "full_name": "Claude"})
		self.assertEqual(ad["shot_links"], [{"link_id": "RL-00107", "shot_id": "SHOT-00107", "piece_id": None, "grade": "strong", "real": True}])
		made = next(i for i in api.list()["items"] if i["id"] == "rm-made")
		self.assertEqual(made["made"], [{"version_id": "PC-00001-v1", "asset_id": None, "title": "Late shift reel v1"}])
		self.assertEqual((made["metrics"], made["image"], made["competitor"]), ({}, None, None))

	def test_filters(self):
		self.assertEqual(self.ids(api.list(status="New")), ["rm-late-shift"])
		self.assertEqual(self.ids(api.list(competitor_key="crumbl")), [AD])
		self.assertEqual(self.ids(api.list(src_type="ig_post")), ["ig-abc"])
		self.assertEqual(self.ids(api.list(media_type="static")), ["rm-late-shift"])
		self.assertEqual(self.ids(api.list(remake="ok")), [AD])
		self.assertEqual(self.ids(api.list(feasibility="can")), [AD])
		self.assertEqual(self.ids(api.list(status="Shortlisted", remake="learn")), [])

	def test_search(self):
		self.assertEqual(self.ids(api.list(q="crumbl")), [AD])
		self.assertEqual(self.ids(api.list(q="LATE")), ["rm-late-shift"])
		self.assertEqual(self.ids(api.list(q="weekly ritual")), [AD])
		self.assertEqual(self.ids(api.list(q="nothing like this")), [])

	def test_sort_reach_and_rank_put_missing_last(self):
		self.assertEqual(self.ids(api.list(sort="reach")), ["rm-late-shift", AD, "ig-abc", "rm-made"])
		self.assertEqual(self.ids(api.list(sort="rank")), ["rm-late-shift", AD, "ig-abc", "rm-made"])
		self.assertEqual(self.ids(api.list(sort="new")), ["rm-made", "ig-abc", "rm-late-shift", AD])

	def test_paging_in_every_sort(self):
		for sort, expected in (("new", ["rm-made", "ig-abc", "rm-late-shift", AD]), ("reach", ["rm-late-shift", AD, "ig-abc", "rm-made"])):
			seen, after = [], None
			for _ in range(4):
				page = api.list(sort=sort, limit=1, after=after)
				assert_matches_shape(page, "references.list")
				seen += self.ids(page)
				after = page["next"]
				if after is None:
					break
			self.assertEqual((sort, seen), (sort, expected))

	def test_bad_sort_and_bad_cursor(self):
		self.assertIsNone(api.list(sort="loud"))
		self.assertFails("VALIDATION", 422, "sort")
		self.reset_response()
		self.assertIsNone(api.list(sort="reach", after="not-a-cursor"))
		self.assertFails("VALIDATION", 422, "after")

	def test_actions_by_role(self):
		seen = {}
		for user in (FOUNDER_USER, LEAD_USER, CREATOR_USER, STORY_USER, BOT_USER):
			self.as_(user)
			seen[user] = api.list()["items"][0]["actions"]
		self.assertEqual(seen[FOUNDER_USER], ["shortlist", "send_to_shoot", "drop", "note", "link", "edit", "set_feasibility"])
		self.assertEqual(seen[LEAD_USER], seen[FOUNDER_USER])
		self.assertEqual(seen[CREATOR_USER], ["shortlist", "send_to_shoot", "note"])
		self.assertEqual((seen[STORY_USER], seen[BOT_USER]), ([], []))

	def test_roles(self):
		for user in NOT_ALLOWED:
			self.as_(user)
			self.assertRefused(api.list)
			self.reset_response()


class TestGet(RefBase):
	def test_get(self):
		out = api.get(reference_id=AD)
		assert_matches_shape(out, "references.get")
		self.assertEqual(out["actions"], ["shortlist", "send_to_shoot", "drop", "note", "link", "edit", "set_feasibility"])

	def test_not_found_and_roles(self):
		self.assertIsNone(api.get(reference_id="nope"))
		self.assertFails("NOT_FOUND", 404)
		for user in NOT_ALLOWED:
			self.as_(user)
			self.assertRefused(api.get, reference_id=AD)
			self.reset_response()


class TestCreate(RefBase):
	def create(self, **kw):
		kw.setdefault("request_id", self.rid())
		return api.create(**kw)

	def test_create_generates_the_id(self):
		out = self.create(title="Crumbl: Weekly Menu!", brand="Crumbl", media_type="reel", src_type="meta_ad", market="OTHER", competitor_key="crumbl", image_media_id="MED-1", url="https://ads.example.test/9", why="A ritual")
		assert_matches_shape(out, "references.create")
		self.assertEqual((out["id"], out["status"], out["added_by"]), ("rm-crumbl-weekly-menu", "New", "abdelrahman"))
		self.assertEqual((out["competitor"]["key"], out["image"]["id"], out["why"]), ("crumbl", "MED-1", "A ritual"))

	def test_generated_id_never_collides(self):
		self.create(title="Late shift jar")
		self.assertEqual(self.create(title="Late shift jar")["id"], "rm-late-shift-jar-2")

	def test_explicit_id_and_lead(self):
		self.as_(LEAD_USER)
		self.assertEqual(self.create(reference_id="gen-001", title="Generated look")["id"], "gen-001")

	def test_retry_with_same_request_id(self):
		rid, before = self.rid(), len(self.site.rows("Studio Reference"))
		first = api.create(title="Once", request_id=rid)
		self.assertEqual(api.create(title="Once", request_id=rid), first)
		self.assertEqual(len(self.site.rows("Studio Reference")), before + 1)

	def test_validation(self):
		for kw, field in (
			({"title": " "}, "title"), ({"title": "x", "media_type": "gif"}, "media_type"),
			({"title": "x", "src_type": "fax"}, "src_type"), ({"title": "x", "market": "MARS"}, "market"),
			({"title": "x", "competitor_key": "nobody"}, "competitor_key"), ({"title": "x", "image_media_id": "MED-9"}, "image_media_id"),
			({"title": "x", "reference_id": AD}, "reference_id"), ({"title": "x", "reference_id": "bad id!"}, "reference_id"),
		):  # fmt: skip
			self.reset_response()
			self.assertIsNone(self.create(**kw), kw)
			self.assertFails("VALIDATION", 422, field)

	def test_roles_and_shadow(self):
		for user in (CREATOR_USER, STORY_USER, BOT_USER, *NOT_ALLOWED):
			self.as_(user)
			self.assertRefused(self.create, title="x")
			self.reset_response()
		self.assertShadow(self.create, title="x")


class TestUpdateStatus(RefBase):
	def move(self, status, reference_id="rm-late-shift", **kw):
		kw.setdefault("request_id", self.rid())
		return api.update_status(reference_id=reference_id, status=status, **kw)

	def test_shortlist(self):
		out = self.move("Shortlisted")
		assert_matches_shape(out, "references.update_status")
		self.assertEqual(out["status"], "Shortlisted")
		self.assertEqual(self.site.row("Studio Reference", "rm-late-shift")["status"], "Shortlisted")

	def test_creator_moves_along_but_cannot_drop(self):
		self.as_(CREATOR_USER)
		self.assertEqual(self.move("Shortlisted")["status"], "Shortlisted")
		self.assertIsNone(self.move("Dropped", note="Not for us"))
		self.assertFails("NOT_PERMITTED", 403)
		self.assertEqual(self.site.row("Studio Reference", "rm-late-shift")["status"], "Shortlisted")

	def test_drop_needs_a_note_and_keeps_it(self):
		self.assertIsNone(self.move("Dropped"))
		self.assertFails("VALIDATION", 422, "note")
		self.reset_response()
		out = self.move("Dropped", note="Not our look")
		self.assertEqual(out["status"], "Dropped")
		self.assertEqual(out["notes"][-1]["text"], "Not our look")
		self.assertEqual(out["notes"][-1]["author"], {"key": "abdelrahman", "full_name": "Abdelrahman"})

	def test_remade_needs_a_made_row_and_made_rows_force_remade(self):
		self.assertIsNone(self.move("Remade"))
		self.assertFails("VALIDATION", 422, "status")
		self.reset_response()
		self.assertEqual(self.move("Shortlisted", reference_id="rm-made")["status"], "Remade")

	def test_for_a_shoot_links_the_shot_once(self):
		out = self.move("For a shoot", shot_id="SHOT-00108")
		self.assertEqual(out["status"], "For a shoot")
		self.assertEqual([(l["shot_id"], l["grade"], l["real"]) for l in out["shot_links"]], [("SHOT-00108", None, False)])
		again = self.move("For a shoot", shot_id="SHOT-00108")
		self.assertEqual(len(again["shot_links"]), 1)

	def test_a_creator_can_send_to_a_shoot(self):
		self.as_(CREATOR_USER)
		self.assertEqual(len(self.move("For a shoot", shot_id="SHOT-00108")["shot_links"]), 1)

	def test_a_shot_is_ignored_for_other_statuses(self):
		self.assertEqual(self.move("Shortlisted", shot_id="SHOT-00108")["shot_links"], [])

	def test_validation(self):
		self.assertIsNone(self.move("Done"))
		self.assertFails("VALIDATION", 422, "status")
		self.reset_response()
		self.assertIsNone(self.move("For a shoot", shot_id="SHOT-99999"))
		self.assertFails("VALIDATION", 422, "shot_id")
		self.assertEqual(self.site.row("Studio Reference", "rm-late-shift")["status"], "New")

	def test_stale_returns_the_fresh_reference(self):
		self.assertIsNone(self.move("Shortlisted", base_modified="2026-01-01T00:00:00+02:00"))
		self.assertFails("STALE", 409)
		fresh = self.site.error["error"]["current"]
		assert_matches_shape(fresh, "Reference")
		self.reset_response()
		self.assertEqual(self.move("Shortlisted", base_modified=fresh["modified"])["status"], "Shortlisted")

	def test_retry_with_same_request_id(self):
		rid = self.rid()
		first = api.update_status(reference_id="rm-late-shift", status="Shortlisted", request_id=rid)
		self.assertEqual(api.update_status(reference_id="rm-late-shift", status="Shortlisted", request_id=rid), first)
		self.assertIsNone(api.update_status(reference_id="rm-late-shift", status="New", request_id=rid))
		self.assertFails("VALIDATION", 422, "request_id")

	def test_not_found_roles_shadow(self):
		self.assertIsNone(self.move("Shortlisted", reference_id="nope"))
		self.assertFails("NOT_FOUND", 404)
		for user in (STORY_USER, BOT_USER, *NOT_ALLOWED):
			self.as_(user)
			self.assertRefused(self.move, "Shortlisted")
			self.reset_response()
		self.assertShadow(self.move, "Shortlisted")


class TestLink(RefBase):
	def link(self, reference_id="rm-late-shift", **kw):
		kw.setdefault("request_id", self.rid())
		return api.link(reference_id=reference_id, **kw)

	def test_link_a_shot_and_a_piece(self):
		out = self.link(shot_id="SHOT-00108", grade="weak")
		assert_matches_shape(out, "references.link")
		self.assertEqual([(l["shot_id"], l["piece_id"], l["grade"]) for l in out["shot_links"]], [("SHOT-00108", None, "weak")])
		row = [r for r in self.site.rows("Studio Ref Link") if r["reference"] == "rm-late-shift"][0]
		self.assertEqual(row["judged_by"], "abdelrahman")
		self.assertIsNotNone(row["judged_at"])
		out = self.link(piece_id="PC-00001")
		self.assertEqual(sorted(((l["shot_id"], l["piece_id"]) for l in out["shot_links"]), key=str), [("SHOT-00108", None), (None, "PC-00001")])

	def test_linking_again_adds_nothing_and_a_grade_updates(self):
		self.link(reference_id=AD, shot_id="SHOT-00107")
		self.assertEqual(len([r for r in self.site.rows("Studio Ref Link") if r["reference"] == AD]), 1)
		out = self.link(reference_id=AD, shot_id="SHOT-00107", grade="weak")
		self.assertEqual([l["grade"] for l in out["shot_links"]], ["weak"])

	def test_unlink(self):
		deleted = []

		def delete_doc(doctype, name, **kw):
			deleted.append((doctype, name, kw.get("ignore_permissions")))
			self.site.tables["Studio Ref Link"] = [r for r in self.site.rows("Studio Ref Link") if r["name"] != name]

		self.patch(frappe, "delete_doc", create=True, side_effect=delete_doc)
		out = self.link(reference_id=AD, shot_id="SHOT-00107", unlink=True)
		self.assertEqual((out["shot_links"], deleted), ([], [("Studio Ref Link", "RL-00107", True)]))
		again = self.link(reference_id=AD, shot_id="SHOT-00107", unlink=True)  # nothing left to remove
		self.assertEqual(again["shot_links"], [])

	def test_validation(self):
		for kw, field in (
			({}, "shot_id"), ({"shot_id": "SHOT-00108", "piece_id": "PC-00001"}, "shot_id"),
			({"shot_id": "SHOT-99999"}, "shot_id"), ({"piece_id": "PC-99999"}, "piece_id"),
			({"shot_id": "SHOT-00108", "grade": "great"}, "grade"),
		):  # fmt: skip
			self.reset_response()
			self.assertIsNone(self.link(**kw), kw)
			self.assertFails("VALIDATION", 422, field)

	def test_not_found(self):
		self.assertIsNone(self.link(reference_id="nope", shot_id="SHOT-00108"))
		self.assertFails("NOT_FOUND", 404)

	def test_lead_may_creator_may_not_and_shadow(self):
		self.as_(LEAD_USER)
		assert_matches_shape(self.link(shot_id="SHOT-00108"), "references.link")
		for user in (CREATOR_USER, STORY_USER, BOT_USER, *NOT_ALLOWED):
			self.as_(user)
			self.assertRefused(self.link, shot_id="SHOT-00108")
			self.reset_response()
		self.assertShadow(self.link, shot_id="SHOT-00108")


class TestNote(RefBase):
	def note(self, reference_id=AD, text="Worth a remake", **kw):
		kw.setdefault("request_id", self.rid())
		return api.note(reference_id=reference_id, text=text, **kw)

	def test_note_is_appended_with_its_author(self):
		out = self.note()
		assert_matches_shape(out, "references.note")
		self.assertEqual(len(out["notes"]), 2)
		self.assertEqual((out["notes"][-1]["text"], out["notes"][-1]["author"]["key"]), ("Worth a remake", "abdelrahman"))
		self.as_(CREATOR_USER)
		self.assertEqual(self.note(text="I like it")["notes"][-1]["author"], {"key": "kareem", "full_name": "Kareem"})

	def test_retry_with_same_request_id_adds_one_note(self):
		rid = self.rid()
		first = api.note(reference_id=AD, text="Once", request_id=rid)
		self.assertEqual(api.note(reference_id=AD, text="Once", request_id=rid), first)
		self.assertEqual(len(api.get(reference_id=AD)["notes"]), 2)

	def test_validation_not_found(self):
		self.assertIsNone(self.note(text="  "))
		self.assertFails("VALIDATION", 422, "text")
		self.reset_response()
		self.assertIsNone(self.note(reference_id="nope"))
		self.assertFails("NOT_FOUND", 404)

	def test_roles_and_shadow(self):
		for user in (STORY_USER, BOT_USER, *NOT_ALLOWED):
			self.as_(user)
			self.assertRefused(self.note)
			self.reset_response()
		self.assertShadow(self.note)


class TestCompetitors(RefBase):
	def test_active_by_name(self):
		out = api.competitors()
		assert_matches_shape(out, "references.competitors")
		self.assertEqual([c["key"] for c in out["items"]], ["1980-coffee", "crumbl"])
		crumbl = out["items"][1]
		self.assertEqual((crumbl["status"], crumbl["references_count"], crumbl["followers"], crumbl["image"]["id"]), ("Active", 1, 1000000, "MED-2"))
		self.assertEqual(crumbl["notes"][0]["text"], "Watch the weekly drops")
		self.assertEqual((out["items"][0]["references_count"], out["items"][0]["image"], out["items"][0]["tier"]), (1, None, None))

	def test_status_group_market_search(self):
		self.assertEqual([c["key"] for c in api.competitors(status="Removed")["items"]], ["old-co"])
		self.assertEqual(api.competitors(status="Removed")["items"][0]["removed_why"], "Closed")
		out = api.competitors(status="all")
		assert_matches_shape(out, "references.competitors")
		self.assertEqual(len(out["items"]), 3)
		self.assertEqual([c["key"] for c in api.competitors(competitor_group="oom")["items"]], ["crumbl"])
		self.assertEqual([c["key"] for c in api.competitors(market="EG")["items"]], ["1980-coffee"])
		self.assertEqual([c["key"] for c in api.competitors(q="coffee")["items"]], ["1980-coffee"])

	def test_paging(self):
		page = api.competitors(limit=1)
		self.assertEqual([c["key"] for c in page["items"]], ["1980-coffee"])
		rest = api.competitors(limit=1, after=page["next"])
		self.assertEqual(([c["key"] for c in rest["items"]], rest["next"]), (["crumbl"], None))

	def test_bad_status_and_roles(self):
		self.assertIsNone(api.competitors(status="Maybe"))
		self.assertFails("VALIDATION", 422, "status")
		for user in (STORY_USER, BOT_USER, CREATOR_USER):
			self.reset_response()
			self.as_(user)
			assert_matches_shape(api.competitors(), "references.competitors")
		for user in NOT_ALLOWED:
			self.as_(user)
			self.assertRefused(api.competitors)
			self.reset_response()

	def test_get(self):
		out = api.competitor_get(key="crumbl")
		assert_matches_shape(out, "references.competitor_get")
		self.assertEqual(out["references_count"], 1)

	def test_get_not_found_and_roles(self):
		self.assertIsNone(api.competitor_get(key="nobody"))
		self.assertFails("NOT_FOUND", 404)
		for user in NOT_ALLOWED:
			self.as_(user)
			self.assertRefused(api.competitor_get, key="crumbl")
			self.reset_response()


if __name__ == "__main__":
	unittest.main()
