"""The ``assets`` endpoint group: every endpoint, happy path and refusals, each against its contract shape."""

from __future__ import annotations

import unittest
from datetime import date, datetime

from jarz_social.api.studio import assets as api
from jarz_social.tests.studio._stub import FakeSite
from jarz_social.tests.studio.contract import assert_error_envelope, assert_matches_shape

FOUNDER, LEAD, CREATOR, STORY, SERVICE, UPLOADER = (
	"Studio Founder", "Studio Marketing Lead", "Studio Creator", "Studio Story Lead", "Studio Service", "Studio Uploader",
)  # fmt: skip
PEOPLE = (FOUNDER, LEAD, CREATOR, STORY)
CDN = "https://cdn.example.test"
T0 = datetime(2026, 11, 24, 15, 0, 0)


class Base(unittest.TestCase):
	def setUp(self):
		self.site = FakeSite(self)
		s = self.site
		# a Studio Rating is named {target}::{person}, which the real controller sets
		s.validators["Studio Rating"] = lambda doc: doc.name or setattr(doc, "name", f"{doc.asset or doc.version}::{doc.person}")
		s.login("reem@example.test", [STORY])
		for key, name, user in (("reem", "Reem", "reem@example.test"), ("ali", "Ali", "ali@example.test"), ("kareem", "Kareem", "kareem@example.test")):
			s.add("Studio Person", name=key, person_key=key, full_name=name, user=user, must_rate=1, enabled=1)
		s.add("Studio Person", name="asmaa", person_key="asmaa", full_name="Asmaa", user=None, must_rate=0, enabled=1)
		s.add("Studio Flavour", name="blueberry-cheesecake", flavour_id="blueberry-cheesecake", flavour_name="Blueberry Cheesecake")
		s.add("Studio Flavour", name="mango-cheesecake", flavour_id="mango-cheesecake", flavour_name="Mango Cheesecake")
		for mid, kind in (("MED-1", "image"), ("MED-2", "image"), ("MED-3", "video"), ("MED-4", "image")):
			key = f"review/2026-11-24-asset-aa11/{mid.lower()}.jpg"
			s.add("Studio Media", name=mid, kind=kind, storage="s3", s3_key=key, cdn_url=f"{CDN}/{key}", thumb_url=f"{CDN}/{mid}/t.jpg", width=1080, height=1920, duration_s=9.5 if kind == "video" else None)
		self.kitchen = self.asset(
			"AST-0000316", title="Hands hold a jar", kind="Story photo", media="MED-1", category="kitchen", uploaded_by="reem",
			tags="spoon\njar", modified=datetime(2026, 11, 24, 15, 0, 5),
		)  # fmt: skip
		self.customer = self.asset(
			"AST-0000318", title="Customer photo: jar on the car seat", kind="Customer content", media="MED-2", category="customers",
			flavour="blueberry-cheesecake", uploaded_by="kareem", consent_status="Asked", consent_by="kareem", modified=datetime(2026, 11, 24, 15, 0, 4),
		)  # fmt: skip
		self.clip = self.asset("AST-0000320", title="Kitchen pour", kind="Clip", media="MED-3", category="kitchen", flavour="mango-cheesecake", status="Used", used_count=2, uploaded_by="ali", theme="pour", modified=datetime(2026, 11, 24, 15, 0, 3))
		self.hidden = self.asset("AST-0000321", title="Hidden old creative", kind="Old creative", media="MED-4", hidden=1, modified=datetime(2026, 11, 24, 15, 0, 2))
		self.asset("AST-0000322", title="Archived", kind="Photo", archived=1, modified=datetime(2026, 11, 24, 15, 0, 1))
		self._n = 0

	def asset(self, name, **kw):
		row = dict(name=name, title=name, kind="Photo", media=None, flavour=None, category=None, tags=None, theme=None, status="New", note=None, uploaded_by=None, used_count=0, rating_open=1, hidden=0, source_ref=None, consent_status=None, consent_who=None, consent_date=None, consent_scope=None, consent_proof=None, consent_by=None, archived=0, creation=T0, modified=T0)  # fmt: skip
		row.update(kw)
		return self.site.add("Studio Asset", **row)

	def rid(self):
		self._n += 1
		return f"req-{self._n}"

	def assertFails(self, code, status, field=None):
		self.assertEqual(self.site.response.get("http_status_code"), status)
		assert_error_envelope(self.site.error, code)
		if field:
			self.assertEqual(self.site.error["error"]["field"], field)


