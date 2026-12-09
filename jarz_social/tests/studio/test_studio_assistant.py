"""The Studio voice assistant, phase 1 (no bench, no network: Anthropic and Gemini are never called).

Layers: the flat schema, the role gate of every kind, interpret (model output mocked) into drafts, confirm through the REAL
Studio endpoints over the in-memory site and through a fake registry (partial failures), own-only conversations, the
Gemini hedged race (the network call replaced), the read-only tool loop and the deterministic briefing.
Run: ``python -m pytest jarz_social/tests/studio/test_studio_assistant.py`` from the app folder.
"""

from __future__ import annotations

import json
import time
import unittest
from datetime import date, datetime
from types import SimpleNamespace
from unittest import mock

import frappe

from jarz_social.api.studio import assistant as api
from jarz_social.services.studio_assistant import ask as ask_mod
from jarz_social.services.studio_assistant import briefing as briefing_mod
from jarz_social.services.studio_assistant import catalog, core, draft, lines, threads, transcribe
from jarz_social.services.studio_assistant import schema as sc
from jarz_social.tests.studio import _stub
from jarz_social.tests.studio._seed_shoots import CREATOR, FOUNDER, LEAD, SERVICE, STORY, UPLOADER
from jarz_social.tests.studio._seed_shoots import Base as ShootsBase

_stub.NAME_PREFIX["Studio Assistant Request"] = "SAR-2026"
SETTINGS = {"anthropic_api_key": "sk-ant-test-key-0000", "gemini_api_key": "AIzaTestKey000000", "draft_model": "claude-sonnet-5-5", "transcription_model": ""}
JPEG = b"\xff\xd8\xff\xe0" + b"0" * 64
B64_JPEG = __import__("base64").b64encode(JPEG).decode()


def act(kind, **fields):
	"""One flat model action with every field of the schema present (not said = empty)."""
	base = {}
	for name, spec in sc._ITEM["properties"].items():
		kind_ = spec.get("type")
		base[name] = [] if kind_ == "array" else (0 if kind_ == "number" else (False if kind_ == "boolean" else ""))
	base.update(kind=kind, confidence="high")
	base.update(fields)
	return base


def model_says(*actions):
	return {"data": {"actions": list(actions)}, "latency_ms": 12, "input_tokens": 100, "output_tokens": 20}


class AssistantBase(ShootsBase):
	def setUp(self):
		super().setUp()
		for row in self.site.rows("Studio Person"):
			row["enabled"] = 1
		s = self.site
		s.add("Studio Flavour", name="mango-cheesecake", flavour_id="mango-cheesecake", flavour_name="Mango Cheesecake", status="live", archived=0, name_keywords="مانجو, مانجا")
		s.add("Studio Flavour", name="tiramisu", flavour_id="tiramisu", flavour_name="Tiramisu", status="live", archived=0)
		self.site.children["Studio Idea"] = {"flavours": "Studio Flavour Ref"}
		for patcher in (
			mock.patch.object(core, "read_settings", return_value=dict(SETTINGS)),
			mock.patch.object(core, "attach", return_value="/private/files/x"),
		):
			patcher.start()
			self.addCleanup(patcher.stop)
		self.claude = mock.patch.object(core, "call_claude", return_value=model_says(act("unsupported")))
		self.claude_mock = self.claude.start()
		self.addCleanup(self.claude.stop)

	def user(self, role):
		self.as_(role)

	def say(self, *actions):
		self.claude_mock.return_value = model_says(*actions)

	def interpret(self, text="كلام", **kw):
		out = api.interpret(text=text, **kw)
		self.assertIsNotNone(out, self.site.error)
		return out

	def request_row(self, name):
		return self.site.row("Studio Assistant Request", name)

	def error_code(self):
		return (self.site.error or {}).get("error", {}).get("code")


# ---- the schema ----------------------------------------------------------------------------


class TestSchema(unittest.TestCase):
	def test_no_union_anywhere_and_every_object_is_closed_and_fully_required(self):
		self.assertFalse(sc.schema_has_union(sc.ASSISTANT_SCHEMA))
		self.assertNotIn("anyOf", json.dumps(sc.ASSISTANT_SCHEMA))
		self.assertNotIn("oneOf", json.dumps(sc.ASSISTANT_SCHEMA))

		def walk(node):
			if isinstance(node, dict):
				if node.get("type") == "object":
					self.assertIs(node.get("additionalProperties"), False)
					self.assertEqual(sorted(node["required"]), sorted(node["properties"]))
				for value in node.values():
					walk(value)
			elif isinstance(node, list):
				for value in node:
					walk(value)

		walk(sc.ASSISTANT_SCHEMA)

	def test_the_detector_sees_a_union(self):
		self.assertTrue(sc.schema_has_union({"type": "object", "properties": {"a": {"anyOf": [{"type": "string"}, {"type": "null"}]}}}))

	def test_kinds_and_endpoints_line_up(self):
		self.assertEqual(set(sc._ITEM["properties"]["kind"]["enum"]), set(sc.ALL_KINDS))
		for kind in (*sc.ACTION_KINDS, *sc.QUESTION_KINDS):
			self.assertIn(kind, sc.KIND_ENDPOINTS)
		self.assertLess(len(json.dumps(sc.ASSISTANT_SCHEMA)), 4500, "keep the grammar small: the API refuses big ones")


# ---- who may use which kind ----------------------------------------------------------------

PHASE1 = {"idea", "task", "task_done", "shoot", "shot_note", "comment", "reference", "ask", "briefing"}
WORK = {"piece_new", "piece_edit", "piece_move", "post_plan", "post_move", "post_wont", "post_posted", "results_read", "shoot_edit"}
FOUNDER_ONLY = {"approve", "send_back", "decide", "idea_keep", "idea_drop"}
PAID = {"paid"}  # the lead runs the buying (contract 1.8); the founder may still act
CREATIVE = {"caption", "script", "shot_list_from_ref"}
EXPECTED = {
	FOUNDER: PHASE1 | WORK | FOUNDER_ONLY | PAID | CREATIVE | {"study"},
	LEAD: PHASE1 | WORK | PAID | CREATIVE | {"study"},
	CREATOR: {"idea", "task_done", "shot_note", "comment", "ask", "briefing", "piece_new", "piece_edit", "piece_move", "results_read", "caption", "script"},
	STORY: {"idea", "task_done", "comment", "ask", "briefing", "post_plan", "post_wont", "post_posted", "caption"},
}


class TestRoleGates(AssistantBase):
	def test_every_role_gets_exactly_the_kinds_its_endpoints_allow(self):
		for role, kinds in EXPECTED.items():
			with self.subTest(role=role):
				self.as_(role)
				out = api.bootstrap()
				self.assertEqual({k for k, on in out["kinds"].items() if on}, kinds)

	def test_the_gate_is_the_endpoints_own_role_list(self):
		for kind, endpoints in sc.KIND_ENDPOINTS.items():
			for role in (FOUNDER, LEAD, CREATOR, STORY):
				self.as_(role)
				want = any(
					all(
						not getattr(api.REGISTRY.function(ep), "studio_roles", ()) or role in api.REGISTRY.function(ep).studio_roles
						for ep in eps
					)
					for eps in (endpoints, *sc.KIND_ALTERNATIVES.get(kind, ()))
				)
				self.assertEqual(core.kinds_for(api.REGISTRY)[kind], want, (kind, role))

	def test_the_script_user_and_an_uploader_cannot_use_it(self):
		for role in (SERVICE, UPLOADER):
			self.as_(role)
			self.assertIsNone(api.bootstrap())
			self.assertEqual(self.error_code(), "NOT_PERMITTED")
			self.site.response.clear()
			self.assertIsNone(api.interpret(text="x"))
			self.assertEqual(self.error_code(), "NOT_PERMITTED")
			self.site.response.clear()

	def test_a_forced_kind_the_role_lacks_is_refused_before_any_model_call(self):
		self.as_(CREATOR)
		self.assertIsNone(api.interpret(text="اعمل تاسك", kind="task"))
		self.assertEqual(self.error_code(), "NOT_PERMITTED")
		self.claude_mock.assert_not_called()

	def test_a_kind_the_model_picks_but_the_role_lacks_becomes_unsupported(self):
		self.as_(CREATOR)
		self.say(act("task", tasks=[{"text": "x", "assignee": "", "due": "", "due_time": "", "piece": "", "shoot": ""}]))
		out = self.interpret()
		self.assertEqual(out["kind"], "unsupported")
		self.assertIsNone(out["draft"])
		self.assertEqual(out["status"], "Answered")

	def test_confirm_refuses_a_kind_the_role_lacks(self):
		self.as_(LEAD)
		self.say(act("task", tasks=[{"text": "ابعت الصور", "assignee": "", "due": "", "due_time": "", "piece": "", "shoot": ""}]))
		req = self.interpret()["request"]
		self.as_(CREATOR)
		self.site.response.clear()
		self.assertIsNone(api.confirm(request=req, draft={"tasks": [{"text": "x"}]}))
		self.assertEqual(self.error_code(), "NOT_FOUND")  # not even theirs: own-only comes first
		row = self.request_row(req)
		row["user"] = "kareem@example.test"  # as if it were theirs: the kind gate still refuses
		self.site.response.clear()
		self.assertIsNone(api.confirm(request=req, draft={"tasks": [{"text": "x"}]}))
		self.assertEqual(self.error_code(), "NOT_PERMITTED")

	def test_confirm_is_refused_in_shadow_mode_but_interpret_works(self):
		self.say(act("idea", title="Mango jar"))
		req = self.interpret()["request"]
		self.site.login("abdelrahman@example.test", [FOUNDER], mode="Shadow")
		self.assertIsNone(api.confirm(request=req, draft={"title": "Mango jar"}))
		self.assertEqual(self.error_code(), "SHADOW_MODE")
		self.site.response.clear()
		self.assertIsNotNone(api.interpret(text="تاني"))


