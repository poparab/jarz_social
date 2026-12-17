"""Story frames rendered into clips (12 Dec 2026): the typed line and the photo frame go into a 1080x1920 clip before the
system posts a story. Rules (who may be posted), the key a clip is filed under, the note parser, the data job, the writes
the renderer calls and the publisher posting the clip instead of the file."""

from __future__ import annotations

import json
import re
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services import publisher as pub
from jarz_social.services.studio import post_rules, service_story, story_note, story_overlay_job
from jarz_social.services.studio.errors import StudioAlreadyDoneError, StudioStaleError, StudioValidationError
from jarz_social.services.studio.publish import schedule, story_bake
from jarz_social.tests import test_publisher as tp

APP = Path(__file__).resolve().parents[2]
NOW = tp.NOW


class FakeDB:
	"""Just enough frappe for ``story_bake`` and ``service_story``: tables of dict rows, get_all with equality / in / !=
	filters, db.get_value and db.set_value. Counts nothing, validates nothing."""

	def __init__(self, **tables):
		self.t = {k: [dict(r) for r in v] for k, v in tables.items()}
		self.db = SimpleNamespace(get_value=self.get_value, set_value=self.set_value)

	@staticmethod
	def _match(row, filters):
		for k, cond in (filters or {}).items():
			v = row.get(k)
			if isinstance(cond, (list, tuple)):
				op, arg = cond[0], cond[1]
				if op == "in" and v not in arg:
					return False
				if op == "!=" and v == arg:
					return False
			elif v != cond:
				return False
		return True

	def get_all(self, doctype, filters=None, fields=None, order_by=None, limit_page_length=None, pluck=None, **kw):
		rows = [r for r in self.t.get(doctype, []) if self._match(r, filters)]
		if order_by and order_by.startswith("idx"):
			rows = sorted(rows, key=lambda r: r.get("idx") or 0)
		if pluck:
			return [r.get(pluck) for r in rows]
		return [dict(r) for r in rows]

	def get_value(self, doctype, name, fields=None, as_dict=False, **kw):
		row = next((r for r in self.t.get(doctype, []) if r.get("name") == name), None)
		if row is None:
			return None
		if isinstance(fields, (list, tuple)):
			out = {f: row.get(f) for f in fields}
			return out if as_dict else tuple(out.values())
		return row.get(fields)

	def set_value(self, doctype, name, fields, value=None, **kw):
		row = next(r for r in self.t[doctype] if r.get("name") == name)
		row.update(fields if isinstance(fields, dict) else {fields: value})

	def get_doc(self, doctype, name):
		row = next(r for r in self.t[doctype] if r.get("name") == name)
		doc = SimpleNamespace(**row)
		doc.get = lambda k, d=None: getattr(doc, k, d)
		doc.save = lambda **kw: self.saved.append(name)
		return doc

	saved: list = []

	def patches(self):
		self.saved = []
		stack = ExitStack()
		for mod in (story_bake, service_story, schedule):
			stack.enter_context(patch.object(mod, "frappe", self))
		return stack


def world(frames=(("a", "image"), ("b", "video")), overlays=None, baked=None):
	"""One story post SP1 on version V1; ``frames`` = (media name, kind) in order."""
	overlays = overlays or {}
	media_rows = [
		{"name": m, "kind": k, "width": 1080, "height": 1920, "duration_s": 12 if k == "video" else None, "feed_url": f"https://cdn/{m}", "cdn_url": f"https://cdn/{m}"}
		for m, k in frames
	]
	fr = FakeDB(
		**{
			"Social Post": [{"name": "SP1", "studio_channel": "Story", "studio_version": "V1", "status": "Scheduled"}],
			"Studio Version Frame": [
				{"name": f"F{i}", "parent": "V1", "parenttype": "Studio Version", "asset": f"AST{i}", "idx": i,
				 "overlay_text": overlays.get(i, ("", ""))[0], "overlay_small": overlays.get(i, ("", ""))[1]}
				for i in range(1, len(frames) + 1)
			],
			"Studio Asset": [{"name": f"AST{i}", "media": m} for i, (m, _k) in enumerate(frames, 1)],
			"Studio Media": media_rows,
			"Post Asset": [
				{"name": f"PA{i}", "parent": "SP1", "parenttype": "Social Post", "idx": i, "studio_media": m,
				 "url": f"https://cdn/{m}", "media_type": "VIDEO" if k == "video" else "IMAGE",
				 "width": 1080, "height": 1920, "duration_s": 12 if k == "video" else 0,
				 "baked_media": (baked or {}).get(i, ("", ""))[0], "bake_key": (baked or {}).get(i, ("", ""))[1]}
				for i, (m, k) in enumerate(frames, 1)
			],
		}
	)
	return fr


def vid(w=1080, h=1920, d=10, **kw):
	return {"media_type": "VIDEO", "width": w, "height": h, "duration_s": d, "url": "https://x/v.mp4", **kw}


def img(**kw):
	return {"media_type": "IMAGE", "width": 1080, "height": 1350, "duration_s": 0, "url": "https://x/p.jpg", **kw}