class TestList(Base):
	def ids(self, out):
		return [a["id"] for a in out["items"]]

	def test_shape_order_and_hidden_archived_left_out(self):
		out = api.list()
		assert_matches_shape(out, "assets.list")
		self.assertEqual(self.ids(out), ["AST-0000316", "AST-0000318", "AST-0000320"])
		self.assertIsNone(out["next"])
		self.assertEqual(out["items"][0]["media"]["thumb_url"], f"{CDN}/MED-1/t.jpg")

	def test_include_hidden(self):
		self.assertIn("AST-0000321", self.ids(api.list(include_hidden=True)))
		self.assertNotIn("AST-0000322", self.ids(api.list(include_hidden=True)))

	def test_filters(self):
		self.assertEqual(self.ids(api.list(kind="Clip")), ["AST-0000320"])
		self.assertEqual(self.ids(api.list(category="kitchen")), ["AST-0000316", "AST-0000320"])
		self.assertEqual(self.ids(api.list(flavour_id="blueberry-cheesecake")), ["AST-0000318"])
		self.assertEqual(self.ids(api.list(status="Used")), ["AST-0000320"])
		self.assertEqual(self.ids(api.list(uploaded_by="kareem")), ["AST-0000318"])
		self.assertEqual(self.ids(api.list(consent="Asked")), ["AST-0000318"])

	def test_search_covers_title_tags_theme_and_note(self):
		self.assertEqual(self.ids(api.list(q="car seat")), ["AST-0000318"])
		self.assertEqual(self.ids(api.list(q="SPOON")), ["AST-0000316"])
		self.assertEqual(self.ids(api.list(q="pour")), ["AST-0000320"])
		self.assertEqual(self.ids(api.list(q="nothing like this")), [])

	def test_paging_with_cursor(self):
		first = api.list(limit=2)
		self.assertEqual(self.ids(first), ["AST-0000316", "AST-0000318"])
		self.assertIsNotNone(first["next"])
		second = api.list(limit=2, after=first["next"])
		self.assertEqual(self.ids(second), ["AST-0000320"])
		self.assertIsNone(second["next"])

	def test_bad_values_are_refused(self):
		for kw, field in (({"kind": "Poster"}, "kind"), ({"category": "x"}, "category"), ({"status": "Gone"}, "status"), ({"consent": "Maybe"}, "consent"), ({"limit": 0}, "limit"), ({"after": "zzz"}, "after")):
			self.assertIsNone(api.list(**kw), kw)
			self.assertFails("VALIDATION", 422, field)

	def test_people_may_read_everyone_else_may_not(self):
		for role in (*PEOPLE, SERVICE):  # contract v1.1: the script user reads
			self.site.login("u@example.test", [role])
			self.assertIsNotNone(api.list(), role)
		for role in (UPLOADER,):
			self.site.login("u@example.test", [role])
			self.assertIsNone(api.list())
			self.assertFails("NOT_PERMITTED", 403)

	def test_reads_work_in_shadow(self):
		self.site.login("reem@example.test", [STORY], mode="Shadow")
		self.assertIsNotNone(api.list())


