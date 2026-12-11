"""One rule at the two entry points: text typed with ``<Two words>`` is stored as ``‹Two words›`` (nothing is lost to
Frappe's sanitiser). ``studio_endpoint`` cleans the arguments of every ``write=True`` endpoint, ``compat.run.handle`` the body
of every write route. Reads are left literal: a search for ``<Two words>`` is a search for exactly that text."""

from __future__ import annotations

import unittest
from unittest import mock

from jarz_social.api.studio import pieces, service
from jarz_social.api.studio import shoots as shoots_api
from jarz_social.api.studio import today as today_api
from jarz_social.api.studio._endpoint import Json, studio_endpoint
from jarz_social.services.studio import decisions, notify
from jarz_social.tests.studio import test_api_media as media
from jarz_social.tests.studio._seed_shoots import LEAD as SHOOT_LEAD
from jarz_social.tests.studio._service_common import ServiceBase
from jarz_social.tests.studio._stub import FakeSite
from jarz_social.tests.studio.compat._base import CompatBase
from jarz_social.tests.studio.test_api_pieces import PieceTestCase
from jarz_social.tests.studio.test_api_service_plan import OPTIONS
from jarz_social.tests.studio.test_api_shoots import ShootBase
from jarz_social.tests.studio.test_api_today_tasks import LEAD as TASK_LEAD
from jarz_social.tests.studio.test_api_today_tasks import TaskBase

LO, HI = "‹", "›"
TYPED, KEPT = "Mango <Two words> day", f"Mango {LO}Two words{HI} day"
calls: list = []


@studio_endpoint(roles=("Studio Founder",), write=True, idempotent=True)
def w_echo(title: str = "", fields: Json = None, key: str = "", url: str = "", request_id: str = ""):
	calls.append(title)
	return {"title": title, "fields": fields, "key": key, "url": url, "n": len(calls)}


@studio_endpoint(roles=("Studio Founder",))
def r_echo(q: str = ""):
	return {"q": q}


class TestDecorator(unittest.TestCase):
	def setUp(self):
		calls.clear()
		self.site = FakeSite(self)
		self.site.login("f@example.test", ["Studio Founder"], mode="Live")

	def test_a_write_keeps_the_typed_words_including_nested_ones(self):
		out = w_echo(title=TYPED, fields={"script": {"lines": [{"line": "Say <Two words>"}]}, "n": 3}, request_id="r1")
		self.assertEqual(out["title"], KEPT)
		self.assertEqual(out["fields"], {"script": {"lines": [{"line": f"Say {LO}Two words{HI}"}]}, "n": 3})

	def test_a_json_string_argument_is_read_then_cleaned(self):
		out = w_echo(fields='{"note": "a <Two words> b"}', request_id="r1b")
		self.assertEqual(out["fields"], {"note": f"a {LO}Two words{HI} b"})

	def test_keys_urls_and_plain_text_pass_through_byte_identical(self):
		key = "review/legacy-0123456789abcdef/2026-11/reel-1_v2.mp4"
		url = "https://cdn.example.test/a/b.jpg?x=1&y=2&sig=AbC%2Fd=="
		out = w_echo(title="3 < 4 and <3 jars", key=key, url=url, fields={"etag": '"9b2cf535f27731c974343645a3985328"', "ct": "video/mp4", "n": None}, request_id="r2")
		self.assertEqual((out["title"], out["key"], out["url"]), ("3 < 4 and <3 jars", key, url))
		self.assertEqual(out["fields"], {"etag": '"9b2cf535f27731c974343645a3985328"', "ct": "video/mp4", "n": None})

	def test_an_idempotent_replay_of_typed_text_returns_the_stored_result(self):
		first = w_echo(title=TYPED, request_id="r3")
		again = w_echo(title=TYPED, request_id="r3")
		self.assertEqual(first, again)
		self.assertEqual(len(calls), 1)  # it did not run twice
		self.assertIsNone(self.site.error)  # and it is not a "different values" conflict

	def test_a_read_endpoint_is_left_literal(self):
		self.assertEqual(r_echo(q="<Two words>"), {"q": "<Two words>"})


class TestPieceEndpoints(PieceTestCase):
	def test_title_and_script_line_are_stored_whole(self):
		out = self.call(pieces.create, title=TYPED, format="reel", use="Feed only", request_id="t-1")
		self.assertEqual(out["title"], KEPT)
		self.assertEqual(self.site.row("Studio Piece", out["id"])["title"], KEPT)
		out = self.call(
			pieces.update, piece_id="PC-00163",
			fields={"script": {"opening": "x", "holds": [], "lines": [{"lang": "en", "t": "0-3", "line": "Say <Two words>"}]}},
		)  # fmt: skip
		self.assertEqual(out["script"]["lines"][0]["line"], f"Say {LO}Two words{HI}")
		self.assertIn(f"Say {LO}Two words{HI}", [r["line"] for r in self.site.rows("Studio Script Line")])


class TestShootKit(ShootBase):
	def test_a_kit_is_stored_whole(self):
		from jarz_social.api.studio import shoots as api

		out = api.create(title="Kit day", kit="Tripod <Two words> lens", request_id=self.rid())
		self.assertEqual(self.site.row("Studio Shoot", out["id"])["kit"], f"Tripod {LO}Two words{HI} lens")


class TestTaskText(TaskBase):
	def test_a_task_text_is_stored_whole(self):
		self.as_(TASK_LEAD)
		out = today_api.task_create(text="Order <Two words> ribbons", request_id=self.rid())
		self.assertEqual(out["text"], f"Order {LO}Two words{HI} ribbons")


class TestDecisionQuestion(ServiceBase):
	def test_a_question_is_stored_whole(self):
		with mock.patch.object(decisions, "on_created", return_value=[]):
			out = self.call(service.decision_ask, dedupe_key="k-angle", question="Raise <Two words> now?", context="c", options=OPTIONS)
		row = next(r for r in self.site.rows("Studio Decision") if r.get("dedupe_key") == "k-angle")
		self.assertEqual(row["question"], f"Raise {LO}Two words{HI} now?")
		self.assertTrue(out)


class TestCompatBody(CompatBase):
	def test_a_note_through_the_old_route_is_stored_whole(self):
		status, body = self.post("st/post/set", {"id": "SP-2026-00218", "note": "Tue <Two words> slot"})
		self.assertEqual(status, 200, body)
		self.assertEqual(self.site.row("Social Post", "SP-2026-00218")["studio_note"], f"Tue {LO}Two words{HI} slot")

	def test_the_same_body_replays_to_the_first_answer(self):
		first = self.post("st/piece/add", {"title": TYPED, "fmt": "reel"})
		again = self.post("st/piece/add", {"title": TYPED, "fmt": "reel"})
		self.assertEqual(first, again)


class TestMediaCalls(media.Base):
	def test_a_begin_and_complete_pass_their_arguments_through(self):
		begun = self.begin(name="photo_1-final.jpg", ct="image/jpeg")
		self.assertIsNone(self.site.error)
		key = next(c[1] for c in self.s3.calls if c[0] in ("presign_put", "create_multipart"))
		self.assertIn("photo_1-final.jpg", key)
		self.assertEqual(self.s3.named("presign_put")[0][2] if self.s3.named("presign_put") else "image/jpeg", "image/jpeg")
		done = self.finish(begun)
		self.assertIsNone(self.site.error)
		self.assertTrue(done)


if __name__ == "__main__":
	unittest.main()
