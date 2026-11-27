"""publisher: decision functions, container params per post type, and the publish_post safety rules."""

from __future__ import annotations

import sys
import types
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services import publisher as pub
from jarz_social.services.meta_client import MetaAPIError

NOW = datetime(2026, 10, 25, 12, 0, 0)


def asset(url, media_type="VIDEO", idx=1):
	return SimpleNamespace(url=url, media_type=media_type, idx=idx)


def make_doc(**kw):
	base = dict(
		name="SP-2026-00001", post_type="Reel", caption="Hello", first_comment="", trial_reel=1,
		share_to_feed=1, cover_url="", thumb_offset=0, location_id="", collaborators="", user_tags="",
		alt_text="", ai_label=0, audio_name="", post_to_instagram=1, post_to_facebook=0, post_to_tiktok=0,
		approved_by="ali@example.com", content_hash="h1", approval_hash="h1", attempts=0,
		ig_container_id="", ig_media_id="", ig_permalink="", fb_post_id="", assets=[asset("https://x/v.mp4")],
	)
	base.update(kw)
	return SimpleNamespace(**base)


class Decisions(unittest.TestCase):
	def test_backoff(self):
		self.assertEqual([pub.next_backoff(n) for n in (1, 2, 3, 4, 5)], [2, 4, 8, 16, 32])
		self.assertEqual(pub.next_backoff(0), 2)
		self.assertEqual(pub.next_backoff(99), 60)

	def test_classify(self):
		E = MetaAPIError
		self.assertEqual(pub.classify_error(E("x", code=1)), "transient")
		self.assertEqual(pub.classify_error(E("x", code=4)), "transient")
		self.assertEqual(pub.classify_error(E("x", code=9007)), "transient")
		self.assertEqual(pub.classify_error(E("x", code="9007/2207027")), "transient")
		self.assertEqual(pub.classify_error(E("x", code="timeout")), "transient")
		self.assertEqual(pub.classify_error(E("x", code=None, http_status=503)), "transient")
		self.assertEqual(pub.classify_error(E("x", code=190, http_status=400)), "permanent")
		self.assertEqual(pub.classify_error(E("x", code=100, http_status=400)), "permanent")
		self.assertEqual(pub.classify_error(pub.PublishError("bad file")), "permanent")
		self.assertEqual(pub.classify_error(RuntimeError("boom")), "transient")

	def test_trial_refusal(self):
		self.assertTrue(pub.is_trial_refusal(MetaAPIError("Trial reels are not available", code=100)))
		self.assertFalse(pub.is_trial_refusal(MetaAPIError("Invalid video", code=100)))
		self.assertFalse(pub.is_trial_refusal(RuntimeError("trial")))

	def test_interpret_status(self):
		self.assertEqual(pub.interpret_status("FINISHED"), "done")
		self.assertEqual(pub.interpret_status("IN_PROGRESS"), "wait")
		self.assertEqual(pub.interpret_status("ERROR"), "error")
		self.assertEqual(pub.interpret_status("EXPIRED"), "error")
		self.assertEqual(pub.interpret_status(None), "wait")

	def test_should_run(self):
		self.assertTrue(pub.should_run("Scheduled", NOW, NOW))
		self.assertFalse(pub.should_run("Publishing", NOW - timedelta(minutes=5), NOW))
		self.assertTrue(pub.should_run("Publishing", NOW - timedelta(minutes=16), NOW))
		for s in ("Published", "Failed", "Draft", "Cancelled"):
			self.assertFalse(pub.should_run(s, NOW - timedelta(days=1), NOW))

	def test_is_due(self):
		self.assertTrue(pub.is_due(None, NOW))
		self.assertTrue(pub.is_due(NOW - timedelta(minutes=1), NOW))
		self.assertFalse(pub.is_due(NOW + timedelta(minutes=1), NOW))

	def test_approval_ok(self):
		self.assertTrue(pub.approval_ok(make_doc()))
		self.assertFalse(pub.approval_ok(make_doc(approved_by="")))
		self.assertFalse(pub.approval_ok(make_doc(approval_hash="other")))
		self.assertFalse(pub.approval_ok(make_doc(content_hash="", approval_hash="")))

	def test_collaborators_capped_at_three(self):
		self.assertEqual(pub.parse_collaborators("@a, b c,d"), ["a", "b", "c"])


