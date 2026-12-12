"""A story with several video clips: who qualifies for By system, clip-by-clip publishing in order, resume after a
partial failure (a clip already live is never posted again), and the single-clip path unchanged."""

from __future__ import annotations

import json
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services import publisher as pub
from jarz_social.services.meta_client import MetaAPIError
from jarz_social.services.studio import post_rules
from jarz_social.services.studio.publish import schedule, story_bake, story_frames
from jarz_social.tests import test_publisher as tp

NOW = tp.NOW


def video(w=1080, h=1920, d=20, url="https://x/s1.mp4"):
	return {"media_type": "VIDEO", "width": w, "height": h, "duration_s": d, "url": url}


def photo(url="https://x/p.jpg"):
	return {"media_type": "IMAGE", "width": 1080, "height": 1920, "duration_s": 0, "url": url}


class Qualification(unittest.TestCase):
	def test_three_nine_sixteen_clips_qualify(self):
		self.assertEqual(post_rules.story_auto_problems([video(url="a"), video(url="b"), video(url="c")]), [])

	def test_ten_frames_qualify_eleven_do_not(self):
		ten = [video(url=str(i)) for i in range(10)]
		self.assertEqual(post_rules.story_auto_problems(ten), [])
		out = post_rules.story_auto_problems(ten + [video(url="11")])
		self.assertTrue(any("at most 10" in r for r in out))

	def test_an_image_story_goes_by_hand(self):
		out = post_rules.story_auto_problems([photo(), photo("https://x/q.jpg")])
		self.assertTrue(out)
		self.assertTrue(all("photo" in r for r in out))

	def test_a_mix_of_images_and_videos_waits_for_the_bake_of_the_photo(self):
		out = post_rules.story_auto_problems([video(), photo()])
		self.assertEqual(len(out), 1)
		self.assertTrue(out[0].startswith("Frame 2: Waiting for the bake"))
		self.assertTrue(post_rules.is_bake_wait(out[0]))

	def test_one_long_clip_names_its_frame(self):
		out = post_rules.story_auto_problems([video(url="a"), video(d=61, url="b"), video(url="c")])
		self.assertEqual(len(out), 1)
		self.assertTrue(out[0].startswith("Frame 2:"))
		self.assertIn("61 s", out[0])

	def test_a_wrong_shape_or_unknown_length_in_one_clip_refuses(self):
		self.assertTrue(post_rules.story_auto_problems([video(), video(1080, 1080, url="b")]))
		self.assertTrue(post_rules.story_auto_problems([video(), video(d=0, url="b")]))

	def test_already_posted_names_the_frames(self):
		out = post_rules.story_auto_problems([video(url="a"), video(url="b")], [2])
		self.assertEqual(len(out), 1)
		self.assertIn("Frame 2", out[0])
		self.assertIn("already posted", out[0])

	def test_the_single_clip_wording_is_unchanged(self):
		self.assertEqual(post_rules.story_auto_problems([video(1080, 1080)]), ["The story is 1080x1080, not 9:16."])
		self.assertEqual(post_rules.story_auto_problems([video(d=61)]), ["The story is 61 s; the limit is 60 s."])
		self.assertTrue(post_rules.story_auto_problems([video()], already_posted=True))

	def test_no_frames_refuses(self):
		self.assertTrue(post_rules.story_auto_problems([]))


def fake_db(rows, other=None, live=()):
	"""A frappe double for ``schedule.story_problems`` and ``story_bake``: Post Asset rows (all posts), the rows of OTHER posts
	that carry one of the urls, and the names of those that are a live story. No version, so no typed lines."""
	fr = MagicMock()

	def get_all(doctype, filters=None, **kw):
		filters = filters or {}
		if doctype == "Post Asset":
			if "url" in filters:
				return list(other or [])
			return list(rows)
		if doctype == "Social Post":
			return list(live)
		return []

	fr.get_all.side_effect = get_all
	fr.db.get_value.return_value = None
	return fr


def patched(fr):
	from contextlib import ExitStack

	stack = ExitStack()
	stack.enter_context(patch.object(schedule, "frappe", fr))
	stack.enter_context(patch.object(story_bake, "frappe", fr))
	return stack


