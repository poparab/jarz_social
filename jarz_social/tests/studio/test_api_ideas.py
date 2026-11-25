"""The ``ideas`` endpoint group: list, get, propose, update, keep, drop, each against its contract shape."""

from __future__ import annotations

import unittest
from datetime import datetime

import frappe

from jarz_social.api.studio import ideas as api
from jarz_social.services.studio import content, flags
from jarz_social.services.studio.common import refuse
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

NOT_ALLOWED = (ROBOT_USER, MOD_USER)  # the script user (BOT_USER) reads since contract v1.1


class IdeaBase(Base):
	def seed(self):
		s = self.site
		s.add("Studio Media", name="MED-1", kind="image", thumb_url="https://cdn.example.test/t.jpg", cdn_url="https://cdn.example.test/o.jpg", width=600, height=1000)
		s.add("Studio Reference", name="rm-crumbl", reference_id="rm-crumbl", title="Crumbl weekly menu", brand="Crumbl", status="Shortlisted", media_type="reel", src_type="meta_ad", image="MED-1", url="https://ads.example.test/1", remake="ok")
		s.add("Studio Idea", name="IDEA-00012", title="A jar for the late shift", title_ar="برطمان لسهرة الشغل", hook="11 pm, one jar and a spoon", format="reel", angle="One jar for me", source="claude", status="Open", raised_by=None)
		s.add("Studio Idea", name="IDEA-00013", title="Cold jar, hot day", format="trial", source="creator", status="Open", raised_by="kareem", source_reference="rm-crumbl")
		s.add("Studio Idea", name="IDEA-00014", title="Kept already", format="reel", source="founder", status="Kept", kept_piece="PC-00001", decided_at=datetime(2026, 11, 24, 10, 0), raised_by="abdelrahman")
		s.add("Studio Idea", name="IDEA-00015", title="Dropped already", format="static", source="creator", status="Dropped", drop_reason="Off brand", decided_at=datetime(2026, 11, 24, 11, 0), raised_by="kareem")
		for parent, flavour in (("IDEA-00012", "tiramisu"), ("IDEA-00013", "mango-cheesecake")):
			s.add("Studio Flavour Ref", parent=parent, parenttype="Studio Idea", idx=1, flavour=flavour)
		s.validators["Studio Idea"] = self._idea_rules
		s.validators["Studio Piece"] = self._piece_rules
		self.seen_flag = []

	def _idea_rules(self, doc):
		snap = {k: doc.get(k) for k in ("status", "drop_reason", "kept_piece")}
		refuse(content.idea_errors(None, snap, flags.in_service()))

	def _piece_rules(self, doc):
		self.seen_flag.append(flags.in_service())
		refuse(content.stage_write_errors(None, doc.get("stage"), doc.is_new(), flags.in_service(), False))