class Rules(unittest.TestCase):
	def test_what_needs_a_clip(self):
		self.assertTrue(post_rules.frame_needs_bake("IMAGE"))
		self.assertTrue(post_rules.frame_needs_bake("VIDEO", "a line"))
		self.assertFalse(post_rules.frame_needs_bake("VIDEO"))
		self.assertFalse(post_rules.frame_needs_bake("VIDEO", "   "))

	def test_a_plain_video_story_is_unchanged(self):
		self.assertEqual(post_rules.story_auto_problems([vid(), vid()]), [])

	def test_a_photo_in_a_story_with_a_video_sends_it_by_hand(self):
		out = post_rules.story_auto_problems([vid(), img()])
		self.assertEqual(len(out), 1)
		self.assertFalse(post_rules.is_bake_wait(out[0]), out)  # a refusal, not a wait: the publisher routes it by hand
		self.assertIn("Frame 2", out[0])
		self.assertIn("by hand", out[0])

	def test_a_clip_does_not_make_a_photo_frame_postable(self):
		clip = {"width": 1080, "height": 1920, "duration_s": 5}
		out = post_rules.story_auto_problems([vid(), img(bake_current=True, baked=clip)])
		self.assertEqual(len(out), 1)
		self.assertFalse(post_rules.is_bake_wait(out[0]))

	def test_a_video_with_a_typed_line_waits_until_it_is_rendered(self):
		self.assertTrue(post_rules.is_bake_wait(post_rules.story_auto_problems([vid(overlay_text="سطر")])[0]))
		clip = {"width": 1080, "height": 1920, "duration_s": 10}
		self.assertEqual(post_rules.story_auto_problems([vid(overlay_text="سطر", bake_current=True, baked=clip)]), [])

	def test_a_video_with_a_line_still_needs_to_be_60_s_or_less(self):
		out = post_rules.story_auto_problems([vid(d=75, overlay_text="x")])
		self.assertTrue(any("75 s" in r for r in out))
		self.assertTrue(any(not post_rules.is_bake_wait(r) for r in out))  # refused, not waiting

	def test_a_current_clip_that_is_not_9_16_is_refused(self):
		out = post_rules.story_auto_problems([vid(overlay_text="x", bake_current=True, baked={"width": 1080, "height": 1080, "duration_s": 5}), vid()])
		self.assertTrue(any("not 9:16" in r for r in out))

	def test_a_story_of_photos_only_stays_by_hand(self):
		out = post_rules.story_auto_problems([img(), img()])
		self.assertEqual(len(out), 2)
		self.assertTrue(all("by hand" in r for r in out))
		self.assertFalse(any(post_rules.is_bake_wait(r) for r in out))

	def test_limit_is_still_ten_frames(self):
		out = post_rules.story_auto_problems([vid() for _ in range(11)])
		self.assertTrue(any("at most 10" in r for r in out))

	def test_bake_wait_reason_with_and_without_a_frame_tag(self):
		self.assertTrue(post_rules.is_bake_wait("Waiting for the bake: x"))
		self.assertTrue(post_rules.is_bake_wait("Frame 3: Waiting for the bake: x"))
		self.assertFalse(post_rules.is_bake_wait("Frame 3: The story is 61 s; the limit is 60 s."))

	def test_default_mode_of_a_new_story(self):
		self.assertEqual(post_rules.default_posting_mode("Story", None, story_all_video=True), "By system")
		self.assertEqual(post_rules.default_posting_mode("Story", None, story_all_video=False), "By hand")
		self.assertEqual(post_rules.default_posting_mode("Story", None), "By hand")
		self.assertEqual(post_rules.default_posting_mode("Story", "By hand", story_all_video=True), "By hand")  # a set mode is kept
		self.assertEqual(post_rules.default_posting_mode("Story", "By system", story_all_video=False), "By hand")  # a photo frame wins
		self.assertEqual(post_rules.default_posting_mode("Story", "By system"), "By system")  # frames not known: kept
		self.assertEqual(post_rules.default_posting_mode("Feed static"), "By hand")  # feed rules unchanged
		self.assertEqual(post_rules.default_posting_mode("Feed reel"), "By system")
		self.assertEqual(post_rules.story_mode_for(["IMAGE", "VIDEO"]), "By hand")  # a mixed story goes by hand
		self.assertEqual(post_rules.story_mode_for(["VIDEO", "VIDEO"]), "By system")
		self.assertEqual(post_rules.story_mode_for(["IMAGE", "IMAGE"]), "By hand")
		self.assertEqual(post_rules.story_mode_for([]), "By hand")

	def test_story_mode_guard_turns_a_photo_story_to_hand(self):
		g = post_rules.story_mode_guard
		self.assertEqual(g("Story", "By system", ["VIDEO", "IMAGE"]), "By hand")
		self.assertIsNone(g("Story", "By system", ["VIDEO", "VIDEO"]))
		self.assertIsNone(g("Story", "By system", []))
		self.assertIsNone(g("Story", "By hand", ["IMAGE"]))
		self.assertIsNone(g("Feed static", "By system", ["IMAGE"]))

	def test_a_story_with_a_photo_is_refused_for_the_system(self):
		video = {"media_type": "VIDEO", "width": 1080, "height": 1920, "duration_s": 10}
		photo = {"media_type": "IMAGE", "width": 1080, "height": 1920}
		self.assertEqual(post_rules.story_auto_problems([video, video]), [])
		got = post_rules.story_auto_problems([video, photo])
		self.assertTrue(got and not any(post_rules.is_bake_wait(r) for r in got))


