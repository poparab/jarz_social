"""The world of the ``today.get`` tests: Wednesday 25 November 2026, 14:05 Cairo (the contract fixtures' day).

``TodayBase`` builds on the shoots seed (people, one shoot with prep, one-off tasks) and adds pieces, versions, posts,
reads, actuals, decisions, ideas, a paid round, signals and a past shoot. Pieces and posts are named for what they
test; the comments say which line each one makes.
"""

from __future__ import annotations

from datetime import date, datetime
from unittest import mock

from jarz_social.services.studio import load
from jarz_social.tests.studio._seed_shoots import Base

NOW = datetime(2026, 11, 25, 14, 5)
FOUNDER_USER, LEAD_USER, CREATOR_USER, STORY_USER = (
	"abdelrahman@example.test", "ali@example.test", "kareem@example.test", "reem@example.test",
)  # fmt: skip


def dt(day, hour=0, minute=0):
	return datetime(2026, 11, day, hour, minute)


class TodayBase(Base):
	NOW = NOW

	def setUp(self):
		p = mock.patch.object(load, "cairo_now", return_value=self.NOW)
		p.start()
		self.addCleanup(p.stop)
		super().setUp()

	def seed(self):
		super().seed()
		s = self.site
		piece = lambda name, **kw: s.add(
			"Studio Piece", name=name, **{"archived": 0, "parked": 0, "modified": dt(24, 9), **kw}
		)  # noqa: E731
		version = lambda name, **kw: s.add("Studio Version", name=name, is_current=1, **kw)  # noqa: E731
		post = lambda name, **kw: s.add("Social Post", name=name, **kw)  # noqa: E731

		# founder: two versions waiting (PC-00163 for 2 days, PC-00188 for 1), oldest first
		piece("PC-00163", title="#3 Thank you, me", format="static", stage="In review", current_version="PC-00163-v2", verdict_label="RUN", score=4.2, modified=dt(23, 10))  # fmt: skip
		version("PC-00163-v2", piece="PC-00163", kind="static", rating_open=1)
		s.add("Studio Media", name="MED-1", kind="image", thumb_url="https://cdn.example.test/1/thumb.jpg", cdn_url="https://cdn.example.test/1/main.jpg")  # fmt: skip
		s.add("Studio Version Media", parent="PC-00163-v2", parenttype="Studio Version", idx=1, media="MED-1")
		s.piece_188 = s.row("Studio Piece", "PC-00188")
		s.piece_188.update(title="Pick one: Mango or Pistachio", stage="In review", current_version="PC-00188-v1", verdict_label="RUN", score=4.1, modified=dt(24, 9), parked=0)  # fmt: skip
		version("PC-00188-v1", piece="PC-00188", kind="video", rating_open=1)
		# a version already approved, and one Fix: neither is waiting
		piece(
			"PC-00170",
			title="Already approved",
			format="static",
			stage="In review",
			current_version="PC-00170-v1",
		)
		version("PC-00170-v1", piece="PC-00170", kind="static", review_outcome="Approved")

		# creator: kareem's pieces
		s.row("Studio Piece", "PC-00101").update(
			assignee="kareem", parked=0, modified=dt(24, 9)
		)  # To shoot: shots to film
		piece("PC-00112", title="Spoon through: Tiramisu", format="reel", stage="To edit", assignee="kareem", current_version="PC-00112-v1")  # sent back  # fmt: skip
		version("PC-00112-v1", piece="PC-00112", kind="video", review_outcome="Fix", review_reason="Open on the spoon by second 2", reviewed_by=FOUNDER_USER)  # fmt: skip
		piece(
			"PC-00120",
			title="Late script",
			format="reel",
			stage="Script",
			assignee="kareem",
			due_date=date(2026, 11, 24),
		)  # overdue
		piece(
			"PC-00121", title="Team script", format="reel", stage="Script", assignee_team="creators"
		)  # the creators' team
		piece(
			"PC-00130",
			title="Ali's script",
			format="reel",
			stage="Script",
			assignee="ali",
			due_date=date(2026, 11, 26),
		)
		piece(
			"PC-00160", title="Parked a while", format="reel", stage="Script", parked=1, parked_at=dt(10, 9)
		)  # lead: blocked

		# posts
		piece(
			"PC-00140",
			title="Gathering Box, opened",
			format="carousel",
			stage="Approved",
			current_version="PC-00140-v1",
		)
		version("PC-00140-v1", piece="PC-00140", kind="carousel", review_outcome="Approved")
		piece("PC-00175", title="Build a jar in 10", format="reel", stage="Scheduled", current_version="PC-00175-v1", assignee_team="creators")  # fmt: skip
		version("PC-00175-v1", piece="PC-00175", kind="video")
		piece(
			"PC-00310",
			title="Kitchen morning, raw",
			format="story",
			stage="Approved",
			current_version="PC-00310-v1",
		)
		version("PC-00310-v1", piece="PC-00310", kind="story", review_outcome="Approved")
		for i, status in enumerate(("posted", "", ""), 1):
			s.add("Studio Version Frame", parent="PC-00310-v1", parenttype="Studio Version", idx=i, asset=f"AST-{i}", status=status)  # fmt: skip
		# ready to post: by hand, slot in 55 minutes
		post("SP-2026-00221", title="Gathering Box, opened", studio_piece="PC-00140", studio_version="PC-00140-v1", studio_channel="Feed carousel", status="Scheduled", posting_mode="By hand", slot_time=dt(25, 15), assignee="abdelrahman", caption_ready=1, caption="x")  # fmt: skip
		# a hand-post that is not due for 3 hours: not yet
		post("SP-2026-00222", title="Later today", studio_piece="PC-00140", studio_version="PC-00140-v1", studio_channel="Feed static", status="Scheduled", posting_mode="By hand", slot_time=dt(25, 17), assignee="abdelrahman", caption_ready=1, caption="x")  # fmt: skip
		# didn't go out: yesterday 20:00 by system; and a failed one this morning
		post("SP-2026-00175", title="Build a jar in 10", studio_piece="PC-00175", studio_version="PC-00175-v1", studio_channel="Feed reel", status="Scheduled", posting_mode="By system", slot_time=dt(24, 20), assignee_team="creators", caption_ready=1, caption="x")  # fmt: skip
		post("SP-2026-00300", title="Failed this morning", studio_piece="PC-00175", studio_version="PC-00175-v1", studio_channel="Feed reel", status="Failed", posting_mode="By system", slot_time=dt(25, 9), caption_ready=1, caption="x")  # fmt: skip
		post("SP-2026-00301", title="Cancelled", studio_piece="PC-00175", studio_channel="Feed reel", status="Cancelled", slot_time=dt(24, 9))  # fmt: skip
		# stories: reem's story post today
		post("SP-2026-00310", title="Kitchen morning, raw", studio_piece="PC-00310", studio_version="PC-00310-v1", studio_channel="Story", status="Scheduled", posting_mode="By hand", slot_time=dt(25, 11), assignee="reem", caption_ready=1, caption="x")  # fmt: skip
		# blocked (lead): TikTok tomorrow evening, piece still in review, no caption
		post("SP-2026-00230", title="Pick one: Mango or Pistachio", studio_piece="PC-00188", studio_version="PC-00188-v1", studio_channel="TikTok", status="Draft", posting_mode="By system", slot_time=dt(26, 20, 30), caption_ready=0)  # fmt: skip
		# reads: one missing, one filed
		post("SP-2026-00190", title="Third jar she tried", studio_piece="PC-00175", studio_channel="Trial reel", status="Published", slot_time=dt(21, 19), assignee_team="creators")  # fmt: skip
		post("SP-2026-00191", title="Filed already", studio_piece="PC-00175", studio_channel="Trial reel", status="Published", slot_time=dt(21, 20))  # fmt: skip
		s.add("Post Results", name="PR-1", social_post="SP-2026-00191", age_bucket="72h", pulled_at=dt(24, 9))  # fmt: skip

		# unplanned on the account (founder)
		s.add("Studio Actual", name="instagram:1801", platform="instagram", kind="reel", posted_at=dt(23, 19, 42), post=None, match="")  # fmt: skip
		s.add("Studio Actual", name="instagram:1802", platform="instagram", kind="reel", posted_at=dt(22, 19, 42), post=None, match="ignored")  # fmt: skip
		s.add("Studio Actual", name="instagram:1803", platform="instagram", kind="reel", posted_at=dt(22, 18, 0), post="SP-2026-00175", match="hand")  # fmt: skip

		# decisions and ideas
		s.add(
			"Studio Decision",
			name="DEC-00007",
			question="Raise the WIN budget step?",
			status="Open",
			waiting_since=dt(24, 9),
		)
		s.add("Studio Decision", name="DEC-00006", question="Answered one", status="Answered")
		s.add("Studio Idea", name="IDEA-1", title="A jar for the late shift", status="Open")
		s.add("Studio Idea", name="IDEA-0", title="Older idea", status="Open", creation=dt(1, 9))
		s.add("Studio Idea", name="IDEA-X", title="Dropped", status="Dropped")

		# paid: R2b launched 18 Nov (day 7 = today), R3 launched 21 Nov (day 4 = yesterday); one ad queued for R4
		s.add("Studio Round", name="R2b", round_code="R2b", launch_date=date(2026, 11, 18), archived=0)
		s.add("Studio Round", name="R3", round_code="R3", launch_date=date(2026, 11, 21), archived=0)
		s.add(
			"Studio Ad",
			name="AD-00013",
			ad_name="reel-p18-v7",
			round="R2b",
			state="Testing",
			social_ad="SA-13",
			archived=0,
		)
		s.add("Studio Ad", name="AD-00015", ad_name="static-flavors-reviews", round="R3", state="Testing", social_ad="SA-15", archived=0)  # fmt: skip
		s.add(
			"Studio Ad",
			name="AD-00016",
			ad_name="settled",
			round="R2b",
			state="Winner",
			social_ad="SA-16",
			archived=0,
		)
		s.add("Studio Ad", name="AD-00020", ad_name="queued-one", round=None, state="Queued", archived=0)
		s.add(
			"Social Ad Daily",
			name="SAD-1",
			social_ad="SA-13",
			date=date(2026, 11, 20),
			spend=1008,
			purchases=6,
		)
		s.add(
			"Social Ad Daily",
			name="SAD-2",
			social_ad="SA-15",
			date=date(2026, 11, 23),
			spend=462,
			purchases=2,
		)

		# a shoot that was never confirmed
		s.add("Studio Shoot", name="SHOOT-0004", title="Old kitchen day", shoot_date=date(2026, 11, 20), status="Prep", archived=0)  # fmt: skip
		# an overdue one-off task of ali's
		s.add("Studio Task", name="TASK-000210", kind="todo", text="Chase the printer", assignee="ali", due=date(2026, 11, 23), done=0, skipped=0, sort_order=210, archived=0)  # fmt: skip
		s.add("Studio Task", name="TASK-000211", kind="todo", text="Far away", assignee="ali", due=date(2026, 12, 20), done=0, skipped=0, sort_order=211, archived=0)  # fmt: skip

		# signals the routines stored
		s.add("Studio Signal", name="2026-11-25:ai:daily-run:ai1", signal_date=date(2026, 11, 25), section="ai", src="daily-run", signal_key="ai1", level="info", text="Two ads are under 185 EGP.", owner_name="Abdelrahman", resolved=0)  # fmt: skip
		s.add("Studio Signal", name="2026-11-25:ai:daily-run:ai2", signal_date=date(2026, 11, 25), section="ai", src="daily-run", signal_key="ai2", level="info", text="R4 needs 3 more reels.", owner_name="Ali", resolved=0)  # fmt: skip
		s.add("Studio Signal", name="2026-11-25:paid:jobs-checks:gate1", signal_date=date(2026, 11, 25), section="paid", src="jobs-checks", signal_key="gate1", level="stop", text="Gate 1: only 71% of orders are tagged.", owner_name="Abdelrahman", resolved=0, ids_json='{"route": "/results"}')  # fmt: skip
		s.add("Studio Signal", name="2026-11-25:ai:daily-run:done", signal_date=date(2026, 11, 25), section="ai", src="daily-run", signal_key="done", level="info", text="Resolved one", owner_name="Ali", resolved=1)  # fmt: skip
		s.add("Studio Signal", name="2026-11-24:ai:daily-run:old", signal_date=date(2026, 11, 24), section="ai", src="daily-run", signal_key="old", level="info", text="Yesterday's", owner_name="Ali", resolved=0)  # fmt: skip

	# ---- helpers --------------------------------------------------------------------------------
	@staticmethod
	def block(out, key):
		return next((b for b in out["blocks"] if b["key"] == key), None)

	def ids(self, out, key):
		b = self.block(out, key)
		return [l["id"] for l in b["lines"]] if b else []

	def keys(self, out):
		return [b["key"] for b in out["blocks"]]