class StoryProblemsFromRows(unittest.TestCase):
	def rows(self, *specs):
		return [dict(parent="S1", url=u, media_type=t, width=w, height=h, duration_s=d, idx=i) for i, (u, t, w, h, d) in enumerate(specs, 1)]

	def test_clips_posted_elsewhere_are_named_by_frame(self):
		fr = fake_db(self.rows(("a", "VIDEO", 1080, 1920, 10), ("b", "VIDEO", 1080, 1920, 10)), [{"parent": "OLD", "url": "b"}], ["OLD"])
		with patched(fr):
			out = schedule.story_problems(["S1"])
		self.assertEqual(len(out["S1"]), 1)
		self.assertIn("Frame 2", out["S1"][0])

	def test_a_file_on_a_post_that_is_not_a_live_story_does_not_count(self):
		fr = fake_db(self.rows(("a", "VIDEO", 1080, 1920, 10), ("b", "VIDEO", 1080, 1920, 10)), [{"parent": "OLD", "url": "b"}], [])
		with patched(fr):
			self.assertEqual(schedule.story_problems(["S1"]), {})

	def test_a_missing_length_is_probed_and_a_failed_probe_leaves_it_unknown(self):
		fr = fake_db(self.rows(("a", "VIDEO", 0, 0, 0)))
		with patched(fr), patch(
			"jarz_social.services.media_probe.probe_video", return_value={"ok": True, "width": 1080, "height": 1920, "duration_s": 12.5}
		) as probe:
			self.assertEqual(schedule.story_problems(["S1"]), {})
		probe.assert_called_once_with("a")
		with patched(fr), patch(
			"jarz_social.services.media_probe.probe_video", return_value={"ok": False, "error": "no moov"}
		):
			out = schedule.story_problems(["S1"])
		self.assertIn("length is unknown", " ".join(out["S1"]))


class FakeGraph:
	"""Instagram's Graph API as far as a story needs it: containers, status, media_publish, in call order."""

	def __init__(self, fail_publish_on=None, container_status="FINISHED"):
		self.calls = []
		self.log = []  # Publish Log rows the real meta_client would have written
		self.fail_publish_on = fail_publish_on  # container url index (1-based) whose media_publish fails
		self.container_status = container_status
		self.urls = {}
		self.published = []

	def post(self, path, data=None, token=None, **kw):
		self.calls.append(("POST", path, dict(data or {})))
		if path.endswith("/media"):
			cid = f"C{len(self.urls) + 1}"
			self.urls[cid] = data["video_url"]
			assert data["media_type"] == "STORIES"
			return {"id": cid}
		if path.endswith("/media_publish"):
			cid = data["creation_id"]
			n = int(cid[1:])
			if self.fail_publish_on == n:
				err = MetaAPIError("Media upload failed", code=100, http_status=400)
				self.log.append({"step": kw["step"], "ok": 0, "response": "", "error_code": "100", "http_status": 400})
				raise err
			mid = f"M{n}"
			self.published.append(self.urls[cid])
			self.log.append({"step": kw["step"], "ok": 1, "response": json.dumps({"id": mid}), "error_code": None, "http_status": 200})
			return {"id": mid}
		raise AssertionError(path)

	def get(self, path, params=None, token=None, **kw):
		self.calls.append(("GET", path, dict(params or {})))
		if path.startswith("C"):
			return {"status_code": self.container_status}
		return {"permalink": "https://instagram.com/stories/x/1"}


def clip(i, **kw):
	base = dict(name=f"PA-{i}", idx=i, media_type="VIDEO", url=f"https://x/c{i}.mp4", ig_container_id="", ig_media_id="", ig_posted_url="")
	base.update(kw)
	return SimpleNamespace(**base)