class Keys(unittest.TestCase):
	def test_the_key_follows_source_text_and_renderer(self):
		k = story_bake.bake_key("MED1", "سطر", "صغير")
		self.assertEqual(k, story_bake.bake_key("MED1", "سطر", "صغير"))
		self.assertNotEqual(k, story_bake.bake_key("MED2", "سطر", "صغير"))  # another source file
		self.assertNotEqual(k, story_bake.bake_key("MED1", "سطر ثاني", "صغير"))  # another main line
		self.assertNotEqual(k, story_bake.bake_key("MED1", "سطر", "صغير تاني"))  # another small line
		self.assertNotEqual(k, story_bake.bake_key("MED1", "سطر", ""))
		self.assertNotEqual(k, story_bake.bake_key("MED1", "سطر", "صغير", renderer="9"))  # a new look re-renders everything

	def test_spacing_alone_does_not_change_the_key(self):
		self.assertEqual(story_bake.bake_key("M", " سطر   كده "), story_bake.bake_key("M", "سطر كده"))
		self.assertEqual(story_bake.bake_key("M", None), story_bake.bake_key("M", ""))

	def test_split_frames_takes_ids_or_objects(self):
		ids, lines = story_bake.split_frames(["A1", {"asset": "A2", "overlay_text": " x  y ", "overlay_small": "z"}])
		self.assertEqual(ids, ["A1", "A2"])
		self.assertEqual(lines, [{"overlay_text": "", "overlay_small": ""}, {"overlay_text": "x y", "overlay_small": "z"}])

	def test_pair_matches_rows_to_frames_by_media_in_order(self):
		frames = [{"media": "a"}, {"media": "b"}, {"media": "a"}]
		rows = [{"studio_media": "a", "n": 1}, {"studio_media": "a", "n": 2}, {"studio_media": "z", "n": 3}]
		got = story_bake.pair(frames, rows)
		self.assertIs(got[0][0], frames[0])
		self.assertIs(got[1][0], frames[2])  # the second 'a' row takes the second 'a' frame
		self.assertIsNone(got[2][0])

	def test_only_a_clip_under_the_current_key_is_current(self):
		row = {"baked_media": "M9", "bake_key": "k1"}
		self.assertTrue(story_bake.is_current(row, "k1"))
		self.assertFalse(story_bake.is_current(row, "k2"))
		self.assertFalse(story_bake.is_current({"baked_media": "", "bake_key": "k1"}, "k1"))
		self.assertFalse(story_bake.is_current(row, None))


class Specs(unittest.TestCase):
	def test_specs_carry_lines_key_and_currency(self):
		key2 = story_bake.bake_key("b", "سطر", "")
		fr = world(overlays={2: ("سطر", "")}, baked={2: ("CLIP2", key2)})
		with fr.patches():
			specs = story_bake.frame_specs("SP1")
		self.assertEqual([s["position"] for s in specs], [1, 2])
		self.assertEqual(specs[0]["key"], story_bake.bake_key("a", "", ""))  # a photo: always a clip
		self.assertFalse(specs[0]["current"])
		self.assertEqual(specs[1]["key"], key2)
		self.assertTrue(specs[1]["current"])

	def test_a_video_without_a_line_needs_no_clip(self):
		fr = world(frames=(("a", "video"),))
		with fr.patches():
			self.assertIsNone(story_bake.frame_specs("SP1")[0]["key"])

	def test_changing_the_line_makes_the_stored_clip_stale_and_clearing_removes_it(self):
		old_key = story_bake.bake_key("b", "قديم", "")
		fr = world(overlays={2: ("جديد", "")}, baked={2: ("CLIP2", old_key)})
		with fr.patches():
			self.assertFalse(story_bake.frame_specs("SP1")[1]["current"])
			self.assertEqual(story_bake.clear_stale("V1"), 1)
		pa = {r["name"]: r for r in fr.t["Post Asset"]}
		self.assertEqual((pa["PA2"]["baked_media"], pa["PA2"]["bake_key"]), ("", ""))

	def test_clearing_keeps_a_current_clip(self):
		key = story_bake.bake_key("b", "سطر", "")
		fr = world(overlays={2: ("سطر", "")}, baked={2: ("CLIP2", key)})
		with fr.patches():
			self.assertEqual(story_bake.clear_stale("V1"), 0)
		self.assertEqual(fr.t["Post Asset"][1]["baked_media"], "CLIP2")

	def test_changing_the_source_file_makes_the_clip_stale(self):
		old_key = story_bake.bake_key("OLDMEDIA", "", "")
		fr = world(baked={1: ("CLIP1", old_key)})
		with fr.patches():
			self.assertFalse(story_bake.frame_specs("SP1")[0]["current"])

	def test_story_problems_waits_then_passes_once_the_clip_is_filed(self):
		fr = world(frames=(("a", "video"), ("b", "video")), overlays={1: ("سطر", "")})
		with fr.patches():
			out = schedule.story_problems(["SP1"])
			self.assertEqual(len(out["SP1"]), 1)
			self.assertTrue(post_rules.is_bake_wait(out["SP1"][0]))
			refused, waiting = schedule.split_story_problems(out)
			self.assertEqual((refused, list(waiting)), ({}, ["SP1"]))
			fr.t["Studio Media"].append({"name": "CLIP1", "kind": "video", "width": 1080, "height": 1920, "duration_s": 5, "feed_url": "https://cdn/clip1.mp4", "cdn_url": "https://cdn/clip1.mp4"})
			fr.t["Post Asset"][0].update(baked_media="CLIP1", bake_key=story_bake.bake_key("a", "سطر", ""))
			self.assertEqual(schedule.story_problems(["SP1"]), {})

	def test_a_story_with_a_photo_is_refused_not_waiting(self):
		fr = world(frames=(("a", "image"), ("b", "video")))
		with fr.patches():
			refused, waiting = schedule.split_story_problems(schedule.story_problems(["SP1"]))
		self.assertEqual((list(refused), waiting), (["SP1"], {}))

	def test_a_story_of_photos_only_is_refused_not_waiting(self):
		fr = world(frames=(("a", "image"), ("b", "image")))
		with fr.patches():
			refused, waiting = schedule.split_story_problems(schedule.story_problems(["SP1"]))
		self.assertEqual((list(refused), waiting), (["SP1"], {}))

	def test_attach_gives_each_asset_its_current_clip_url(self):
		key = story_bake.bake_key("a", "", "")
		fr = world(baked={1: ("CLIP1", key)})
		fr.t["Studio Media"].append({"name": "CLIP1", "kind": "video", "width": 1080, "height": 1920, "duration_s": 5, "feed_url": "https://cdn/clip1.mp4", "cdn_url": "https://cdn/c.mp4"})
		doc = SimpleNamespace(name="SP1", assets=[SimpleNamespace(name="PA1"), SimpleNamespace(name="PA2")])
		with fr.patches():
			story_bake.attach_baked(doc)
		self.assertEqual(doc.assets[0].baked_url, "https://cdn/clip1.mp4")
		self.assertIsNone(doc.assets[1].baked_url)


