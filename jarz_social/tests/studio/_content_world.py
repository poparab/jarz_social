"""A small content world for the pieces / versions / calendar / inbox endpoint tests (Wednesday 25 November 2026).

from jarz_social.tests.studio._content_world import World
w = World(self)                       # FakeSite + rows; w.site, w.ids
w.site.login(w.USERS["ali"], ["Studio Marketing Lead"])
"""

from __future__ import annotations

from datetime import date, datetime
from unittest import mock

from jarz_social.tests.studio._stub import FakeSite

USERS = {
	"abdelrahman": "abdelrahman@jarz.test",
	"ali": "ali@jarz.test",
	"kareem": "kareem@jarz.test",
	"reem": "reem@jarz.test",
}
ROLES = {
	"abdelrahman": ["Studio Founder"],
	"ali": ["Studio Marketing Lead"],
	"kareem": ["Studio Creator"],
	"reem": ["Studio Story Lead"],
}
NOW = datetime(2026, 11, 25, 14, 0, 0)
CDN = "https://cdn.example.test/review"


def media_row(n, kind="image", **extra):
	name = f"MED-{n:09d}"
	row = {
		"name": name, "kind": kind, "cdn_url": f"{CDN}/{name}/main", "thumb_url": f"{CDN}/{name}/thumb.jpg",
		"poster_url": f"{CDN}/{name}/poster.jpg" if kind == "video" else None, "feed_url": f"{CDN}/{name}/feed",
		"width": 1080, "height": 1350 if kind == "image" else 1920, "duration_s": 24.0 if kind == "video" else None,
		"lang": None,
	}  # fmt: skip
	row.update(extra)
	return row