# ---- interpret: model output to drafts -----------------------------------------------------


class TestInterpret(AssistantBase):
	def test_a_task_list_with_names_and_dates_resolved_on_the_server(self):
		self.as_(LEAD)
		tasks = [
			{"text": "ابعت صور المانجو", "assignee": "كريم", "due": "2026-11-26", "due_time": "14:00", "piece": "", "shoot": ""},
			{"text": "راجع الاسكريبت", "assignee": "reem", "due": "2026-11-27", "due_time": "", "piece": "PC-00188", "shoot": ""},
			{"text": "حاجة لمين؟", "assignee": "ghost", "due": "2026-11-26", "due_time": "", "piece": "PC-99999", "shoot": ""},
			{"text": "ليا انا", "assignee": "انا", "due": "", "due_time": "", "piece": "", "shoot": "SHOOT-0006"},
		]
		self.say(act("task", tasks=tasks, say="تمام"))
		out = self.interpret(text="تاسكات")
		got = out["draft"]["tasks"]
		self.assertEqual([t["assignee"] for t in got], ["kareem", "reem", None, "ali"])
		self.assertEqual(got[0]["due"], "2026-11-26")
		self.assertEqual(got[0]["due_time"], "14:00")
		self.assertEqual(got[1]["piece_id"], "PC-00188")
		self.assertIsNone(got[2]["piece_id"], "an id the catalog does not list is never kept")
		self.assertEqual(got[3]["shoot_id"], "SHOOT-0006")
		self.assertTrue(any("ghost" in w for w in out["warnings"]))
		self.assertTrue(any("PC-99999" in w for w in out["warnings"]))
		self.assertEqual(out["status"], "Draft")
		self.assertEqual(out["say"], draft.NEEDS_REVIEW_AR, "a draft with warnings never claims it is ready")
		self.assertEqual(self.request_row(out["request"])["thread"], out["request"])
		self.assertEqual(out["thread"], out["request"])

	def test_more_than_ten_tasks_keep_ten_and_warn(self):
		self.as_(LEAD)
		many = [{"text": f"مهمة {n}", "assignee": "", "due": "", "due_time": "", "piece": "", "shoot": ""} for n in range(14)]
		self.say(act("task", tasks=many))
		out = self.interpret()
		self.assertEqual(len(out["draft"]["tasks"]), 10)
		self.assertTrue(out["warnings"])

	def test_a_date_far_away_is_dropped_with_a_warning(self):
		self.as_(LEAD)
		self.say(act("task", tasks=[{"text": "x", "assignee": "", "due": "2031-01-01", "due_time": "", "piece": "", "shoot": ""}]))
		out = self.interpret()
		self.assertIsNone(out["draft"]["tasks"][0]["due"])
		self.assertTrue(out["warnings"])

	def test_an_ambiguous_piece_asks_back_instead_of_guessing(self):
		self.as_(LEAD)
		self.site.add("Studio Piece", name="PC-00200", title="Pick one: Mango or Tiramisu", format="reel", stage="Script", archived=0)
		self.say(act("comment", piece="Pick one", body="الافتتاحية بطيئة"))
		out = self.interpret()
		self.assertIsNone(out["draft"]["piece_id"])
		self.assertTrue(out["ask_back"])
		self.assertEqual(out["say"], out["ask_back"])

	def test_a_comment_names_the_piece_by_words_and_keeps_the_video_second_in_the_body(self):
		self.as_(CREATOR)
		self.site.row("Studio Piece", "PC-00188")["current_version"] = "PC-00188-v2"
		self.say(act("comment", piece="Mango or Pistachio", body="الافتتاحية بطيئة عند ثانية 3", frame=0))
		out = self.interpret()
		self.assertEqual(out["draft"]["piece_id"], "PC-00188")
		self.assertEqual(out["draft"]["version_id"], "PC-00188-v2")
		self.assertIsNone(out["draft"]["frame"])
		self.assertIn("ثانية 3", out["draft"]["body"])

	def test_idea_resolves_flavours_by_id_and_by_spoken_keyword(self):
		self.as_(CREATOR)
		self.say(act("idea", title="Mango jar reel", hook="first bite", format="reel", flavours=["مانجو", "tiramisu", "durian"]))
		out = self.interpret()
		self.assertEqual(out["draft"]["flavour_ids"], ["mango-cheesecake", "tiramisu"])
		self.assertEqual(out["draft"]["format"], "reel")
		self.assertTrue(any("durian" in w for w in out["warnings"]))

	def test_an_idea_without_a_subject_asks(self):
		self.as_(CREATOR)
		self.say(act("idea"))
		out = self.interpret()
		self.assertTrue(out["ask_back"])

	def test_reference_from_a_link_and_from_a_screenshot(self):
		self.as_(LEAD)
		self.say(act("reference", url="instagram.com/reel/abc", brand="Crumbl", why="weekly menu"))
		out = self.interpret()
		self.assertEqual(out["draft"]["url"], "https://instagram.com/reel/abc")
		self.assertEqual(out["draft"]["src_type"], "ig_reel")
		self.assertEqual(out["draft"]["title"], "Crumbl reference")
		self.say(act("reference", brand="Crumbl"))
		out = self.interpret(images=[{"data": B64_JPEG}])
		self.assertTrue(out["draft"]["has_screenshot"])
		self.assertEqual(out["image_count"], 1)
		self.assertTrue(out["has_image"])
		self.assertIsNone(out["draft"]["image_media_id"])

	def test_shoot_with_a_shot_list_and_a_spoken_name(self):
		self.as_(LEAD)
		shots = [{"what": "جار بيتفتح", "setup": "window", "len_s": 5}, {"what": "معلقة", "setup": "", "len_s": 0}]
		self.say(act("shoot", title="تصوير الاسبوع", date="2026-11-28", time="11:00", place="مطبخ عبدالرحمن", person="عبد الرحمن", shots=shots))
		out = self.interpret()
		d = out["draft"]
		self.assertEqual((d["assignee"], d["shoot_date"], d["shoot_time"]), ("abdelrahman", "2026-11-28", "11:00"))
		self.assertEqual([s["what"] for s in d["shots"]], ["جار بيتفتح", "معلقة"])
		self.assertEqual([s["len_s"] for s in d["shots"]], [5.0, None])

	def test_shot_note_resolves_the_shot_from_the_open_list(self):
		self.as_(CREATOR)
		self.say(act("shot_note", shot="Four jars land", body="الإضاءة قوية"))
		out = self.interpret()
		self.assertEqual(out["draft"]["shot_id"], "SHOT-00108")
		self.assertEqual(out["draft"]["shoot_title"], "Home lifestyle set")

	def test_task_done_matches_the_open_task_and_never_a_done_one(self):
		self.as_(LEAD)
		self.say(act("task_done", task="jar counts"))
		out = self.interpret()
		self.assertEqual(out["draft"]["task_id"], "TASK-000201")
		self.say(act("task_done", task="Done earlier"))
		out = self.interpret()
		self.assertIsNone(out["draft"]["task_id"])

	def test_several_actions_become_one_request_each_sharing_a_batch(self):
		self.as_(CREATOR)
		self.say(act("idea", title="A"), act("idea", title="B"))
		out = self.interpret()
		self.assertEqual(len(out["more"]), 1)
		self.assertEqual(out["more"][0]["batch"], out["request"])
		self.assertEqual(out["batch"], out["request"])
		self.assertEqual(len(self.site.rows("Studio Assistant Request")), 2)
		self.assertEqual(self.request_row(out["more"][0]["request"])["thread"], out["request"])

	def test_input_is_validated(self):
		self.as_(CREATOR)
		self.assertIsNone(api.interpret())
		self.assertEqual(self.error_code(), "VALIDATION")
		self.site.response.clear()
		self.assertIsNone(api.interpret(images=[{"data": __import__("base64").b64encode(b"not an image at all").decode()}]))
		self.assertEqual(self.error_code(), "VALIDATION")
		self.site.response.clear()
		self.assertIsNone(api.interpret(text="x", images=[{"data": B64_JPEG}] * 5))
		self.assertEqual(self.error_code(), "VALIDATION")
		self.site.response.clear()
		self.assertIsNone(api.interpret(text="x", kind="nonsense"))
		self.assertEqual(self.error_code(), "VALIDATION")

	def test_the_model_failing_leaves_a_failed_request_and_a_plain_message(self):
		self.as_(CREATOR)
		self.claude_mock.side_effect = RuntimeError("boom")
		self.assertIsNone(api.interpret(text="x"))
		self.assertEqual(self.error_code(), "VALIDATION")
		row = self.site.rows("Studio Assistant Request")[0]
		self.assertEqual(row["status"], "Failed")
		self.assertNotIn("sk-ant", row["error"])

	def test_no_ai_key_is_a_clear_refusal(self):
		self.as_(CREATOR)
		with mock.patch.object(core, "read_settings", return_value={"anthropic_api_key": "", "draft_model": "x"}):
			self.assertIsNone(api.interpret(text="x"))
		self.assertEqual(self.error_code(), "VALIDATION")
		self.claude_mock.assert_not_called()

	def test_a_voice_note_is_transcribed_and_read_with_the_text_and_photos_as_one_message(self):
		self.as_(CREATOR)
		fake = mock.Mock()
		fake.result.return_value = ("اعمل فكرة ريلز بالمانجو", "gemini-4-hydrogen")
		with mock.patch.object(transcribe, "Transcription", return_value=fake) as t:
			self.say(act("idea", title="ريلز المانجو"))
			out = self.interpret(text="زي ده", audio_data=B64_JPEG, audio_mime="audio/mp4", images=[{"data": B64_JPEG}])
		self.assertEqual(out["transcript"], "اعمل فكرة ريلز بالمانجو")
		self.assertEqual(self.request_row(out["request"])["transcription_model"], "gemini-4-hydrogen")
		self.assertEqual(t.call_args.args[0], SETTINGS | {})  # settings handed over as plain data
		self.assertEqual(self.claude_mock.call_count, 1)
		user_text = self.claude_mock.call_args.args[3]
		self.assertIn("اعمل فكرة ريلز بالمانجو", user_text)
		self.assertIn("زي ده", user_text)
		self.assertIn("A photo is attached", user_text)
		self.assertEqual(len(self.claude_mock.call_args.args[4]), 1)
		self.assertIn("Today is", user_text)

	def test_a_failed_transcription_is_a_failed_request_not_a_draft(self):
		self.as_(CREATOR)
		fake = mock.Mock()
		fake.result.side_effect = RuntimeError("gemini-4-hydrogen: HTTP 503")
		with mock.patch.object(transcribe, "Transcription", return_value=fake):
			self.assertIsNone(api.interpret(audio_data=B64_JPEG, audio_mime="audio/mp4"))
		self.assertEqual(self.site.rows("Studio Assistant Request")[0]["status"], "Failed")
		self.claude_mock.assert_not_called()

	def test_a_follow_up_revises_the_same_request(self):
		self.as_(LEAD)
		self.say(act("task", tasks=[{"text": "ابعت الصور", "assignee": "", "due": "", "due_time": "", "piece": "", "shoot": ""}]))
		first = self.interpret()
		self.say(act("task", tasks=[{"text": "ابعت الصور", "assignee": "كريم", "due": "2026-11-26", "due_time": "", "piece": "", "shoot": ""}]))
		out = self.interpret(text="لكريم بكرة", follow_up_of=first["request"])
		self.assertEqual(out["request"], first["request"])
		self.assertEqual(out["draft"]["tasks"][0]["assignee"], "kareem")
		self.assertEqual(len(self.site.rows("Studio Assistant Request")), 1)
		self.assertIn("Previous draft", self.claude_mock.call_args.args[3])