class Planning(unittest.TestCase):
	ROW = {"name": "S1", "studio_channel": "Story", "posting_mode": "By system", "slot_time": NOW}

	def test_a_waiting_story_is_neither_posted_nor_sent_to_hand(self):
		plan = schedule.plan_tick([self.ROW], [], NOW, 3, asset_types={"S1": "VIDEO"}, story_waiting={"S1"})
		self.assertEqual((plan["post"], plan["hand"], plan["miss"]), ([], [], []))

	def test_a_waiting_story_is_missed_when_its_window_is_over(self):
		from datetime import timedelta

		late = dict(self.ROW, slot_time=NOW - timedelta(hours=10))
		plan = schedule.plan_tick([late], [], NOW, 3, asset_types={"S1": "VIDEO"}, story_waiting={"S1"})
		self.assertEqual(plan["miss"], ["S1"])


class Publishing(tp.PublishPostBase):
	def test_waiting_for_the_bake_leaves_the_story_scheduled_and_not_by_hand(self):
		self.doc.post_type = "Story"
		with patch.object(schedule, "story_problems", return_value={"SP-1": ["Frame 2: Waiting for the bake: this frame has a photo, so it is rendered into a clip first."]}), patch.object(
			schedule, "route_story_to_hand"
		) as route:
			pub.publish_post("SP-1")
		route.assert_not_called()
		self.ig.assert_not_called()
		self.assertNotIn("Publishing", self.statuses())

	def test_a_refusal_next_to_a_wait_still_goes_by_hand(self):
		self.doc.post_type = "Story"
		with patch.object(schedule, "story_problems", return_value={"SP-1": ["Frame 1: Waiting for the bake: x", "Frame 2: The story is 61 s; the limit is 60 s."]}), patch.object(
			schedule, "route_story_to_hand"
		) as route:
			pub.publish_post("SP-1")
		route.assert_called_once()

	def test_the_clip_is_posted_instead_of_the_file(self):
		doc = SimpleNamespace(ai_label=0)
		asset = SimpleNamespace(media_type="IMAGE", url="https://x/p.jpg", baked_url="https://cdn/clip.mp4")
		self.assertEqual(pub.build_story_frame_params(doc, asset), {"media_type": "STORIES", "video_url": "https://cdn/clip.mp4"})
		plain = SimpleNamespace(media_type="IMAGE", url="https://x/p.jpg")
		self.assertEqual(pub.build_story_frame_params(doc, plain), {"media_type": "STORIES", "image_url": "https://x/p.jpg"})
		video = SimpleNamespace(media_type="VIDEO", url="https://x/v.mp4", baked_url=None)
		self.assertEqual(pub.build_story_frame_params(doc, video), {"media_type": "STORIES", "video_url": "https://x/v.mp4"})


class Notes(unittest.TestCase):
	NOTE = (
		"Raw frames. Download each one, type the line in Instagram's own text (casual, any colour), add the sticker, post in this order.\n"
		"1. Type: «بجد عايزين نعرف: مين بيفضّي البرطمان في طبق؟»  ·  Sticker: poll: أنا / مستحيل\n"
		"2. Type: «بص على اللمعة دي», smaller line: «حشوات معمولة بفاكهة حقيقية» · Missed 2026-12-05; re-slotted 8 Dec.\n"
		"3. Customer review screenshot (as it is). Add the WhatsApp link sticker on it: اطلب على واتساب\n"
		"4. Customer review screenshot (as it is)\n"
		"Still on the shot list: not a frame line. Line ready for it: «لا يتقرا»"
	)

	def test_each_numbered_line_is_read(self):
		got = {r["position"]: r for r in story_note.parse(self.NOTE)}
		self.assertEqual(sorted(got), [1, 2, 3, 4])
		self.assertEqual(got[1]["overlay_text"], "بجد عايزين نعرف: مين بيفضّي البرطمان في طبق؟")
		self.assertEqual(got[1]["overlay_small"], "")
		self.assertEqual((got[1]["sticker"], got[1]["link"]), ("poll: أنا / مستحيل", ""))
		self.assertEqual(got[2]["overlay_text"], "بص على اللمعة دي")
		self.assertEqual(got[2]["overlay_small"], "حشوات معمولة بفاكهة حقيقية")
		self.assertEqual(got[2]["sticker"], "")  # the missed-slot trail is not a sticker
		self.assertEqual((got[3]["overlay_text"], got[3]["sticker"], got[3]["link"]), ("", "", "اطلب على واتساب"))
		self.assertEqual((got[4]["overlay_text"], got[4]["sticker"]), ("", ""))

	def test_nothing_in_a_note_with_no_frame_lines(self):
		self.assertEqual(story_note.parse("Not a story to post. These frames were replaced."), [])
		self.assertEqual(story_note.parse(None), [])

	def test_a_small_line_without_a_main_line_is_dropped(self):
		self.assertEqual(story_note.parse("1. smaller line: «x»")[0]["overlay_small"], "")