class TestGet(Base):
	def test_shape_and_actions_by_kind(self):
		out = api.get(asset_id="AST-0000316")
		assert_matches_shape(out, "assets.get")
		self.assertEqual(out["title"], "Hands hold a jar")
		self.assertEqual(out["tags"], ["spoon", "jar"])
		self.assertEqual(out["uploaded_by"], {"key": "reem", "full_name": "Reem"})
		self.assertEqual(out["actions"], ["rate", "comment", "edit", "mark_used"])
		self.assertIsNone(out["consent"])
		self.assertIsNone(out["flavour"])
		self.assertEqual(out["created"], "2026-11-24T15:00:00+02:00")
		cust = api.get(asset_id="AST-0000318")
		assert_matches_shape(cust, "assets.get")
		self.assertEqual(cust["flavour"], {"id": "blueberry-cheesecake", "name": "Blueberry Cheesecake"})
		self.assertEqual(cust["actions"], ["rate", "comment", "edit", "set_consent", "mark_used"])
		self.assertEqual(cust["consent"]["status"], "Asked")
		self.assertFalse(cust["consent"]["paid_ok"])
		self.assertEqual(cust["consent"]["logged_by"]["key"], "kareem")

	def test_closed_rating_hides_the_rate_action_and_the_waiting_list(self):
		self.site.row("Studio Asset", "AST-0000316")["rating_open"] = 0
		out = api.get(asset_id="AST-0000316")
		self.assertNotIn("rate", out["actions"])
		self.assertEqual(out["rating"]["waiting"], [])

	def test_rating_stats_my_rating_and_comments(self):
		s = self.site
		s.add("Studio Rating", name="AST-0000316::reem", asset="AST-0000316", person="reem", score=5, comment="Yes", rated_at=datetime(2026, 11, 25, 9, 0))
		s.add("Studio Rating", name="AST-0000316::ali", asset="AST-0000316", person="ali", score=3, comment=None, rated_at=datetime(2026, 11, 25, 9, 5))
		s.add("Comment", reference_doctype="Studio Asset", reference_name="AST-0000316", comment_type="Comment", content="one")
		s.add("Comment", reference_doctype="Studio Asset", reference_name="AST-0000316", comment_type="Comment", content="two")
		s.add("Comment", reference_doctype="Studio Asset", reference_name="AST-0000316", comment_type="Info", content="not a comment")
		s.add("Comment", reference_doctype="Studio Version", reference_name="AST-0000316", comment_type="Comment", content="other doctype")
		out = api.get(asset_id="AST-0000316")
		assert_matches_shape(out, "assets.get")
		self.assertEqual(out["rating"]["n"], 2)
		self.assertEqual(out["rating"]["avg"], 4.0)
		self.assertEqual(out["rating"]["sd"], 1.0)
		self.assertEqual(out["rating"]["distribution"], [0, 0, 1, 0, 1])
		self.assertEqual(out["rating"]["with_comment"], 1)
		self.assertEqual([p["key"] for p in out["rating"]["waiting"]], ["kareem"])
		self.assertEqual(out["my_rating"]["score"], 5)
		self.assertEqual(out["my_rating"]["person"]["key"], "reem")
		self.assertEqual(out["comments_count"], 2)

	def test_given_consent_is_paid_ok_only_with_the_wide_scope(self):
		row = self.site.row("Studio Asset", "AST-0000318")
		row.update(consent_status="Given", consent_who="Sara", consent_date=date(2026, 11, 20), consent_scope="Organic and paid", consent_proof="MED-4")
		out = api.get(asset_id="AST-0000318")
		assert_matches_shape(out, "assets.get")
		self.assertTrue(out["consent"]["paid_ok"])
		self.assertEqual(out["consent"]["proof"]["id"], "MED-4")
		self.assertEqual(out["consent"]["date"], "2026-11-20")
		row["consent_scope"] = "Organic only"
		self.assertFalse(api.get(asset_id="AST-0000318")["consent"]["paid_ok"])

	def test_not_found_and_archived(self):
		for bad in ("AST-nope", "AST-0000322", ""):
			self.assertIsNone(api.get(asset_id=bad))
			self.assertFails("NOT_FOUND", 404)

	def test_roles(self):
		self.site.login("bot@example.test", [SERVICE])
		assert_matches_shape(api.get(asset_id="AST-0000316"), "assets.get")  # v1.1: the script user reads