class ContainerParams(unittest.TestCase):
	def test_trial_reel(self):
		p = pub.build_container_params(make_doc(cover_url="https://x/c.jpg", collaborators="@a,@b", location_id="55", audio_name="Jarz"), {})
		self.assertEqual(p["media_type"], "REELS")
		self.assertEqual(p["video_url"], "https://x/v.mp4")
		self.assertEqual(p["trial_params"], {"graduation_strategy": "MANUAL"})
		self.assertIs(p["share_to_feed"], True)
		self.assertEqual(p["cover_url"], "https://x/c.jpg")
		self.assertNotIn("thumb_offset", p)
		self.assertEqual(p["collaborators"], ["a", "b"])
		self.assertEqual((p["location_id"], p["audio_name"]), ("55", "Jarz"))

	def test_reel_without_trial_and_thumb_offset(self):
		p = pub.build_container_params(make_doc(trial_reel=0, thumb_offset=1500))
		self.assertNotIn("trial_params", p)
		self.assertEqual(p["thumb_offset"], 1500)
		p = pub.build_container_params(make_doc(), include_trial=False)
		self.assertNotIn("trial_params", p)

	def test_image(self):
		d = make_doc(post_type="Image", assets=[asset("https://x/i.jpg", "IMAGE")], alt_text="a cake", user_tags='[{"username":"u","x":0.5,"y":0.5}]')
		p = pub.build_container_params(d)
		self.assertEqual(p["image_url"], "https://x/i.jpg")
		self.assertEqual(p["alt_text"], "a cake")
		self.assertEqual(p["user_tags"][0]["username"], "u")
		self.assertNotIn("media_type", p)
		self.assertNotIn("trial_params", p)

	def test_image_bad_user_tags_ignored(self):
		d = make_doc(post_type="Image", assets=[asset("https://x/i.jpg", "IMAGE")], user_tags="not json")
		self.assertNotIn("user_tags", pub.build_container_params(d))

	def test_carousel(self):
		a = [asset("https://x/2.jpg", "IMAGE", 2), asset("https://x/1.mp4", "VIDEO", 1)]
		d = make_doc(post_type="Carousel", assets=a, ai_label=1)
		self.assertEqual([x["is_carousel_item"] for x in map(pub.build_carousel_child_params, pub.ordered_assets(d))], [True, True])
		self.assertEqual(pub.ordered_assets(d)[0].url, "https://x/1.mp4")
		self.assertEqual(pub.build_carousel_child_params(a[1])["media_type"], "VIDEO")
		self.assertEqual(pub.build_carousel_child_params(a[0]), {"image_url": "https://x/2.jpg", "is_carousel_item": True})
		p = pub.build_container_params(d, children=["c1", "c2"])
		self.assertEqual((p["media_type"], p["children"]), ("CAROUSEL", "c1,c2"))
		self.assertTrue(p["is_ai_generated"])

	def test_story(self):
		p = pub.build_container_params(make_doc(post_type="Story", assets=[asset("https://x/s.jpg", "IMAGE")]))
		self.assertEqual(p, {"media_type": "STORIES", "image_url": "https://x/s.jpg"})
		p = pub.build_container_params(make_doc(post_type="Story"))
		self.assertEqual(p["video_url"], "https://x/v.mp4")


class PublishPostBase(unittest.TestCase):
	def setUp(self):
		self.frappe = MagicMock()
		self.frappe.db.get_single_value.return_value = 1
		self.frappe.db.get_value.return_value = SimpleNamespace(status="Scheduled", modified=NOW)
		self.doc = make_doc()
		self.frappe.get_doc.return_value = self.doc
		for target, val in [
			(pub, "frappe"),
		]:
			p = patch.object(target, val, self.frappe)
			p.start()
			self.addCleanup(p.stop)
		for name, rv in [("now_datetime", NOW), ("send_alert", None), ("_settings_dict", {"ig_user_id": "IG1", "fb_page_id": "PG1", "max_attempts": 5, "graduation_strategy": "MANUAL"})]:
			p = patch.object(pub, name, **({"return_value": rv} if name != "send_alert" else {}))
			setattr(self, name, p.start())
			self.addCleanup(p.stop)
		# the pre-post gate and host guard have their own tests (studio/test_publish_*.py); here they pass
		patch.object(pub, "_gate", return_value=[]).start()
		patch.object(pub, "_site_problems", return_value=[]).start()
		self.ig = patch.object(pub, "_publish_instagram").start()
		self.fb = patch.object(pub, "_publish_facebook").start()
		self.addCleanup(patch.stopall)

	def sets(self):
		return [c.args[2] for c in self.frappe.db.set_value.call_args_list]

	def statuses(self):
		return [s["status"] for s in self.sets() if "status" in s]