# ---- confirm through the real endpoints ----------------------------------------------------


class TestConfirm(AssistantBase):
	def calls(self, spy):
		return [(c.args[0], c.kwargs) for c in spy.call_args_list]

	def test_an_idea_is_posted_through_ideas_propose_with_the_request_name_as_request_id(self):
		self.as_(CREATOR)
		self.say(act("idea", title="Mango jar reel", format="reel", flavours=["tiramisu"]))
		first = self.interpret()
		with mock.patch.object(api.REGISTRY, "call", wraps=api.REGISTRY.call) as spy:
			out = api.confirm(request=first["request"], draft={**first["draft"], "hook": "edited hook"})
		self.assertIsNotNone(out, self.site.error)
		self.assertEqual(out["status"], "Confirmed")
		endpoint, kwargs = self.calls(spy)[0]
		self.assertEqual(endpoint, "ideas.propose")
		self.assertEqual(kwargs["request_id"], first["request"])
		self.assertEqual(kwargs["hook"], "edited hook")
		self.assertEqual(kwargs["flavour_ids"], ["tiramisu"])
		ideas = self.site.rows("Studio Idea")
		self.assertEqual(len(ideas), 1)
		self.assertEqual((out["result_doctype"], out["result_name"]), ("Studio Idea", ideas[0]["name"]))
		self.assertEqual(ideas[0]["raised_by"], "kareem")
		self.assertEqual(ideas[0]["source"], "creator")

	def test_a_second_confirm_replays_and_never_posts_twice(self):
		self.as_(CREATOR)
		self.say(act("idea", title="Once only"))
		first = self.interpret()
		a = api.confirm(request=first["request"], draft=first["draft"])
		with mock.patch.object(api.REGISTRY, "call", wraps=api.REGISTRY.call) as spy:
			b = api.confirm(request=first["request"], draft=first["draft"])
		self.assertEqual(spy.call_count, 0, "the second tap reaches no endpoint")
		self.assertEqual(len(self.site.rows("Studio Idea")), 1)
		self.assertEqual((a["status"], b["status"]), ("Confirmed", "Confirmed"))
		self.assertEqual(a["result_name"], b["result_name"])

	def test_the_endpoint_itself_also_replays_the_same_request_id(self):
		"""Even if the request row were lost, the endpoint's own idempotency makes the same request_id a replay."""
		self.as_(CREATOR)
		from jarz_social.api.studio import ideas

		one = ideas.propose(title="Same", request_id="SAR-2026-77")
		two = ideas.propose(title="Same", request_id="SAR-2026-77")
		self.assertEqual(one["id"], two["id"])
		self.assertEqual(len(self.site.rows("Studio Idea")), 1)

	def test_several_tasks_each_get_their_own_request_id_and_assignee(self):
		self.as_(LEAD)
		tasks = [
			{"text": "ابعت صور المانجو", "assignee": "كريم", "due": "2026-11-26", "due_time": "14:00", "piece": "", "shoot": ""},
			{"text": "راجع الاسكريبت", "assignee": "reem", "due": "2026-11-27", "due_time": "", "piece": "PC-00188", "shoot": ""},
		]
		self.say(act("task", tasks=tasks))
		first = self.interpret()
		with mock.patch.object(api.REGISTRY, "call", wraps=api.REGISTRY.call) as spy:
			with mock.patch("jarz_social.services.studio.tasks_api.notify.notify", return_value=[]):
				out = api.confirm(request=first["request"], draft=first["draft"])
		self.assertEqual(out["status"], "Confirmed", self.site.error)
		got = self.calls(spy)
		self.assertEqual([c[0] for c in got], ["today.task_create", "today.task_create"])
		ids = [c[1]["request_id"] for c in got]
		self.assertTrue(all(i.startswith(first["request"] + ".") for i in ids))
		self.assertEqual(len(set(ids)), 2)
		self.assertTrue(all(len(i) <= 64 for i in ids))
		made = [r for r in self.site.rows("Studio Task") if r.get("text") in ("ابعت صور المانجو", "راجع الاسكريبت")]
		self.assertEqual({r["assignee"] for r in made}, {"kareem", "reem"})
		self.assertEqual(out["result_doctype"], "Studio Task")

	def test_task_done_ticks_through_task_tick(self):
		self.as_(LEAD)
		self.say(act("task_done", task="TASK-000201"))
		first = self.interpret()
		out = api.confirm(request=first["request"], draft=first["draft"])
		self.assertEqual(out["status"], "Confirmed", self.site.error)
		self.assertEqual(self.site.row("Studio Task", "TASK-000201")["done"], 1)

	def test_shot_note_goes_through_shoots_shot_note(self):
		self.as_(CREATOR)
		self.say(act("shot_note", shot="SHOT-00108", body="الإضاءة قوية"))
		first = self.interpret()
		out = api.confirm(request=first["request"], draft=first["draft"])
		self.assertEqual(out["status"], "Confirmed", self.site.error)
		self.assertEqual(self.site.row("Studio Shot", "SHOT-00108")["note"], "الإضاءة قوية")
		self.assertEqual(out["result_name"], "SHOT-00108")

	def test_an_error_envelope_keeps_the_draft_and_marks_the_request_failed(self):
		self.as_(LEAD)
		self.say(act("task_done", task="TASK-000201"))
		first = self.interpret()
		edited = {**first["draft"], "task_id": "TASK-000204"}  # edited on the card to a task that is already done
		out = api.confirm(request=first["request"], draft=edited)
		self.assertIsNotNone(out, "a refused post is a Failed request, not an error response")
		self.assertEqual(out["status"], "Failed")
		self.assertEqual(out["error_code"], "ALREADY_DONE")
		self.assertTrue(out["error"])
		self.assertEqual(out["draft"]["task_id"], "TASK-000204", "the edited draft is kept")
		self.assertEqual(self.request_row(first["request"])["status"], "Failed")
		self.assertIsNone(self.site.error, "the endpoint's refusal does not leak into this response")
		self.assertIsNone(self.site.response.get("http_status_code"))
		# the person fixes the card and confirms again
		fixed = api.confirm(request=first["request"], draft={**first["draft"], "task_id": "TASK-000201"})
		self.assertEqual(fixed["status"], "Confirmed")

	def test_an_incomplete_draft_is_refused_and_posts_nothing(self):
		self.as_(LEAD)
		self.say(act("task", tasks=[{"text": "x", "assignee": "", "due": "", "due_time": "", "piece": "", "shoot": ""}]))
		first = self.interpret()
		tasks_before = len(self.site.rows("Studio Task"))
		with mock.patch.object(api.REGISTRY, "call", wraps=api.REGISTRY.call) as spy:
			self.assertIsNone(api.confirm(request=first["request"], draft={"tasks": [{"text": "x", "assignee": "nobody"}]}))
			self.assertEqual(self.error_code(), "VALIDATION")
			self.site.response.clear()
			self.assertIsNone(api.confirm(request=first["request"], draft={"tasks": [{"text": "  "}]}))
			self.site.response.clear()
			self.assertIsNone(api.confirm(request=first["request"], draft={"tasks": []}))
		self.assertEqual(spy.call_count, 0)
		self.assertEqual(len(self.site.rows("Studio Task")), tasks_before)
		self.assertEqual(self.request_row(first["request"])["status"], "Draft")

	def test_a_person_the_model_never_offered_is_refused_at_confirm_too(self):
		self.as_(LEAD)
		self.site.add("Studio Person", name="gone", person_key="gone", full_name="Gone", studio_role="Creator", enabled=0)
		self.say(act("task", tasks=[{"text": "x", "assignee": "", "due": "", "due_time": "", "piece": "", "shoot": ""}]))
		first = self.interpret()
		self.assertIsNone(api.confirm(request=first["request"], draft={"tasks": [{"text": "x", "assignee": "gone"}]}))
		self.assertEqual(self.error_code(), "VALIDATION")

	def test_discard_then_confirm_is_refused_and_a_confirmed_request_cannot_be_discarded(self):
		self.as_(CREATOR)
		self.say(act("idea", title="One"), act("idea", title="Two"))
		first = self.interpret()
		gone = api.discard(request=first["request"])
		self.assertEqual(gone["status"], "Discarded")
		self.assertIsNone(api.confirm(request=first["request"], draft=first["draft"]))
		self.assertEqual(self.error_code(), "VALIDATION")
		self.site.response.clear()
		second = first["more"][0]
		self.assertEqual(api.confirm(request=second["request"], draft=second["draft"])["status"], "Confirmed")
		self.assertIsNone(api.discard(request=second["request"]))
		self.assertEqual(self.error_code(), "VALIDATION")

	def test_a_reference_needs_a_link_text_or_an_uploaded_image(self):
		self.as_(LEAD)
		self.say(act("reference", brand="Crumbl"))
		first = self.interpret(images=[{"data": B64_JPEG}])
		self.assertIsNone(api.confirm(request=first["request"], draft=first["draft"]))
		self.assertEqual(self.error_code(), "VALIDATION")
		self.assertEqual(self.site.error["error"]["field"], "url")
		self.site.response.clear()
		ok = api.confirm(request=first["request"], draft={**first["draft"], "image_media_id": "MED-000000310"})
		self.assertEqual(ok["status"], "Confirmed", self.site.error)
		self.assertEqual(ok["result_doctype"], "Studio Reference")