class TestCreate(Base):
	def create(self, **kw):
		self.site.response.clear()
		return api.create(request_id=kw.pop("request_id", self.rid()), **kw)

	def test_creates_a_new_asset(self):
		out = self.create(media_id="MED-4", kind="Story photo", title="Jar on the table", flavour_id="mango-cheesecake", category="jars", tags='["spoon", "Spoon", " jar "]', theme="table", note="nice", source_ref="drive:abc")
		assert_matches_shape(out, "assets.create")
		self.assertEqual(out["status"], "New")
		self.assertEqual(out["flavour"]["id"], "mango-cheesecake")
		self.assertEqual(out["tags"], ["spoon", "jar"])
		self.assertEqual(out["uploaded_by"]["key"], "reem")
		self.assertTrue(out["rating_open"])
		self.assertEqual(out["used_count"], 0)
		self.assertIsNone(out["consent"])
		self.assertEqual(out["media"]["id"], "MED-4")
		self.assertEqual(self.site.rows("Studio Asset")[-1]["tags"], "spoon\njar")

	def test_title_defaults_to_the_file_name(self):
		out = self.create(media_id="MED-4", kind="Photo")
		self.assertEqual(out["title"], "med-4.jpg")

	def test_customer_content_starts_with_consent_asked(self):
		out = self.create(media_id="MED-4", kind="Customer content", category="customers")
		assert_matches_shape(out, "assets.create")
		self.assertEqual(out["consent"]["status"], "Asked")
		self.assertEqual(out["consent"]["logged_by"]["key"], "reem")
		self.assertIn("set_consent", out["actions"])

	def test_validation_and_not_found(self):
		for kw, code, status, field in (
			(dict(media_id="MED-4", kind="Poster"), "VALIDATION", 422, "kind"),
			(dict(media_id="MED-4", kind=None), "VALIDATION", 422, "kind"),
			(dict(media_id="MED-4", kind="Photo", category="x"), "VALIDATION", 422, "category"),
			(dict(media_id="MED-4", kind="Photo", flavour_id="nope"), "VALIDATION", 422, "flavour_id"),
			(dict(media_id="MED-4", kind="Photo", tags='"spoon"'), "VALIDATION", 422, "tags"),
			(dict(media_id="MED-404", kind="Photo"), "NOT_FOUND", 404, None),
			(dict(media_id="", kind="Photo"), "VALIDATION", 422, "media_id"),
		):
			self.assertIsNone(self.create(**kw), kw)
			self.assertFails(code, status, field)
		self.assertEqual(len(self.site.rows("Studio Asset")), 5)

	def test_retry_with_the_same_request_id_makes_one_asset(self):
		first = api.create(media_id="MED-4", kind="Photo", request_id="same")
		self.assertEqual(api.create(media_id="MED-4", kind="Photo", request_id="same"), first)
		self.assertEqual(len(self.site.rows("Studio Asset")), 6)
		self.assertIsNone(api.create(media_id="MED-4", kind="Clip", request_id="same"))
		self.assertFails("VALIDATION", 422, "request_id")

	def test_roles_and_shadow(self):
		for role in PEOPLE:
			self.site.login("u@example.test", [role])
			self.assertIsNotNone(self.create(media_id="MED-4", kind="Photo"), role)
		for role in (SERVICE, UPLOADER):
			self.site.login("u@example.test", [role])
			self.assertIsNone(self.create(media_id="MED-4", kind="Photo"))
			self.assertFails("NOT_PERMITTED", 403)
		self.site.login("reem@example.test", [STORY], mode="Shadow")
		self.assertIsNone(self.create(media_id="MED-4", kind="Photo"))
		self.assertFails("SHADOW_MODE", 423)


class TestUpdate(Base):
	def update(self, fields, **kw):
		self.site.response.clear()
		return api.update(asset_id=kw.pop("asset_id", "AST-0000316"), fields=fields, **kw)

	def test_changes_what_was_sent_only(self):
		out = self.update({"title": " New title ", "flavour_id": "mango-cheesecake", "category": "jars", "tags": ["a", "b"], "theme": "t", "note": "n", "rating_open": False, "hidden": True})
		assert_matches_shape(out, "assets.update")
		self.assertEqual(out["title"], "New title")
		self.assertEqual(out["flavour"]["id"], "mango-cheesecake")
		self.assertEqual(out["category"], "jars")
		self.assertEqual(out["tags"], ["a", "b"])
		self.assertEqual((out["theme"], out["note"]), ("t", "n"))
		self.assertFalse(out["rating_open"])
		self.assertTrue(out["hidden"])
		self.assertEqual(out["kind"], "Story photo")
		again = self.update({"note": None, "flavour_id": None, "category": ""})
		self.assertIsNone(again["note"])
		self.assertIsNone(again["flavour"])
		self.assertIsNone(again["category"])
		self.assertEqual(again["title"], "New title")

	def test_json_string_fields_are_read(self):
		out = api.update(asset_id="AST-0000316", fields='{"title": "From JSON"}')
		self.assertEqual(out["title"], "From JSON")

	def test_stale_copy_returns_the_fresh_asset(self):
		self.assertIsNone(self.update({"title": "x"}, base_modified=datetime(2026, 11, 24, 14, 0, 0)))
		self.assertFails("STALE", 409)
		current = self.site.error["error"]["current"]
		assert_matches_shape(current, "Asset")
		self.assertEqual(current["id"], "AST-0000316")
		self.assertEqual(self.site.row("Studio Asset", "AST-0000316")["title"], "Hands hold a jar")

	def test_current_copy_passes_the_stale_check(self):
		out = self.update({"title": "x"}, base_modified=datetime(2026, 11, 24, 15, 0, 5))
		self.assertEqual(out["title"], "x")

	def test_validation(self):
		for fields, field in (
			({}, "fields"),
			(None, "fields"),
			({"status": "Used"}, "fields"),
			({"kind": "Clip"}, "fields"),
			({"title": ""}, "fields"),
			({"category": "x"}, "fields"),
			({"flavour_id": "nope"}, "flavour_id"),
			({"tags": "spoon"}, "tags"),
			({"hidden": "yes"}, "fields"),
		):
			self.assertIsNone(self.update(fields), fields)
			self.assertFails("VALIDATION", 422, field)

	def test_not_found_roles_shadow(self):
		self.assertIsNone(self.update({"title": "x"}, asset_id="AST-nope"))
		self.assertFails("NOT_FOUND", 404)
		self.site.login("bot@example.test", [SERVICE])
		self.assertIsNone(self.update({"title": "x"}))
		self.assertFails("NOT_PERMITTED", 403)
		self.site.login("reem@example.test", [STORY], mode="Shadow")
		self.assertIsNone(self.update({"title": "x"}))
		self.assertFails("SHADOW_MODE", 423)


