"""Send to TikTok now (``api.tiktok.send_tiktok_now``): the founder sends only the TikTok part of a post whose Instagram part
is already out. The HTTP layer is mocked; Instagram, Facebook and the first comment are tripwires that fail the test if touched."""

from __future__ import annotations

import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest import mock

import frappe
import requests

from jarz_social.api import tiktok as api
from jarz_social.services import meta_client, publisher, tiktok, tiktok_photo
from jarz_social.services.studio import gate, post_rules, tiktok_now, words
from jarz_social.services.studio.publish import checks, config
from jarz_social.services.studio.wire import actions
from jarz_social.tests.studio._content_world import ROLES, USERS, World
from jarz_social.tests.studio._stub import FakeDoc
from jarz_social.tests.studio.contract import assert_error_envelope, assert_matches_shape
from jarz_social.tests.test_tiktok import ok
from jarz_social.tests.test_tiktok_connect import PROD, STAGING, settings_mock
from jarz_social.tests.test_tiktok_photo import PREFIX, jpg_bytes

REEL, STATIC = "SP-2026-00224", "SP-2026-00218"
VIDEO_URL = "https://cdn.example.test/review/MED-000000184/main.mp4"
PHOTO_URL = PREFIX + "abc/p1.jpg"
REQ = iter(f"send-{i:04d}" for i in range(1, 10000))


class Base(unittest.TestCase):
	def setUp(self):
		self.w = World(self)
		self.site = self.w.site
		self.login("abdelrahman")
		self.enabled, self.connected, self.kill, self.host = 1, True, True, PROD
		self.tiktok_calls: list[dict] = []
		self.pending_seen: list[int] = []
		self.answer = lambda path, body: ok({"share_id": "tt-1"})
		self.start(mock.patch.object(frappe, "get_single", side_effect=lambda *a: settings_mock(tiktok_enabled=self.enabled)))
		self.start(mock.patch.object(FakeDoc, "db_set", lambda doc, k, v: self.site.set_value("Social Post", doc.name, k, v), create=True))
		self.start(mock.patch.object(frappe, "flags", SimpleNamespace(), create=True))
		self.start(mock.patch.object(frappe.db, "commit", mock.MagicMock(), create=True))
		self.start(mock.patch.object(checks, "kill_switch_on", side_effect=lambda: self.kill))
		self.start(mock.patch.object(config, "conf_value", side_effect=lambda *a: self.host))
		self.start(mock.patch.object(config, "site_name", return_value=PROD))
		self.start(mock.patch.object(tiktok, "is_connected", side_effect=lambda s=None: self.connected))
		self.start(mock.patch.object(tiktok, "refresh_token_if_needed", return_value="AT"))
		self.start(mock.patch.object(tiktok, "_request", side_effect=self.fake_request))
		self.start(mock.patch.object(gate, "gate_check", return_value=[]))  # the machine gate needs readings the stub world has not got
		self.start(mock.patch.object(tiktok_photo, "verified_prefixes", return_value=[PREFIX]))
		self.start(mock.patch.object(tiktok_photo, "_download", return_value=jpg_bytes()))
		# Tripwires: nothing of Instagram, Facebook or the first comment may be called, and no HTTP leaves the process.
		self.tripwires = [
			mock.patch.object(publisher, name, side_effect=AssertionError(f"publisher.{name} was called"))
			for name in ("_publish_instagram", "_publish_facebook", "publish_post", "enqueue_publish", "run_due")
		] + [
			mock.patch.object(meta_client, name, side_effect=AssertionError(f"meta_client.{name} was called"))
			for name in ("graph_get", "graph_post", "graph_delete", "_request")
		] + [mock.patch.object(requests, "request", side_effect=AssertionError("a real HTTP call"))]
		for p in self.tripwires:
			self.start(p)
		self.approve_reel()
		self.publish(REEL, "video")

	def start(self, patcher):
		patcher.start()
		self.addCleanup(patcher.stop)

	def fake_request(self, method, path, token=None, body=None, params=None):
		self.tiktok_calls.append({"path": path, "body": body})
		self.pending_seen.append(self.pending(self.current))
		return self.answer(path, body)

	def pending(self, name):
		return tiktok_now.pending_sends(name)

	def login(self, who, mode="Live"):
		self.site.login(USERS[who], ROLES[who], mode)

	def row(self, name=REEL):
		return self.site.row("Social Post", name)

	def approve_reel(self):
		self.site.row("Studio Version", "PC-00188-v1").update(review_outcome="Approved", reviewed_by="abdelrahman", locked=1)
		self.site.row("Studio Piece", "PC-00188")["stage"] = "Approved"

	def approve_static(self):
		self.site.row("Studio Version", "PC-00163-v2").update(review_outcome="Approved", reviewed_by="abdelrahman", locked=1)
		self.site.row("Studio Piece", "PC-00163")["stage"] = "Approved"

	def publish(self, name, kind):
		"""The post as the old Studio left it: Instagram is out, the TikTok part is still planned, and the approval stands."""
		self.current = name
		if kind == "video":
			assets = [("VIDEO", VIDEO_URL, 24.0)]
		else:
			self.approve_static()
			assets = [("IMAGE", PHOTO_URL, None)]
		for r in [r for r in self.site.rows("Post Asset") if r.get("parent") == name]:
			self.site.tables["Post Asset"].remove(r)
		for i, (media_type, url, seconds) in enumerate(assets, 1):
			self.site.add("Post Asset", parent=name, parenttype="Social Post", media_type=media_type, url=url, duration_s=seconds, idx=i)
		self.row(name).update(
			status="Published", workflow_state="Published", post_to_instagram=1, post_to_tiktok=1, tiktok_status="", tiktok_error="",
			tiktok_publish_id=None, approved_by="abdelrahman", published_at=datetime(2026, 11, 26, 20, 0), ig_permalink="https://instagram.test/p/x",
			slot_time=datetime(2026, 11, 26, 20), caption="Pick one #JarzEgypt",
		)  # fmt: skip
		self.restamp(name)

	def restamp(self, name):
		"""Store the approval hash of what the post holds now (what Approve did)."""
		h = checks.recompute_hash(frappe.get_doc("Social Post", name))
		self.row(name).update(approval_hash=h, content_hash=h)

	def send(self, name=REEL, **kw):
		self.current = name
		self.site.response.clear()
		kw.setdefault("request_id", next(REQ))
		return api.send_tiktok_now(post_id=name, **kw)

	def refused(self, code, name=REEL, **kw):
		self.assertIsNone(self.send(name, **kw))
		assert_error_envelope(self.site.error, code)
		self.assertEqual(self.tiktok_calls, [])
		return self.site.error["error"]

	def logs(self, step):
		return [r for r in self.site.rows("Publish Log") if r.get("social_post") == self.current and r.get("step") == step]