class FakeRegistry:
	"""Records calls and answers from a script; the role gate is a plain set of allowed endpoints."""

	def __init__(self, allowed=None, script=None):
		self.allowed_set = allowed
		self.script = script or {}
		self.calls: list[tuple[str, dict]] = []

	def allowed(self, name):
		return True if self.allowed_set is None else name in self.allowed_set

	def call(self, name, **kwargs):
		self.calls.append((name, kwargs))
		step = self.script.get(name)
		if callable(step):
			step = step(kwargs, len([c for c in self.calls if c[0] == name]))
		if step is None:
			return {"id": f"{name}-{len(self.calls)}"}, None
		return step


class TestConfirmSteps(AssistantBase):
	def make(self, kind, draft_data):
		row = self.site.add("Studio Assistant Request", name="SAR-2026-90001", user="abdelrahman@example.test", status="Draft", kind=kind, draft_json=json.dumps(draft_data))
		return row["name"]

	def test_a_shoot_posts_the_shoot_then_one_shot_set_per_line_bound_to_it(self):
		reg = FakeRegistry()
		name = self.make("shoot", {})
		data = {"title": "Reels week", "shoot_date": "2026-11-28", "assignee": "ali", "shots": [{"what": "A", "len_s": 5}, {"what": "B"}]}
		out = core.confirm("abdelrahman@example.test", name, data, reg)
		self.assertEqual(out["status"], "Confirmed")
		self.assertEqual([c[0] for c in reg.calls], ["shoots.create", "shoots.shot_set", "shoots.shot_set"])
		self.assertEqual(len({c[1]["request_id"] for c in reg.calls}), 3)
		self.assertTrue(all(c[1]["request_id"].startswith(name + ".") for c in reg.calls))
		self.assertEqual(reg.calls[1][1]["shoot_id"], "shoots.create-1")
		self.assertEqual(reg.calls[2][1]["shoot_id"], "shoots.create-1")
		self.assertEqual([c[1].get("len_s") for c in reg.calls[1:]], [5.0, None])
		self.assertEqual(out["result_name"], "shoots.create-1")

	def test_a_failure_halfway_keeps_what_went_through_and_a_retry_resumes_after_it(self):
		bad = {"code": "VALIDATION", "message": "what is needed.", "field": "what", "problems": None, "current": None}
		reg = FakeRegistry(script={"shoots.shot_set": lambda kw, n: (None, bad) if n == 2 else None})
		name = self.make("shoot", {})
		data = {"title": "Reels week", "assignee": "ali", "shots": [{"what": "A"}, {"what": "B"}, {"what": "C"}]}
		out = core.confirm("abdelrahman@example.test", name, data, reg)
		self.assertEqual(out["status"], "Failed")
		self.assertEqual(out["error"], "what is needed.")
		self.assertEqual(out["error_code"], "VALIDATION")
		self.assertEqual(out["draft"], data)
		self.assertEqual(len(json.loads(self.request_row(name)["final_json"])["done"]), 2)
		reg.script = {}
		before = len(reg.calls)
		again = core.confirm("abdelrahman@example.test", name, data, reg)
		self.assertEqual(again["status"], "Confirmed")
		resumed = [c[0] for c in reg.calls[before:]]
		self.assertEqual(resumed, ["shoots.shot_set", "shoots.shot_set"], "the shoot and the first shot are not posted again")

	def test_a_comment_posts_on_the_pieces_current_version_read_at_confirm(self):
		self.site.row("Studio Piece", "PC-00188")["current_version"] = "PC-00188-v3"
		reg = FakeRegistry()
		name = self.make("comment", {})
		draft_data = {"piece_id": "PC-00188", "version_id": "PC-00188-v1", "body": "الافتتاحية بطيئة عند ثانية 3", "frame": None}
		out = core.confirm("abdelrahman@example.test", name, draft_data, reg)
		self.assertEqual(out["status"], "Confirmed")
		endpoint, kwargs = reg.calls[0]
		self.assertEqual((endpoint, kwargs["version_id"], kwargs["request_id"]), ("versions.comment", "PC-00188-v3", name))

	def test_a_reference_posts_the_whole_card(self):
		reg = FakeRegistry()
		name = self.make("reference", {})
		core.confirm("abdelrahman@example.test", name, {"url": "https://www.instagram.com/reel/x/", "title": "T", "why": "w"}, reg)
		endpoint, kwargs = reg.calls[0]
		self.assertEqual(endpoint, "references.create")
		self.assertEqual((kwargs["src_type"], kwargs["url"]), ("ig_reel", "https://www.instagram.com/reel/x/"))

	def test_a_task_list_over_ten_is_refused(self):
		reg = FakeRegistry()
		name = self.make("task", {})
		with self.assertRaises(Exception) as ctx:
			core.confirm("abdelrahman@example.test", name, {"tasks": [{"text": f"t{n}"} for n in range(11)]}, reg)
		self.assertIn("10", str(ctx.exception))
		self.assertEqual(reg.calls, [])

	def test_a_row_stuck_in_posting_is_refused_while_live_and_resumes_when_stale(self):
		reg = FakeRegistry()
		name = self.make("idea", {})
		row = self.request_row(name)
		row["status"] = "Posting"
		with mock.patch.object(core, "_posting_is_live", return_value=True):
			with self.assertRaises(Exception) as ctx:
				core.confirm("abdelrahman@example.test", name, {"title": "x"}, reg)
		self.assertEqual(str(ctx.exception), lines.t("e_posting_now_wait", "ar"))
		self.assertEqual(reg.calls, [])
		out = core.confirm("abdelrahman@example.test", name, {"title": "x"}, reg)  # stale: a crashed attempt
		self.assertEqual(out["status"], "Confirmed")