class PublishPostFlow(PublishPostBase):
	def test_kill_switch_off_does_nothing(self):
		self.frappe.db.get_single_value.return_value = 0
		pub.publish_post("SP-1")
		self.frappe.db.set_value.assert_not_called()
		self.ig.assert_not_called()

	def test_status_publishing_committed_before_meta(self):
		order = []
		self.frappe.db.commit.side_effect = lambda: order.append("commit")
		self.ig.side_effect = lambda *a: order.append("meta")
		pub.publish_post("SP-1")
		self.assertEqual(order[:2], ["commit", "meta"])
		self.assertEqual(self.statuses(), ["Publishing", "Published"])
		self.assertTrue(all(s.get("workflow_state") == s["status"] for s in self.sets() if "status" in s))
		self.assertEqual(self.sets()[0]["attempts"], 1)

	def test_unapproved_or_changed_fails_closed(self):
		self.doc.approval_hash = "stale"
		pub.publish_post("SP-1")
		self.ig.assert_not_called()
		self.assertEqual(self.statuses(), ["Failed"])
		self.send_alert.assert_called_once()

	def test_not_scheduled_is_skipped(self):
		self.frappe.db.get_value.return_value = SimpleNamespace(status="Published", modified=NOW)
		pub.publish_post("SP-1")
		self.ig.assert_not_called()
		self.frappe.db.set_value.assert_not_called()

	def test_fresh_publishing_is_not_taken_over(self):
		self.frappe.db.get_value.return_value = SimpleNamespace(status="Publishing", modified=NOW - timedelta(minutes=2))
		pub.publish_post("SP-1")
		self.ig.assert_not_called()

	def test_facebook_skipped_for_story_and_when_off(self):
		self.doc.post_to_facebook = 1
		self.doc.post_type = "Story"
		pub.publish_post("SP-1")
		self.fb.assert_not_called()
		self.doc.post_type = "Reel"
		pub.publish_post("SP-1")
		self.fb.assert_called_once()

	def test_transient_failure_schedules_backoff(self):
		self.ig.side_effect = MetaAPIError("rate", code=4)
		pub.publish_post("SP-1")
		last = self.sets()[-1]
		self.assertEqual(last["status"], "Scheduled")
		self.assertEqual(last["next_attempt_at"], NOW + timedelta(minutes=2))
		self.send_alert.assert_not_called()

	def test_permanent_failure_marks_failed_and_alerts(self):
		self.ig.side_effect = MetaAPIError("bad", code=100, http_status=400)
		pub.publish_post("SP-1")
		self.assertEqual(self.statuses()[-1], "Failed")
		self.send_alert.assert_called_once()

	def test_max_attempts_gives_up(self):
		self.doc.attempts = 4  # this run is attempt 5 of 5
		self.ig.side_effect = MetaAPIError("rate", code=4)
		pub.publish_post("SP-1")
		self.assertEqual(self.statuses()[-1], "Failed")
		self.send_alert.assert_called_once()

	def test_kill_switch_mid_publish_returns_to_scheduled(self):
		self.ig.side_effect = pub.KillSwitchOff()
		pub.publish_post("SP-1")
		self.assertEqual(self.statuses()[-1], "Scheduled")
		self.assertEqual(self.sets()[-1]["attempts"], 0)
		self.send_alert.assert_not_called()

	def test_tiktok_failure_does_not_fail_post(self):
		self.doc.post_to_tiktok = 1
		self.frappe.db.get_single_value.return_value = 1
		fake = types.ModuleType("jarz_social.services.tiktok")
		fake.publish = MagicMock(side_effect=RuntimeError("tiktok down"))
		with patch.dict(sys.modules, {"jarz_social.services.tiktok": fake}), patch.object(pub.meta_client, "log_call") as lc:
			import jarz_social.services as svc

			with patch.object(svc, "tiktok", fake, create=True):
				pub.publish_post("SP-1")
		# a transient TikTok failure inside the grace window is retried, with no alert yet and no second Instagram post
		self.assertEqual(self.statuses()[-1], "Scheduled")
		self.assertEqual(lc.call_args.kwargs["channel"], "TikTok")
		self.assertIn({"tiktok_status": "Failed", "tiktok_error": "tiktok down"}, self.sets())
		self.send_alert.assert_not_called()