class TestAllowed(Base):
	def test_a_published_video_post_with_a_pending_tiktok_part_is_sent(self):
		before = dict(self.row())
		out = self.send()
		assert_matches_shape(out, "calendar.post_get")
		self.assertEqual(out["id"], REEL)
		self.assertEqual([c["path"] for c in self.tiktok_calls], ["/business/video/publish/"])
		self.assertEqual(self.tiktok_calls[0]["body"]["video_url"], VIDEO_URL)
		row = self.row()
		self.assertEqual((row["tiktok_status"], row["tiktok_publish_id"], row["tiktok_error"]), ("Sent", "tt-1", ""))
		self.assertEqual(out["platform_status"]["TikTok"], "posted")
		for k in ("status", "slot_time", "approval_hash", "content_hash", "approved_by", "ig_permalink", "published_at", "caption", "fb_post_id"):
			self.assertEqual(row.get(k), before.get(k), k)

	def test_each_unsent_tiktok_state_may_be_sent(self):
		for state in ("", "By hand", "Failed"):
			with self.subTest(state=state):
				self.tiktok_calls.clear()
				self.row().update(tiktok_status=state, tiktok_publish_id=None, tiktok_error="old" if state else "")
				self.assertEqual(self.send()["id"], REEL)
				self.assertEqual(len(self.tiktok_calls), 1)
				self.assertEqual(self.row()["tiktok_status"], "Sent")

	def test_a_pending_mark_is_written_before_the_request_and_cleared_after(self):
		self.send()
		self.assertEqual(self.pending_seen, [1])  # the request saw one unsettled send
		self.assertEqual((len(self.logs("send_now_pending")), len(self.logs("send_now_cleared"))), (1, 1))
		self.assertEqual(self.pending(REEL), 0)
		self.assertIn(words.plain(words.line("cal.send_tiktok_now")), self.logs("send_now_pending")[0]["response"])

	def test_the_approval_hash_is_unchanged_and_still_valid(self):
		h = self.row()["approval_hash"]
		self.send()
		self.assertEqual(self.row()["approval_hash"], h)
		self.assertEqual(checks.recompute_hash(frappe.get_doc("Social Post", REEL)), h)

	def test_a_replay_with_the_same_request_id_answers_the_same_and_sends_once(self):
		a = self.send(request_id="same-1")
		b = self.send(request_id="same-1")
		self.assertEqual(a, b)
		self.assertEqual(len(self.tiktok_calls), 1)