class OverlayJob(unittest.TestCase):
	def post(self, note, frames):
		return {"name": "SP1", "title": "t", "studio_version": "V1", "studio_note": note, "frames": frames}

	def frames(self, *have):
		return [{"name": f"F{i}", "media": f"m{i}", "overlay_text": t, "overlay_small": s} for i, (t, s) in enumerate(have, 1)]

	def test_plan_sets_lines_and_counts_dropped_stickers(self):
		items, counts = story_overlay_job._plan(
			[self.post(Notes.NOTE, self.frames(("", ""), ("", ""), ("", ""), ("", "")))], overwrite=False
		)
		self.assertEqual([i["id"] for i in items], ["SP1#1", "SP1#2", "SP1#3"])
		self.assertEqual(items[1]["changes"][1]["now"], "حشوات معمولة بفاكهة حقيقية")
		self.assertEqual((items[2]["changes"][0]["now"], items[2]["link_line"]), ("اطلب على واتساب", "main"))
		self.assertEqual(items[0]["sticker"], "poll: أنا / مستحيل")
		self.assertEqual(counts["stickers_dropped"], 1)  # the poll; the WhatsApp link on a screenshot is baked
		self.assertEqual(counts["frames"], 3)  # frame 3 (a screenshot) now carries the link as its line
		self.assertEqual(counts["links_baked"], 1)

	def test_a_frame_with_a_line_is_kept_unless_overwrite(self):
		have = self.frames(("يدوي", ""), ("", ""), ("", ""), ("", ""))
		items, counts = story_overlay_job._plan([self.post(Notes.NOTE, have)], overwrite=False)
		self.assertEqual([i["id"] for i in items], ["SP1#2", "SP1#3"])
		self.assertEqual(counts["kept"], 1)
		items, _ = story_overlay_job._plan([self.post(Notes.NOTE, have)], overwrite=True)
		self.assertEqual([i["id"] for i in items], ["SP1#1", "SP1#2", "SP1#3"])

	def test_the_same_line_is_unchanged_and_a_line_without_a_frame_is_counted(self):
		have = self.frames(("بجد عايزين نعرف: مين بيفضّي البرطمان في طبق؟", ""))
		items, counts = story_overlay_job._plan([self.post(Notes.NOTE, have)], overwrite=False)
		self.assertEqual(items, [])
		self.assertEqual((counts["unchanged"], counts["lines_without_frame"]), (1, 3))

	def post_note(self, note, n=1):
		return story_overlay_job._plan([self.post(note, self.frames(*[("", "")] * n))], overwrite=False)

	def test_a_link_sticker_becomes_the_small_line_under_a_main_line(self):
		items, counts = self.post_note("1. Type: «سطر»  ·  Sticker: link: اطلب على واتساب")
		self.assertEqual([c["now"] for c in items[0]["changes"]], ["سطر", "اطلب على واتساب"])
		self.assertEqual((items[0]["link_line"], items[0]["sticker"], counts["links_baked"], counts["stickers_dropped"]), ("small", None, 1, 0))

	def test_a_link_sticker_on_a_screenshot_becomes_its_main_line(self):
		items, _ = self.post_note("1. Customer review screenshot (as it is). Add the WhatsApp link sticker on it: اطلب على واتساب")
		self.assertEqual([c["now"] for c in items[0]["changes"]], ["اطلب على واتساب", None])
		self.assertEqual(items[0]["link_line"], "main")
		items, _ = self.post_note("1. Customer review screenshot (as it is)\n2. Type: «سطر»  ·  Sticker: link: اطلب على واتساب", 2)
		self.assertEqual([i["id"] for i in items], ["SP1#2"])

	def test_a_frame_that_already_has_both_lines_cannot_take_the_link(self):
		items, counts = self.post_note("1. Type: «سطر», smaller line: «صغير»  ·  Sticker: link: اطلب على واتساب")
		self.assertEqual([c["now"] for c in items[0]["changes"]], ["سطر", "صغير"])
		self.assertEqual((items[0]["link_line"], items[0]["link"], counts["links_dropped"], counts["links_baked"]), ("dropped", "اطلب على واتساب", 1, 0))

	def test_polls_questions_quizzes_and_sliders_are_still_dropped(self):
		for st in ("poll: أ / ب", "question: اكتب", "quiz: 5 / 7", "slider: 🤤"):
			items, counts = self.post_note(f"1. Type: «سطر»  ·  Sticker: {st}")
			self.assertEqual((items[0]["changes"][1]["now"], items[0]["sticker"], counts["stickers_dropped"]), (None, st, 1))

	def test_the_link_is_first_fill_content_and_keeps_an_approved_post_approved(self):
		# the lines (link included) are written like any first fill, so sync_posts restamps instead of reverting
		fr = world(frames=(("a", "image"),))
		fr.t["Social Post"][0].update(studio_note="1. Customer review screenshot (as it is). Add the WhatsApp link sticker on it: اطلب على واتساب", title="t", approval_hash="OLD", status="Scheduled")
		from jarz_social.services.studio.publish import checks

		hashes = {"": "OLD", None: "NEW"}
		with fr.patches(), patch.object(story_overlay_job, "frappe", fr), patch.object(
			checks, "recompute_hash", side_effect=lambda doc, story_lines=None: hashes[story_lines]
		):
			story_overlay_job.run(False, post_ids=["SP1"])
		self.assertEqual(fr.t["Studio Version Frame"][0]["overlay_text"], "اطلب على واتساب")
		self.assertEqual(fr.t["Social Post"][0]["approval_hash"], "NEW")
		self.assertEqual(fr.saved, [])

	def test_run_writes_only_on_apply_and_clears_stale_clips(self):
		fr = world(frames=(("a", "video"), ("b", "video")))
		fr.t["Social Post"][0].update(studio_note="1. Type: «واحد»\n2. Type: «اتنين», smaller line: «صغير»", title="t")
		fr.t["Post Asset"][0].update(baked_media="OLD", bake_key="old")
		with fr.patches(), patch.object(story_overlay_job, "frappe", fr), patch.object(story_bake, "sync_posts", return_value={}):
			dry = story_overlay_job.run(True, post_ids=["SP1"])
			self.assertEqual(len(dry["items"]), 2)
			self.assertFalse(fr.t["Studio Version Frame"][0]["overlay_text"])
			done = story_overlay_job.run(False, post_ids=["SP1"])
		self.assertEqual(len(done["items"]), 2)
		self.assertEqual(fr.t["Studio Version Frame"][0]["overlay_text"], "واحد")
		self.assertEqual(fr.t["Studio Version Frame"][1]["overlay_small"], "صغير")
		self.assertEqual(fr.t["Post Asset"][0]["baked_media"], "")  # the clip made under no line is stale now
		self.assertNotIn("frame", done["items"][0])

	def test_the_job_is_registered_with_words_and_a_cap(self):
		from jarz_social.services.studio import data_jobs

		job = data_jobs.get("story_overlay_from_notes")
		self.assertEqual(job.apply_policy, data_jobs.BOT_AFTER_PREVIEW)
		self.assertTrue(job.title() and job.description())
		self.assertEqual(set(job.params), {"days", "overwrite", "post_ids"})


