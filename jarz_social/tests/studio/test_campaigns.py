"""Studio Campaigns (contract 1.22, CAMPAIGNS_SPEC): create and the similar rule, the One-offs default, the title, rounds,
the In review gate without a date, close and reopen, derived status and ``no_date``, the filters, the Today quiet line
and the role checks. Everything against the in-memory site; the real controllers are run on a bare document where a test
needs one (the stub runs none)."""

from __future__ import annotations

import json
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

import frappe

from jarz_social.api.studio import campaigns, ideas, inbox, pieces, review, service, versions
from jarz_social.jarz_studio.doctype.studio_campaign.studio_campaign import StudioCampaign
from jarz_social.jarz_studio.doctype.studio_piece.studio_piece import StudioPiece
from jarz_social.jarz_studio.doctype.studio_version.studio_version import StudioVersion
from jarz_social.services.studio import campaigns as rules
from jarz_social.services.studio import gate
from jarz_social.services.studio.errors import StudioValidationError
from jarz_social.tests.studio import _facts as F
from jarz_social.tests.studio._content_world import ROLES, USERS
from jarz_social.tests.studio.contract import FIXTURES, assert_error_envelope, assert_matches_shape
from jarz_social.tests.studio.test_api_review import P188, V188, ReviewCase

NOW = datetime(2026, 11, 25, 15, 0)
MONTH = date(2026, 11, 1)
TITLE_ONE_OFFS = "One-offs · One-offs · Nov 2026"


def fixture(name):
	return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


class CampaignCase(ReviewCase):
	"""The review world (PC-00188 In review, PC-00163 In review) plus a clock fixed at 25 Nov 2026."""

	def setUp(self):
		super().setUp()
		p = mock.patch.object(rules, "now", return_value=NOW)
		p.start()
		self.addCleanup(p.stop)
		s = self.site
		s.add("Studio Flavour", name="carrot-cheesecake", flavour_id="carrot-cheesecake", flavour_name="Carrot Cheesecake", status="paused", sort_order=3)
		s.add("Studio Flavour", name="old-flavour", flavour_id="old-flavour", flavour_name="Old Flavour", status="live", archived=1)
		s.add("Studio Moment", name="MOM-LAUNCH", kind="launch", title="Carrot launch", effective_date=None, date=None)
		s.add("Studio Moment", name="MOM-DATED", kind="launch", title="Mango launch", effective_date=date(2026, 12, 27), date=date(2026, 12, 27))
		s.add("Studio Moment", name="MOM-STEP", kind="hero_window", title="Window", parent_moment="MOM-DATED", effective_date=date(2026, 12, 28))
		s.children = {**s.children, "Studio Campaign": {"shoots": "Studio Campaign Shoot"}}
		self.rn = 0

	def rid2(self):
		self.rn += 1
		return f"cmp-{self.rn}"

	def create(self, who="ali", **kw):
		self.login(who)
		args = {"topic": "Carrot Cheesecake", "kind": "Launch", "request_id": self.rid2()}
		args.update(kw)
		return self.call(campaigns.create, **args)

	def camp(self, name="CMP-1", **kw):
		row = {
			"name": name, "title": f"Carrot Cheesecake · Launch · Nov 2026", "topic": "Carrot Cheesecake", "kind": "Launch", "month": MONTH,
			"closed": 0, "current_round": 1, "last_activity": datetime(2026, 11, 20, 9), "modified": datetime(2026, 11, 20, 9),
			"creation": datetime(2026, 11, 1),
		}
		row.update(kw)
		self.site.add("Studio Campaign", **row)
		return name

	def put(self, piece, campaign, **kw):
		self.site.row("Studio Piece", piece).update(campaign=campaign, **kw)

	def row(self, name="CMP-1"):
		return self.site.row("Studio Campaign", name)

	def piece_row(self, **kw):
		n = len(self.site.rows("Studio Piece")) + 1
		row = {"name": f"PC-9{n:04d}", "title": f"Piece {n}", "format": "reel", "stage": "Idea", "archived": 0, "campaign": "CMP-1", "modified": NOW, "creation": NOW}
		row.update(kw)
		self.site.add("Studio Piece", **row)
		return row["name"]


# ---- pure rules ----------------------------------------------------------------------------


class TestPureRules(unittest.TestCase):
	def test_the_title_pattern(self):
		self.assertEqual(rules.build_title("Carrot Cheesecake", "Launch", date(2026, 12, 21)), "Carrot Cheesecake · Launch · Dec 2026")
		self.assertEqual(rules.build_title("One-offs", "One-offs", datetime(2027, 1, 31, 23)), "One-offs · One-offs · Jan 2027")

	def test_the_first_of_the_month(self):
		self.assertEqual(rules.first_of_month(date(2026, 12, 21)), date(2026, 12, 1))

	def piece(self, **kw):
		return {"stage": "Idea", "waiting": False, "posted": False, "in_ads": False, "parked": None, "rejected": False, "archived": False, **kw}

	def test_status_is_derived_in_the_spec_order(self):
		status = rules.derive_status
		self.assertEqual(status(True, [self.piece(waiting=True)]), "Done")
		self.assertEqual(status(False, [self.piece(stage="Approved"), self.piece(stage="In review", waiting=True)]), "In review")
		self.assertEqual(status(False, [self.piece(stage="Approved"), self.piece(stage="To edit")]), "Making")
		self.assertEqual(status(False, [self.piece(stage="Approved"), self.piece(stage="Posted", posted=True)]), "Live")
		self.assertEqual(status(False, [self.piece(stage="Approved", in_ads=True)]), "Live")
		self.assertEqual(status(False, [self.piece(stage="Approved"), self.piece(stage="Approved")]), "Ready")
		self.assertEqual(status(False, []), "Making")

	def test_a_parked_or_rejected_piece_does_not_hold_the_status(self):
		status = rules.derive_status
		parked = self.piece(stage="Idea", parked="Campaign closed: not used")
		self.assertEqual(status(False, [self.piece(stage="Approved"), parked]), "Ready")
		self.assertEqual(status(False, [self.piece(stage="Approved"), self.piece(stage="Idea", rejected=True)]), "Ready")

	def test_no_date(self):
		no_date = rules.derive_no_date
		self.assertTrue(no_date(False, "Launch", "MOM-1", None))  # a launch with no date
		self.assertFalse(no_date(False, "Launch", "MOM-1", date(2026, 12, 27)))
		self.assertTrue(no_date(False, "Launch", None, None))  # Launch and Tease need a launch
		self.assertTrue(no_date(False, "Tease", None, None))
		self.assertFalse(no_date(False, "Shoot batch", None, None))
		self.assertFalse(no_date(False, "One-offs", None, None))
		self.assertTrue(no_date(False, "Shoot batch", "MOM-1", None))  # a launch is set, so its date matters
		self.assertFalse(no_date(True, "Launch", None, None))  # a closed campaign is not on hold