class TestNothingElseIsTouched(Base):
	def test_no_instagram_facebook_or_first_comment_call_in_any_outcome(self):
		self.send()  # the tripwires raise AssertionError, which the endpoint would turn into a 500: it must be a success
		self.assertIsNone(self.site.error)
		self.answer = lambda path, body: (_ for _ in ()).throw(tiktok.TikTokError("no", code=40001, http_status=200))
		self.row().update(tiktok_status="Failed", tiktok_publish_id=None)
		self.assertIsNone(self.send())
		self.assertEqual(self.site.error["error"]["code"], "VALIDATION")  # TikTok said no; still no Meta call

	def test_the_only_http_target_is_tiktok(self):
		self.send()
		self.assertTrue(all(c["path"].startswith("/business/") for c in self.tiktok_calls))


class TestRefused(Base):
	def test_a_scheduled_post_is_refused(self):
		for state in ("Scheduled", "Draft", "Failed", "Cancelled"):
			self.row().update(status=state)
			e = self.refused("VALIDATION")
			self.assertIn("not gone out on Instagram", e["message"])
			self.assertEqual(e["field"], "post_id")

	def test_a_post_that_already_has_a_tiktok_id_is_refused(self):
		self.row().update(tiktok_publish_id="old-id", tiktok_status="")
		e = self.refused("ALREADY_DONE")
		self.assertEqual(e["current"]["id"], REEL)
		self.assertEqual(self.row()["tiktok_publish_id"], "old-id")

	def test_a_post_whose_tiktok_part_is_posted_or_a_draft_is_refused(self):
		for state in ("Sent", "Draft sent"):
			self.row().update(tiktok_status=state, tiktok_publish_id=None)
			self.refused("ALREADY_DONE")

	def test_a_post_that_does_not_go_to_tiktok_is_refused(self):
		self.row().update(post_to_tiktok=0)
		self.assertEqual(self.refused("VALIDATION")["message"], "This post does not go to TikTok.")

	def test_a_post_without_files_and_an_unknown_post_are_refused(self):
		self.site.tables["Post Asset"] = [r for r in self.site.rows("Post Asset") if r.get("parent") != REEL]
		self.refused("VALIDATION")
		self.refused("NOT_FOUND", "SP-NOPE")

	def test_only_the_founder_may_call_it(self):
		for who in ("ali", "kareem", "reem"):
			self.login(who)
			self.refused("NOT_PERMITTED")
		self.site.login("bot@jarz.test", ["Studio Service"], "Live")
		self.refused("NOT_PERMITTED")
		self.assertEqual(self.row()["tiktok_status"], "")

	def test_shadow_mode_refuses(self):
		self.login("abdelrahman", mode="Shadow")
		self.refused("SHADOW_MODE")

	def test_a_staging_site_can_never_send(self):
		self.host = None  # staging has no posting host configured
		e = self.refused("GATE_FAILED")
		self.assertEqual([p["code"] for p in e["problems"]], ["host_not_configured"])
		self.host = PROD
		with mock.patch.object(config, "site_name", return_value=STAGING):
			e = self.refused("GATE_FAILED")
		self.assertEqual([p["code"] for p in e["problems"]], ["wrong_host"])
		self.assertEqual(self.row()["tiktok_status"], "")

	def test_the_kill_switch_refuses(self):
		self.kill = False
		e = self.refused("GATE_FAILED")
		self.assertEqual([p["code"] for p in e["problems"]], ["kill_switch_off"])

	def test_tiktok_switched_off_or_not_connected_refuses(self):
		self.enabled = 0
		self.assertIn("switched off", self.refused("VALIDATION")["message"])
		self.enabled, self.connected = 1, False
		self.assertIn("not connected", self.refused("VALIDATION")["message"])

	def test_a_post_changed_after_approval_is_refused(self):
		self.row()["caption"] = "A new caption nobody approved"
		e = self.refused("GATE_FAILED")
		self.assertIn("changed_after_approval", [p["code"] for p in e["problems"]])

	def test_a_post_without_approval_or_with_the_version_unapproved_is_refused(self):
		self.row().update(approved_by=None)
		self.assertIn("changed_after_approval", [p["code"] for p in self.refused("GATE_FAILED")["problems"]])
		self.row().update(approved_by="abdelrahman")
		self.site.row("Studio Version", "PC-00188-v1")["review_outcome"] = None
		self.assertIn("not_approved", [p["code"] for p in self.refused("GATE_FAILED")["problems"]])

	def test_a_piece_that_already_went_to_tiktok_from_another_post_is_refused(self):
		self.site.add("Social Post", name="SP-OTHER", studio_piece="PC-00188", studio_channel="Trial reel", status="Published", tiktok_publish_id="x-1")
		self.assertIn("already went to TikTok", self.refused("VALIDATION")["message"])