class Writes(unittest.TestCase):
	def run_with(self, fr, fn, *a):
		with fr.patches(), patch.object(service_story, "post_get", side_effect=lambda pid: {"id": pid}), patch.object(
			story_bake, "sync_posts", return_value={"restamped": [], "reverted": []}
		):
			return fn(*a)

	def test_overlay_set_writes_the_lines_and_clears_a_clip_made_under_other_lines(self):
		key = story_bake.bake_key("b", "قديم", "")
		fr = world(overlays={2: ("قديم", "")}, baked={2: ("CLIP2", key)})
		self.run_with(fr, service_story.overlay_set, "SP1", 2, "  جديد   سطر ", "صغير")
		self.assertEqual(fr.t["Studio Version Frame"][1]["overlay_text"], "جديد سطر")
		self.assertEqual(fr.t["Studio Version Frame"][1]["overlay_small"], "صغير")
		self.assertEqual(fr.t["Post Asset"][1]["baked_media"], "")

	def test_overlay_set_with_the_same_lines_is_already_done(self):
		fr = world(overlays={1: ("سطر", "")})
		with self.assertRaises(StudioAlreadyDoneError):
			self.run_with(fr, service_story.overlay_set, "SP1", 1, "سطر", None)

	def test_overlay_set_refuses_a_small_line_alone_a_bad_position_and_a_hand_post_of_another_channel(self):
		fr = world()
		with self.assertRaises(StudioValidationError):
			self.run_with(fr, service_story.overlay_set, "SP1", 1, "", "صغير")
		with self.assertRaises(StudioValidationError):
			self.run_with(fr, service_story.overlay_set, "SP1", 9, "x", None)
		fr.t["Social Post"][0]["studio_channel"] = "Feed reel"
		with self.assertRaises(Exception):
			self.run_with(fr, service_story.overlay_set, "SP1", 1, "x", None)

	def test_overlay_set_clears_the_lines(self):
		fr = world(overlays={1: ("سطر", "صغير")})
		self.run_with(fr, service_story.overlay_set, "SP1", 1, "", "")
		self.assertFalse(fr.t["Studio Version Frame"][0]["overlay_text"])
		self.assertFalse(fr.t["Studio Version Frame"][0]["overlay_small"])

	def test_bake_set_files_the_clip_under_the_current_key(self):
		fr = world()
		key = story_bake.bake_key("a", "", "")
		fr.t["Studio Media"].append({"name": "CLIP1", "kind": "video", "width": 1080, "height": 1920, "duration_s": 5})
		self.run_with(fr, service_story.bake_set, "SP1", 1, "CLIP1", key)
		self.assertEqual((fr.t["Post Asset"][0]["baked_media"], fr.t["Post Asset"][0]["bake_key"]), ("CLIP1", key))
		with self.assertRaises(StudioAlreadyDoneError):  # the same call again
			self.run_with(fr, service_story.bake_set, "SP1", 1, "CLIP1", key)

	def test_bake_set_with_an_old_key_is_stale_and_writes_nothing(self):
		fr = world(overlays={2: ("جديد", "")})
		fr.t["Studio Media"].append({"name": "CLIP2", "kind": "video", "width": 1080, "height": 1920, "duration_s": 12})
		with self.assertRaises(StudioStaleError):
			self.run_with(fr, service_story.bake_set, "SP1", 2, "CLIP2", story_bake.bake_key("b", "قديم", ""))
		self.assertFalse(fr.t["Post Asset"][1]["baked_media"])

	def test_bake_set_refuses_a_frame_that_needs_no_clip_a_photo_file_and_a_wrong_shape(self):
		fr = world(frames=(("a", "video"), ("b", "image")))
		fr.t["Studio Media"] += [
			{"name": "OK", "kind": "video", "width": 1080, "height": 1920, "duration_s": 5},
			{"name": "PHOTO", "kind": "image", "width": 1080, "height": 1920, "duration_s": None},
			{"name": "SQUARE", "kind": "video", "width": 1080, "height": 1080, "duration_s": 5},
		]
		with self.assertRaises(StudioValidationError):  # a plain video frame is posted as it is
			self.run_with(fr, service_story.bake_set, "SP1", 1, "OK", "whatever")
		key = story_bake.bake_key("b", "", "")
		with self.assertRaises(StudioValidationError):
			self.run_with(fr, service_story.bake_set, "SP1", 2, "PHOTO", key)
		with self.assertRaises(StudioValidationError):
			self.run_with(fr, service_story.bake_set, "SP1", 2, "SQUARE", key)
		self.assertFalse(fr.t["Post Asset"][1]["baked_media"])

	def test_bake_set_probes_a_newly_uploaded_clip_when_dimensions_are_zero(self):
		fr = world()
		key = story_bake.bake_key("a", "", "")
		fr.t["Studio Media"].append(
			{"name": "CLIP_NEW", "kind": "video", "width": 0, "height": 0, "duration_s": 0, "cdn_url": "https://cdn/clip.mp4"}
		)
		with patch("jarz_social.services.media_probe.probe_video", return_value={"ok": True, "width": 1080, "height": 1920, "duration_s": 5.0}) as probe:
			self.run_with(fr, service_story.bake_set, "SP1", 1, "CLIP_NEW", key)
		probe.assert_called_once_with("https://cdn/clip.mp4")
		clip = next(m for m in fr.t["Studio Media"] if m["name"] == "CLIP_NEW")
		self.assertEqual((clip["width"], clip["height"], clip["duration_s"]), (1080, 1920, 5.0))
		self.assertEqual((fr.t["Post Asset"][0]["baked_media"], fr.t["Post Asset"][0]["bake_key"]), ("CLIP_NEW", key))

	def test_bake_set_refuses_when_probe_fails_on_unknown_dimensions(self):
		fr = world()
		key = story_bake.bake_key("a", "", "")
		fr.t["Studio Media"].append(
			{"name": "CLIP_BAD", "kind": "video", "width": 0, "height": 0, "duration_s": 0, "cdn_url": "https://cdn/bad.mp4"}
		)
		with patch("jarz_social.services.media_probe.probe_video", return_value={"ok": False, "error": "timeout"}):
			with self.assertRaises(StudioValidationError):
				self.run_with(fr, service_story.bake_set, "SP1", 1, "CLIP_BAD", key)
		self.assertFalse(fr.t["Post Asset"][0]["baked_media"])

	def test_complete_upload_row_without_dimensions_passes_bake_set_and_story_problems(self):
		fr = world(frames=(("a", "video"), ("b", "video")), overlays={1: ("سطر", "")})
		key = story_bake.bake_key("a", "سطر", "")
		fr.t["Studio Media"].append(
			{"name": "CLIP_UPLOADED", "kind": "video", "cdn_url": "https://cdn/uploaded.mp4"}
		)
		with fr.patches(), patch.object(service_story, "post_get", side_effect=lambda pid: {"id": pid}), patch.object(
			story_bake, "sync_posts", return_value={"restamped": [], "reverted": []}
		), patch(
			"jarz_social.services.media_probe.probe_video",
			return_value={"ok": True, "width": 1080, "height": 1920, "duration_s": 5.0},
		):
			service_story.bake_set("SP1", 1, "CLIP_UPLOADED", key)
			self.assertEqual(schedule.story_problems(["SP1"]), {})

	def test_story_problems_probes_baked_clip_when_dimensions_are_missing(self):
		key = story_bake.bake_key("a", "سطر", "")
		fr = world(frames=(("a", "video"), ("b", "video")), overlays={1: ("سطر", "")}, baked={1: ("CLIP_RAW", key)})
		fr.t["Studio Media"].append(
			{"name": "CLIP_RAW", "kind": "video", "width": 0, "height": 0, "duration_s": 0, "cdn_url": "https://cdn/raw.mp4"}
		)
		with fr.patches(), patch(
			"jarz_social.services.media_probe.probe_video",
			return_value={"ok": True, "width": 1080, "height": 1920, "duration_s": 5.0},
		) as probe:
			self.assertEqual(schedule.story_problems(["SP1"]), {})
		probe.assert_called_once_with("https://cdn/raw.mp4")