# ---- topics, create, the similar rule -------------------------------------------------------


class TestTopicsAndCreate(CampaignCase):
	def test_topics_are_the_controlled_list(self):
		self.login("ali")
		out = self.call(campaigns.topics)
		assert_matches_shape(out, "campaigns.topics")
		topics = out["topics"]
		self.assertIn("Carrot Cheesecake", topics)  # a paused flavour
		self.assertIn("Mango Cheesecake", topics)
		self.assertIn("How we got here", topics)  # the series
		self.assertEqual(topics[-3:], ["Aesthetics", "Brand", "One-offs"])
		self.assertNotIn("Old Flavour", topics)  # archived
		self.assertEqual(out["kinds"], ["Launch", "Tease", "Shoot batch", "Series season", "Seasonal", "One-offs"])

	def test_create_builds_the_title_and_the_derived_fields(self):
		out = self.create(note="Launch reels", drive_folder="Raw/carrot", owner="ali", launch="MOM-LAUNCH")
		assert_matches_shape(out, "campaigns.create")
		self.assertEqual(out["title"], "Carrot Cheesecake · Launch · Nov 2026")
		self.assertEqual((out["topic"], out["kind"], out["month"]), ("Carrot Cheesecake", "Launch", "2026-11-01"))
		self.assertEqual(out["flavour"], {"id": "carrot-cheesecake", "name": "Carrot Cheesecake"})  # a flavour topic names its flavour
		self.assertEqual(out["owner"], {"key": "ali", "full_name": "Ali"})
		self.assertEqual((out["status"], out["closed"], out["current_round"], out["rounds"]), ("Making", False, 1, [1]))
		self.assertEqual((out["launch"]["id"], out["launch_date"], out["no_date"]), ("MOM-LAUNCH", None, True))  # the launch has no date
		self.assertEqual((out["note"], out["drive_folder"], out["pieces"], out["shoots"]), ("Launch reels", "Raw/carrot", [], []))
		self.assertEqual(out["totals"], {"pieces": 0, "approved": 0, "waiting": 0, "posted": 0, "in_ads": 0, "not_used": 0, "idea_groups": 0})
		self.assertEqual(out["last_activity"], "2026-11-25T15:00:00+02:00")

	def test_the_title_is_never_typed_and_the_month_defaults_and_can_be_set(self):
		out = self.create(topic="carrot cheesecake", kind="launch")  # any capitalisation is the list's spelling
		self.assertEqual(out["title"], "Carrot Cheesecake · Launch · Nov 2026")
		other = self.create(kind="Tease", month="2026-12-17")
		self.assertEqual((other["month"], other["title"]), ("2026-12-01", "Carrot Cheesecake · Tease · Dec 2026"))
		self.assertEqual(self.row(out["id"])["title"], "Carrot Cheesecake · Launch · Nov 2026")

	def test_a_dated_launch_clears_no_date(self):
		out = self.create(topic="Mango Cheesecake", launch="MOM-DATED")
		self.assertEqual((out["launch_date"], out["no_date"]), ("2026-12-27", False))

	def test_validation(self):
		self.login("ali")
		for kw, field in (
			({"topic": "Nonsense"}, "topic"), ({"topic": ""}, "topic"), ({"kind": "Party"}, "kind"), ({"kind": ""}, "kind"),
			({"launch": "MOM-STEP"}, "launch"),  # a step of a launch, not the launch
			({"launch": "MOM-NOPE"}, "launch"), ({"owner": "nobody"}, "owner"), ({"flavour": "nope"}, "flavour"),
		):
			with self.subTest(kw):
				self.assertIsNone(self.create(**kw))
				assert_error_envelope(self.site.error, "VALIDATION")
				self.assertEqual(self.site.error["error"]["field"], field)
		self.assertEqual(self.site.rows("Studio Campaign"), [])

	def test_a_second_create_for_an_open_topic_and_kind_returns_similar_and_makes_nothing(self):
		first = self.create()
		out = self.create()
		assert_matches_shape(out, "CampaignSimilar")
		self.assertEqual([c["id"] for c in out["similar"]], [first["id"]])
		self.assertEqual(len(self.site.rows("Studio Campaign")), 1)

	def test_confirm_new_makes_it_anyway_and_another_kind_is_not_similar(self):
		first = self.create()
		again = self.create(confirm_new=True)
		assert_matches_shape(again, "campaigns.create")
		self.assertNotEqual(again["id"], first["id"])
		tease = self.create(kind="Tease")
		self.assertNotIn("similar", tease)
		self.assertEqual(len(self.site.rows("Studio Campaign")), 3)

	def test_a_closed_campaign_is_not_similar(self):
		first = self.create()
		self.row(first["id"])["closed"] = 1
		out = self.create()
		self.assertNotIn("similar", out)

	def test_roles(self):
		for who in ("abdelrahman", "ali"):
			self.assertIsNotNone(self.create(who, kind="Seasonal", confirm_new=True), who)
		self.login("ali")
		self.site.login("bot@jarz.test", ["Studio Service"])
		self.assertIsNotNone(self.call(campaigns.create, topic="Brand", kind="Shoot batch", request_id="bot-1"))
		for who in ("kareem", "reem"):
			self.login(who)
			self.refused("NOT_PERMITTED", campaigns.create, topic="Brand", kind="Seasonal", request_id=f"x-{who}")

	def test_shadow_mode_refuses_writes(self):
		self.login("ali", "Shadow")
		self.refused("SHADOW_MODE", campaigns.create, topic="Brand", kind="Seasonal", request_id="sh-1")

	def test_a_repeat_with_the_same_request_id_is_replayed(self):
		a = self.create(request_id="same")
		b = self.create(request_id="same")
		self.assertEqual(a["id"], b["id"])
		self.assertEqual(len(self.site.rows("Studio Campaign")), 1)