class TestOneSendOnly(Base):
	def test_a_second_call_after_the_first_sends_nothing(self):
		self.send()
		self.assertEqual(len(self.tiktok_calls), 1)
		self.assertIsNone(self.send())  # a new request id: a real second click
		assert_error_envelope(self.site.error, "ALREADY_DONE")
		self.assertEqual(len(self.tiktok_calls), 1)

	def test_a_send_that_was_never_settled_blocks_the_next_one(self):
		self.site.add("Publish Log", social_post=REEL, channel="TikTok", step="send_now_pending", ok=0)
		self.assertIn("never confirmed", self.refused("VALIDATION")["message"])
		self.site.add("Publish Log", social_post=REEL, channel="TikTok", step="photo_pending", ok=0)
		self.site.add("Publish Log", social_post=REEL, channel="TikTok", step="send_now_cleared", ok=1)
		self.assertIn("never confirmed", self.refused("VALIDATION")["message"])

	def test_a_timeout_leaves_the_send_pending_and_nothing_goes_twice(self):
		def boom(path, body):
			raise requests.exceptions.Timeout("slow")  # patched ``requests.request`` is not reached: ``_request`` is the fake

		self.answer = boom
		self.assertIsNone(self.send())
		assert_error_envelope(self.site.error, "VALIDATION")
		self.assertEqual((self.row()["tiktok_status"], self.pending(REEL)), ("By hand", 1))
		self.assertIn("never confirmed", self.row()["tiktok_error"])
		self.answer = lambda path, body: ok({"share_id": "tt-2"})
		self.refused_after_calls = len(self.tiktok_calls)
		self.assertIsNone(self.send())
		self.assertEqual(len(self.tiktok_calls), self.refused_after_calls)  # the second click sent nothing

	def test_tiktok_saying_no_is_stored_and_may_be_tried_again(self):
		self.answer = lambda path, body: (_ for _ in ()).throw(tiktok.TikTokError("The video is too short.", code=40002, http_status=200))
		self.assertIsNone(self.send())
		e = self.site.error["error"]
		self.assertEqual(e["code"], "VALIDATION")
		self.assertIn("too short", e["message"])
		row = self.row()
		self.assertEqual((row["tiktok_status"], row["tiktok_publish_id"]), ("Failed", None))
		self.assertIn("too short", row["tiktok_error"])
		self.assertEqual(self.pending(REEL), 0)  # TikTok answered: nothing was made
		self.answer = lambda path, body: ok({"share_id": "tt-3"})
		self.assertEqual(self.send()["id"], REEL)
		self.assertEqual(self.row()["tiktok_publish_id"], "tt-3")


