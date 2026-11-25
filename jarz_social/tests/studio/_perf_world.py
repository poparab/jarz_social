"""A scalable world for the query-count tests: the paid world (content world, rules, three rounds) plus ``grow(n)``,
which adds ``n`` made-up pieces with versions, files, flavours, ratings, comments, verdicts, posts, reads and ads.
Names are made up; nothing here is real data. Everything is deterministic (no clock, no randomness), so the output
for one ``n`` is the same on every run (``test_perf_queries`` compares it with a stored fixture).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from jarz_social.tests.studio._content_world import media_row

DAY = datetime(2026, 11, 25, 14, 0)
FORMATS = ("static", "reel", "carousel", "story")
STAGES = (  # 12 long: the first 4 are In review, so every piece format waits for the founder; every stage appears
	"In review", "In review", "In review", "In review", "Approved", "Scheduled", "To shoot", "To edit", "Script", "Idea", "Posted", "Read",
)  # fmt: skip
CHANNELS = ("Feed static", "Feed reel", "Feed carousel", "Story", "TikTok")
FLAVOURS = ("red-velvet-cheesecake", "mango-cheesecake")


def grow(site, n: int, start: int = 0):
	"""Add ``n`` pieces ``PF-<i>`` (i from ``start``+1), each with 3 versions (the newest current), 2 files per
	version, a flavour, 3 ratings, 2 comments, a final verdict with a fix, 2 posts (one Published with a 72h read,
	one dated in the next days) and a Testing ad with daily numbers; every third piece also has a planned shot."""
	if not site.row("Studio Shoot", "SHOOT-F1"):
		site.add("Studio Shoot", name="SHOOT-F1", title="Made-up shoot", shoot_date=date(2026, 11, 28), status="Prep", archived=0)
	for k in range(start, start + n):
		i = k + 1
		piece = f"PF-{i:05d}"
		v1, v2, v3 = f"{piece}-v1", f"{piece}-v2", f"{piece}-v3"  # v3 is current
		fmt = FORMATS[k % len(FORMATS)]
		kind = {"reel": "video"}.get(fmt, fmt)
		stage = STAGES[k % len(STAGES)]  # the first 12 pieces cover every stage and every format
		site.add(
			"Studio Piece", name=piece, title=f"Made-up piece {i}", format=fmt, use="Feed + paid", stage=stage, persona="Household",
			situation="Jars for the house", layer="Hub", level=2, assignee=("kareem", "ali", "reem")[k % 3], archived=0, parked=None,
			current_version=v3, next_post=f"SPF-{i:05d}-b", verdict_label="RUN", verdict_phase="final", verdict_stale=0,
			creation=DAY - timedelta(days=30, hours=k), modified=DAY - timedelta(hours=k + 1), due_date=date(2026, 11, 26 + k % 3),
		)  # fmt: skip
		site.add("Studio Piece Flavour", parent=piece, parenttype="Studio Piece", flavour=FLAVOURS[k % 2], idx=1)
		site.add("Studio Script Line", parent=piece, parenttype="Studio Piece", lang="en", t="0-3", line=f"Made-up line {i}", idx=1)
		if k % 3 == 0:  # a planned shot, some with a reference link
			site.add("Studio Shot", name=f"SHF-{i:05d}", shoot="SHOOT-F1", what=f"Made-up shot {i}", done=0, archived=0, brief_why="why" if k % 2 == 0 else None)
			site.add("Studio Shot Piece", parent=f"SHF-{i:05d}", parenttype="Studio Shot", idx=1, piece=piece)
			if k % 2 == 0:
				site.add("Studio Ref Link", name=f"RLF-{i:05d}", reference="ref-f1", shot=f"SHF-{i:05d}", grade="strong", real=1)
		for j, v in enumerate((v1, v2, v3), 1):
			site.add(
				"Studio Version", name=v, piece=piece, version_no=j, kind=kind, is_current=int(j == 3), rating_open=1, hidden=0,
				locked=0, review_outcome=None, ready_for_ads=1, owner="kareem@jarz.test", creation=DAY - timedelta(days=5 - j, hours=k),
				modified=DAY - timedelta(hours=k + j), title=f"Made-up piece {i} cut {j}",
			)  # fmt: skip
			for f in (1, 2):
				m = 1000 + k * 10 + j * 3 + f
				site.add("Studio Media", **media_row(m, "video" if kind == "video" else "image"))
				site.add("Studio Version Media", parent=v, parenttype="Studio Version", media=f"MED-{m:09d}", lang=None, idx=f)
				if kind == "story":
					a = f"ASF-{i}-{j}-{f}"
					site.add("Studio Asset", name=a, title=f"Frame {a}", kind="Story frame", media=f"MED-{m:09d}", rating_open=1, hidden=0, archived=0)  # fmt: skip
					site.add("Studio Version Frame", name=f"{v}-fr{f}", parent=v, parenttype="Studio Version", idx=f, asset=a, status="")  # fmt: skip
		site.add("Studio Gate Check", name=f"GCF-{i:05d}", piece=piece, kind="attest", check_key="claims", ok=1, detail="Made up", version=v3, caption_hash=None, at=DAY - timedelta(hours=k), creation=DAY - timedelta(hours=k))  # fmt: skip
		if k % 2:
			site.add("Studio Creative Reading", name=f"{v3}::read", text_ar="نص", text_en=f"Made-up reading {i}", claims_json="[]")
		for person, score in (("abdelrahman", 4), ("ali", 5), ("kareem", 3)):
			site.add("Studio Rating", name=f"{v3}::{person}", version=v3, person=person, score=score, comment=f"c{k}", rated_at=DAY - timedelta(hours=k))  # fmt: skip
		for c in (1, 2):
			site.add("Comment", name=f"COMF-{i}-{c}", comment_type="Comment", reference_doctype="Studio Version", reference_name=v3, content=f"Note {c}", comment_email="ali@jarz.test", studio_frame=None, creation=DAY - timedelta(hours=k + c))  # fmt: skip
		vrd = f"VRD-F{i:05d}"
		site.add("Studio Verdict", name=vrd, piece=piece, version=v3, phase="final", verdict="RUN", sell=4.0, pct=80, stale=0, judged_on=date(2026, 11, 24), judged_by="claude", creation=DAY - timedelta(hours=k), why="Made up", stops="Made up")  # fmt: skip
		site.add("Studio Verdict Fix", parent=vrd, parenttype="Studio Verdict", fix="0-3 s: made-up fix", idx=1)
		published = f"SPF-{i:05d}-a"
		site.add(
			"Social Post", name=published, studio_piece=piece, studio_version=v3, studio_channel=CHANNELS[k % 5], status="Published",
			posting_mode="By hand", slot_time=DAY - timedelta(days=3, hours=k), caption=f"Caption {i}", caption_ready=1, permalink=f"https://social.example.test/p/{i}/",
			modified=DAY - timedelta(days=3),
		)  # fmt: skip
		site.add("Post Results", name=f"PRF-{i}", social_post=published, age_bucket="72h", pulled_at=DAY - timedelta(days=1), views=1000 + k, hold3_pct=20.5, likes=10, saves=3, shares=2, comments=1)  # fmt: skip
		site.add(
			"Social Post", name=f"SPF-{i:05d}-b", studio_piece=piece, studio_version=v3, studio_channel=CHANNELS[(k + 1) % 5], status="Scheduled",
			posting_mode="By system", slot_time=DAY + timedelta(days=1 + k % 12, hours=k % 5), caption=f"Next caption {i}", caption_ready=1,
			assignee="abdelrahman", modified=DAY - timedelta(hours=k),
		)  # fmt: skip
		ad = f"ADF-{i:05d}"
		site.add("Studio Ad", name=ad, ad_name=f"made-up-ad-{i}", state="Testing", round="R2b" if k % 2 else "R3", piece=piece, version=v3, social_ad=f"SAF-{i}", archived=0, owner="abdelrahman@jarz.test", creation=DAY - timedelta(days=4), modified=DAY - timedelta(hours=k))  # fmt: skip
		for d in range(3):
			site.add("Social Ad Daily", social_ad=f"SAF-{i}", date=date(2026, 11, 20 + d), spend=100 + k, purchases=1 + k % 3, purchase_value=300, impressions=1000, reach=800, clicks=20, video_plays_3s=200)  # fmt: skip


def more_versions(site, piece: str, n: int):
	"""Add ``n`` older versions to ``piece`` (numbered after its newest), each with 2 files, 3 ratings, a comment, a final
	verdict and a cancelled post: the rows that make one ``pieces.get`` bigger."""
	have = max((r.get("version_no") or 0) for r in site.rows("Studio Version") if r.get("piece") == piece)
	for j in range(have + 1, have + n + 1):
		v = f"{piece}-v{j}"
		site.add("Studio Version", name=v, piece=piece, version_no=j, kind="static", is_current=0, rating_open=1, hidden=0, locked=1, review_outcome="Fix", review_reason="Made up", ready_for_ads=0, owner="kareem@jarz.test", creation=DAY - timedelta(days=40 - j), modified=DAY - timedelta(days=30 - j), title=f"{piece} cut {j}")  # fmt: skip
		for f in (1, 2):
			m = 5000 + j * 3 + f
			site.add("Studio Media", **media_row(m))
			site.add("Studio Version Media", parent=v, parenttype="Studio Version", media=f"MED-{m:09d}", lang=None, idx=f)
		for person, score in (("abdelrahman", 2), ("ali", 3), ("kareem", 3)):
			site.add("Studio Rating", name=f"{v}::{person}", version=v, person=person, score=score, comment=None, rated_at=DAY - timedelta(days=20 - j))  # fmt: skip
		site.add("Comment", name=f"COMM-{piece}-{j}", comment_type="Comment", reference_doctype="Studio Version", reference_name=v, content="Older note", comment_email="ali@jarz.test", studio_frame=None, creation=DAY - timedelta(days=20 - j))  # fmt: skip
		vrd = f"VRD-M{piece[-5:]}{j}"
		site.add("Studio Verdict", name=vrd, piece=piece, version=v, phase="final", verdict="FIX", sell=3.0, pct=60, stale=1, judged_on=date(2026, 11, 1), judged_by="claude", creation=DAY - timedelta(days=20 - j), why="Made up", stops="Made up")  # fmt: skip
		site.add("Social Post", name=f"SPM-{piece[-5:]}-{j}", studio_piece=piece, studio_version=v, studio_channel="Feed static", status="Cancelled", posting_mode="By hand", slot_time=DAY - timedelta(days=20 - j), caption="Old", caption_ready=1, modified=DAY - timedelta(days=20 - j))  # fmt: skip