class InstagramSteps(unittest.TestCase):
	def setUp(self):
		self.gp = patch.object(pub.meta_client, "graph_post").start()
		self.gg = patch.object(pub.meta_client, "graph_get").start()
		self.frappe = MagicMock()
		self.frappe.db.get_single_value.return_value = 1
		self.frappe.db.exists.return_value = False
		patch.object(pub, "frappe", self.frappe).start()
		patch.object(pub, "now_datetime", return_value=NOW).start()
		patch.object(pub.time, "sleep").start()
		self.alert = patch.object(pub, "send_alert").start()
		self.addCleanup(patch.stopall)
		self.settings = {"ig_user_id": "IG1", "fb_page_id": "PG1", "max_attempts": 5}

	def posts(self):
		return [c.args[0] for c in self.gp.call_args_list]

	def test_happy_path_persists_ids_and_comments(self):
		d = make_doc(first_comment="Link in bio")
		self.gp.side_effect = lambda path, data, **kw: {"id": "CONT1"} if path.endswith("/media") else {"id": "MEDIA1"}
		self.gg.side_effect = lambda path, params, **kw: {"status_code": "FINISHED"} if path == "CONT1" else {"permalink": "https://ig/p/1"}
		pub._publish_instagram(d, self.settings, 1)
		self.assertEqual(self.posts(), ["IG1/media", "IG1/media_publish", "MEDIA1/comments"])
		sent = self.frappe.db.set_value.call_args_list
		self.assertIn({"ig_container_id": "CONT1"}, [c.args[2] for c in sent])
		self.assertTrue(any(c.args[2].get("ig_media_id") == "MEDIA1" for c in sent))
		self.assertEqual(self.gp.call_args_list[0].args[1]["trial_params"], {"graduation_strategy": "MANUAL"})

	def test_resume_with_media_id_never_publishes_again(self):
		d = make_doc(ig_media_id="M9", ig_permalink="https://ig/p/9")
		pub._publish_instagram(d, self.settings, 2)
		self.gp.assert_not_called()

	def test_resume_with_container_polls_not_recreates(self):
		d = make_doc(ig_container_id="C7")
		self.gg.side_effect = lambda path, params, **kw: {"status_code": "FINISHED"} if path == "C7" else {}
		self.gp.return_value = {"id": "M7"}
		pub._publish_instagram(d, self.settings, 2)
		self.assertEqual(self.posts(), ["IG1/media_publish"])
		self.assertEqual(self.gp.call_args.args[1], {"creation_id": "C7"})

	def test_first_comment_not_repeated(self):
		d = make_doc(first_comment="x", ig_media_id="M9", ig_permalink="p")
		self.frappe.db.exists.return_value = True
		pub._publish_instagram(d, self.settings, 2)
		self.gp.assert_not_called()

	def test_first_comment_failure_alerts_but_does_not_raise(self):
		d = make_doc(first_comment="x", ig_media_id="M9", ig_permalink="p")
		self.gp.side_effect = MetaAPIError("no", code=100)
		pub._publish_instagram(d, self.settings, 1)
		self.alert.assert_called_once()

	def test_trial_refused_falls_back_to_normal_reel(self):
		d = make_doc()
		calls = []

		def post(path, data, **kw):
			calls.append((path, dict(data)))
			if path == "IG1/media" and "trial_params" in data:
				raise MetaAPIError("Trial reels are not enabled for this account", code=100, http_status=400)
			return {"id": "CONT2"} if path == "IG1/media" else {"id": "M2"}

		self.gp.side_effect = post
		self.gg.side_effect = lambda path, params, **kw: {"status_code": "FINISHED"}
		with patch.object(pub, "_note") as note:
			pub._publish_instagram(d, self.settings, 1)
		media_calls = [c for c in calls if c[0] == "IG1/media"]
		self.assertEqual(len(media_calls), 2)
		self.assertNotIn("trial_params", media_calls[1][1])
		self.assertTrue(any(c.args[2].get("trial_reel") == 0 for c in self.frappe.db.set_value.call_args_list))
		note.assert_called_once()
		self.assertIn("Meta refused trial", note.call_args.args[1])
		self.alert.assert_called_once()

	def test_other_container_error_is_not_swallowed(self):
		self.gp.side_effect = MetaAPIError("Invalid video", code=100, http_status=400)
		with self.assertRaises(MetaAPIError):
			pub._publish_instagram(make_doc(), self.settings, 1)
		self.assertEqual(self.gp.call_count, 1)

	def test_kill_switch_blocks_media_publish(self):
		d = make_doc(ig_container_id="C7")
		self.gg.return_value = {"status_code": "FINISHED"}
		self.frappe.db.get_single_value.return_value = 0
		with self.assertRaises(pub.KillSwitchOff):
			pub._publish_instagram(d, self.settings, 1)
		self.gp.assert_not_called()

	def test_container_error_is_permanent_and_clears_container(self):
		d = make_doc(ig_container_id="C7")
		self.gg.return_value = {"status_code": "ERROR"}
		with self.assertRaises(pub.PublishError):
			pub._publish_instagram(d, self.settings, 1)
		self.assertTrue(any(c.args[2].get("ig_container_id") == "" for c in self.frappe.db.set_value.call_args_list))
		self.gp.assert_not_called()

	def test_still_processing_is_transient(self):
		d = make_doc(ig_container_id="C7")
		self.gg.return_value = {"status_code": "IN_PROGRESS"}
		with patch.object(pub, "POLL_MAX", 3):
			with self.assertRaises(MetaAPIError) as cm:
				pub._publish_instagram(d, self.settings, 1)
		self.assertEqual(pub.classify_error(cm.exception), "transient")
		self.gp.assert_not_called()

	def test_carousel_creates_children_then_parent(self):
		a = [asset("https://x/1.jpg", "IMAGE", 1), asset("https://x/2.jpg", "IMAGE", 2)]
		d = make_doc(post_type="Carousel", assets=a)
		ids = iter(["K1", "K2", "PARENT"])
		self.gp.side_effect = lambda path, data, **kw: {"id": next(ids)} if path == "IG1/media" else {"id": "M3"}
		self.gg.return_value = {"status_code": "FINISHED"}
		pub._publish_instagram(d, self.settings, 1)
		parent = self.gp.call_args_list[2].args[1]
		self.assertEqual((parent["media_type"], parent["children"]), ("CAROUSEL", "K1,K2"))