class Approval(unittest.TestCase):
	"""A line edited after approval needs approval again; the job's first fill does not un-approve."""

	def test_the_digest_is_empty_without_lines_so_old_hashes_stay(self):
		from jarz_social.jarz_social.doctype.social_post import social_post_logic as logic

		fr = world()
		with fr.patches():
			self.assertEqual(story_bake.lines_digest("V1"), "")
		base = {"post_type": "Story", "caption": "c", "studio_version": "V1"}
		self.assertEqual(logic.compute_content_hash({**base, "story_lines": ""}, ["u"]), logic.compute_content_hash(base, ["u"]))

	def test_a_line_changes_the_digest_and_the_hash(self):
		from jarz_social.jarz_social.doctype.social_post import social_post_logic as logic

		a, b, c = world(overlays={1: ("سطر", "")}), world(overlays={1: ("سطر ثاني", "")}), world(overlays={1: ("سطر", "صغير")})
		got = []
		for fr in (a, b, c):
			with fr.patches():
				got.append(story_bake.lines_digest("V1"))
		self.assertEqual(len(set(got)), 3)
		base = {"post_type": "Story", "studio_version": "V1"}
		approved = logic.compute_content_hash({**base, "story_lines": got[0]}, ["u"])
		changed = logic.compute_content_hash({**base, "story_lines": got[1]}, ["u"])
		self.assertTrue(logic.needs_revert("Scheduled", changed, approved))
		self.assertFalse(logic.needs_revert("Scheduled", approved, approved))

	def post_world(self, lines, status="Scheduled", approved=True):
		fr = world(overlays=lines)
		fr.t["Social Post"][0].update(status=status, approval_hash="OLD" if approved else None)
		return fr

	def test_a_first_fill_restamps_an_approved_post(self):
		from jarz_social.services.studio.publish import checks

		fr = self.post_world({1: ("سطر", "")})
		fr.db.set_value = lambda *a, **k: FakeDB.set_value(fr, *a, **k)
		hashes = {"": "OLD", None: "NEW"}
		with fr.patches(), patch.object(checks, "recompute_hash", side_effect=lambda doc, story_lines=None: hashes[story_lines]):
			out = story_bake.sync_posts("V1", "", first_fill=True)
		self.assertEqual(out, {"restamped": ["SP1"], "reverted": []})
		self.assertEqual((fr.t["Social Post"][0]["approval_hash"], fr.t["Social Post"][0]["content_hash"]), ("NEW", "NEW"))
		self.assertEqual(fr.saved, [])  # nothing was saved: the post stays Scheduled

	def test_a_first_fill_leaves_an_unapproved_post_alone(self):
		from jarz_social.services.studio.publish import checks

		fr = self.post_world({1: ("سطر", "")}, approved=False)
		with fr.patches(), patch.object(checks, "recompute_hash", return_value="X"):
			self.assertEqual(story_bake.sync_posts("V1", "", first_fill=True), {"restamped": [], "reverted": []})
		self.assertEqual(fr.saved, [])

	def test_an_edit_after_the_first_fill_saves_the_post_so_it_goes_back_for_approval(self):
		fr = self.post_world({1: ("سطر جديد", "")})
		old = story_bake.bake_key("x")  # any digest unlike the current one
		with fr.patches():
			out = story_bake.sync_posts("V1", old)
		self.assertEqual(out, {"restamped": [], "reverted": ["SP1"]})
		self.assertEqual(fr.saved, ["SP1"])

	def test_an_overwrite_of_existing_lines_is_not_a_first_fill(self):
		fr = self.post_world({1: ("سطر جديد", "")})
		with fr.patches():
			out = story_bake.sync_posts("V1", "someolddigest", first_fill=True)
		self.assertEqual(out["reverted"], ["SP1"])

	def test_no_change_touches_nothing_and_drafts_and_published_posts_are_skipped(self):
		fr = self.post_world({})
		with fr.patches():
			self.assertEqual(story_bake.sync_posts("V1", ""), {"restamped": [], "reverted": []})
		fr = self.post_world({1: ("x", "")}, status="Draft")
		with fr.patches():
			self.assertEqual(story_bake.sync_posts("V1", "old")["reverted"], [])

	def test_overlay_set_and_the_job_ask_for_the_sync(self):
		fr = world()
		with fr.patches(), patch.object(service_story, "post_get", return_value={}), patch.object(
			story_bake, "sync_posts", return_value={}
		) as sync:
			service_story.overlay_set("SP1", 1, "سطر", None)
		self.assertEqual(sync.call_args.args, ("V1", ""))
		self.assertFalse(sync.call_args.kwargs.get("first_fill"))
		fr = world(frames=(("a", "video"),))
		fr.t["Social Post"][0].update(studio_note="1. Type: «واحد»", title="t")
		with fr.patches(), patch.object(story_overlay_job, "frappe", fr), patch.object(story_bake, "sync_posts", return_value={}) as sync:
			story_overlay_job.run(False, post_ids=["SP1"])
		self.assertEqual((sync.call_args.args, sync.call_args.kwargs), (("V1", ""), {"first_fill": True}))

	def test_recompute_hash_includes_the_lines_of_a_story_only(self):
		from jarz_social.services.studio.publish import checks

		fr = world(overlays={1: ("سطر", "")})
		doc = SimpleNamespace(post_type="Story", studio_version="V1", assets=[], slot_time=None)
		doc.get = lambda k, d=None: getattr(doc, k, d)
		with fr.patches():
			with_lines = checks.recompute_hash(doc)
			without = checks.recompute_hash(doc, story_lines="")
			self.assertNotEqual(with_lines, without)
			doc.post_type = "Image"  # a non-story ignores the lines
			with_lines_image = checks.recompute_hash(doc)
		with world().patches():
			self.assertEqual(checks.recompute_hash(doc), with_lines_image)


