"""``service.references_upsert``, ``competitors_upsert``, ``assets_upsert``, ``signals_write`` and ``claims_sync``."""

from __future__ import annotations

import json
import unittest
from datetime import date
from unittest import mock

import frappe

from jarz_social.api.studio import service
from jarz_social.tests.studio._service_common import ServiceBase
from jarz_social.tests.studio.contract import assert_matches_shape

IMG = "https://cdn.example.test/ref/ad-1.jpg"


class BulkBase(ServiceBase):
	def setUp(self):
		super().setUp()
		self.site.add("Studio Competitor", name="1980-coffee", competitor_key="1980-coffee", competitor_name="1980 Coffee",
			competitor_group="eg-cafe", competitor_status="Active", added_by="ali")  # fmt: skip
		self.site.add("Studio Reference", name="rm-locked", reference_id="rm-locked", title="Locked one", status="Shortlisted", locked=1,
			persona="household", layer="hub", take="Our take", added_by="abdelrahman")  # fmt: skip
		self.site.add("Studio Reference", name="rm-shortlisted", reference_id="rm-shortlisted", title="Old title", status="Shortlisted",
			added_by="abdelrahman", locked=0, brand="Crumbl")  # fmt: skip


class TestReferencesUpsert(BulkBase):
	def item(self, **kw):
		return {"id": "ad-111", "title": "Mango launch", "brand": "Crumbl", "url": "https://ads.example.test/111", "src_type": "meta_ad",
			"media_type": "reel", "competitor_key": "1980-coffee", "text": "Mango is back", "why": "Hook", "take": "Copy the cut",
			"metrics": {"views": 1200, "rank": 3}, "image_url": IMG, **kw}  # fmt: skip

	def test_creates_new_references_with_the_bot_as_adder_and_status_new(self):
		out = self.call(service.references_upsert, items=[self.item(), self.item(id="ad-112", title="Second")])
		assert_matches_shape(out, "service.references_upsert")
		self.assertEqual((out["created"], out["updated"], out["skipped"], out["ids"]), (2, 0, [], ["ad-111", "ad-112"]))
		row = self.site.row("Studio Reference", "ad-111")
		self.assertEqual((row["status"], row["added_by"], row["competitor"], row["metrics_json"]), ("New", "claude", "1980-coffee", json.dumps({"views": 1200, "rank": 3})))
		self.assertEqual(self.site.row("Studio Media", row["image"])["cdn_url"], IMG)

	def test_a_second_run_updates_in_place_and_adds_nothing(self):
		self.call(service.references_upsert, items=[self.item()])
		media = len(self.site.rows("Studio Media"))
		out = self.call(service.references_upsert, items=[self.item(text="Mango is back, again")])
		self.assertEqual((out["created"], out["updated"], out["ids"]), (0, 1, ["ad-111"]))
		self.assertEqual(len(self.rows("Studio Reference", reference_id="ad-111")), 1)
		self.assertEqual(len(self.site.rows("Studio Media")), media)  # the same image link is the same media row

	def test_a_retry_with_the_same_request_id_returns_the_first_result(self):
		kw = {"items": [self.item()], "request_id": "once"}
		first = service.references_upsert(**kw)
		self.assertEqual(service.references_upsert(**kw), first)
		self.assertEqual(len(self.rows("Studio Reference", reference_id="ad-111")), 1)

	def test_an_upsert_never_overwrites_status_notes_made_added_by_or_locked(self):
		row = self.site.row("Studio Reference", "rm-shortlisted")
		row["notes"] = [{"text": "Keep this"}]
		out = self.call(service.references_upsert, items=[{"id": "rm-shortlisted", "title": "New title"}])
		self.assertEqual((out["created"], out["updated"]), (0, 1))
		row = self.site.row("Studio Reference", "rm-shortlisted")
		self.assertEqual((row["title"], row["status"], row["added_by"], row["locked"]), ("New title", "Shortlisted", "abdelrahman", 0))
		for key in ("status", "notes", "made", "added_by", "locked"):
			self.site.response.clear()
			bad = self.call(service.references_upsert, items=[{"id": "rm-shortlisted", key: "x"}])
			self.assertEqual(bad["skipped"][0]["index"], 0)
			self.assertEqual(self.site.row("Studio Reference", "rm-shortlisted")["status"], "Shortlisted")

	def test_a_locked_reference_keeps_what_a_person_owns(self):
		out = self.call(service.references_upsert, items=[{"id": "rm-locked", "persona": "self", "take": "Other take"}, {"id": "rm-locked", "metrics": {"views": 5}}])
		self.assertEqual((out["created"], out["updated"]), (0, 1))
		self.assertEqual(out["skipped"][0]["index"], 0)
		self.assertIn("Locked reference: person-owned fields not overwritten", out["skipped"][0]["reason"])
		row = self.site.row("Studio Reference", "rm-locked")
		self.assertEqual((row["persona"], row["take"]), ("household", "Our take"))
		self.assertEqual(row["metrics_json"], '{"views": 5}')

	def test_one_bad_row_never_costs_the_others(self):
		out = self.call(
			service.references_upsert,
			items=[
				self.item(id="ok-1"),
				{"title": "No id"},
				{"id": "bad id!", "title": "x"},
				{"id": "ok-2"},  # new with no title
				self.item(id="ok-3", competitor_key="nobody"),
				self.item(id="ok-4", media_type="hologram"),
				self.item(id="ok-5", metrics={"views": "lots"}),
				self.item(id="ok-6", image_url="http://not-https.example.test/a.jpg"),
				self.item(id="ok-7", sparkle=1),
				"not an object",
				self.item(id="ok-8"),
			],
		)
		assert_matches_shape(out, "service.references_upsert")
		self.assertEqual(out["ids"], ["ok-1", "ok-8"])
		self.assertEqual([s["index"] for s in out["skipped"]], [1, 2, 3, 4, 5, 6, 7, 8, 9])
		self.assertTrue(all(s["reason"].split(":")[0].isupper() for s in out["skipped"]))
		self.assertEqual(sorted(r["reference_id"] for r in self.site.rows("Studio Reference")), ["ok-1", "ok-8", "rm-locked", "rm-shortlisted"])

	def test_batch_limits(self):
		self.assertIsNone(self.call(service.references_upsert, items=[]))
		self.assertFails("VALIDATION", 422, "items")
		self.assertIsNone(self.call(service.references_upsert, items=[{"id": f"a{i}", "title": "t"} for i in range(201)]))
		self.assertFails("VALIDATION", 422, "items")
		out = self.call(service.references_upsert, items=[{"id": f"a{i}", "title": "t"} for i in range(200)])
		self.assertEqual(out["created"], 200)