# ---- the One-offs default ------------------------------------------------------------------


class TestOneOffsDefault(CampaignCase):
	def make(self, **kw):
		self.login("ali")
		args = {"title": "A new idea", "format": "reel", "use": "Feed only", "request_id": self.rid2()}
		args.update(kw)
		return self.call(pieces.create, **args)

	def test_a_new_piece_with_no_campaign_goes_to_this_months_one_offs(self):
		out = self.make()
		assert_matches_shape(out, "pieces.create")
		made = self.site.rows("Studio Campaign")
		self.assertEqual([(c["topic"], c["kind"], c["title"], c["month"]) for c in made], [("One-offs", "One-offs", TITLE_ONE_OFFS, MONTH)])
		self.assertEqual((out["campaign"], out["campaign_title"]), (made[0]["name"], TITLE_ONE_OFFS))
		self.assertEqual(made[0]["last_activity"], NOW)

	def test_the_second_piece_finds_the_same_campaign(self):
		a, b = self.make(), self.make()
		self.assertEqual(a["campaign"], b["campaign"])
		self.assertEqual(len(self.site.rows("Studio Campaign")), 1)

	def test_a_closed_one_offs_is_not_used_and_a_new_month_makes_its_own(self):
		a = self.make()
		self.row(a["campaign"])["closed"] = 1
		b = self.make()
		self.assertNotEqual(a["campaign"], b["campaign"])
		with mock.patch.object(rules, "now", return_value=datetime(2026, 12, 2, 9)):
			c = self.make()
		self.assertEqual(self.row(c["campaign"])["title"], "One-offs · One-offs · Dec 2026")

	def test_a_given_campaign_is_used_and_must_exist_and_be_open(self):
		cid = self.camp()
		out = self.make(campaign=cid, idea_group="Pour reveal", hook_no="h2")
		self.assertEqual((out["campaign"], out["idea_group"], out["hook_no"]), (cid, "Pour reveal", "h2"))
		self.assertEqual(self.row(cid)["last_activity"], NOW)
		self.assertEqual([c["name"] for c in self.site.rows("Studio Campaign")], [cid])  # no One-offs made
		self.assertIsNone(self.make(campaign="CMP-NOPE"))
		assert_error_envelope(self.site.error, "VALIDATION")
		self.assertEqual(self.site.error["error"]["field"], "campaign")
		self.row(cid)["closed"] = 1
		self.assertIsNone(self.make(campaign=cid))
		assert_error_envelope(self.site.error, "VALIDATION")

	def test_existing_pieces_are_not_touched(self):
		self.make()
		self.assertIsNone(self.site.row("Studio Piece", "PC-00163").get("campaign"))
		self.assertIsNone(self.call(pieces.get, piece_id="PC-00163")["campaign"])

	def test_the_bot_piece_upsert_and_ideas_keep_use_the_same_default(self):
		self.site.login("bot@jarz.test", ["Studio Service"])
		out = self.call(service.piece_upsert, source_key="k-1", fields={"title": "From the bot", "format": "reel", "use": "Feed only"}, request_id="bu-1")
		self.assertEqual(out["campaign_title"], TITLE_ONE_OFFS)
		cid = self.camp()
		out = self.call(service.piece_upsert, source_key="k-2", fields={"title": "Into one", "format": "reel", "use": "Feed only", "campaign": cid}, request_id="bu-2")
		self.assertEqual(out["campaign"], cid)
		moved = self.call(service.piece_upsert, piece_id=out["id"], fields={"idea_group": "Pour reveal", "hook_no": "h1"}, request_id="bu-3")
		self.assertEqual((moved["idea_group"], moved["hook_no"]), ("Pour reveal", "h1"))

	def test_ideas_keep(self):
		self.login("abdelrahman")
		self.site.add("Studio Idea", name="IDEA-1", title="Idea one", format="reel", status="Open", angle="a", hook="h")
		out = self.call(ideas.keep, idea_id="IDEA-1", use="Feed only", request_id="k-1")
		self.assertIsNotNone(out, self.site.error)
		self.assertEqual(self.site.row("Studio Piece", out["piece"]["id"])["campaign"], self.site.rows("Studio Campaign")[0]["name"])
		self.assertEqual(self.site.rows("Studio Campaign")[0]["title"], TITLE_ONE_OFFS)
		cid = self.camp()
		self.site.add("Studio Idea", name="IDEA-2", title="Idea two", format="reel", status="Open")
		out = self.call(ideas.keep, idea_id="IDEA-2", use="Feed only", campaign=cid, request_id="k-2")
		self.assertEqual(self.site.row("Studio Piece", out["piece"]["id"])["campaign"], cid)

	def test_a_variation_stays_in_its_parents_open_campaign(self):
		cid = self.camp()
		self.put("PC-00163", cid)
		self.login("ali")
		out = self.call(pieces.variation_from, piece_id="PC-00163", brief="Another hook", request_id="va-1")
		self.assertEqual(out["campaign"], cid)
		self.row(cid)["closed"] = 1
		out = self.call(pieces.variation_from, piece_id="PC-00163", brief="Another hook", request_id="va-2")
		self.assertEqual(out["campaign_title"], TITLE_ONE_OFFS)


# ---- moving a piece, update ------------------------------------------------------------------