class TestPhotos(Base):
	def setUp(self):
		super().setUp()
		self.publish(STATIC, "photo")
		self.row(STATIC).update(studio_channel="Feed static", posting_mode="By hand")
		self.restamp(STATIC)
		patcher = mock.patch("jarz_social.services.studio.tiktok_now.tell.tiktok_draft_sent")
		self.tell = patcher.start()
		self.addCleanup(patcher.stop)

	def test_a_photo_post_goes_to_the_tiktok_drafts(self):
		out = self.send(STATIC)
		self.assertEqual(out["id"], STATIC)
		self.assertEqual([c["path"] for c in self.tiktok_calls], ["/business/photo/publish/"])
		body = self.tiktok_calls[0]["body"]
		self.assertIs(body["post_info"]["is_draft"], True)
		self.assertEqual(body["post_info"]["privacy_level"], "SELF_ONLY")
		self.assertEqual(body["photo_images"], [PHOTO_URL])
		row = self.row(STATIC)
		self.assertEqual((row["tiktok_status"], row["tiktok_publish_id"], row["status"]), ("Draft sent", "tt-1", "Published"))
		self.assertEqual(self.pending_seen, [1])  # the photo pending mark stood when the request went out
		self.tell.assert_called_once()
		self.assertEqual(out["platform_status"]["TikTok"], "by hand")  # the founder adds a sound and posts it

	def test_a_photo_that_cannot_be_sent_stays_by_hand_with_the_reason(self):
		with mock.patch.object(tiktok_photo, "verified_prefixes", return_value=[]):
			self.assertIsNone(self.send(STATIC))
		self.assertEqual(self.site.error["error"]["code"], "VALIDATION")
		row = self.row(STATIC)
		self.assertEqual(row["tiktok_status"], "By hand")
		self.assertIn("not a verified TikTok address", row["tiktok_error"])
		self.assertEqual(self.tiktok_calls, [])

	def test_a_photo_draft_is_sent_once(self):
		self.send(STATIC)
		self.assertIsNone(self.send(STATIC))
		assert_error_envelope(self.site.error, "ALREADY_DONE")
		self.assertEqual(len(self.tiktok_calls), 1)

	def test_a_photo_post_is_not_sent_as_a_video(self):
		self.send(STATIC)
		self.assertNotIn("/business/video/publish/", [c["path"] for c in self.tiktok_calls])


class TestActionsAndWords(unittest.TestCase):
	PENDING = {"status": "Published", "post_to_tiktok": 1, "tiktok_status": "", "tiktok_publish_id": None, "studio_channel": "Feed reel"}

	def acts(self, roles, **row):
		return actions.actions_for("Post", roles, {**self.PENDING, **row})

	def test_the_action_is_the_founders_when_it_applies(self):
		self.assertIn("send_tiktok_now", self.acts(["Studio Founder"]))
		for state in ("By hand", "Failed"):
			self.assertIn("send_tiktok_now", self.acts(["Studio Founder"], tiktok_status=state))
		for roles in (["Studio Marketing Lead"], ["Studio Creator"], ["Studio Story Lead"], ["Studio Service"]):
			self.assertNotIn("send_tiktok_now", self.acts(roles))

	def test_the_action_is_hidden_when_it_does_not_apply(self):
		for change in (
			{"status": "Scheduled"}, {"status": "Failed"}, {"post_to_tiktok": 0}, {"tiktok_publish_id": "x"},
			{"tiktok_status": "Sent"}, {"tiktok_status": "Draft sent"},
		):  # fmt: skip
			self.assertNotIn("send_tiktok_now", self.acts(["Studio Founder"], **change), change)

	def test_the_other_actions_of_a_published_post_are_unchanged(self):
		self.assertEqual(self.acts(["Studio Marketing Lead"]), ["edit"])
		self.assertEqual(self.acts(["Studio Founder"], tiktok_status="Sent"), ["edit"])

	def test_the_rule_is_pure(self):
		self.assertIsNone(post_rules.tiktok_now_refusal(self.PENDING))
		self.assertEqual(post_rules.tiktok_now_refusal({**self.PENDING, "status": "Draft"})[0], "not_published")

	def test_the_word_key_is_in_both_languages(self):
		self.assertEqual(words.say("cal.send_tiktok_now", "en"), "Send to TikTok now")
		ar = words.say("cal.send_tiktok_now", "ar")
		self.assertIn("TikTok", ar)
		self.assertIn("دلوقتي", ar)

	def test_the_endpoint_is_founder_only_and_a_write(self):
		self.assertEqual(api.send_tiktok_now.studio_roles, ("Studio Founder",))
		self.assertTrue(api.send_tiktok_now.studio_write)
		self.assertFalse(api.send_tiktok_now.studio_shadow_ok)


if __name__ == "__main__":
	unittest.main()