# ---- own-only conversations ----------------------------------------------------------------


class TestThreads(AssistantBase):
	def test_a_conversation_is_only_ever_its_owners(self):
		self.as_(CREATOR)
		self.say(act("idea", title="Kareem's idea"))
		mine = self.interpret(text="فكرة كريم")
		self.as_(LEAD)
		self.assertEqual(api.threads(), {"threads": [], "has_more": False})
		for call in (
			lambda: api.get_request(request=mine["request"]),
			lambda: api.get_thread(thread=mine["thread"]),
			lambda: api.discard(request=mine["request"]),
			lambda: api.confirm(request=mine["request"], draft=mine["draft"]),
			lambda: api.interpret(text="x", thread=mine["thread"]),
			lambda: api.interpret(text="x", follow_up_of=mine["request"]),
		):
			self.site.response.clear()
			self.assertIsNone(call())
			self.assertEqual(self.error_code(), "NOT_FOUND")
		self.assertEqual(self.request_row(mine["request"])["status"], "Draft")
		# not even a System Manager reads another person's requests through the API
		self.site.login("boss@example.test", [FOUNDER, "System Manager"])
		self.site.response.clear()
		self.assertIsNone(api.get_request(request=mine["request"]))
		self.assertEqual(self.error_code(), "NOT_FOUND")

	def test_a_thread_collects_the_follow_up_requests_in_order(self):
		self.as_(CREATOR)
		self.say(act("idea", title="First"))
		a = self.interpret(text="واحد")
		self.say(act("idea", title="Second"))
		b = self.interpret(text="اتنين", thread=a["thread"])
		self.assertEqual(b["thread"], a["thread"])
		self.assertNotEqual(b["request"], a["request"])
		listing = api.threads()
		self.assertEqual(len(listing["threads"]), 1)
		self.assertEqual((listing["threads"][0]["count"], listing["threads"][0]["title"]), (2, "واحد"))
		turns = api.get_thread(thread=a["thread"])["turns"]
		self.assertEqual([t["request"] for t in turns], [a["request"], b["request"]])
		# asking by the second request's own name resolves to the same conversation
		self.assertEqual(api.get_thread(thread=b["request"])["thread"], a["thread"])
		self.assertEqual(len(api.threads(search="اتنين")["threads"]), 1)
		self.assertEqual(api.threads(search="لا يوجد")["threads"], [])

	def test_the_model_sees_the_earlier_requests_but_never_the_current_one(self):
		self.as_(CREATOR)
		self.say(act("idea", title="First"))
		a = self.interpret(text="فكرة المانجو")
		self.interpret(text="وكمان التيراميسو", thread=a["thread"])
		user_text = self.claude_mock.call_args.args[3]
		self.assertIn("<earlier_conversation>", user_text)
		self.assertIn("فكرة المانجو", user_text)
		self.assertNotIn("وكمان التيراميسو</earlier_conversation>", user_text)
		block = threads.conversation_block("kareem@example.test", a["thread"], exclude=a["request"])
		self.assertNotIn("فكرة المانجو", block)

	def test_another_persons_rows_never_enter_the_context(self):
		self.as_(CREATOR)
		self.say(act("idea", title="secret"))
		mine = self.interpret(text="سر كريم")
		self.assertEqual(threads.conversation_block("ali@example.test", mine["thread"]), "")
		self.assertIsNone(threads.conversation_root("ali@example.test", mine["thread"]))


# ---- the Gemini race -----------------------------------------------------------------------


class TestTranscriptionRace(unittest.TestCase):
	def setUp(self):
		for name, value in (("GEMINI_HEDGE_SECONDS", 0.05), ("GEMINI_PREFER_GRACE_SECONDS", 0.05), ("GEMINI_BUDGET_SECONDS", 3.0), ("GEMINI_LAST_RESORT_RESERVE_SECONDS", 1.0)):
			p = mock.patch.object(transcribe, name, value)
			p.start()
			self.addCleanup(p.stop)

	def race(self, behaviour, models=None):
		calls = []

		def fake(api_key, model, mime, content, instruction):
			calls.append(model)
			return behaviour(model)

		with mock.patch.object(transcribe, "_post_gemini", side_effect=fake):
			problems: list[str] = []
			try:
				return transcribe.gemini_race("AIzaSyTESTKEY12345", models or ["m1", "m2", "m3"], "audio/mp4", b"x", "go", problems), calls
			except RuntimeError as exc:
				return exc, calls

	def test_the_first_model_wins_when_it_answers(self):
		(text, model), calls = self.race(lambda m: "كلام")
		self.assertEqual((text, model), ("كلام", "m1"))
		self.assertEqual(calls, ["m1"])

	def test_a_failing_model_hands_over_to_the_next_at_once(self):
		def behaviour(model):
			if model == "m1":
				raise RuntimeError("HTTP 503")
			return "تمام"

		(text, model), calls = self.race(behaviour)
		self.assertEqual((text, model), ("تمام", "m2"))
		self.assertEqual(calls[:2], ["m1", "m2"])

	def test_a_slow_model_is_hedged_and_the_preferred_one_still_wins_inside_the_grace(self):
		def behaviour(model):
			if model == "m1":
				time.sleep(0.09)
				return "الاول"
			return "التاني"

		(text, model), _ = self.race(behaviour)
		self.assertEqual(model, "m1", "the preferred model answered within the grace window")

	def test_a_later_model_wins_when_the_preferred_one_is_too_slow(self):
		def behaviour(model):
			if model == "m1":
				time.sleep(1.0)
				return "late"
			return "fast"

		(text, model), _ = self.race(behaviour)
		self.assertEqual((text, model), ("fast", "m2"))

	def test_last_resort_models_only_after_the_others_failed_and_their_answer_is_used(self):
		last = transcribe.GEMINI_LAST_RESORT_MODELS[0]

		def behaviour(model):
			if model == last:
				return "آخر حل"
			raise RuntimeError("HTTP 503")

		(text, model), calls = self.race(behaviour, ["m1", "m2", last])
		self.assertEqual((text, model), ("آخر حل", last))
		self.assertEqual(calls[-1], last)

	def test_every_model_failing_raises_a_message_that_names_them_and_never_the_key(self):
		def behaviour(model):
			raise RuntimeError("HTTP 500 AIzaSyTESTKEY12345 leaked")

		exc, _ = self.race(behaviour)
		self.assertIsInstance(exc, RuntimeError)
		for model in ("m1", "m2", "m3"):
			self.assertIn(model, str(exc))
		self.assertNotIn("AIzaSyTESTKEY12345", str(exc))

	def test_an_empty_answer_counts_as_a_failure(self):
		(text, model), _ = self.race(lambda m: "" if m == "m1" else "نص")
		self.assertEqual(model, "m2")

	def test_prepare_resolves_everything_on_the_calling_thread_and_checks_the_input(self):
		prepared = transcribe.prepare_gemini({"gemini_api_key": "AIzaKey000000", "transcription_model": "gemini-x"}, b"abc", "audio/mp4;codecs=x", "v.m4a")
		self.assertEqual((prepared["mime"], prepared["models"][0]), ("audio/mp4", "gemini-x"))
		self.assertEqual(prepared["models"].count("gemini-x"), 1)
		for bad, mime in ((b"", "audio/mp4"), (b"abc", "text/plain"), (b"x" * (transcribe.GEMINI_MAX_AUDIO_BYTES + 1), "audio/mp4")):
			with self.assertRaises(RuntimeError):
				transcribe.prepare_gemini({"gemini_api_key": "AIzaKey000000"}, bad, mime, "v")
		with self.assertRaises(RuntimeError):
			transcribe.prepare_gemini({"gemini_api_key": ""}, b"abc", "audio/mp4")

	def test_the_request_never_carries_the_key_in_its_url_or_body(self):
		url, body = transcribe.build_gemini_request("gemini-4-hydrogen", "audio/mp4", b"abc", "go")
		self.assertNotIn("key=", url)
		self.assertNotIn("AIza", json.dumps(body))

	def test_parse_and_redact(self):
		self.assertEqual(transcribe.parse_gemini_response({"candidates": [{"content": {"parts": [{"text": "هاي"}, {"text": "x", "thought": True}]}}]}), ("هاي", None))
		self.assertEqual(transcribe.parse_gemini_response({"promptFeedback": {"blockReason": "SAFETY"}}), ("", "blocked: SAFETY"))
		self.assertNotIn("AIzaSyTESTKEY12345", transcribe.redact("x AIzaSyTESTKEY12345 y", "sk-live-secret-1"))

	def test_the_transcription_thread_touches_no_frappe_state_and_returns_the_result(self):
		with mock.patch.object(transcribe, "gemini_race", return_value=("  كلام \n حلو ", "m1")) as race:
			t = transcribe.Transcription({"gemini_api_key": "AIzaKey000000"}, b"abc", "audio/mp4", "voice.m4a")
			text, model = t.result()
		self.assertEqual((text, model), ("كلام\nحلو", "m1"))
		self.assertEqual(race.call_args.args[0], "AIzaKey000000")

	def test_a_preparation_error_surfaces_at_result(self):
		t = transcribe.Transcription({"gemini_api_key": ""}, b"abc", "audio/mp4", "voice.m4a")
		with self.assertRaises(RuntimeError):
			t.result()