class TestList(IdeaBase):
	def test_open_newest_first_matches_shape(self):
		out = api.list()
		assert_matches_shape(out, "ideas.list")
		self.assertEqual([i["id"] for i in out["items"]], ["IDEA-00013", "IDEA-00012"])
		first = out["items"][0]
		self.assertEqual(first["flavours"], [{"id": "mango-cheesecake", "name": "Mango Cheesecake"}])
		self.assertEqual(first["raised_by"], {"key": "kareem", "full_name": "Kareem"})
		self.assertEqual(first["source_reference"]["id"], "rm-crumbl")
		self.assertEqual(first["source_reference"]["image"]["id"], "MED-1")
		self.assertIsNone(out["items"][1]["raised_by"])

	def test_status_filter_and_all(self):
		self.assertEqual([i["id"] for i in api.list(status="Kept")["items"]], ["IDEA-00014"])
		self.assertEqual([i["id"] for i in api.list(status="Dropped")["items"]], ["IDEA-00015"])
		out = api.list(status="all")
		assert_matches_shape(out, "ideas.list")
		self.assertEqual(len(out["items"]), 4)
		dropped = next(i for i in out["items"] if i["id"] == "IDEA-00015")
		self.assertEqual((dropped["drop_reason"], dropped["actions"]), ("Off brand", []))

	def test_source_and_mine(self):
		self.assertEqual([i["id"] for i in api.list(source="claude")["items"]], ["IDEA-00012"])
		self.as_(CREATOR_USER)
		self.assertEqual([i["id"] for i in api.list(mine=True)["items"]], ["IDEA-00013"])
		self.as_(LEAD_USER)  # a person with no ideas of their own
		self.assertEqual(api.list(mine=True)["items"], [])

	def test_mine_with_no_person_is_empty_not_everything(self):
		self.site.login("nobody@example.test", ["Studio Creator"])
		self.assertEqual(api.list(mine=True)["items"], [])

	def test_paging(self):
		page = api.list(limit=1)
		self.assertEqual([i["id"] for i in page["items"]], ["IDEA-00013"])
		self.assertIsNotNone(page["next"])
		rest = api.list(limit=1, after=page["next"])
		self.assertEqual([i["id"] for i in rest["items"]], ["IDEA-00012"])
		self.assertIsNone(rest["next"])

	def test_actions_by_role(self):
		by_role = {}
		for user in (FOUNDER_USER, LEAD_USER, CREATOR_USER, STORY_USER):
			self.as_(user)
			by_role[user] = {i["id"]: i["actions"] for i in api.list()["items"]}
		self.assertEqual(by_role[FOUNDER_USER]["IDEA-00013"], ["keep", "drop", "edit"])
		self.assertEqual(by_role[LEAD_USER]["IDEA-00013"], ["edit"])
		self.assertEqual(by_role[CREATOR_USER]["IDEA-00013"], ["edit"])  # his own
		self.assertEqual(by_role[CREATOR_USER]["IDEA-00012"], [])  # Claude's
		self.assertEqual(by_role[STORY_USER]["IDEA-00013"], [])

	def test_bad_status_and_roles(self):
		self.assertIsNone(api.list(status="Maybe"))
		self.assertFails("VALIDATION", 422, "status")
		for user in NOT_ALLOWED:
			self.as_(user)
			self.assertRefused(api.list)
			self.reset_response()


class TestGet(IdeaBase):
	def test_get(self):
		out = api.get(idea_id="IDEA-00012")
		assert_matches_shape(out, "ideas.get")
		self.assertEqual(out["flavours"], [{"id": "tiramisu", "name": "Tiramisu"}])

	def test_not_found_and_roles(self):
		self.assertIsNone(api.get(idea_id="IDEA-99999"))
		self.assertFails("NOT_FOUND", 404)
		for user in NOT_ALLOWED:
			self.as_(user)
			self.assertRefused(api.get, idea_id="IDEA-00012")
			self.reset_response()