class TestMoveAndUpdate(CampaignCase):
	def test_a_piece_moves_and_both_campaigns_show_activity(self):
		a, b = self.camp("CMP-1"), self.camp("CMP-2", title="Brand · Shoot batch · Nov 2026", topic="Brand", kind="Shoot batch")
		self.put("PC-00163", a)
		self.login("ali")
		out = self.call(pieces.update, piece_id="PC-00163", fields={"campaign": b})
		self.assertEqual((out["campaign"], out["campaign_title"]), (b, "Brand · Shoot batch · Nov 2026"))
		self.assertEqual((self.row(a)["last_activity"], self.row(b)["last_activity"]), (NOW, NOW))

	def test_a_move_needs_an_open_campaign_and_never_a_blank(self):
		a = self.camp()
		self.login("ali")
		for value in ("CMP-NOPE", ""):
			self.refused("VALIDATION", pieces.update, piece_id="PC-00163", fields={"campaign": value})
		self.row(a)["closed"] = 1
		self.refused("VALIDATION", pieces.update, piece_id="PC-00163", fields={"campaign": a})

	def test_a_creator_cannot_move_a_piece_but_can_set_its_idea_group(self):
		a = self.camp()
		self.login("kareem")
		self.refused("NOT_PERMITTED", pieces.update, piece_id="PC-00163", fields={"campaign": a})
		out = self.call(pieces.update, piece_id="PC-00163", fields={"idea_group": "Pour reveal", "hook_no": "h3"})
		self.assertEqual((out["idea_group"], out["hook_no"]), ("Pour reveal", "h3"))

	def test_the_hook_type_label_is_not_the_hook_number(self):
		self.login("ali")
		out = self.call(pieces.update, piece_id="PC-00163", fields={"hook": "question", "hook_no": "h1"})
		self.assertEqual((out["hook"], out["hook_no"]), ("question", "h1")) if out else self.assertEqual(self.site.error["error"]["field"], "fields")

	def test_the_campaign_update_changes_the_allowed_fields(self):
		cid = self.camp()
		self.site.add("Studio Shoot", name="SHOOT-1", title="Carrot shoot", shoot_date=date(2026, 11, 19))
		self.login("ali")
		out = self.call(campaigns.update, campaign_id=cid, fields={"drive_folder": "Raw/new", "note": "Goal", "owner": "kareem", "launch": "MOM-DATED", "flavour": "carrot-cheesecake", "shoots": ["SHOOT-1"]})
		assert_matches_shape(out, "campaigns.update")
		self.assertEqual((out["drive_folder"], out["note"], out["owner"]["key"], out["launch"]["id"], out["launch_date"]), ("Raw/new", "Goal", "kareem", "MOM-DATED", "2026-12-27"))
		self.assertEqual(out["shoots"], [{"id": "SHOOT-1", "title": "Carrot shoot", "shoot_date": "2026-11-19"}])
		self.assertEqual(self.row(cid)["last_activity"], NOW)
		cleared = self.call(campaigns.update, campaign_id=cid, fields={"owner": None, "shoots": []})
		self.assertEqual((cleared["owner"], cleared["shoots"]), (None, []))

	def test_a_new_topic_renames_the_campaign_and_the_title_follows(self):
		cid = self.camp()
		self.site.login("bot@jarz.test", ["Studio Service"])
		out = self.call(campaigns.update, campaign_id=cid, fields={"topic": "aesthetics"})
		self.assertEqual(out["topic"], "Aesthetics")  # the list's spelling
		self.assertTrue(out["title"].startswith("Aesthetics · Launch · "), out["title"])

	def test_update_refuses_what_it_does_not_know_and_a_stale_copy(self):
		cid = self.camp()
		self.login("ali")
		for fields in ({}, {"topic": "Nonsense"}, {"topic": ""}, {"title": "x"}, {"shoots": "SHOOT-1"}, {"shoots": ["SHOOT-NOPE"]}, {"launch": "MOM-STEP"}):
			with self.subTest(fields):
				self.refused("VALIDATION", campaigns.update, campaign_id=cid, fields=fields)
		self.refused("NOT_FOUND", campaigns.update, campaign_id="CMP-NOPE", fields={"note": "x"})
		self.refused("STALE", campaigns.update, campaign_id=cid, fields={"note": "x"}, base_modified="2026-11-19T09:00:00+02:00")

	def test_update_roles(self):
		cid = self.camp()
		self.site.login("bot@jarz.test", ["Studio Service"])
		self.assertIsNotNone(self.call(campaigns.update, campaign_id=cid, fields={"note": "by the bot"}))
		self.login("kareem")
		self.refused("NOT_PERMITTED", campaigns.update, campaign_id=cid, fields={"note": "x"})
		self.login("ali", "Shadow")
		self.refused("SHADOW_MODE", campaigns.update, campaign_id=cid, fields={"note": "x"})


# ---- rounds -----------------------------------------------------------------------------------