class TestCompetitorsUpsert(BulkBase):
	def item(self, **kw):
		return {"key": "crumbl", "name": "Crumbl", "competitor_group": "oom", "market": "US", "tier": "A", "ig_handle": "@crumbl",
			"stats": {"followers": 9000000, "live_ads": 40}, "image_url": IMG, **kw}  # fmt: skip

	def test_creates_then_updates_in_place(self):
		out = self.call(service.competitors_upsert, items=[self.item()])
		assert_matches_shape(out, "service.competitors_upsert")
		self.assertEqual((out["created"], out["updated"], out["ids"]), (1, 0, ["crumbl"]))
		row = self.site.row("Studio Competitor", "crumbl")
		self.assertEqual((row["competitor_status"], row["added_by"], row["followers"], row["live_ads"]), ("Active", "claude", 9000000, 40))
		again = self.call(service.competitors_upsert, items=[self.item(stats={"followers": 9100000})])
		self.assertEqual((again["created"], again["updated"]), (0, 1))
		self.assertEqual(self.site.row("Studio Competitor", "crumbl")["followers"], 9100000)
		self.assertEqual(len(self.rows("Studio Competitor", competitor_key="crumbl")), 1)

	def test_a_removed_competitor_stays_removed(self):
		row = self.site.row("Studio Competitor", "1980-coffee")
		row.update(competitor_status="Removed", removed_why="Closed", removed_by="ali")
		self.call(service.competitors_upsert, items=[{"key": "1980-coffee", "stats": {"followers": 10}}])
		row = self.site.row("Studio Competitor", "1980-coffee")
		self.assertEqual((row["competitor_status"], row["removed_why"], row["added_by"], row["followers"]), ("Removed", "Closed", "ali", 10))

	def test_a_retry_with_the_same_request_id_returns_the_first_result(self):
		kw = {"items": [self.item()], "request_id": "once"}
		self.assertEqual(service.competitors_upsert(**kw), service.competitors_upsert(**kw))
		self.assertEqual(len(self.site.rows("Studio Competitor")), 2)

	def test_bad_rows_are_listed_and_the_rest_go_in(self):
		out = self.call(
			service.competitors_upsert,
			items=[
				self.item(key="a1"),
				{"name": "No key", "competitor_group": "oom"},
				self.item(key="a2", competitor_group="space"),
				{"key": "a3", "competitor_group": "oom"},  # new, no name
				{"key": "a4", "name": "X"},  # new, no group
				self.item(key="a5", stats={"fans": 3}),
				self.item(key="a6", market="Mars"),
				self.item(key="a7"),
			],
		)
		assert_matches_shape(out, "service.competitors_upsert")
		self.assertEqual(out["ids"], ["a1", "a7"])
		self.assertEqual([s["index"] for s in out["skipped"]], [1, 2, 3, 4, 5, 6])