class Schema(unittest.TestCase):
	"""The fields exist on the doctypes (``bench migrate`` adds the columns on release) and in the contract."""

	def fields(self, rel):
		doc = json.loads((APP / rel).read_text(encoding="utf-8"))
		return {f["fieldname"]: f for f in doc["fields"]}, doc["field_order"]

	def test_post_asset_has_the_clip_fields(self):
		fields, order = self.fields("jarz_social/doctype/post_asset/post_asset.json")
		self.assertEqual((fields["baked_media"]["fieldtype"], fields["baked_media"]["options"]), ("Link", "Studio Media"))
		self.assertEqual(fields["bake_key"]["fieldtype"], "Data")
		self.assertEqual(sorted(set(order)), sorted(order))
		self.assertTrue({"baked_media", "bake_key"} <= set(order))

	def test_the_frame_has_the_lines(self):
		fields, order = self.fields("jarz_studio/doctype/studio_version_frame/studio_version_frame.json")
		self.assertEqual(fields["overlay_text"]["fieldtype"], "Small Text")
		self.assertEqual(fields["overlay_small"]["fieldtype"], "Small Text")
		self.assertTrue({"overlay_text", "overlay_small"} <= set(order))

	def test_a_clip_is_a_media_the_library_will_not_delete(self):
		from jarz_social.services.studio import media

		self.assertIn(("Post Asset", "baked_media"), media.REFERENCED_BY)

	def test_every_field_in_a_field_order_has_a_definition(self):
		for rel in ("jarz_social/doctype/post_asset/post_asset.json", "jarz_studio/doctype/studio_version_frame/studio_version_frame.json"):
			fields, order = self.fields(rel)
			self.assertEqual(set(order), set(fields), rel)

	def test_the_frame_wire_carries_the_lines_and_the_key(self):
		from jarz_social.services.studio.wire import version as version_wire

		rows = [{"name": "F1", "asset": "A1", "idx": 1, "overlay_text": "سطر", "overlay_small": None}]
		out = version_wire.story_frames(rows, {"A1": {"name": "A1", "title": "t", "kind": "k", "media": None}}, {}, {}, MagicMock(key=lambda x: None))
		self.assertEqual((out[0]["overlay_text"], out[0]["overlay_small"], out[0]["bake_key"], out[0]["baked"]), ("سطر", None, None, None))

	def test_line_endings_of_the_edited_files_are_not_mixed(self):
		for rel in ("services/publisher.py", "services/studio/publish/schedule.py", "services/studio/wire/version.py", "services/studio/words/en.py", "services/studio/words/ar.py"):
			raw = (APP / rel).read_bytes()
			crlf = raw.count(b"\r\n")
			lf = raw.count(b"\n") - crlf
			self.assertTrue(crlf == 0 or lf == 0, f"{rel}: {crlf} CRLF and {lf} LF")