class TestSetConsent(Base):
	def consent(self, **kw):
		self.site.response.clear()
		return api.set_consent(asset_id=kw.pop("asset_id", "AST-0000318"), request_id=kw.pop("request_id", self.rid()), **kw)

	def test_given_with_everything(self):
		out = self.consent(status="Given", who="Sara (Instagram)", date="2026-11-20", scope="Organic and paid", proof_media_id="MED-4")
		assert_matches_shape(out, "assets.set_consent")
		c = out["consent"]
		self.assertEqual((c["status"], c["who"], c["date"], c["scope"]), ("Given", "Sara (Instagram)", "2026-11-20", "Organic and paid"))
		self.assertEqual(c["proof"]["id"], "MED-4")
		self.assertTrue(c["paid_ok"])
		self.assertEqual(c["logged_by"]["key"], "reem")

	def test_each_missing_piece_is_named(self):
		full = dict(status="Given", who="Sara", date="2026-11-20", scope="Organic only", proof_media_id="MED-4")
		for missing, field in (("who", "who"), ("date", "date"), ("scope", "scope"), ("proof_media_id", "proof_media_id")):
			self.assertIsNone(self.consent(**{k: v for k, v in full.items() if k != missing}))
			self.assertFails("VALIDATION", 422, field)
		self.assertEqual(self.site.row("Studio Asset", "AST-0000318")["consent_status"], "Asked")

	def test_later_calls_keep_what_was_already_recorded(self):
		self.consent(status="Given", who="Sara", date="2026-11-20", scope="Organic only", proof_media_id="MED-4")
		out = self.consent(status="Refused")
		self.assertEqual(out["consent"]["status"], "Refused")
		self.assertEqual(out["consent"]["who"], "Sara")
		back = self.consent(status="Given")
		self.assertEqual(back["consent"]["status"], "Given")
		self.assertFalse(back["consent"]["paid_ok"])

	def test_status_without_proof_when_not_given(self):
		out = self.consent(status="Not needed")
		assert_matches_shape(out, "assets.set_consent")
		self.assertEqual(out["consent"]["status"], "Not needed")

	def test_other_validation(self):
		for kw, code, status, field in (
			(dict(status="Maybe"), "VALIDATION", 422, "status"),
			(dict(status=None), "VALIDATION", 422, "status"),
			(dict(status="Asked", scope="Everywhere"), "VALIDATION", 422, "scope"),
			(dict(status="Given", proof_media_id="MED-404"), "NOT_FOUND", 404, None),
			(dict(status="Asked", asset_id="AST-0000316"), "VALIDATION", 422, "asset_id"),
			(dict(status="Asked", asset_id="AST-nope"), "NOT_FOUND", 404, None),
		):
			self.assertIsNone(self.consent(**kw), kw)
			self.assertFails(code, status, field)

	def test_roles_shadow_and_replay(self):
		self.assertIsNotNone(self.consent(status="Asked", request_id="same"))
		self.assertIsNone(self.consent(status="Refused", request_id="same"))
		self.assertFails("VALIDATION", 422, "request_id")
		self.site.login("bot@example.test", [SERVICE])
		self.assertIsNone(self.consent(status="Asked"))
		self.assertFails("NOT_PERMITTED", 403)
		self.site.login("reem@example.test", [STORY], mode="Shadow")
		self.assertIsNone(self.consent(status="Asked"))
		self.assertFails("SHADOW_MODE", 423)