# ---- ask: the read-only tool loop ----------------------------------------------------------


def block(**kw):
	return SimpleNamespace(**kw)


def reply(*blocks, tokens=(10, 5)):
	return SimpleNamespace(content=list(blocks), usage=SimpleNamespace(input_tokens=tokens[0], output_tokens=tokens[1]))


class TestAsk(AssistantBase):
	def script(self, *replies):
		it = iter(replies)
		seen = []

		def fake_create(client, **kwargs):
			seen.append(kwargs)
			return next(it)

		p1 = mock.patch.object(ask_mod, "_client", return_value=SimpleNamespace())
		p2 = mock.patch.object(ask_mod, "_create", side_effect=fake_create)
		p1.start(), p2.start()
		self.addCleanup(p1.stop), self.addCleanup(p2.stop)
		return seen

	def test_a_question_reads_through_the_real_endpoint_as_the_person(self):
		self.as_(CREATOR)
		seen = self.script(
			reply(block(type="tool_use", id="t1", name="today_tasks", input={"status": "open"})),
			reply(block(type="text", text="عندك مهمة واحدة: الصور للـ creators.")),
		)
		self.say(act("ask", question="إيه اللي مستنيني؟"))
		out = self.interpret(text="إيه اللي مستنيني؟")
		self.assertEqual(out["kind"], "ask")
		self.assertEqual(out["status"], "Answered")
		self.assertIn("مهمة واحدة", out["answer"])
		self.assertEqual(out["tools"][0]["name"], "today_tasks")
		self.assertIsNone(out["draft"])
		result = seen[1]["messages"][-1]["content"][0]
		self.assertEqual(result["type"], "tool_result")
		self.assertIn("Photos for the creators", result["content"], "the creators' own task came back through today.tasks")
		self.assertNotIn("Send Karim the jar counts", result["content"], "and nobody else's")
		self.assertEqual(self.request_row(out["request"])["status"], "Answered")

	def test_only_the_tools_the_role_may_call_are_offered_and_a_forbidden_call_is_refused(self):
		self.as_(CREATOR)
		self.assertNotIn("results_summary", ask_mod.allowed_tools(api.REGISTRY))
		self.assertNotIn("results_by_piece", ask_mod.allowed_tools(api.REGISTRY))
		self.assertIn("today_tasks", ask_mod.allowed_tools(api.REGISTRY))
		self.assertEqual(ask_mod.run_tool(api.REGISTRY, "results_summary", {"from_date": "2026-11-01", "to_date": "2026-11-25"}), {"error": "not allowed for this person"})
		self.assertEqual(ask_mod.run_tool(api.REGISTRY, "rm_rf", {}), {"error": "unknown tool rm_rf"})
		self.as_(LEAD)
		self.assertIn("results_summary", ask_mod.allowed_tools(api.REGISTRY))
		seen = self.script(reply(block(type="text", text="تمام")))
		ask_mod.answer(api.REGISTRY, catalog.load("ali@example.test"), "x", "k", "m")
		self.assertIn("results_by_piece", [t["name"] for t in seen[0]["tools"]])
		self.as_(CREATOR)
		seen = self.script(reply(block(type="text", text="تمام")))
		ask_mod.answer(api.REGISTRY, catalog.load("kareem@example.test"), "x", "k", "m")
		self.assertNotIn("results_by_piece", [t["name"] for t in seen[0]["tools"]])

	def test_a_tool_call_with_stray_arguments_passes_only_the_declared_ones(self):
		reg = FakeRegistry()
		ask_mod.run_tool(reg, "today_tasks", {"status": "open", "assignee": "ali", "limit": 9999, "evil": "1", "due_before": ""})
		name, kwargs = reg.calls[0]
		self.assertEqual(name, "today.tasks")
		self.assertEqual(kwargs, {"status": "open", "assignee": "ali", "limit": ask_mod.MAX_LIST})

	def test_a_forced_question_skips_the_classifying_call(self):
		self.as_(CREATOR)
		self.script(reply(block(type="text", text="مفيش حاجة")))
		out = self.interpret(text="إيه اللي هينزل بكرة؟", kind="ask")
		self.claude_mock.assert_not_called()
		self.assertEqual(out["kind"], "ask")
		self.assertEqual(out["answer"], "مفيش حاجة")

	def test_a_broken_model_is_a_polite_answer_and_never_a_failed_note(self):
		self.as_(CREATOR)
		p1 = mock.patch.object(ask_mod, "_client", return_value=SimpleNamespace())
		p2 = mock.patch.object(ask_mod, "_create", side_effect=RuntimeError("503"))
		p1.start(), p2.start()
		self.addCleanup(p1.stop), self.addCleanup(p2.stop)
		out = ask_mod.answer(api.REGISTRY, catalog.load("kareem@example.test"), "x", "k", "m")
		self.assertIn("مقدرتش", out["answer"])

	def test_results_are_slimmed_and_capped(self):
		fat = {"items": [{"id": i, "thumb": {"url": "x" * 50}, "picture": "y", "text": "t" * 400} for i in range(100)]}
		text = ask_mod.cap_result(fat)
		self.assertLessEqual(len(text), ask_mod.MAX_RESULT_CHARS + 20)
		self.assertNotIn("thumb", text)


# ---- the briefing --------------------------------------------------------------------------

BRIEF = {
	"calendar.range": ({"posts": [{"piece": {"title": "Mango reel"}, "channel": "Reel", "slot_time": "2026-11-25T13:00:00+02:00"}]}, None),
	"inbox.counts": ({"to_approve": 3, "decisions": 0, "ideas": 7, "to_rate": 0}, None),
	"shoots.list": ({"items": [{"title": "Home set", "shoot_time": "11:00", "place": "Kitchen"}]}, None),
	"today.tasks": ({"items": [{"text": "Send counts", "due": "2026-11-24"}]}, None),
	"results.by_piece": ({"items": [{"piece": {"title": "Third jar"}, "best_views": 12345}]}, None),
}