class TestAssetsUpsert(BulkBase):
	def item(self, **kw):
		return {"media_id": "MED-000000100", "kind": "Kitchen shot", "title": "Whisking", "flavour_id": "mango-cheesecake", "category": "kitchen",
			"tags": ["whisk", "close"], "note": "Top shot", "source_ref": "kitchen/2026-11-20/clip-01", **kw}  # fmt: skip

	def test_creates_raw_material_then_finds_it_by_source_ref(self):
		out = self.call(service.assets_upsert, items=[self.item(), self.item(media_id="MED-000000170", source_ref="kitchen/2026-11-20/clip-02", title="Piping")])
		assert_matches_shape(out, "service.assets_upsert")
		self.assertEqual((out["created"], out["updated"], len(out["ids"])), (2, 0, 2))
		count = len(self.site.rows("Studio Asset"))
		again = self.call(service.assets_upsert, items=[self.item(title="Whisking the base")])
		self.assertEqual((again["created"], again["updated"]), (0, 1))
		self.assertEqual(again["ids"], [out["ids"][0]])
		self.assertEqual(len(self.site.rows("Studio Asset")), count)
		self.assertEqual(self.site.row("Studio Asset", out["ids"][0])["title"], "Whisking the base")

	def test_a_file_that_is_already_an_asset_keeps_its_kind(self):
		out = self.call(service.assets_upsert, items=[{"media_id": "MED-000000121", "kind": "Photo"}, {"media_id": "MED-000000121", "kind": "Kitchen shot", "note": "ok"}])
		self.assertEqual((out["created"], out["updated"], [s["index"] for s in out["skipped"]]), (0, 1, [0]))

	def test_an_upsert_never_touches_status_consent_or_ratings(self):
		out = self.call(service.assets_upsert, items=[self.item()])
		row = self.site.row("Studio Asset", out["ids"][0])
		row.update(status="Used", used_count=3)
		self.call(service.assets_upsert, items=[self.item(title="New title")])
		row = self.site.row("Studio Asset", out["ids"][0])
		self.assertEqual((row["status"], row["used_count"]), ("Used", 3))

	def test_a_retry_with_the_same_request_id_returns_the_first_result(self):
		kw = {"items": [self.item()], "request_id": "once"}
		self.assertEqual(service.assets_upsert(**kw), service.assets_upsert(**kw))
		self.assertEqual(len(self.rows("Studio Asset", source_ref="kitchen/2026-11-20/clip-01")), 1)

	def test_one_bad_row_never_costs_the_others(self):
		out = self.call(
			service.assets_upsert,
			items=[
				self.item(),
				self.item(media_id="MED-000009999", source_ref="x1"),  # no such file
				self.item(media_id="MED-000000184", source_ref="x2", kind="Hologram"),
				self.item(media_id="MED-000000184", source_ref="x3", flavour_id="no-such"),
				self.item(media_id="MED-000000184", source_ref="x4", category="space"),
				{"kind": "Clip"},
				self.item(media_id="MED-000000177", source_ref="x5"),
			],
		)
		assert_matches_shape(out, "service.assets_upsert")
		self.assertEqual(len(out["ids"]), 2)
		self.assertEqual([s["index"] for s in out["skipped"]], [1, 2, 3, 4, 5])