class TestMarkUsed(Base):
	def used(self, **kw):
		self.site.response.clear()
		return api.mark_used(asset_id=kw.pop("asset_id", "AST-0000316"), request_id=kw.pop("request_id", self.rid()), **kw)

	def test_used_is_the_default(self):
		out = self.used()
		assert_matches_shape(out, "assets.mark_used")
		self.assertEqual(out["status"], "Used")
		self.assertEqual(out["used_count"], 1)
		row = self.site.row("Studio Asset", "AST-0000316")
		self.assertEqual(row["status_by"], "reem")
		self.assertIsNotNone(row["status_at"])

	def test_a_higher_count_is_not_lowered(self):
		self.assertEqual(self.used(asset_id="AST-0000320")["used_count"], 2)

	def test_skipped_retired_new_and_note(self):
		self.assertEqual(self.used(status="Skipped", note="blurry")["status"], "Skipped")
		self.assertEqual(self.site.row("Studio Asset", "AST-0000316")["note"], "blurry")
		self.assertEqual(self.used(status="Retired")["status"], "Retired")
		back = self.used(status="New")
		self.assertEqual(back["status"], "New")
		self.assertEqual(back["used_count"], 0)

	def test_customer_content_needs_given_consent_to_be_used(self):
		self.assertIsNone(self.used(asset_id="AST-0000318"))
		self.assertFails("VALIDATION", 422, "asset_id")
		self.assertEqual(self.used(asset_id="AST-0000318", status="Skipped")["status"], "Skipped")
		self.site.row("Studio Asset", "AST-0000318").update(consent_status="Given")
		self.assertEqual(self.used(asset_id="AST-0000318")["status"], "Used")

	def test_validation_not_found_roles_shadow_replay(self):
		self.assertIsNone(self.used(status="Gone"))
		self.assertFails("VALIDATION", 422, "status")
		self.assertIsNone(self.used(asset_id="AST-nope"))
		self.assertFails("NOT_FOUND", 404)
		self.assertIsNotNone(self.used(request_id="same"))
		self.assertIsNone(self.used(request_id="same", status="Skipped"))
		self.assertFails("VALIDATION", 422, "request_id")
		self.site.login("bot@example.test", [SERVICE])
		self.assertIsNone(self.used())
		self.assertFails("NOT_PERMITTED", 403)
		self.site.login("reem@example.test", [STORY], mode="Shadow")
		self.assertIsNone(self.used())
		self.assertFails("SHADOW_MODE", 423)