class TestBriefing(unittest.TestCase):
	def test_every_section_comes_from_an_endpoint_and_a_forbidden_one_is_left_out(self):
		full = briefing_mod.build(FakeRegistry(script=BRIEF), "2026-11-25", "ali")
		self.assertEqual(
			[s["title"] for s in full["sections"]],
			["بوستات النهارده", "مستنياك", "تصوير النهارده", "مهام متأخرة", "أحسن حاجة الأسبوع اللي فات"],
		)
		self.assertEqual(full["sections"][0]["rows"], [{"label": "Mango reel", "value": "Reel 13:00"}])
		self.assertEqual([r["value"] for r in full["sections"][1]["rows"]], ["3", "7"])
		self.assertIn("12,345", full["sections"][4]["rows"][0]["value"])
		limited = FakeRegistry(allowed={"calendar.range", "inbox.counts", "shoots.list", "today.tasks"}, script=BRIEF)
		got = briefing_mod.build(limited, "2026-11-25", "kareem")
		self.assertNotIn("أحسن حاجة الأسبوع اللي فات", [s["title"] for s in got["sections"]])
		self.assertNotIn("results.by_piece", [c[0] for c in limited.calls])

	def test_last_weeks_window_is_the_previous_monday_to_sunday_and_tasks_are_the_persons_own(self):
		reg = FakeRegistry(script=BRIEF)
		briefing_mod.build(reg, "2026-11-25", "ali")  # a Wednesday
		by = dict(reg.calls)
		self.assertEqual((by["results.by_piece"]["from_date"], by["results.by_piece"]["to_date"]), ("2026-11-16", "2026-11-22"))
		self.assertEqual(by["today.tasks"]["assignee"], "ali")
		self.assertEqual(by["today.tasks"]["due_before"], "2026-11-26", "one read: overdue and due-today are split from it")

	def test_an_endpoint_refusal_leaves_the_section_out(self):
		reg = FakeRegistry(script={**BRIEF, "shoots.list": (None, {"code": "NOT_PERMITTED", "message": "no"})})
		titles = [s["title"] for s in briefing_mod.build(reg, "2026-11-25", None)["sections"]]
		self.assertNotIn("تصوير النهارده", titles)


class TestBriefingEndpoint(AssistantBase):
	def test_no_model_is_involved_and_no_request_row_is_made(self):
		self.as_(CREATOR)
		out = api.briefing()
		self.assertIsNotNone(out, self.site.error)
		self.assertEqual(out["kind"], "briefing")
		self.assertEqual(out["date"], "2026-11-25")
		self.claude_mock.assert_not_called()
		self.assertEqual(self.site.rows("Studio Assistant Request"), [])
		self.assertNotIn("أحسن حاجة الأسبوع اللي فات", [s["title"] for s in out["sections"]], "a creator may not read results")

	def test_a_bad_date_is_refused(self):
		self.as_(CREATOR)
		self.assertIsNone(api.briefing(date="yesterday"))
		self.assertEqual(self.error_code(), "VALIDATION")


# ---- the catalog and the resolvers ---------------------------------------------------------


class TestCatalogAndResolvers(AssistantBase):
	def test_the_catalog_lists_what_the_model_may_name(self):
		ctx = catalog.load("ali@example.test")
		self.assertIn("kareem", [p["key"] for p in ctx["people"]])
		self.assertEqual({p["id"] for p in ctx["pieces"]}, {"PC-00101", "PC-00188"})
		self.assertEqual([s["id"] for s in ctx["shoots"]], ["SHOOT-0006"])
		self.assertEqual({s["id"] for s in ctx["shots"]}, {"SHOT-00108", "SHOT-00109"}, "open shots only: not the done one, not the archived one")
		self.assertEqual(ctx["me"]["key"], "ali")
		text = catalog.shared_text(ctx)
		self.assertIn("PC-00188", text)
		self.assertNotIn("Send Karim", text, "per-person lines stay out of the cached block")
		self.assertIn("Send Karim", catalog.personal_text(ctx))

	def test_a_person_only_sees_their_own_open_tasks_unless_lead_or_founder(self):
		self.as_(CREATOR)
		self.assertEqual({t["id"] for t in catalog.load("kareem@example.test")["tasks"]}, {"TASK-000202"})
		self.as_(LEAD)
		self.assertIn("TASK-000203", {t["id"] for t in catalog.load("ali@example.test")["tasks"]})

	def test_person_matching(self):
		ctx = catalog.load("ali@example.test")
		for said, want in (("كريم", "kareem"), ("Kareem", "kareem"), ("ريم", "reem"), ("أسماء", "asmaa"), ("عبد الرحمن", "abdelrahman"), ("انا", "ali"), ("علي", "ali")):
			self.assertEqual(draft.match_person(said, ctx)[0], want, said)
		self.assertEqual(draft.match_person("ghost", ctx), (None, []))
		self.assertEqual(draft.match_person("", ctx), (None, []))

	def test_the_arabic_fold_ignores_marks_and_digit_forms(self):
		self.assertEqual(draft.fold("إِسْماء"), draft.fold("اسماء"))
		self.assertEqual(draft.fold("٣ جار"), "3 جار")

	def test_time_and_date_parsing(self):
		self.assertEqual(draft.parse_time("9:05"), "09:05")
		self.assertIsNone(draft.parse_time("25:00"))
		self.assertEqual(draft.parse_date("٢٠٢٦-١١-٢٦", "2026-11-25"), "2026-11-26")
		self.assertEqual(draft.result_id({"comment": {"target_id": "PC-1-v2"}, "comments_count": 1}), "PC-1-v2")
		self.assertEqual(draft.result_id({"id": "X"}), "X")


class TestDocType(unittest.TestCase):
	def test_the_doctype_has_the_fields_the_brief_names(self):
		path = __import__("pathlib").Path(__file__).resolve().parents[2] / "jarz_studio" / "doctype" / "studio_assistant_request" / "studio_assistant_request.json"
		meta = json.loads(path.read_text(encoding="utf8"))
		names = {f["fieldname"] for f in meta["fields"]}
		want = {"user", "thread", "kind", "status", "input_text", "transcript", "audio_file", "image_file", "answer", "draft_json", "final_json", "result_doctype", "result_name", "error", "model", "transcription_model", "latency_ms", "input_tokens", "output_tokens", "batch"}
		self.assertLessEqual(want, names)
		self.assertEqual(meta["autoname"], "SAR-.YYYY.-.#####")
		status = next(f for f in meta["fields"] if f["fieldname"] == "status")["options"].split("\n")
		self.assertEqual(status, ["Draft", "Posting", "Confirmed", "Answered", "Failed", "Discarded"])
		self.assertEqual([p["role"] for p in meta["permissions"]], ["System Manager"])
		link = next(f for f in meta["fields"] if f["fieldname"] == "result_name")
		self.assertEqual((link["fieldtype"], link["options"]), ("Dynamic Link", "result_doctype"))


class TestNoOtherAppIsImported(unittest.TestCase):
	def test_the_assistant_never_imports_pos_courier_or_woo_or_an_api_module(self):
		import re
		from pathlib import Path

		root = Path(__file__).resolve().parents[2]
		files = [*(root / "services" / "studio_assistant").glob("*.py"), root / "api" / "studio" / "assistant.py"]
		for path in files:
			text = path.read_text(encoding="utf8")
			self.assertIsNone(re.search(r"^\s*(from|import)\s+(jarz_pos|jarz_courier|jarz_woocommerce)", text, re.M), path.name)
			if path.parent.name == "studio_assistant":
				self.assertIsNone(re.search(r"^\s*(from|import)\s+jarz_social\.api", text, re.M), path.name)


# ---- review fixes --------------------------------------------------------------------------