class TestSignalsWrite(BulkBase):
	def lines(self):
		return [
			{"key": "win-cpp", "level": "warn", "text": "WIN cost per purchase is 192", "owner_name": "Abdelrahman", "ids": ["AD-00013"], "route": "/paid"},
			{"key": "budget-step", "level": "action", "text": "Step due Saturday", "ids": []},
			{"key": "e08", "level": "stop", "text": "E08 is wearing out"},
		]  # fmt: skip

	def write(self, **kw):
		base = {"src": "ads-daily", "signal_date": date(2026, 11, 25), "section": "paid", "lines": self.lines()}
		base.update(kw)
		return self.call(service.signals_write, **base)

	def test_writes_the_days_lines(self):
		out = self.write()
		assert_matches_shape(out, "service.signals_write")
		self.assertEqual(out, {"written": 3, "replaced": 0, "resolved": 0})
		row = self.site.row("Studio Signal", "2026-11-25:paid:ads-daily:win-cpp")
		self.assertEqual((row["level"], row["owner_name"], row["ids_json"], row.get("resolved") or 0), ("warn", "Abdelrahman", '["AD-00013"]', 0))

	def test_a_second_run_overwrites_the_same_rows_and_adds_none(self):
		self.write()
		out = self.write()
		self.assertEqual(out, {"written": 3, "replaced": 3, "resolved": 0})
		self.assertEqual(len(self.site.rows("Studio Signal")), 3)

	def test_a_line_the_job_no_longer_reports_is_resolved_not_deleted(self):
		self.write()
		out = self.write(lines=self.lines()[:2])
		self.assertEqual(out, {"written": 2, "replaced": 2, "resolved": 1})
		self.assertEqual(self.site.row("Studio Signal", "2026-11-25:paid:ads-daily:e08")["resolved"], 1)
		self.assertEqual(len(self.site.rows("Studio Signal")), 3)

	def test_another_job_or_day_or_section_is_left_alone(self):
		self.write()
		self.write(src="other-job", lines=[{"key": "x", "level": "info", "text": "y"}])
		self.write(signal_date=date(2026, 11, 26), lines=[{"key": "x", "level": "info", "text": "y"}])
		self.write(section="ai", lines=[{"key": "x", "level": "info", "text": "y"}])
		self.assertEqual(self.site.row("Studio Signal", "2026-11-25:paid:ads-daily:e08").get("resolved") or 0, 0)

	def test_a_person_resolved_line_stays_resolved_when_the_job_writes_it_again(self):
		self.write()
		self.site.row("Studio Signal", "2026-11-25:paid:ads-daily:e08")["resolved"] = 1
		self.write()
		self.assertEqual(self.site.row("Studio Signal", "2026-11-25:paid:ads-daily:e08")["resolved"], 1)

	def test_a_retry_with_the_same_request_id_returns_the_first_result(self):
		kw = {"src": "j", "signal_date": date(2026, 11, 25), "section": "ai", "lines": self.lines(), "request_id": "once"}
		first = service.signals_write(**kw)
		self.assertEqual(service.signals_write(**kw), first)
		self.assertEqual(first["replaced"], 0)

	def test_all_or_nothing(self):
		bad = (
			({"section": "weather"}, "section"),
			({"lines": []}, "lines"),
			({"src": None}, "src"),
			({"signal_date": None}, "signal_date"),
			({"lines": self.lines() + [{"key": "win-cpp", "level": "info", "text": "again"}]}, "lines"),
			({"lines": self.lines() + [{"key": "k", "level": "loud", "text": "x"}]}, "lines"),
			({"lines": self.lines() + [{"key": "k", "level": "info"}]}, "lines"),
			({"lines": self.lines() + ["x"]}, "lines"),
		)
		for kw, field in bad:
			with self.subTest(kw=list(kw)):
				self.site.response.clear()
				self.assertIsNone(self.write(**kw))
				self.assertFails("VALIDATION", 422, field)
				self.assertEqual(self.site.rows("Studio Signal"), [])