class TestRounds(CampaignCase):
	def setUp(self):
		super().setUp()
		self.cid = self.camp()
		for piece, version in ((P188, V188), ("PC-00163", "PC-00163-v2")):
			self.put(piece, self.cid)
			self.site.row("Studio Version", version)["round"] = 1
		self.login("abdelrahman")

	def fix(self, version=V188):
		return self.call(versions.fix, version_id=version, reason="Recut the opening", request_id=self.rid())

	def test_a_send_back_in_the_current_round_starts_the_next_round_once(self):
		self.assertIsNotNone(self.fix(), self.site.error)
		self.assertEqual((self.row()["current_round"], self.row()["round_bumped_at"]), (2, NOW))
		# the other piece's version is still round 1: sending it back does not start round 3
		self.assertIsNotNone(self.fix("PC-00163-v2"), self.site.error)
		self.assertEqual(self.row()["current_round"], 2)

	def test_the_same_version_sent_back_twice_does_not_bump_twice(self):
		self.fix()
		self.site.row("Studio Version", V188)["review_outcome"] = None
		self.site.row("Studio Piece", P188)["stage"] = "In review"
		self.fix()
		self.assertEqual(self.row()["current_round"], 2)

	def test_a_version_made_after_the_bump_carries_the_new_round(self):
		self.fix()
		self.login("ali")
		out = self.call(versions.add, piece_id=P188, kind="video", media_ids='["MED-000000184"]', request_id="add-1")
		self.assertIsNotNone(out, self.site.error)
		self.assertEqual(out["round"], 2)
		self.assertEqual(self.site.row("Studio Version", out["id"])["round"], 2)
		self.assertEqual(self.call(pieces.get, piece_id=P188)["current_version"]["round"], 2)

	def test_a_piece_without_a_campaign_makes_a_version_with_no_round(self):
		self.site.row("Studio Piece", P188)["campaign"] = None
		self.fix()
		self.login("ali")
		out = self.call(versions.add, piece_id=P188, kind="video", media_ids='["MED-000000184"]', request_id="add-2")
		self.assertIsNone(out["round"])
		self.assertEqual(self.row()["current_round"], 1)

	def test_a_version_with_no_round_never_bumps(self):
		self.site.row("Studio Version", V188)["round"] = None
		self.fix()
		self.assertEqual(self.row()["current_round"], 1)

	def test_on_sent_back_directly(self):
		self.assertEqual(rules.on_sent_back(V188), 2)
		self.assertIsNone(rules.on_sent_back(V188))  # the round has moved on
		self.assertEqual(self.row()["current_round"], 2)

	def test_a_review_decision_is_activity(self):
		self.row()["last_activity"] = datetime(2026, 10, 1)
		self.call(versions.approve, version_id=V188, request_id=self.rid())
		self.assertEqual(self.row()["last_activity"], NOW)

	def test_the_version_controller_stamps_the_round_and_the_piece_controller_touches(self):
		doc = mock.MagicMock()
		doc.piece, doc.round = P188, None
		doc.get = lambda k, d=None: getattr(doc, k, d)
		with mock.patch.object(frappe, "flags", mock.MagicMock(in_import_studio=False), create=True):
			StudioVersion.before_insert(doc)
		self.assertEqual(doc.round, 1)
		doc.round = 3  # one already set is kept
		with mock.patch.object(frappe, "flags", mock.MagicMock(in_import_studio=False), create=True):
			StudioVersion.before_insert(doc)
		self.assertEqual(doc.round, 3)
		piece = mock.MagicMock()
		piece.get = lambda k, d=None: {"campaign": "CMP-2"}.get(k, d)
		piece.get_doc_before_save = lambda: mock.MagicMock(get=lambda k, d=None: {"campaign": "CMP-1"}.get(k, d))
		self.camp("CMP-2")
		self.row()["last_activity"] = self.row("CMP-2")["last_activity"] = datetime(2026, 10, 1)
		StudioPiece.on_update(piece)
		self.assertEqual((self.row()["last_activity"], self.row("CMP-2")["last_activity"]), (NOW, NOW))

	def test_the_campaign_controller_builds_the_title(self):
		doc = mock.MagicMock()
		doc.kind, doc.topic, doc.month, doc.launch, doc.current_round = "launch", "Carrot Cheesecake", date(2026, 12, 17), None, None
		doc.title = "typed by someone"
		StudioCampaign.validate(doc)
		self.assertEqual((doc.title, doc.kind, doc.month, doc.current_round), ("Carrot Cheesecake · Launch · Dec 2026", "Launch", date(2026, 12, 1), 1))


# ---- the gate ---------------------------------------------------------------------------------


class TestGate(unittest.TestCase):
	def codes(self, piece, **over):
		facts = F.facts(**over)
		facts["piece"] = piece
		return [p["code"] for p in gate.gate_problems(piece, "In review", facts)]

	def test_a_campaign_piece_needs_no_dated_post_for_review(self):
		self.assertNotIn("no_slot", self.codes(F.piece(campaign="CMP-00001"), posts=[]))
		self.assertEqual(self.codes(F.piece(campaign="CMP-00001")), self.codes(F.piece()))  # a dated post changes nothing else
		self.assertNotIn("no_slot", self.codes(F.piece(campaign="CMP-00001"), posts=[F.post(slot_time=None)]))

	def test_a_piece_with_no_campaign_keeps_the_rule(self):
		self.assertIn("no_slot", self.codes(F.piece(), posts=[]))
		self.assertIn("no_slot", self.codes(F.piece(campaign=None), posts=[]))
		self.assertIn("no_slot", self.codes(F.piece(campaign=""), posts=[F.post(slot_time=None)]))

	def test_every_other_check_still_applies_to_a_campaign_piece(self):
		piece = F.piece(campaign="CMP-00001")
		self.assertIn("no_version", self.codes(piece, version=None))
		self.assertNotIn("sell_needed", self.codes(piece, verdict=None))  # review is open: no verdict needed to enter
		self.assertNotIn("gate_type", self.codes(piece, attestations=F.attestations(type=None)))  # the machine gate is for Approve


# ---- close and reopen -------------------------------------------------------------------------