class TestReviewFixes(AssistantBase):
	def test_a_refused_read_tool_does_not_roll_back_the_request_row(self):
		self.site.honour_rollback()
		self.as_(LEAD)
		p1 = mock.patch.object(ask_mod, "_client", return_value=SimpleNamespace())
		replies = iter(
			[
				reply(block(type="tool_use", id="t1", name="today_tasks", input={"assignee": "nobody"})),
				reply(block(type="text", text="مفيش")),
			]
		)
		p2 = mock.patch.object(ask_mod, "_create", side_effect=lambda client, **kw: next(replies))
		p1.start(), p2.start()
		self.addCleanup(p1.stop), self.addCleanup(p2.stop)
		self.say(act("ask", question="مهام مين؟"))
		out = self.interpret(text="مهام مين؟")
		self.assertEqual(out["status"], "Answered")
		self.assertEqual(self.request_row(out["request"])["status"], "Answered")
		self.assertTrue(self.site.rows("Studio Assistant Request"), "the row survived the endpoint's rollback")

	def test_rollback_in_the_stub_really_drops_uncommitted_rows(self):
		self.site.honour_rollback()
		self.site.add("Studio Flavour", name="uncommitted")
		frappe.db.rollback()
		self.assertIsNone(self.site.row("Studio Flavour", "uncommitted"))

	def test_a_retry_never_forgets_or_reposts_a_posted_step_and_edits_to_it_are_refused(self):
		self.site.honour_rollback()
		bad = {"code": "VALIDATION", "message": "no.", "field": "what", "problems": None, "current": None}

		def second_shot_fails(kw, n):
			if n == 2:
				frappe.db.rollback()
				return None, bad
			return None

		reg = FakeRegistry(script={"shoots.shot_set": second_shot_fails})
		row = self.site.add("Studio Assistant Request", name="SAR-2026-90010", user="abdelrahman@example.test", status="Draft", kind="shoot")
		name = row["name"]
		data = {"title": "T", "shots": [{"what": "A"}, {"what": "B"}, {"what": "C"}]}
		out = core.confirm("abdelrahman@example.test", name, data, reg)
		self.assertEqual(out["status"], "Failed")
		self.assertEqual([p["label"] for p in out["posted"]], ["T", "A"], "posted steps are reported (read-only in the app)")
		self.assertEqual(len(json.loads(self.request_row(name)["final_json"])["done"]), 2, "the commits survived the rollback")
		# discard would hide posted work
		with self.assertRaises(Exception) as ctx:
			core.discard("abdelrahman@example.test", name)
		self.assertIn("T, A", str(ctx.exception))
		# editing a posted step is refused and posts nothing
		before = len(reg.calls)
		with self.assertRaises(Exception) as ctx:
			core.confirm("abdelrahman@example.test", name, {"title": "T", "shots": [{"what": "A edited"}, {"what": "B"}]}, reg)
		self.assertEqual(str(ctx.exception), lines.t("e_already_posted_steps", "ar", steps="A"))
		self.assertEqual(len(reg.calls), before)
		# reordering the unposted tail is fine: only B and C are posted, A and the shoot are not repeated
		reg.script = {}
		again = core.confirm("abdelrahman@example.test", name, {"title": "T", "shots": [{"what": "A"}, {"what": "C"}, {"what": "B"}]}, reg)
		self.assertEqual(again["status"], "Confirmed")
		self.assertEqual([c[1]["what"] for c in reg.calls[before:]], ["C", "B"])
		self.assertEqual(len({c[1]["request_id"] for c in reg.calls}), len(reg.calls), "every step has its own request_id")

	def test_two_identical_lines_are_two_steps(self):
		reg = FakeRegistry()
		name = self.site.add("Studio Assistant Request", name="SAR-2026-90011", user="abdelrahman@example.test", status="Draft", kind="task")["name"]
		core.confirm("abdelrahman@example.test", name, {"tasks": [{"text": "same"}, {"text": "same"}]}, reg)
		self.assertEqual(len(reg.calls), 2)

	def test_each_step_is_committed_before_the_next_one_runs(self):
		order = []
		reg = FakeRegistry(script={"today.task_create": lambda kw, n: order.append(("call", n, frappe.db.commit.call_count)) or None})
		name = self.site.add("Studio Assistant Request", name="SAR-2026-90012", user="abdelrahman@example.test", status="Draft", kind="task")["name"]
		core.confirm("abdelrahman@example.test", name, {"tasks": [{"text": "a"}, {"text": "b"}]}, reg)
		self.assertGreater(order[1][2], order[0][2] + 1, "commits happened between the two calls")

	def test_the_newest_conversations_survive_the_scan_cap(self):
		self.as_(CREATOR)
		self.say(act("idea", title="x"))
		with mock.patch.object(threads, "SCAN_MAX", 3):
			for n in range(5):
				self.interpret(text=f"رسالة {n}")
			titles = [t["title"] for t in api.threads()["threads"]]
		self.assertEqual(titles[0], "رسالة 4")
		self.assertNotIn("رسالة 0", titles)

	def test_a_photo_over_five_megabytes_is_refused_with_a_plain_message(self):
		self.as_(CREATOR)
		big = __import__("base64").b64encode(JPEG + b"0" * (5 * 1024 * 1024)).decode()
		self.assertIsNone(api.interpret(text="x", images=[{"data": big}]))
		self.assertEqual(self.error_code(), "VALIDATION")
		self.assertEqual(self.site.error["error"]["message"], lines.t("e_photo_big", "en"), "typed English: answered in English")

	def test_the_model_call_gets_a_bounded_timeout_and_a_timeout_ends_the_row_failed(self):
		self.as_(CREATOR)
		self.interpret(text="x")
		self.assertLessEqual(self.claude_mock.call_args.kwargs["timeout"], 45.0)
		self.claude_mock.side_effect = TimeoutError("slow")
		self.site.response.clear()
		self.assertIsNone(api.interpret(text="y"))
		self.assertEqual(self.site.rows("Studio Assistant Request")[-1]["status"], "Failed")
		with mock.patch.object(core, "INTERPRET_BUDGET_SECONDS", 5.0):
			self.claude_mock.side_effect = None
			self.site.response.clear()
			self.assertIsNone(api.interpret(text="z"))
		self.assertEqual(self.site.rows("Studio Assistant Request")[-1]["status"], "Failed")

	def test_anything_that_breaks_after_the_row_exists_leaves_it_failed_not_draft(self):
		self.as_(CREATOR)
		with mock.patch.object(drafts_mod(), "postprocess_all", side_effect=RuntimeError("lock lost")):
			self.assertIsNone(api.interpret(text="x"))
		self.assertEqual(self.site.rows("Studio Assistant Request")[-1]["status"], "Failed")

	def test_error_text_never_carries_an_api_key(self):
		self.as_(CREATOR)
		self.claude_mock.side_effect = RuntimeError("401 bad key sk-ant-test-key-0000 and AIzaTestKey000000")
		self.assertIsNone(api.interpret(text="x"))
		row = self.site.rows("Studio Assistant Request")[-1]
		self.assertNotIn("sk-ant-test-key-0000", row["error"])
		self.assertNotIn("AIzaTestKey000000", row["error"])
		logged = json.dumps([c.kwargs for c in frappe.log_error.call_args_list], default=str)
		self.assertNotIn("sk-ant-test-key-0000", logged)

	def test_confirm_and_discard_are_post_only(self):
		self.assertEqual(api.confirm.studio_methods, ["POST"])
		self.assertEqual(api.discard.studio_methods, ["POST"])
		self.assertIsNone(api.interpret.studio_methods)
		seen = {}
		with mock.patch.object(frappe, "whitelist", side_effect=lambda **kw: seen.update(kw) or (lambda f: f)):
			from jarz_social.api.studio._endpoint import studio_endpoint

			studio_endpoint(roles=(), methods=["POST"])(lambda: 1)
		self.assertEqual(seen.get("methods"), ["POST"])

	def test_confirm_takes_the_row_lock_and_reads_it_fresh(self):
		self.as_(CREATOR)
		self.say(act("idea", title="Locked"))
		first = self.interpret()
		real = frappe.get_doc
		with mock.patch.object(frappe, "get_doc", side_effect=real) as spy:
			api.confirm(request=first["request"], draft=first["draft"])
		self.assertTrue(any(c.kwargs.get("for_update") for c in spy.call_args_list))

	def test_confirm_applies_the_date_window_too(self):
		self.as_(LEAD)
		self.say(act("task", tasks=[{"text": "x", "assignee": "", "due": "", "due_time": "", "piece": "", "shoot": ""}]))
		first = self.interpret()
		for far in ("2020-01-01", "2030-01-01"):
			self.site.response.clear()
			self.assertIsNone(api.confirm(request=first["request"], draft={"tasks": [{"text": "x", "due": far}]}))
			self.assertEqual(self.error_code(), "VALIDATION")
		self.site.response.clear()
		self.assertEqual(api.confirm(request=first["request"], draft={"tasks": [{"text": "x", "due": "2026-11-30"}]})["status"], "Confirmed")

	def test_a_follow_up_by_someone_who_lost_the_role_gets_a_plain_refusal(self):
		self.as_(LEAD)
		self.say(act("task", tasks=[{"text": "x", "assignee": "", "due": "", "due_time": "", "piece": "", "shoot": ""}]))
		first = self.interpret()
		self.request_row(first["request"])["user"] = "kareem@example.test"
		self.as_(CREATOR)
		self.site.response.clear()
		self.assertIsNone(api.interpret(text="خليها بكرة", follow_up_of=first["request"]))
		self.assertEqual(self.error_code(), "NOT_PERMITTED")


def drafts_mod():
	return core.drafts


if __name__ == "__main__":
	unittest.main()