class Publishing(unittest.TestCase):
	def setUp(self):
		self.g = FakeGraph()
		self.frappe = MagicMock()
		self.frappe.get_all.side_effect = lambda doctype, **kw: [r for r in self.g.log if r["step"] in kw["filters"]["step"][1]] if doctype == "Publish Log" else []
		self.marks = []
		self.sleeps = []
		for p in (
			patch.object(pub, "frappe", self.frappe),
			patch.object(pub, "now_datetime", return_value=NOW),
			patch.object(pub, "_publishing_enabled", return_value=True),
			patch.object(pub.meta_client, "graph_post", side_effect=self.g.post),
			patch.object(pub.meta_client, "graph_get", side_effect=self.g.get),
			patch.object(pub.resume, "mark_started", side_effect=lambda *a, **k: self.marks.append(a[2])),
			patch.object(pub.time, "sleep", side_effect=self.sleeps.append),
		):
			p.start()
			self.addCleanup(p.stop)
		self.settings = {"ig_user_id": "IG1"}

	def story(self, n=3, **kw):
		base = tp.make_doc(post_type="Story", trial_reel=0, assets=[clip(i) for i in range(1, n + 1)])
		for k, v in kw.items():
			setattr(base, k, v)
		return base

	def test_clips_are_published_in_frame_order_with_a_gap(self):
		doc = self.story(3)
		doc.assets = [doc.assets[2], doc.assets[0], doc.assets[1]]  # stored out of order
		pub._publish_instagram(doc, self.settings, 1)
		self.assertEqual(self.g.published, ["https://x/c1.mp4", "https://x/c2.mp4", "https://x/c3.mp4"])
		self.assertEqual(self.marks, ["story_publish_1", "story_publish_2", "story_publish_3"])
		self.assertEqual(self.sleeps, [story_frames.GAP_SECONDS] * 2)
		self.assertEqual([a.ig_media_id for a in pub.ordered_assets(doc)], ["M1", "M2", "M3"])
		self.assertEqual(doc.ig_media_id, "M1")  # the post keeps the first clip's id
		# each media_publish happens only after that clip's container was FINISHED and before the next container
		kinds = [(c[0], c[1].split("/")[-1]) for c in self.g.calls if c[1] != "M1"]
		self.assertEqual([k for k in kinds if k[1] == "media_publish"], [("POST", "media_publish")] * 3)

	def test_no_clip_is_sent_as_a_photo_url_or_with_a_carousel_flag(self):
		pub._publish_instagram(self.story(2), self.settings, 1)
		for method, path, data in self.g.calls:
			if path.endswith("/media"):
				self.assertEqual(set(data), {"media_type", "video_url"})

	def test_a_failure_on_clip_two_keeps_clip_one_and_a_retry_posts_only_the_rest(self):
		doc = self.story(3)
		self.g.fail_publish_on = 2
		with self.assertRaises(MetaAPIError) as cm:
			pub._publish_instagram(doc, self.settings, 1)
		self.assertIn("Clip 2 of 3", str(cm.exception))
		self.assertEqual(self.g.published, ["https://x/c1.mp4"])
		self.assertEqual(doc.assets[0].ig_media_id, "M1")
		self.assertFalse(doc.assets[1].ig_media_id)
		self.assertFalse(doc.ig_media_id)  # not live as a whole
		# the retry: Instagram works now
		self.g.fail_publish_on = None
		self.g.calls.clear()
		pub._publish_instagram(doc, self.settings, 2)
		self.assertEqual(self.g.published, ["https://x/c1.mp4", "https://x/c2.mp4", "https://x/c3.mp4"])  # c1 once only
		created = [c[2]["video_url"] for c in self.g.calls if c[1].endswith("/media")]
		self.assertEqual(created, ["https://x/c3.mp4"])  # clip 2 kept its container, clip 1 was not touched
		self.assertEqual([a.ig_media_id for a in doc.assets], ["M1", "M2", "M3"])

	def test_a_retry_when_everything_is_out_makes_no_network_call(self):
		doc = self.story(2)
		pub._publish_instagram(doc, self.settings, 1)
		self.g.calls.clear()
		pub._publish_instagram(doc, self.settings, 2)
		self.assertEqual([c for c in self.g.calls if c[0] == "POST"], [])

	def test_a_clip_whose_publish_started_without_an_answer_is_not_posted_again(self):
		doc = self.story(2)
		doc.assets[0].ig_media_id, doc.assets[0].ig_posted_url = "M1", doc.assets[0].url
		self.g.log.append({"step": "story_publish_2_started", "ok": 1, "response": "about to publish", "error_code": None, "http_status": None})
		with self.assertRaises(pub.PublishError) as cm:
			pub._publish_instagram(doc, self.settings, 2)
		self.assertIn("Clip 2 of 2", str(cm.exception))
		self.assertEqual(self.g.published, [])
		self.assertEqual(pub.classify_error(cm.exception), "permanent")

	def test_a_clip_whose_answer_is_in_the_log_is_recovered_not_reposted(self):
		doc = self.story(2)
		doc.assets[0].ig_media_id, doc.assets[0].ig_posted_url = "M1", doc.assets[0].url
		self.g.log += [
			{"step": "story_publish_2_started", "ok": 1, "response": "about to publish", "error_code": None, "http_status": None},
			{"step": "story_publish_2", "ok": 1, "response": json.dumps({"id": "M22"}), "error_code": None, "http_status": 200},
		]
		pub._publish_instagram(doc, self.settings, 2)
		self.assertEqual(doc.assets[1].ig_media_id, "M22")
		self.assertEqual([c for c in self.g.calls if c[0] == "POST"], [])

	def test_a_publish_that_meta_refused_is_safe_to_retry(self):
		state, _ = story_frames.frame_publish_state(
			2,
			[
				{"step": "story_publish_2_started", "ok": 1},
				{"step": "story_publish_2", "ok": 0, "error_code": "100", "http_status": 400},
			],
		)
		self.assertEqual(state, story_frames.SAFE)
		state, _ = story_frames.frame_publish_state(
			2, [{"step": "story_publish_2_started", "ok": 1}, {"step": "story_publish_2", "ok": 0, "error_code": "timeout", "http_status": None}]
		)
		self.assertEqual(state, story_frames.UNSAFE)

	def test_an_edited_file_is_a_new_clip(self):
		doc = self.story(2)
		doc.assets[0].ig_media_id, doc.assets[0].ig_posted_url = "M1", "https://x/old.mp4"
		pub._publish_instagram(doc, self.settings, 1)
		self.assertIn("https://x/c1.mp4", self.g.published)

	def test_a_rejected_clip_names_itself_and_drops_its_container(self):
		self.g.container_status = "ERROR"
		doc = self.story(2)
		with self.assertRaises(pub.PublishError) as cm:
			pub._publish_instagram(doc, self.settings, 1)
		self.assertIn("Clip 1 of 2", str(cm.exception))
		self.assertEqual(doc.assets[0].ig_container_id, "")

	def test_the_kill_switch_stops_between_clips_without_naming_a_failure(self):
		doc = self.story(2)
		with patch.object(pub, "_publishing_enabled", side_effect=[True, True, False]):
			with self.assertRaises(pub.KillSwitchOff):
				pub._publish_instagram(doc, self.settings, 1)
		self.assertEqual(doc.assets[0].ig_media_id, "M1")