class TestPropose(IdeaBase):
	def propose(self, **kw):
		kw.setdefault("request_id", self.rid())
		return api.propose(**kw)

	def test_creator_proposes_and_source_is_server_set(self):
		self.as_(CREATOR_USER)
		out = self.propose(title="Rooftop jar", format="reel", hook="Golden hour", flavour_ids='["tiramisu"]', source="claude")
		assert_matches_shape(out, "ideas.propose")
		self.assertEqual((out["source"], out["status"], out["format"]), ("creator", "Open", "reel"))
		self.assertEqual(out["raised_by"], {"key": "kareem", "full_name": "Kareem"})
		self.assertEqual(out["flavours"], [{"id": "tiramisu", "name": "Tiramisu"}])
		self.assertEqual(out["actions"], ["edit"])

	def test_founder_and_lead_sources(self):
		self.assertEqual(self.propose(title="From the founder")["source"], "founder")
		self.as_(LEAD_USER)
		self.assertEqual(self.propose(title="From the lead")["source"], "creator")

	def test_arabic_title_reference_and_flavour_list_as_real_json(self):
		out = self.propose(title="Late shift", title_ar="سهرة", source_reference_id="rm-crumbl", flavour_ids=["mango-cheesecake", "mango-cheesecake"])
		self.assertEqual(out["title_ar"], "سهرة")
		self.assertEqual(out["source_reference"]["title"], "Crumbl weekly menu")
		self.assertEqual(len(out["flavours"]), 1)

	def test_retry_with_same_request_id_returns_first_result_and_adds_nothing(self):
		before = len(self.site.rows("Studio Idea"))
		rid = self.rid()
		first = api.propose(title="Once", request_id=rid)
		again = api.propose(title="Once", request_id=rid)
		self.assertEqual(first, again)
		self.assertEqual(len(self.site.rows("Studio Idea")), before + 1)
		self.assertIsNone(api.propose(title="Twice", request_id=rid))
		self.assertFails("VALIDATION", 422, "request_id")

	def test_validation(self):
		for kw, field in (
			({"title": "  "}, "title"),
			({"title": "x", "format": "tiktok"}, "format"),
			({"title": "x", "flavour_ids": '["nope"]'}, "flavour_ids"),
			({"title": "x", "flavour_ids": '"tiramisu"'}, "flavour_ids"),
			({"title": "x", "source_reference_id": "ad-missing"}, "source_reference_id"),
		):
			self.reset_response()
			self.assertIsNone(self.propose(**kw), kw)
			self.assertFails("VALIDATION", 422, field)

	def test_missing_request_id(self):
		self.assertIsNone(api.propose(title="x"))
		self.assertFails("VALIDATION", 422, "request_id")

	def test_roles_and_shadow(self):
		for user in NOT_ALLOWED:
			self.as_(user)
			self.assertRefused(self.propose, title="x")
			self.reset_response()
		self.assertShadow(self.propose, title="x")


class TestUpdate(IdeaBase):
	def test_founder_edits_any_open_idea(self):
		out = api.update(idea_id="IDEA-00013", fields='{"title": "Cold jar, hotter day", "hook": "3 pm", "format": "reel", "flavour_ids": ["tiramisu"], "angle": null}')
		assert_matches_shape(out, "ideas.update")
		self.assertEqual((out["title"], out["hook"], out["format"], out["angle"]), ("Cold jar, hotter day", "3 pm", "reel", None))
		self.assertEqual(out["flavours"], [{"id": "tiramisu", "name": "Tiramisu"}])

	def test_lead_edits_any_creator_only_their_own(self):
		self.as_(LEAD_USER)
		self.assertEqual(api.update(idea_id="IDEA-00012", fields={"hook": "From the lead"})["hook"], "From the lead")
		self.as_(CREATOR_USER)
		self.assertEqual(api.update(idea_id="IDEA-00013", fields={"angle": "mine"})["angle"], "mine")
		self.assertIsNone(api.update(idea_id="IDEA-00012", fields={"angle": "not mine"}))
		self.assertFails("NOT_PERMITTED", 403)
		self.reset_response()
		self.as_(STORY_USER)
		self.assertIsNone(api.update(idea_id="IDEA-00013", fields={"angle": "x"}))
		self.assertFails("NOT_PERMITTED", 403)

	def test_decided_idea_is_already_done_with_the_current_idea(self):
		self.assertIsNone(api.update(idea_id="IDEA-00014", fields={"title": "New"}))
		self.assertFails("ALREADY_DONE", 409)
		assert_matches_shape(self.site.error["error"]["current"], "Idea")
		self.assertEqual(self.site.error["error"]["current"]["status"], "Kept")

	def test_stale_returns_the_fresh_idea(self):
		old = datetime(2026, 11, 25, 8, 0, 0).isoformat()
		self.assertIsNone(api.update(idea_id="IDEA-00012", fields={"title": "X"}, base_modified=old))
		self.assertFails("STALE", 409)
		self.assertEqual(self.site.error["error"]["current"]["id"], "IDEA-00012")
		self.reset_response()
		current = api.get(idea_id="IDEA-00012")["modified"]
		self.assertEqual(api.update(idea_id="IDEA-00012", fields={"title": "Fresh"}, base_modified=current)["title"], "Fresh")

	def test_validation(self):
		for fields, field in (
			(None, "fields"), ({}, "fields"), ({"status": "Kept"}, "fields"), ({"title": " "}, "fields"),
			({"format": "tiktok"}, "format"), ({"flavour_ids": ["nope"]}, "flavour_ids"),
		):  # fmt: skip
			self.reset_response()
			self.assertIsNone(api.update(idea_id="IDEA-00012", fields=fields), fields)
			self.assertFails("VALIDATION", 422, field)

	def test_not_found_roles_shadow(self):
		self.assertIsNone(api.update(idea_id="IDEA-99999", fields={"title": "x"}))
		self.assertFails("NOT_FOUND", 404)
		for user in NOT_ALLOWED:
			self.as_(user)
			self.assertRefused(api.update, idea_id="IDEA-00012", fields={"title": "x"})
			self.reset_response()
		self.assertShadow(api.update, idea_id="IDEA-00012", fields={"title": "x"})