class FacebookSteps(unittest.TestCase):
	def setUp(self):
		self.gp = patch.object(pub.meta_client, "graph_post").start()
		self.gg = patch.object(pub.meta_client, "graph_get").start()
		self.frappe = MagicMock()
		self.frappe.db.get_single_value.return_value = 1
		patch.object(pub, "frappe", self.frappe).start()
		self.addCleanup(patch.stopall)
		self.settings = {"ig_user_id": "IG1", "fb_page_id": "PG1", "max_attempts": 5}
		self.gg.side_effect = lambda path, params, **kw: {"access_token": "PAGETOK"} if path == "PG1" else {"permalink_url": "https://fb/p"}

	def test_image_uses_page_token(self):
		self.gp.return_value = {"id": "ph1", "post_id": "PG1_9"}
		pub._publish_facebook(make_doc(post_type="Image", assets=[asset("https://x/i.jpg", "IMAGE")]), self.settings, 1)
		self.assertEqual(self.gp.call_args.args[0], "PG1/photos")
		self.assertEqual(self.gp.call_args.kwargs["token"], "PAGETOK")
		self.assertTrue(any(c.args[2].get("fb_post_id") == "PG1_9" for c in self.frappe.db.set_value.call_args_list))

	def test_carousel_multi_photo(self):
		a = [asset("https://x/1.jpg", "IMAGE", 1), asset("https://x/v.mp4", "VIDEO", 2), asset("https://x/3.jpg", "IMAGE", 3)]
		ids = iter(["p1", "p2"])
		self.gp.side_effect = lambda path, data, **kw: {"id": next(ids)} if path.endswith("/photos") else {"id": "FEED1"}
		pub._publish_facebook(make_doc(post_type="Carousel", assets=a), self.settings, 1)
		paths = [c.args[0] for c in self.gp.call_args_list]
		self.assertEqual(paths, ["PG1/photos", "PG1/photos", "PG1/feed"])
		self.assertIs(self.gp.call_args_list[0].args[1]["published"], False)
		feed = self.gp.call_args.args[1]
		self.assertEqual(feed["attached_media[0]"], {"media_fbid": "p1"})
		self.assertEqual(feed["attached_media[1]"], {"media_fbid": "p2"})

	def test_reel_three_phase(self):
		def post(path, data, **kw):
			if path == "PG1/video_reels" and data.get("upload_phase") == "start":
				return {"video_id": "V1", "upload_url": "https://rupload.facebook.com/video-upload/v23.0/V1"}
			return {"success": True}

		self.gp.side_effect = post
		pub._publish_facebook(make_doc(post_type="Reel"), self.settings, 1)
		c = self.gp.call_args_list
		self.assertEqual(len(c), 3)
		self.assertEqual(c[1].kwargs["headers"]["file_url"], "https://x/v.mp4")
		self.assertEqual(c[1].kwargs["headers"]["Authorization"], "OAuth PAGETOK")
		self.assertEqual(c[2].args[1]["video_state"], "PUBLISHED")
		self.assertEqual(c[2].args[1]["upload_phase"], "finish")

	def test_already_published_skips(self):
		pub._publish_facebook(make_doc(fb_post_id="X"), self.settings, 1)
		self.gp.assert_not_called()

	def test_kill_switch_blocks_write(self):
		self.frappe.db.get_single_value.return_value = 0
		with self.assertRaises(pub.KillSwitchOff):
			pub._publish_facebook(make_doc(post_type="Image", assets=[asset("u", "IMAGE")]), self.settings, 1)
		self.gp.assert_not_called()