class SingleClipPath(unittest.TestCase):
	def test_one_clip_goes_through_the_original_path(self):
		doc = tp.make_doc(post_type="Story", trial_reel=0, assets=[tp.asset("https://x/s.mp4")])
		self.assertFalse(pub._is_multi_clip_story(doc))
		self.assertEqual(pub.build_container_params(doc), {"media_type": "STORIES", "video_url": "https://x/s.mp4"})
		with patch.object(pub, "_publish_story_frames") as frames, patch.object(pub, "frappe", MagicMock()), patch.object(
			pub, "_create_container", return_value="C1"
		) as create, patch.object(pub, "_poll_container"), patch.object(pub, "_guard"), patch.object(
			pub.resume, "mark_started"
		), patch.object(pub.meta_client, "graph_post", return_value={"id": "M1"}), patch.object(
			pub.meta_client, "graph_get", return_value={}
		), patch.object(pub, "now_datetime", return_value=NOW):
			pub._publish_instagram(doc, {"ig_user_id": "IG1"}, 1)
		frames.assert_not_called()
		create.assert_called_once()
		self.assertEqual(doc.ig_media_id, "M1")

	def test_a_story_never_goes_to_tiktok(self):
		doc = tp.make_doc(post_type="Story", post_to_tiktok=1, assets=[tp.asset("a"), tp.asset("b", idx=2)])
		with patch("jarz_social.services.tiktok.publish", create=True) as tt:
			self.assertIsNone(pub._publish_tiktok(doc))
		tt.assert_not_called()

	def test_a_multi_clip_story_is_by_system_only_when_its_first_frame_is_a_video_and_not_blocked(self):
		row = {"studio_channel": "Story", "posting_mode": "By system"}
		self.assertTrue(schedule.posted_by_system(row, "VIDEO"))
		self.assertFalse(schedule.posted_by_system(row, "VIDEO", story_blocked=True))


class FailureRecord(unittest.TestCase):
	def test_a_permanent_clip_failure_fails_the_post_naming_the_clip(self):
		err = pub._frame_error(MetaAPIError("Media upload failed", code=100, http_status=400), 2, 3)
		with patch.object(pub, "_set_status") as st, patch.object(pub, "tell"), patch.object(pub, "send_alert"):
			pub._handle_failure("SP-1", err, 1, {"max_attempts": 5})
		args, kw = st.call_args
		self.assertEqual(args[1], "Failed")
		self.assertIn("Clip 2 of 3", kw["last_error"])

	def test_a_transient_clip_failure_waits_and_keeps_the_clip_name(self):
		err = pub._frame_error(MetaAPIError("busy", code=2), 3, 3)
		with patch.object(pub, "_set_status") as st, patch.object(pub, "now_datetime", return_value=NOW):
			pub._handle_failure("SP-1", err, 1, {"max_attempts": 5})
		args, kw = st.call_args
		self.assertEqual(args[1], "Scheduled")
		self.assertIn("Clip 3 of 3", kw["last_error"])