class TestClaimsSync(BulkBase):
	def claims(self):
		return [
			{"claim_id": "7-layers", "text_en": "7 layers", "text_ar": "7 طبقات", "status": "APPROVED", "keywords": ["7 layers"], "registry_ref": "Registry 3.1"},
			{"claim_id": "low-sugar", "text_en": "Low sugar", "status": "APPROVED", "keywords": []},
			{"claim_id": "organic", "text_en": "Organic", "status": "HOLD", "keywords": ["organic", "عضوي"]},
		]  # fmt: skip

	def sync(self, claims=None, **kw):
		self.site.response.clear()
		return service.claims_sync(claims=claims if claims is not None else self.claims(), **kw)

	def setUp(self):
		super().setUp()
		self.deleted = []

		def delete_doc(doctype, name, **kw):
			self.deleted.append(name)
			self.site.tables[doctype] = [r for r in self.site.rows(doctype) if r["name"] != name]

		p = mock.patch.object(frappe, "delete_doc", delete_doc, create=True)
		p.start()
		self.addCleanup(p.stop)

	def test_mirrors_the_registry_rows(self):
		out = self.sync()
		assert_matches_shape(out, "service.claims_sync")
		self.assertEqual(out, {"created": 3, "updated": 0, "deleted": 0})
		row = self.site.row("Studio Claim", "organic")
		self.assertEqual((row["status"], row["keywords_json"], row["synced_at"] is not None), ("HOLD", json.dumps(["organic", "عضوي"], ensure_ascii=False), True))

	def test_a_second_run_with_the_same_file_changes_nothing(self):
		self.sync()
		stamp = self.site.row("Studio Claim", "organic")["synced_at"]
		out = self.sync()
		self.assertEqual(out, {"created": 0, "updated": 0, "deleted": 0})
		self.assertEqual(self.site.row("Studio Claim", "organic")["synced_at"], stamp)

	def test_a_changed_row_is_updated_and_a_row_gone_from_the_file_is_deleted(self):
		self.sync()
		claims = self.claims()[:2]
		claims[1] = {**claims[1], "status": "HOLD"}
		out = self.sync(claims)
		self.assertEqual(out, {"created": 0, "updated": 1, "deleted": 1})
		self.assertEqual(self.site.row("Studio Claim", "low-sugar")["status"], "HOLD")
		self.assertEqual(self.deleted, ["organic"])
		self.assertEqual(sorted(r["name"] for r in self.site.rows("Studio Claim")), ["7-layers", "low-sugar"])

	def test_an_empty_set_is_refused_and_nothing_is_deleted(self):
		self.sync()
		for empty in ([], None):
			self.site.response.clear()
			self.assertIsNone(service.claims_sync(claims=empty))
			self.assertFails("VALIDATION", 422, "claims")
		self.assertEqual(len(self.site.rows("Studio Claim")), 3)

	def test_a_bad_row_refuses_the_whole_set(self):
		self.sync()
		for bad in (
			{"claim_id": "Bad Id", "text_en": "x", "status": "APPROVED"},
			{"claim_id": "x", "text_en": "x", "status": "MAYBE"},
			{"claim_id": "x", "status": "APPROVED"},
			{"claim_id": "x", "text_en": "x", "status": "APPROVED", "keywords": "organic"},
		):
			with self.subTest(bad=bad):
				self.site.response.clear()
				self.assertIsNone(service.claims_sync(claims=self.claims()[:1] + [bad]))
				self.assertFails("VALIDATION", 422, "claims")
		self.assertEqual(len(self.site.rows("Studio Claim")), 3)
		self.assertEqual(self.deleted, [])

	def test_a_repeated_claim_id_is_refused(self):
		self.assertIsNone(service.claims_sync(claims=self.claims() + self.claims()[:1]))
		self.assertFails("VALIDATION", 422, "claims")

	def test_a_request_id_is_accepted_and_ignored(self):
		self.assertEqual(self.sync(request_id="anything")["created"], 3)


if __name__ == "__main__":
	unittest.main()