class TestRate(Base):
	def rate(self, **kw):
		self.site.response.clear()
		return api.rate(asset_id=kw.pop("asset_id", "AST-0000316"), request_id=kw.pop("request_id", self.rid()), **kw)

	def test_rates_and_shows_it_back(self):
		out = self.rate(score=5)
		assert_matches_shape(out, "assets.rate")
		self.assertEqual(out["my_rating"]["score"], 5)
		self.assertEqual(out["my_rating"]["person"]["key"], "reem")
		self.assertEqual(out["rating"]["n"], 1)
		self.assertEqual(out["rating"]["avg"], 5.0)
		self.assertEqual([p["key"] for p in out["rating"]["waiting"]], ["ali", "kareem"])

	def test_rating_again_replaces_the_score_and_the_comment(self):
		self.rate(score=2, comment="Dark")
		out = self.rate(score=4)
		self.assertEqual(out["rating"]["n"], 1)
		self.assertEqual(out["my_rating"]["score"], 4)
		self.assertIsNone(out["my_rating"]["comment"])
		self.assertEqual(len(self.site.rows("Studio Rating")), 1)

	def test_comment_is_kept(self):
		out = self.rate(score=3, comment=" Use it before Monday ")
		self.assertEqual(out["my_rating"]["comment"], "Use it before Monday")
		self.assertEqual(out["rating"]["with_comment"], 1)

	def test_bad_scores(self):
		for score in (0, 6, None):
			self.assertIsNone(self.rate(score=score), score)
			self.assertFails("VALIDATION", 422, "score")
		self.assertEqual(self.site.rows("Studio Rating"), [])

	def test_closed_asset_takes_no_new_rating_but_an_old_one_can_change(self):
		self.rate(score=3)
		self.site.row("Studio Asset", "AST-0000316")["rating_open"] = 0
		self.assertEqual(self.rate(score=1)["my_rating"]["score"], 1)
		self.site.login("ali@example.test", [LEAD])
		self.assertIsNone(self.rate(score=5))
		self.assertFails("VALIDATION", 422, "asset_id")

	def test_login_without_a_person_cannot_rate(self):
		self.site.login("stranger@example.test", [CREATOR])
		self.assertIsNone(self.rate(score=5))
		self.assertFails("NOT_PERMITTED", 403)

	def test_not_found_roles_shadow_replay(self):
		self.assertIsNone(self.rate(asset_id="AST-nope", score=5))
		self.assertFails("NOT_FOUND", 404)
		self.assertIsNotNone(self.rate(score=5, request_id="same"))
		self.assertEqual(self.rate(score=5, request_id="same")["my_rating"]["score"], 5)
		self.assertIsNone(self.rate(score=4, request_id="same"))
		self.assertFails("VALIDATION", 422, "request_id")
		self.site.login("bot@example.test", [SERVICE])
		self.assertIsNone(self.rate(score=5))
		self.assertFails("NOT_PERMITTED", 403)
		self.site.login("reem@example.test", [STORY], mode="Shadow")
		self.assertIsNone(self.rate(score=5))
		self.assertFails("SHADOW_MODE", 423)


class TestComment(Base):
	def comment(self, **kw):
		self.site.response.clear()
		return api.comment(asset_id=kw.pop("asset_id", "AST-0000316"), request_id=kw.pop("request_id", self.rid()), **kw)

	def test_adds_a_comment_and_counts_them(self):
		out = self.comment(body=" Use it before the Monday repeat. ")
		assert_matches_shape(out, "assets.comment")
		self.assertEqual(out["comment"]["body"], "Use it before the Monday repeat.")
		self.assertEqual(out["comment"]["target_type"], "asset")
		self.assertEqual(out["comment"]["target_id"], "AST-0000316")
		self.assertIsNone(out["comment"]["frame"])
		self.assertEqual(out["comment"]["person"], {"key": "reem", "full_name": "Reem"})
		self.assertEqual(out["comments_count"], 1)
		self.assertEqual(self.comment(body="second")["comments_count"], 2)
		self.assertEqual(api.get(asset_id="AST-0000316")["comments_count"], 2)
		row = self.site.rows("Comment")[0]
		self.assertEqual((row["comment_type"], row["reference_doctype"], row["comment_email"]), ("Comment", "Studio Asset", "reem@example.test"))

	def test_a_login_with_no_person_still_comments(self):
		self.site.login("stranger@example.test", [CREATOR])
		out = self.comment(body="hi")
		assert_matches_shape(out, "assets.comment")
		self.assertEqual(out["comment"]["person"]["key"], "stranger@example.test")

	def test_validation_not_found_roles_shadow_replay(self):
		for body in ("", "   ", None, "x" * 2001):
			self.assertIsNone(self.comment(body=body))
			self.assertFails("VALIDATION", 422, "body")
		self.assertIsNone(self.comment(asset_id="AST-nope", body="hi"))
		self.assertFails("NOT_FOUND", 404)
		first = self.comment(body="once", request_id="same")
		self.assertEqual(self.comment(body="once", request_id="same"), first)
		self.assertEqual(len(self.site.rows("Comment")), 1)
		self.site.login("bot@example.test", [SERVICE])
		self.assertIsNone(self.comment(body="hi"))
		self.assertFails("NOT_PERMITTED", 403)
		self.site.login("reem@example.test", [STORY], mode="Shadow")
		self.assertIsNone(self.comment(body="hi"))
		self.assertFails("SHADOW_MODE", 423)


if __name__ == "__main__":
	unittest.main()