class TestClose(CampaignCase):
	def setUp(self):
		super().setUp()
		self.cid = self.camp()

	def pieces(self):
		return {
			"idea": self.piece_row(stage="Idea"),
			"script": self.piece_row(stage="Script"),
			"approved": self.piece_row(stage="Approved", use="Feed only"),
			"scheduled": self.piece_row(stage="Scheduled", use="Feed only"),
			"posted": self.piece_row(stage="Posted", use="Feed only"),
			"on_post": self.piece_row(stage="Approved", use="Feed only"),
			"ads": self.piece_row(stage="Approved", use="Feed + paid"),
			"rejected": self.piece_row(stage="Rejected", rejected_reason="No", use="Feed only"),
			"parked": self.piece_row(stage="Idea", parked="Waits", parked_by="ali", parked_at=NOW),
		}

	def test_close_marks_it_done_and_stamps_who_and_when(self):
		self.login("ali")
		out = self.call(campaigns.close, campaign_id=self.cid, request_id="c-1")
		assert_matches_shape(out, "campaigns.close")
		self.assertEqual((out["closed"], out["status"], out["no_date"]), (True, "Done", False))
		row = self.row()
		self.assertEqual((row["closed"], row["closed_on"], row["closed_by"], row["last_activity"]), (1, NOW, "ali", NOW))

	def test_close_without_the_flag_leaves_every_piece_alone(self):
		ids = self.pieces()
		self.login("abdelrahman")
		self.call(campaigns.close, campaign_id=self.cid, request_id="c-2")
		self.assertEqual([self.site.row("Studio Piece", p).get("parked") for p in ids.values()], [None] * 8 + ["Waits"])

	def test_mark_rest_not_used_parks_what_is_not_posted_in_ads_or_rejected(self):
		ids = self.pieces()
		self.site.add("Social Post", name="SP-ON", studio_piece=ids["on_post"], status="Published", slot_time=NOW, published_at=NOW)
		self.site.add("Social Post", name="SP-ADS", studio_piece=ids["scheduled"], status="Scheduled", slot_time=NOW)
		self.login("ali")
		out = self.call(campaigns.close, campaign_id=self.cid, mark_rest_not_used=True, request_id="c-3")
		self.assertIsNotNone(out, self.site.error)
		parked = {k: self.site.row("Studio Piece", v).get("parked") for k, v in ids.items()}
		reason = "Campaign closed: not used"
		self.assertEqual(parked["idea"], reason)
		self.assertEqual(parked["script"], reason)
		self.assertEqual(parked["approved"], reason)
		self.assertIsNone(parked["posted"])  # stage Posted
		self.assertIsNone(parked["on_post"])  # a published post
		self.assertIsNone(parked["scheduled"])  # going out
		self.assertIsNone(parked["rejected"])
		self.assertEqual(parked["parked"], "Waits")  # an earlier reason is kept
		by = self.site.row("Studio Piece", ids["idea"])
		self.assertEqual(by["parked_by"], "ali")
		self.assertEqual(parked["ads"], reason)  # no ad spend in this world
		self.assertEqual(out["totals"]["not_used"], 4)
		marked = {p["id"] for p in out["pieces"] if p["parked"] == reason}
		self.assertEqual(marked, {ids["idea"], ids["script"], ids["approved"], ids["ads"]})

	def test_a_piece_in_ads_is_not_marked(self):
		ids = self.pieces()
		with mock.patch("jarz_social.services.studio.paid_view.ad_activity", return_value=({ids["ads"]: {"week": {"spend": 100.0}, "period": {"spend": 100.0}}}, None, None)):
			self.login("ali")
			self.call(campaigns.close, campaign_id=self.cid, mark_rest_not_used=True, request_id="c-4")
		self.assertIsNone(self.site.row("Studio Piece", ids["ads"]).get("parked"))
		self.assertEqual(self.site.row("Studio Piece", ids["idea"]).get("parked"), "Campaign closed: not used")

	def test_a_second_close_is_already_done_and_reopen_clears_it(self):
		self.login("ali")
		self.call(campaigns.close, campaign_id=self.cid, request_id="c-5")
		self.refused("ALREADY_DONE", campaigns.close, campaign_id=self.cid, request_id="c-6")
		self.login("abdelrahman")
		out = self.call(campaigns.reopen, campaign_id=self.cid, request_id="r-1")
		assert_matches_shape(out, "campaigns.reopen")
		self.assertEqual((out["closed"], self.row()["closed_on"], self.row()["closed_by"]), (False, None, None))
		self.refused("ALREADY_DONE", campaigns.reopen, campaign_id=self.cid, request_id="r-2")

	def test_roles_on_close_and_reopen(self):
		self.login("ali")
		self.call(campaigns.close, campaign_id=self.cid, request_id="c-7")
		self.refused("NOT_PERMITTED", campaigns.reopen, campaign_id=self.cid, request_id="r-3")  # the lead cannot reopen
		for who in ("kareem", "reem"):
			self.login(who)
			self.refused("NOT_PERMITTED", campaigns.close, campaign_id=self.cid, request_id=f"c-{who}")
		self.site.login("bot@jarz.test", ["Studio Service"])
		self.refused("NOT_PERMITTED", campaigns.close, campaign_id=self.cid, request_id="c-bot")
		self.refused("NOT_PERMITTED", campaigns.reopen, campaign_id=self.cid, request_id="r-bot")
		self.login("ali", "Shadow")
		self.refused("SHADOW_MODE", campaigns.close, campaign_id=self.cid, request_id="c-sh")

	def test_unknown_campaign(self):
		self.login("ali")
		self.refused("NOT_FOUND", campaigns.close, campaign_id="CMP-NOPE", request_id="c-8")
		self.refused("NOT_FOUND", campaigns.get, campaign_id="CMP-NOPE")
		self.refused("VALIDATION", campaigns.get, campaign_id="")


# ---- list, get, derived status and totals ---------------------------------------------------