class RunDue(unittest.TestCase):
	def setUp(self):
		self.frappe = MagicMock()
		patch.object(pub, "frappe", self.frappe).start()
		patch.object(pub, "now_datetime", return_value=NOW).start()
		self.enq = patch.object(pub, "enqueue_publish").start()
		patch.object(pub, "_site_problems", return_value=[]).start()
		self.addCleanup(patch.stopall)

	def test_kill_switch_off(self):
		self.frappe.db.get_single_value.return_value = 0
		pub.run_due()
		self.frappe.get_all.assert_not_called()
		self.enq.assert_not_called()

	def test_enqueues_due_and_stuck_skips_backoff(self):
		self.frappe.db.get_single_value.return_value = 1
		due = [SimpleNamespace(name="A", next_attempt_at=None), SimpleNamespace(name="B", next_attempt_at=NOW + timedelta(minutes=4)),
			   SimpleNamespace(name="C", next_attempt_at=NOW - timedelta(minutes=1))]
		self.frappe.get_all.side_effect = [due, ["S"]]
		pub.run_due()
		self.assertEqual([c.args[0] for c in self.enq.call_args_list], ["A", "C", "S"])


class EnqueueTest(unittest.TestCase):
	def test_enqueue_dedupes(self):
		fr = MagicMock()
		with patch.object(pub, "frappe", fr):
			pub.enqueue_publish("SP-9")
		kw = fr.enqueue.call_args.kwargs
		self.assertEqual((kw["job_id"], kw["deduplicate"], kw["queue"]), ("social-publish-SP-9", True, "long"))


class PublishNowApi(unittest.TestCase):
	def setUp(self):
		from jarz_social.api import publish as api

		self.api = api
		self.frappe = MagicMock()
		self.frappe.throw.side_effect = RuntimeError
		patch.object(api, "frappe", self.frappe).start()
		self.enq = patch.object(api.publisher, "enqueue_publish").start()
		self.addCleanup(patch.stopall)

	def test_requires_kill_switch_on(self):
		self.frappe.db.get_single_value.return_value = 0
		with self.assertRaises(RuntimeError):
			self.api.publish_now("SP-1")
		self.enq.assert_not_called()

	def test_requires_scheduled_and_approved(self):
		self.frappe.db.get_single_value.return_value = 1
		self.frappe.get_doc.return_value = make_doc(status="Draft")
		with self.assertRaises(RuntimeError):
			self.api.publish_now("SP-1")
		self.frappe.get_doc.return_value = make_doc(status="Scheduled", approval_hash="stale")
		with self.assertRaises(RuntimeError):
			self.api.publish_now("SP-1")
		self.enq.assert_not_called()

	def test_queues(self):
		self.frappe.db.get_single_value.return_value = 1
		self.frappe.get_doc.return_value = make_doc(status="Scheduled")
		self.assertEqual(self.api.publish_now("SP-1")["queued"], True)
		self.enq.assert_called_once_with("SP-1")


if __name__ == "__main__":
	unittest.main()