class TestKeep(IdeaBase):
	def keep(self, idea_id="IDEA-00012", **kw):
		kw.setdefault("request_id", self.rid())
		return api.keep(idea_id=idea_id, **kw)

	def test_keep_creates_the_piece_at_idea_and_links_both_ways(self):
		out = self.keep(assignee="ali")
		assert_matches_shape(out, "ideas.keep")
		idea, piece = out["idea"], out["piece"]
		self.assertEqual((idea["status"], idea["actions"]), ("Kept", []))
		self.assertEqual(idea["kept_piece_id"], piece["id"])
		self.assertEqual((piece["stage"], piece["format"], piece["title"]), ("Idea", "reel", "A jar for the late shift"))
		self.assertEqual(piece["title_ar"], "برطمان لسهرة الشغل")
		self.assertEqual(piece["flavours"], [{"id": "tiramisu", "name": "Tiramisu"}])
		self.assertEqual(piece["assignee"], {"key": "ali", "full_name": "Ali"})
		row = self.site.row("Studio Piece", piece["id"])
		self.assertEqual((row["script_opening"], row["why"], row["source_key"]), ("11 pm, one jar and a spoon", "One jar for me", "idea:IDEA-00012"))
		self.assertIsNotNone(self.site.row("Studio Idea", "IDEA-00012")["kept_piece"])
		self.assertEqual(self.seen_flag, [True])  # the piece went through the controller with the service flag on
		self.assertFalse(getattr(frappe.flags, flags.SERVICE_FLAG))  # and the flag is off again

	def test_assignee_is_told_but_the_caller_is_not(self):
		self.keep(assignee="ali")
		log = self.site.rows("Notification Log")
		self.assertEqual([(r["for_user"], r["studio_event"]) for r in log], [("ali@example.test", "studio_assigned")])
		self.assertTrue(log[0]["link"].startswith("/pieces/"))

	def test_keep_without_assignee(self):
		out = self.keep()
		self.assertIsNone(out["piece"]["assignee"])
		self.assertEqual(self.site.rows("Notification Log"), [])

	def test_retry_with_same_request_id_creates_one_piece(self):
		rid = self.rid()
		first = api.keep(idea_id="IDEA-00012", request_id=rid)
		again = api.keep(idea_id="IDEA-00012", request_id=rid)
		self.assertEqual(first, again)
		self.assertEqual(len(self.site.rows("Studio Piece")), 1)

	def test_second_keep_with_a_new_request_id_is_already_done(self):
		self.keep()
		self.assertIsNone(self.keep())
		self.assertFails("ALREADY_DONE", 409)
		current = self.site.error["error"]["current"]
		assert_matches_shape(current, "Idea")
		self.assertEqual(current["status"], "Kept")
		self.assertEqual(len(self.site.rows("Studio Piece")), 1)

	def test_dropped_idea_cannot_be_kept(self):
		self.assertIsNone(self.keep("IDEA-00015"))
		self.assertFails("ALREADY_DONE", 409)
		self.assertEqual(self.site.error["error"]["current"]["status"], "Dropped")

	def test_validation(self):
		self.assertIsNone(self.keep(assignee="nobody"))
		self.assertFails("VALIDATION", 422, "assignee")
		self.reset_response()
		self.assertIsNone(self.keep(assignee="gone"))  # disabled person
		self.assertFails("VALIDATION", 422, "assignee")
		self.reset_response()
		self.site.add("Studio Idea", name="IDEA-00020", title="No format yet", source="creator", status="Open")
		self.assertIsNone(self.keep("IDEA-00020"))
		self.assertFails("VALIDATION", 422, "format")
		self.assertEqual(self.site.rows("Studio Piece"), [])

	def test_not_found(self):
		self.assertIsNone(self.keep("IDEA-99999"))
		self.assertFails("NOT_FOUND", 404)

	def test_only_the_founder(self):
		for user in (LEAD_USER, CREATOR_USER, STORY_USER, *NOT_ALLOWED):
			self.as_(user)
			self.assertRefused(self.keep)
			self.reset_response()
		self.assertEqual(self.site.rows("Studio Piece"), [])

	def test_shadow(self):
		self.assertShadow(self.keep)
		self.assertEqual(self.site.rows("Studio Piece"), [])

	def test_a_failure_after_the_piece_is_made_rolls_everything_back(self):
		def boom(doc):
			if doc.get("status") == "Kept":
				frappe.throw("The idea could not be saved.")

		self.site.validators["Studio Idea"] = boom
		self.assertIsNone(self.keep())
		self.assertFails("VALIDATION", 422)
		self.assertTrue(frappe.db.rollback.called)