class TestReads(CampaignCase):
	def setUp(self):
		super().setUp()
		self.cid = self.camp()

	def test_get_lists_the_pieces_grouped_by_idea_with_the_derived_fields(self):
		self.put(P188, self.cid, idea_group="Pour reveal", hook_no="h1")
		self.put("PC-00163", self.cid, idea_group="Pour reveal", hook_no="h2")
		loose = self.piece_row(stage="Idea")
		self.site.row("Studio Version", V188)["round"] = 1
		self.site.row("Studio Version", "PC-00163-v2")["round"] = 1
		self.login("ali")
		out = self.call(campaigns.get, campaign_id=self.cid)
		assert_matches_shape(out, "campaigns.get")
		self.assertEqual([p["id"] for p in out["pieces"]], [P188, "PC-00163", loose])  # an idea group, then the loose ones
		first = out["pieces"][0]
		self.assertEqual((first["idea_group"], first["hook"], first["stage"], first["waiting"], first["posted"], first["in_ads"]), ("Pour reveal", "h1", "In review", True, False, False))
		self.assertEqual(first["current_version"]["id"], V188)
		self.assertEqual((first["current_version"]["number"], first["current_version"]["round"], first["current_version"]["outcome"]), (1, 1, None))
		self.assertEqual(first["sell"], {"score": 4.1, "verdict": "RUN"})
		self.assertEqual(out["status"], "In review")
		self.assertEqual(out["totals"], {"pieces": 3, "approved": 0, "waiting": 2, "posted": 0, "in_ads": 0, "not_used": 0, "idea_groups": 1})
		self.assertEqual(out["rounds"], [1])
		self.assertIsNotNone(out["cover_thumb"])
		self.assertIsNone(out["pieces"][2]["current_version"])

	def test_status_follows_the_pieces(self):
		a = self.piece_row(stage="Approved")
		self.login("ali")
		self.assertEqual(self.call(campaigns.get, campaign_id=self.cid)["status"], "Ready")
		b = self.piece_row(stage="To edit")
		self.assertEqual(self.call(campaigns.get, campaign_id=self.cid)["status"], "Making")
		self.site.row("Studio Piece", b)["parked"] = "Campaign closed: not used"
		out = self.call(campaigns.get, campaign_id=self.cid)
		self.assertEqual((out["status"], out["totals"]["not_used"], out["totals"]["pieces"], out["totals"]["approved"]), ("Ready", 1, 1, 1))
		self.site.add("Social Post", name="SP-LIVE", studio_piece=a, status="Published", slot_time=NOW, published_at=NOW)
		out = self.call(campaigns.get, campaign_id=self.cid)
		self.assertEqual((out["status"], out["totals"]["posted"]), ("Live", 1))

	def test_a_waiting_piece_is_in_review_even_when_others_are_still_being_made(self):
		self.piece_row(stage="Idea")
		self.put(P188, self.cid)
		self.login("ali")
		self.assertEqual(self.call(campaigns.get, campaign_id=self.cid)["status"], "In review")

	def test_a_sent_back_version_is_making_not_waiting(self):
		self.put(P188, self.cid)
		self.site.row("Studio Piece", P188)["stage"] = "To edit"
		self.site.row("Studio Version", V188)["review_outcome"] = "Fix"
		self.login("ali")
		out = self.call(campaigns.get, campaign_id=self.cid)
		self.assertEqual((out["status"], out["totals"]["waiting"], out["pieces"][0]["current_version"]["outcome"], out["pieces"][0]["waiting"]), ("Making", 0, "Fix", False))

	def test_no_date_for_a_launch_campaign_with_no_launch_or_no_date(self):
		self.login("ali")
		self.assertTrue(self.call(campaigns.get, campaign_id=self.cid)["no_date"])  # Launch, no launch moment
		self.row()["launch"] = "MOM-LAUNCH"
		self.assertTrue(self.call(campaigns.get, campaign_id=self.cid)["no_date"])  # the launch has no date
		self.row()["launch"] = "MOM-DATED"
		out = self.call(campaigns.get, campaign_id=self.cid)
		self.assertEqual((out["no_date"], out["launch_date"], out["launch"]["effective_date"]), (False, "2026-12-27", "2026-12-27"))
		self.row()["kind"] = "Shoot batch"
		self.row()["launch"] = None
		self.assertFalse(self.call(campaigns.get, campaign_id=self.cid)["no_date"])

	def test_list_filters_sorts_and_pages(self):
		self.camp("CMP-2", title="Brand · Shoot batch · Nov 2026", topic="Brand", kind="Shoot batch", last_activity=datetime(2026, 11, 24), modified=datetime(2026, 11, 24))
		self.camp("CMP-3", title="Tiramisu · Tease · Oct 2026", topic="Tiramisu", kind="Tease", closed=1, last_activity=datetime(2026, 10, 1), modified=datetime(2026, 10, 1))
		self.login("ali")
		out = self.call(campaigns.list)
		assert_matches_shape(out, "campaigns.list")
		self.assertEqual([c["id"] for c in out["items"]], ["CMP-2", self.cid])  # active, newest activity first
		self.assertEqual([c["id"] for c in self.call(campaigns.list, state="done")["items"]], ["CMP-3"])
		self.assertEqual([c["id"] for c in self.call(campaigns.list, state="all")["items"]], ["CMP-2", self.cid, "CMP-3"])
		self.assertEqual([c["id"] for c in self.call(campaigns.list, kind="Shoot batch")["items"]], ["CMP-2"])
		self.assertEqual([c["id"] for c in self.call(campaigns.list, q="carrot")["items"]], [self.cid])
		first = self.call(campaigns.list, state="all", limit=2)
		self.assertEqual(len(first["items"]), 2)
		self.assertIsNotNone(first["next_cursor"])
		rest = self.call(campaigns.list, state="all", limit=2, cursor=first["next_cursor"])
		self.assertEqual([c["id"] for c in rest["items"]], ["CMP-3"])
		self.assertIsNone(rest["next_cursor"])
		self.refused("VALIDATION", campaigns.list, state="nope")
		self.refused("VALIDATION", campaigns.list, kind="Party")

	def test_every_role_that_reads_can_and_a_moderator_cannot(self):
		for who in ("abdelrahman", "ali", "kareem", "reem"):
			self.login(who)
			self.assertIsNotNone(self.call(campaigns.list), who)
		self.site.login("bot@jarz.test", ["Studio Service"])
		self.assertIsNotNone(self.call(campaigns.get, campaign_id=self.cid))
		self.assertIsNotNone(self.call(campaigns.topics))
		self.site.login("mod@jarz.test", ["Studio Moderator"])
		self.refused("NOT_PERMITTED", campaigns.list)

	def test_the_fixtures_match_what_the_server_sends_in_shape(self):
		for name in ("campaigns.get", "campaigns.update", "campaigns.close", "campaigns.reopen", "campaigns.create"):
			assert_matches_shape(fixture(name), name)
		assert_matches_shape(fixture("campaigns.create.similar"), "CampaignSimilar")
		assert_matches_shape(fixture("campaigns.list"), "campaigns.list")
		assert_matches_shape(fixture("campaigns.topics"), "campaigns.topics")


# ---- filters ----------------------------------------------------------------------------------


