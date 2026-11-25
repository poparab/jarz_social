"""Shared seed for the shoots, tasks and results endpoint tests: people, one shoot with shots, prep, posts, a scorecard."""

from __future__ import annotations

import unittest
from datetime import date, datetime

from jarz_social.tests.studio._stub import FakeSite
from jarz_social.tests.studio.contract import assert_error_envelope

FOUNDER, LEAD, CREATOR, STORY, SERVICE, UPLOADER = (
	"Studio Founder", "Studio Marketing Lead", "Studio Creator", "Studio Story Lead", "Studio Service", "Studio Uploader",
)  # fmt: skip
TOKEN = "a1b2c3d4e5f60718293a4b5c6d7e8f90"
FOUNDER_USER, LEAD_USER, CREATOR_USER, STORY_USER = (
	"abdelrahman@example.test", "ali@example.test", "kareem@example.test", "reem@example.test",
)  # fmt: skip
MEDIA = {"kind": "image", "cdn_url": "https://cdn.example.test/m/main.jpg", "thumb_url": "https://cdn.example.test/m/thumb.jpg", "feed_url": None, "poster_url": None, "width": 607, "height": 1080, "duration_s": None}  # fmt: skip


class Base(unittest.TestCase):
	def setUp(self):
		self.site = FakeSite(self)
		self.site.children["Studio Shot"] = {"pieces": "Studio Shot Piece"}
		self.site.children["Studio Scorecard"] = {"lines": "Studio Scorecard Line"}
		self.site.login(FOUNDER_USER, [FOUNDER])
		self.seed()

	def as_(self, role, user=None):
		users = {FOUNDER: FOUNDER_USER, LEAD: LEAD_USER, CREATOR: CREATOR_USER, STORY: STORY_USER}
		self.site.login(user or users.get(role, "someone@example.test"), [role])

	def rid(self):
		self._n = getattr(self, "_n", 0) + 1
		return f"req-{self._n}"

	def assertFails(self, code, status, field=None):
		self.assertEqual(self.site.response.get("http_status_code"), status)
		assert_error_envelope(self.site.error, code)
		if field:
			self.assertEqual(self.site.error["error"]["field"], field)

	def seed(self):
		s = self.site
		for key, name, role, user in (
			("abdelrahman", "Abdelrahman", "Founder", FOUNDER_USER),
			("ali", "Ali", "Marketing Lead", LEAD_USER),
			("kareem", "Kareem", "Creator", CREATOR_USER),
			("reem", "Reem", "Story Lead", STORY_USER),
			("asmaa", "Asmaa", "Creator", None),
		):
			s.add("Studio Person", name=key, person_key=key, full_name=name, studio_role=role, user=user)
		s.add(
			"Studio Piece",
			name="PC-00101",
			title="Ten minutes before the doorbell",
			format="trial",
			stage="To shoot",
			archived=0,
		)
		s.add(
			"Studio Piece",
			name="PC-00188",
			title="Pick one: Mango or Pistachio",
			format="reel",
			stage="In review",
			archived=0,
		)
		s.add("Studio Media", name="MED-000000310", **MEDIA)
		s.add("Studio Reference", name="ad-1114", title="Crumbl: new menu every week", brand="Crumbl", status="Shortlisted", media_type="reel", src_type="meta_ad", image="MED-000000310", url="https://ads.example.test/1114", remake="ok")  # fmt: skip
		s.add(
			"Studio Shoot", name="SHOOT-0006", legacy_id="sh-6", title="Home lifestyle set", shoot_date=date(2026, 11, 26),
			shoot_time="11:00:00", status="Prep", place="Abdelrahman's kitchen", people="Abdelrahman films", kit="Phone, tripod",
			assignee="abdelrahman", share_token=TOKEN, archived=0, modified=datetime(2026, 11, 24, 11, 0),
		)  # fmt: skip
		brief = {
			"brief_why": "Opening beat",
			"brief_frame": "Vertical 9:16",
			"brief_action": "She glances at the clock",
		}
		s.add("Studio Shot", name="SHOT-00107", shoot="SHOOT-0006", setup="Window table", sort_order=7, what="Ten minutes before the doorbell", len_s=15, done=1, done_by="kareem", done_at=datetime(2026, 11, 24, 11, 40), archived=0, modified=datetime(2026, 11, 24, 11, 40), **brief)  # fmt: skip
		s.add("Studio Shot", name="SHOT-00108", shoot="SHOOT-0006", setup="Window table", sort_order=8, what="Four jars land on the table", len_s=15, done=0, archived=0, modified=datetime(2026, 11, 24, 11, 0), **brief)  # fmt: skip
		s.add("Studio Shot", name="SHOT-00109", shoot="SHOOT-0006", sort_order=9, what="A spoon goes in", done=0, archived=0, modified=datetime(2026, 11, 24, 11, 0))  # fmt: skip
		s.add("Studio Shot", name="SHOT-OLD", shoot="SHOOT-0006", sort_order=1, what="Dropped shot", done=0, archived=1, modified=datetime(2026, 11, 24, 11, 0))  # fmt: skip
		s.add("Studio Shot Piece", parent="SHOT-00107", parenttype="Studio Shot", idx=1, piece="PC-00101")
		s.add("Studio Shot Piece", parent="SHOT-00108", parenttype="Studio Shot", idx=1, piece="PC-00101")
		s.add("Studio Shot Piece", parent="SHOT-00108", parenttype="Studio Shot", idx=2, piece="PC-00188")
		s.add(
			"Studio Ref Link", name="RL-00107", reference="ad-1114", shot="SHOT-00107", grade="strong", real=1
		)
		s.add("Studio Task", name="TASK-000191", kind="prep", text="Blueberry Cheesecake, Large x2", shoot="SHOOT-0006", done=1, skipped=0, done_by="kareem", done_at=datetime(2026, 11, 24, 10, 0), sort_order=191, archived=0, modified=datetime(2026, 11, 24, 10, 0))  # fmt: skip
		s.add("Studio Task", name="TASK-000192", kind="prep", text="Strawberry Cheesecake, Large x2", shoot="SHOOT-0006", done=0, skipped=0, sort_order=192, archived=0, modified=datetime(2026, 11, 24, 10, 0))  # fmt: skip
		s.add("Studio Task", name="TASK-000193", kind="prep", text="Clean spoons, 6", shoot="SHOOT-0006", done=0, skipped=0, sort_order=193, assignee="asmaa", archived=0, modified=datetime(2026, 11, 24, 10, 0))  # fmt: skip
		s.add("Studio Task", name="TASK-000194", kind="prep", text="Skipped line", shoot="SHOOT-0006", done=0, skipped=1, sort_order=194, archived=0, modified=datetime(2026, 11, 24, 10, 0))  # fmt: skip
		s.add("Studio Task", name="TASK-000201", kind="todo", text="Send Karim the jar counts", assignee="ali", due=date(2026, 11, 25), due_time="15:00:00", shoot="SHOOT-0006", done=0, skipped=0, sort_order=201, archived=0, modified=datetime(2026, 11, 24, 12, 0))  # fmt: skip
		s.add("Studio Task", name="TASK-000202", kind="todo", text="Photos for the creators", assignee_team="creators", due=date(2026, 11, 27), done=0, skipped=0, sort_order=202, archived=0, modified=datetime(2026, 11, 24, 12, 0))  # fmt: skip
		s.add("Studio Task", name="TASK-000203", kind="todo", text="Reem's own task", assignee="reem", due=date(2026, 11, 25), done=0, skipped=0, sort_order=203, archived=0, modified=datetime(2026, 11, 24, 12, 0))  # fmt: skip
		s.add("Studio Task", name="TASK-000204", kind="todo", text="Done earlier", assignee="ali", done=1, skipped=0, done_by="ali", done_at=datetime(2026, 11, 20, 9, 0), sort_order=204, archived=0, modified=datetime(2026, 11, 20, 9, 0))  # fmt: skip