class TestDrop(IdeaBase):
	def drop(self, idea_id="IDEA-00013", **kw):
		kw.setdefault("reason", "Does not fit the brand")
		kw.setdefault("request_id", self.rid())
		return api.drop(idea_id=idea_id, **kw)

	def test_drop(self):
		out = self.drop()
		assert_matches_shape(out, "ideas.drop")
		self.assertEqual((out["status"], out["drop_reason"], out["actions"]), ("Dropped", "Does not fit the brand", []))
		self.assertEqual(self.site.row("Studio Idea", "IDEA-00013")["status"], "Dropped")

	def test_retry_same_request_id(self):
		rid = self.rid()
		first = api.drop(idea_id="IDEA-00013", reason="x", request_id=rid)
		self.assertEqual(api.drop(idea_id="IDEA-00013", reason="x", request_id=rid), first)

	def test_reason_is_required(self):
		for reason in (None, "", "   "):
			self.reset_response()
			self.assertIsNone(self.drop(reason=reason))
			self.assertFails("VALIDATION", 422, "reason")
		self.assertEqual(self.site.row("Studio Idea", "IDEA-00013")["status"], "Open")

	def test_decided_ideas_are_already_done(self):
		for idea_id, status in (("IDEA-00014", "Kept"), ("IDEA-00015", "Dropped")):
			self.reset_response()
			self.assertIsNone(self.drop(idea_id))
			self.assertFails("ALREADY_DONE", 409)
			self.assertEqual(self.site.error["error"]["current"]["status"], status)

	def test_not_found_roles_shadow(self):
		self.assertIsNone(self.drop("IDEA-99999"))
		self.assertFails("NOT_FOUND", 404)
		for user in (LEAD_USER, CREATOR_USER, STORY_USER, *NOT_ALLOWED):
			self.as_(user)
			self.assertRefused(self.drop)
			self.reset_response()
		self.assertShadow(self.drop)


if __name__ == "__main__":
	unittest.main()