class TestFilters(CampaignCase):
	def setUp(self):
		super().setUp()
		self.cid = self.camp()
		self.put(P188, self.cid)
		self.site.row("Studio Piece", P188)["next_post"] = "SP-2026-00224"

	def test_pieces_list(self):
		self.login("ali")
		out = self.call(pieces.list, campaign=self.cid)
		assert_matches_shape(out, "pieces.list")
		self.assertEqual([p["id"] for p in out["items"]], [P188])
		self.assertEqual((out["items"][0]["campaign"], out["items"][0]["campaign_title"]), (self.cid, "Carrot Cheesecake · Launch · Nov 2026"))
		self.assertEqual(self.call(pieces.list, campaign="CMP-OTHER")["items"], [])
		self.assertGreater(len(self.call(pieces.list)["items"]), 1)

	def test_pieces_library(self):
		self.site.row("Studio Piece", P188)["stage"] = "Approved"
		self.login("ali")
		everyone = {r["piece"]["id"] for r in self.call(pieces.library)["items"]}
		self.assertGreater(len(everyone), 1)
		out = self.call(pieces.library, campaign=self.cid)
		assert_matches_shape(out, "pieces.library")
		self.assertEqual([r["piece"]["id"] for r in out["items"]], [P188])

	def test_the_review_queue(self):
		self.login("abdelrahman")
		everything = self.call(review.queue, queue="approve")
		self.assertEqual(len(everything["items"]), 2)
		out = self.call(review.queue, queue="approve", campaign=self.cid)
		assert_matches_shape(out, "review.queue")
		self.assertEqual([i["version"]["id"] for i in out["items"]], [V188])
		self.assertEqual(self.call(review.queue, queue="approve", campaign="CMP-OTHER")["items"], [])
		item = self.call(review.item, version_id=V188, queue="approve", campaign=self.cid)
		self.assertEqual((item["position"], item["total"]), (1, 1))

	def test_inbox_to_approve(self):
		self.login("abdelrahman")
		self.assertEqual(len(self.call(inbox.to_approve)["items"]), 2)
		out = self.call(inbox.to_approve, campaign=self.cid)
		assert_matches_shape(out, "inbox.to_approve")
		self.assertEqual([c["version"]["id"] for c in out["items"]], [V188])

	def test_the_piece_and_version_wire_carry_the_new_fields(self):
		self.put(P188, self.cid, idea_group="Pour reveal", hook_no="h1")
		self.site.row("Studio Version", V188)["round"] = 2
		self.login("ali")
		out = self.call(pieces.get, piece_id=P188)
		assert_matches_shape(out, "pieces.get")
		self.assertEqual((out["campaign"], out["campaign_title"], out["idea_group"], out["hook_no"]), (self.cid, "Carrot Cheesecake · Launch · Nov 2026", "Pour reveal", "h1"))
		self.assertEqual((out["current_version"]["round"], out["versions"][0]["round"]), (2, 2))
		version = self.call(versions.get, version_id=V188)
		assert_matches_shape(version, "versions.get")
		self.assertEqual(version["round"], 2)
		old = self.call(pieces.get, piece_id="PC-00163")  # a piece made before campaigns
		self.assertEqual((old["campaign"], old["campaign_title"], old["idea_group"], old["hook_no"], old["current_version"]["round"]), (None, None, None, None, None))


# ---- Today -------------------------------------------------------------------------------------


class TestTodayQuietLine(unittest.TestCase):
	def test_the_line_is_in_today_for_the_founder_and_the_lead_only(self):
		from jarz_social.api.studio import today as api
		from jarz_social.tests.studio._seed_shoots import CREATOR, FOUNDER, LEAD, STORY
		from jarz_social.tests.studio._today_world import NOW as TODAY_NOW, TodayBase, dt

		class Case(TodayBase):
			def runTest(self):  # pragma: no cover - run below
				pass

		case = Case()
		case.setUp()
		self.addCleanup(case.doCleanups)
		s = case.site
		s.add("Studio Campaign", name="CMP-OLD", title="Carrot Cheesecake · Launch · Oct 2026", topic="Carrot Cheesecake", kind="Launch", closed=0, last_activity=dt(1, 9) .replace(month=10))
		s.add("Studio Campaign", name="CMP-EDGE", title="Brand · Shoot batch · Oct 2026", topic="Brand", kind="Shoot batch", closed=0, last_activity=TODAY_NOW.replace(month=10, day=25, hour=14, minute=0))  # 31 days
		s.add("Studio Campaign", name="CMP-29", title="Trust · Series season · Oct 2026", topic="Trust", kind="Series season", closed=0, last_activity=TODAY_NOW.replace(month=10, day=27, hour=14, minute=5))  # 29 days
		s.add("Studio Campaign", name="CMP-FRESH", title="Tiramisu · Tease · Nov 2026", topic="Tiramisu", kind="Tease", closed=0, last_activity=dt(20, 9))
		s.add("Studio Campaign", name="CMP-DONE", title="Mango · Launch · Sep 2026", topic="Mango Cheesecake", kind="Launch", closed=1, last_activity=dt(1, 9).replace(month=9))
		for role in (FOUNDER, LEAD):
			case.as_(role)
			out = api.get()
			assert_matches_shape(out, "today.get")
			lines = [l for b in out["blocks"] for l in b["lines"] if l["id"].startswith("campaign:")]
			by_id = {l["id"]: l for l in lines}
			self.assertEqual(sorted(by_id), ["campaign:CMP-EDGE", "campaign:CMP-OLD"], role)  # older than 30 days; not 29 days, not fresh, not closed
			old = by_id["campaign:CMP-OLD"]
			self.assertEqual(old["route"], "/library/campaign/CMP-OLD")
			self.assertEqual(old["ref"], {"doctype": "Studio Campaign", "name": "CMP-OLD"})
			self.assertRegex(old["title"], r"^Carrot Cheesecake · Launch · Oct 2026: quiet for \d+ days\. Close it\?$")
		for role in (CREATOR, STORY):
			case.as_(role)
			lines = [l for b in api.get()["blocks"] for l in b["lines"] if l["id"].startswith("campaign:")]
			self.assertEqual(lines, [], role)

	def test_the_arabic_line_reads_like_the_english_one(self):
		from jarz_social.services.studio import words

		self.assertIn("نقفلها", words.say("today.campaign_quiet", "ar", title="X", days=words.count_days(34)))


if __name__ == "__main__":
	unittest.main()