class World:
	USERS = USERS
	ROLES = ROLES

	def __init__(self, test):
		self.test = test
		self.site = site = FakeSite(test)
		site.clock = NOW
		site.children = {
			**site.children,
			"Studio Piece": {"flavours": "Studio Piece Flavour", "script_lines": "Studio Script Line"},
			"Studio Version": {"media": "Studio Version Media", "frames": "Studio Version Frame"},
			"Social Post": {"assets": "Post Asset"},
		}
		for target in ("jarz_social.services.studio.load.cairo_now",):
			p = mock.patch(target, lambda: NOW)
			p.start()
			test.addCleanup(p.stop)
		for target in (
			"jarz_social.services.studio.pieces_api.today_cairo",
			"jarz_social.services.studio.inbox_api.today_cairo",  # v1.14: the Rate backlog parks what is older than 60 days
			"jarz_social.services.studio.usage.today_cairo",  # v1.14: the Library flags
		):
			p = mock.patch(target, lambda: date(2026, 11, 25))
			p.start()
			test.addCleanup(p.stop)
		self.ids = {}
		self._people()
		self._flavours()
		self._content()
		site.validators["Studio Version"] = self._name_version
		site.validators["Studio Rating"] = self._name_rating
		site.login(USERS["ali"], ROLES["ali"])

	# ---- naming the stub cannot do (the real controllers do it) ---------------------------------
	def _name_version(self, doc):
		if doc.is_new() and not doc.name:
			nums = [
				r.get("version_no") or 0
				for r in self.site.rows("Studio Version")
				if r.get("piece") == doc.piece
			]
			doc.owner = self.site.user
			doc.version_no = max(nums + [0]) + 1
			doc.name = f"{doc.piece}-v{doc.version_no}"
			doc.is_current = 1
			doc.rating_open = 1
			doc.locked = 0
			for r in self.site.rows("Studio Version"):
				if r.get("piece") == doc.piece:
					r["is_current"] = 0
			self.site.set_value("Studio Piece", doc.piece, "current_version", doc.name, update_modified=False)

	def _name_rating(self, doc):
		if doc.is_new() and not doc.name:
			doc.name = f"{doc.version or doc.asset}::{doc.person}"

	# ---- rows ------------------------------------------------------------------------------------
	def _people(self):
		s = self.site
		for i, (key, full, role, must) in enumerate(
			(
				("abdelrahman", "Abdelrahman", "Founder", 1),
				("ali", "Ali", "Marketing Lead", 1),
				("kareem", "Kareem", "Creator", 1),
				("reem", "Reem", "Story Lead", 0),
			),
			1,
		):
			s.add(
				"Studio Person", name=key, person_key=key, full_name=full, studio_role=role, user=USERS[key],
				must_rate=must, enabled=1, sort_order=i,
			)  # fmt: skip

	def _flavours(self):
		s = self.site
		for fid, name in (
			("red-velvet-cheesecake", "Red Velvet Cheesecake"),
			("mango-cheesecake", "Mango Cheesecake"),
		):
			s.add("Studio Flavour", name=fid, flavour_id=fid, flavour_name=name, status="live")

	def _content(self):
		s = self.site
		for n in (100, 170, 177, 184, 121, 777, 778):
			s.add(
				"Studio Media",
				**media_row(n, "video" if n == 184 else "image", lang="ar" if n == 170 else None),
			)
		M = lambda n: f"MED-{n:09d}"  # noqa: E731
		# PC-00163: a static In review, v1 sent back, v2 waiting for the Founder
		s.add(
			"Studio Piece", name="PC-00163", legacy_id="cx-163", title="#3 Thank you, me", title_ar="شكراً لنفسي",
			format="static", use="Feed only", stage="In review", persona="Self-treater", situation="One jar for me",
			layer="Hub", level=2, no_flavour=0, assignee="kareem", owner=USERS["kareem"], archived=0,
			current_version="PC-00163-v2", next_post="SP-2026-00218", verdict_label="RUN", verdict_phase="final",
			verdict_stale=0, parked=None, creation=datetime(2026, 11, 10, 9), modified=datetime(2026, 11, 24, 18),
			script_holds='["Check the layer count"]', script_opening="Thank you, me",
		)  # fmt: skip
		s.add(
			"Studio Piece Flavour",
			parent="PC-00163",
			parenttype="Studio Piece",
			flavour="red-velvet-cheesecake",
			idx=1,
		)
		s.add(
			"Studio Script Line",
			parent="PC-00163",
			parenttype="Studio Piece",
			lang="ar",
			t="0-3",
			line="شكراً",
			idx=1,
		)
		s.add(
			"Studio Version", name="PC-00163-v1", piece="PC-00163", version_no=1, kind="static", is_current=0,
			rating_open=1, hidden=0, locked=1, review_outcome="Fix", review_reason="Move the headline",
			reviewed_by=USERS["abdelrahman"], reviewed_at=datetime(2026, 11, 22, 13), owner=USERS["kareem"],
			creation=datetime(2026, 11, 20, 10), modified=datetime(2026, 11, 22, 13), tags="Old version\nx",
		)  # fmt: skip
		s.add(
			"Studio Version", name="PC-00163-v2", piece="PC-00163", version_no=2, kind="static", is_current=1,
			rating_open=1, hidden=0, locked=1, review_outcome=None, owner=USERS["kareem"], title="#3 Thank you, me (cut 2)",
			creation=datetime(2026, 11, 22, 13, 10), modified=datetime(2026, 11, 24, 9, 30), ready_for_ads=0,
			batch_name="Statics round", batch="b31",
		)  # fmt: skip
		for v, nums in (("PC-00163-v1", [100]), ("PC-00163-v2", [170, 177])):
			for i, n in enumerate(nums, 1):
				s.add(
					"Studio Version Media", parent=v, parenttype="Studio Version", media=M(n),
					lang="ar" if n == 170 else "en" if n == 177 else None, idx=i,
				)  # fmt: skip
		s.add("Studio Rating", name="PC-00163-v2::abdelrahman", version="PC-00163-v2", person="abdelrahman", score=4,
			comment="Strong", rated_at=datetime(2026, 11, 24, 10))  # fmt: skip
		s.add("Studio Rating", name="PC-00163-v2::ali", version="PC-00163-v2", person="ali", score=5, comment=None,
			rated_at=datetime(2026, 11, 24, 11))  # fmt: skip
		s.add("Comment", name="COM-1", comment_type="Comment", reference_doctype="Studio Version",
			reference_name="PC-00163-v2", content="<p>Looks right</p>", comment_email=USERS["ali"],
			studio_frame=None, creation=datetime(2026, 11, 24, 12))  # fmt: skip
		s.add("Comment", name="COM-2", comment_type="Comment", reference_doctype="Studio Version",
			reference_name="PC-00163-v2", content="Cut the closing line", comment_email=USERS["abdelrahman"],
			studio_frame=None, creation=datetime(2026, 11, 24, 13))  # fmt: skip
		s.add(
			"Studio Verdict", name="VRD-000489", piece="PC-00163", version="PC-00163-v2", phase="final", verdict="RUN",
			sell=4.2, pct=81, conf="medium", judged_on=date(2026, 11, 24), why="Opens on the spoon", stops="Repeats the title",
			stale=0, judged_by="claude", batch="b31", creation=datetime(2026, 11, 24, 9),
		)  # fmt: skip
		s.add(
			"Studio Verdict Fix",
			parent="VRD-000489",
			parenttype="Studio Verdict",
			fix="12-15 s: cut the closing line",
			idx=1,
		)
		s.add(
			"Social Post", name="SP-2026-00218", title=None, studio_piece="PC-00163", studio_version="PC-00163-v2",
			studio_channel="Feed static", slot_time=datetime(2026, 12, 1, 13), status="Draft", posting_mode="By hand",
			assignee="abdelrahman", caption="اتعاملي مع نفسك بلطف\n#JarzEgypt", caption_ready=1, post_how="Save the files.",
			modified=datetime(2026, 11, 24, 18, 30),
		)  # fmt: skip
		s.add("Post Asset", parent="SP-2026-00218", parenttype="Social Post", studio_media=M(170), idx=1)
		s.add("Post Asset", parent="SP-2026-00218", parenttype="Social Post", studio_media=M(177), idx=2)

		# PC-00188: a reel In review, nobody has rated it
		s.add(
			"Studio Piece", name="PC-00188", legacy_id="cx-188", title="Pick one: Mango or Pistachio", format="reel",
			use="Feed only", stage="In review", assignee="kareem", owner=USERS["kareem"], archived=0,
			current_version="PC-00188-v1", next_post="SP-2026-00224", verdict_label="RUN", verdict_phase="final",
			creation=datetime(2026, 11, 12), modified=datetime(2026, 11, 24, 9, 30),
		)  # fmt: skip
		s.add(
			"Studio Version", name="PC-00188-v1", piece="PC-00188", version_no=1, kind="video", is_current=1,
			rating_open=1, hidden=0, locked=0, owner=USERS["kareem"], creation=datetime(2026, 11, 22, 13, 10),
			modified=datetime(2026, 11, 24, 9, 30),
		)  # fmt: skip
		s.add(
			"Studio Version Media",
			parent="PC-00188-v1",
			parenttype="Studio Version",
			media=M(184),
			lang=None,
			idx=1,
		)
		s.add(
			"Studio Verdict", name="VRD-000564", piece="PC-00188", version="PC-00188-v1", phase="final", verdict="RUN",
			sell=4.1, pct=79, stale=0, judged_on=date(2026, 11, 24), judged_by="claude", creation=datetime(2026, 11, 24, 9),
		)  # fmt: skip
		s.add(
			"Social Post", name="SP-2026-00224", studio_piece="PC-00188", studio_version="PC-00188-v1",
			studio_channel="Feed reel", slot_time=datetime(2026, 11, 27, 20), status="Draft", posting_mode="By system",
			caption="مانجا ولا فستق؟ #JarzEgypt", caption_ready=1, modified=datetime(2026, 11, 24, 9),
		)  # fmt: skip

		# an Idea, a parked Script, an Approved
		s.add("Studio Piece", name="PC-00001", title="Tiramisu idea", format="reel", stage="Idea", archived=0,
			assignee=None, assignee_team="claude", modified=datetime(2026, 11, 20))  # fmt: skip
		s.add("Studio Piece", name="PC-00002", title="Parked script", format="static", stage="Script", archived=0,
			parked="Waits for the label", parked_by="ali", parked_at=datetime(2026, 11, 21), assignee="ali",
			modified=datetime(2026, 11, 21))  # fmt: skip
		s.add("Studio Piece", name="PC-00003", title="Story set", format="story", use="Stories only", stage="To edit",
			archived=0, assignee="reem", owner=USERS["reem"], due_date=date(2026, 11, 26), modified=datetime(2026, 11, 22))  # fmt: skip
		# a Script-stage piece (no versions allowed yet) owned by someone else
		s.add("Studio Piece", name="PC-00004", title="Not mine", format="static", stage="To shoot", archived=0,
			assignee="ali", owner=USERS["ali"], modified=datetime(2026, 11, 22), due_date=date(2026, 11, 27))  # fmt: skip

		# assets
		s.add("Studio Asset", name="AST-1", title="Kitchen clip", kind="Kitchen shot", media=M(121), rating_open=1,
			hidden=0, archived=0, status="New", creation=datetime(2026, 11, 20))  # fmt: skip
		s.add("Studio Asset", name="AST-2", title="Story frame A", kind="Story frame", media=M(121), rating_open=1,
			hidden=0, archived=0, status="New", creation=datetime(2026, 11, 21), uploaded_by="reem")  # fmt: skip
		s.add("Studio Asset", name="AST-3", title="A customer photo", kind="Customer content", media=M(777),
			rating_open=1, hidden=0, archived=0, status="New", consent_status="Asked", creation=datetime(2026, 11, 19))  # fmt: skip
		s.add("Studio Asset", name="AST-4", title="Given customer photo", kind="Customer content", media=M(778),
			rating_open=1, hidden=0, archived=0, status="New", consent_status="Given", consent_scope="Organic only",
			creation=datetime(2026, 11, 18))  # fmt: skip

	def call(self, fn, *args, **kwargs):
		"""Call a decorated endpoint; returns the result, or None with ``self.site.error`` set."""
		self.site.response.clear()
		return fn(*args, **kwargs)
