"""A SMALL synthetic export for the importer tests (invented rows, no private data).

    ex = Synth(self)          # writes the jsonl files into a temp folder; ex.dir is the export_dir
    ex.add("votes", {...})    # extra rows before ``ex.write()``
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile

CF = "https://d2kmxpqxfsin2u.cloudfront.net/review/"
PREFIX = "review/legacy-0123456789abcdef"


def body(**kw) -> str:
	return json.dumps(kw, ensure_ascii=False)


def base_rows() -> dict[str, list[dict]]:
	T = "2026-11-10T10:00:00+00:00"
	return {
		"people": [
			{"k": "abdelrahman", "n": "Abdelrahman", "req": 1, "admin": 1, "token": "MASKED", "ord": 0, "role": "founder"},
			{"k": "ali", "n": "Ali", "req": 1, "admin": 0, "token": "MASKED", "ord": 1, "role": "marketing"},
			{"k": "reem", "n": "Reem", "req": 1, "admin": 0, "token": "MASKED", "ord": 2, "role": "stories"},
			{"k": "asmaa", "n": "Asmaa", "req": 0, "admin": 0, "token": "MASKED", "ord": 3, "role": "creator"},
		],
		"flavour": [
			{"id": "mango-cheesecake", "name": "Mango Cheesecake", "status": "live", "available_from": "2026-11-09", "available_to": "", "note": "", "ord": 1, "archived": 0, "created": T, "updated": T},
			{"id": "tiramisu", "name": "Tiramisu", "status": "paused", "available_from": "", "available_to": "", "note": "", "ord": 2, "archived": 0, "created": T, "updated": T},
		],
		"st_claim": [{"id": "low-sugar", "text_en": "low sugar", "text_ar": "سكر أقل", "status": "APPROVED", "keywords": '["low sugar"]'}],
		"rule": [
			{"id": 1, "key": "winner_max_cpp", "value": "185", "valid_from": "2026-11-06", "note": "", "archived": 0, "created": T, "updated": T},
			{"id": 2, "key": "winner_max_cpp", "value": "150", "valid_from": "2026-11-17", "note": "Moved", "archived": 0, "created": T, "updated": T},
			{"id": 3, "key": "veto_hours", "value": "4", "valid_from": "2026-11-06", "note": "", "archived": 0, "created": T, "updated": T},
			{"id": 4, "key": "made_up_rule", "value": "7", "valid_from": "2026-11-06", "note": "A rule nobody registered", "archived": 0, "created": T, "updated": T},
			{"id": 5, "key": "made_up_rule", "value": "9", "valid_from": "2026-11-06", "note": "", "archived": 0, "created": T, "updated": T},
		],
		"st_moment": [
			{"id": "ev-1", "kind": "launch", "title": "Mango returns", "date": "2026-11-09", "end_date": "", "flavour_id": "mango-cheesecake", "parent_id": None, "offset_days": None, "owner": "abdelrahman", "note": "", "meta": "{}", "archived": 0, "created": T, "updated": T},
			{"id": "ev-2", "kind": "hero_window", "title": "Window", "date": "", "end_date": "2026-11-12", "flavour_id": None, "parent_id": "ev-1", "offset_days": 1, "owner": "", "note": "", "meta": "{}", "archived": 0, "created": T, "updated": T},
		],
		"st_launch": [{"moment_id": "ev-1", "reveal_time": "12:00", "stage": "live", "label": "old", "name_rule": 1, "approved_lines": '["A line"]', "updated": T}],
		"st_piece": [
			_piece("cx-1", "Idea piece", "Idea", "reel"),
			_piece("cx-2", "Reviewed reel", "In review", "reel", owner="ali", team="", level=2, launch_id="ev-1"),
			_piece("cx-3", "Archived static", "To shoot", "static", archived=1),
			_piece("cx-4", "Posted reel", "Posted", "reel", owner="creators", team=""),
		],
		"st_script_line": [
			{"id": 1, "piece_id": "cx-2", "lang": "en", "t": "0-3", "line": "English first", "ord": 0},
			{"id": 2, "piece_id": "cx-2", "lang": "ar", "t": "0-3", "line": "عربي", "ord": 0},
			{"id": 3, "piece_id": "cx-2", "lang": "ar", "t": "", "line": "   ", "ord": 1},
		],
		"st_piece_flavour": [
			{"piece_id": "cx-2", "flavour_id": "mango-cheesecake"},
			{"piece_id": "cx-2", "flavour_id": "ghost-flavour"},
		],
		"items": [
			{"id": "i1", "ord": 1.0, "status": "open", "updated": T, "body": body(title="Cut one", kind="video", v=1, group="g1", tags=["Old version"], xtags=["Voted"], created="2026-11-01T10:00:00Z", media=[{"k": "video", "a": CF + "b1/reel-1.mp4", "t": CF + "b1/reel-1_t.jpg", "w": 1080, "h": 1920}], verdict="Run", verdictWhy="Strong hook")},
			{"id": "i2", "ord": 2.0, "status": "closed", "updated": T, "body": body(title="Cut two", kind="video", v=2, group="g1", created="2026-11-05T10:00:00Z", media=[{"k": "video", "a": "2026-11-05-batch/reel-2.mp4", "w": 1080, "h": 1920}], route="ads", ad={"headline": "اسمعوا", "primary": "Primary text"})},
			{"id": "i3", "ord": 3.0, "status": "open", "updated": T, "body": body(title="Kitchen clip", kind="video", lib="kitchen", media=[{"k": "video", "a": "kitchen/k1.mp4"}])},
			{"id": "i4", "ord": 4.0, "status": "open", "updated": T, "body": body(title="Story frame", kind="static", tags=["story"], hide=True, media=[{"k": "image", "a": "story/f1.jpg"}, {"k": "image", "a": "story/f2.jpg"}])},
			{"id": "i5", "ord": 5.0, "status": "open", "updated": T, "body": body(title="Shares a file", kind="static", media=[{"k": "image", "a": "story/f1.jpg"}])},
			{"id": "i6", "ord": 6.0, "status": "open", "updated": T, "body": "not json"},
			{"id": "i7", "ord": 7.0, "status": "open", "updated": T, "body": body(title="Bad path", kind="static", media=[{"k": "image", "a": "x/../../etc/passwd"}])},
		],
		"st_version": [
			{"id": 1, "piece_id": "cx-2", "media_id": "i2", "ord": 0},
			{"id": 2, "piece_id": "cx-2", "media_id": "i1", "ord": 1},
			{"id": 3, "piece_id": "cx-4", "media_id": "i1", "ord": 0},
			{"id": 4, "piece_id": "cx-9", "media_id": "i1", "ord": 0},
		],
		"votes": [
			{"item": "i1", "k": "reem", "s": 5, "c": "great", "t": "2026-11-02T10:00:00+00:00"},
			{"item": "i1", "k": "ali", "s": 3, "c": "", "t": "2026-11-02T11:00:00+00:00"},
			{"item": "i3", "k": "reem", "s": 4, "c": "", "t": "2026-11-02T12:00:00+00:00"},
			{"item": "i4", "k": "ali", "s": 0, "c": "frame comment", "t": "2026-11-02T12:30:00+00:00"},
			{"item": "i3", "k": "nobody", "s": 2, "c": "", "t": "2026-11-02T12:00:00+00:00"},
			{"item": "gone", "k": "reem", "s": 2, "c": "", "t": "2026-11-02T12:00:00+00:00"},
		],
		"st_review": [
			{"id": 1, "piece_id": "cx-2", "mode": 1, "tier": "hard", "why": "[]", "sent_at": "2026-11-03 10:00", "veto_until": "", "outcome": "approved", "outcome_by": "abdelrahman", "outcome_at": "2026-11-03T10:00:00+00:00", "note": "", "gate": '{"media_id": "i2"}'},
			{"id": 2, "piece_id": "cx-2", "mode": 1, "tier": "hard", "why": "[]", "sent_at": "2026-11-03 10:00", "veto_until": "", "outcome": "withdrawn", "outcome_by": "", "outcome_at": "", "note": "", "gate": '{"media_id": "i1"}'},
		],
		"st_verdict": [
			{"id": 1, "piece_id": "cx-2", "verdict": "FIX", "phase": "script", "sell": 3.0, "pct": 60.0, "conf": "", "at": "2026-11-02", "batch": "b", "why": "w", "stops": "s", "fixes": '["one", "two"]', "stale": 0, "by": "claude", "created": "2026-11-02T09:00:00+00:00"},
			{"id": 2, "piece_id": "cx-2", "verdict": "RUN", "phase": "final", "sell": 4.0, "pct": 80.0, "conf": "high", "at": "2026-11-06", "batch": "b2", "why": "w", "stops": "", "fixes": "[]", "stale": 0, "by": "claude", "created": "2026-11-06T09:00:00+00:00"},
		],
		"st_gate": [
			{"id": 1, "piece_id": "cx-2", "media_id": "i2", "cap_hash": "abc", "kind": "attest", "check_key": "voice_en", "ok": 1, "detail": "", "by": "claude", "at": "2026-11-06T09:00:00+00:00"},
			{"id": 2, "piece_id": "cx-2", "media_id": "i2", "cap_hash": "abc", "kind": "attest", "check_key": "facts", "ok": 0, "detail": "", "by": "claude", "at": "2026-11-06T09:00:00+00:00"},
			{"id": 3, "piece_id": "cx-2", "media_id": "i2", "cap_hash": "abc", "kind": "attest", "check_key": "nonsense", "ok": 1, "detail": "", "by": "claude", "at": "2026-11-06T09:00:00+00:00"},
		],
		"st_shows": [
			{"piece_id": "cx-2", "media_id": "i2", "text_ar": "نص", "text_en": "JARZ", "flavours_named": "[]", "flavours_shown": '["mango-cheesecake", "unknown"]', "prices": "[120]", "claims": "[]", "date_words": "[]", "date_ref": "", "label": "old", "tease": 0, "by": "claude", "at": "2026-11-06T09:00:00+00:00"},
		],
		"st_post": [
			_post("ev-10", "cx-2", "Feed reel", "2026-11-20", "20:00", "planned", title="Slot title"),
			_post("ev-11", "cx-4", "Trial reel → feed", "2026-11-13", "16:30", "posted", posted_at="2026-11-13T14:49:00+00:00", posted_by="ali"),
			_post("ev-12", None, "Feed static", "2026-11-01", "", "skipped", note="Not posted"),
			_post("ev-13", "cx-1", "Feed static", "2026-11-15", "10:00", "planned", archived=1),
			_post("ev-14", "cx-2", "Carrier pigeon", "2026-11-15", "10:00", "planned"),
		],
		"st_read": [
			{"id": 1, "post_id": "ev-11", "ad_id": None, "win": "72h", "hold3": 55.5, "watch": 5.5, "sends": 2, "reach": 100, "views": 120, "len": 20.0, "by": "claude", "at": "2026-11-16T07:00:00+00:00"},
			{"id": 2, "post_id": None, "ad_id": 1, "win": "d4", "hold3": 1.0, "watch": 1.0, "sends": 0, "reach": 1, "views": 1, "len": None, "by": "claude", "at": "2026-11-16T07:00:00+00:00"},
		],
		"st_actual": [
			{"id": 1, "platform": "instagram", "kind": "story", "ext_id": "s1", "permalink": "", "posted_at": "2026-11-10T20:00:00+02:00", "caption": "", "thumb_url": "", "ad_name": "", "campaign": "", "adset": "", "post_id": "task:2", "match": "hand", "score": None, "at": T},
			{"id": 2, "platform": "meta_ads", "kind": "ad", "ext_id": "a1", "permalink": "", "posted_at": "", "caption": "", "thumb_url": "", "ad_name": "x", "campaign": "", "adset": "", "post_id": None, "match": "", "score": None, "at": T},
			{"id": 3, "platform": "instagram", "kind": "reel", "ext_id": "r1", "permalink": "", "posted_at": "2026-11-13T16:49:00+02:00", "caption": "c", "thumb_url": "", "ad_name": "", "campaign": "", "adset": "", "post_id": "ev-gone", "match": "auto", "score": 0.9, "at": T},
		],
		"st_shoot": [
			{"id": "sh-1", "title": "Home shoot", "date": "2026-11-12", "time": "10:00", "place": "Home", "people": "", "kit": "", "notes": "", "status": "Prep", "owner": "ali", "team": "", "key": "day:x", "legacy_cal": "", "archived": 0, "created": T, "updated": T},
			{"id": "sh-2", "title": "Old shoot", "date": "", "time": "", "place": "", "people": "", "kit": "", "notes": "", "status": "Done", "owner": None, "team": "creators", "key": "", "legacy_cal": "", "archived": 1, "created": T, "updated": T},
		],
		"cxshoot": [{"id": "sh-1", "body": body(footage="Drive folder A"), "created": T, "updated": T, "archived": 0}],
		"st_shot": [
			{"id": 1, "shoot_id": "sh-1", "setup": "Table", "ord": 1.0, "what": "Pour", "len_s": 5.0, "note": "", "ar": "", "en": "", "brief": body(why="Because", frame="9:16"), "done": 1, "done_by": "ali", "done_at": "2026-11-12T11:00:00+00:00", "archived": 0, "updated": T},
			{"id": 2, "shoot_id": "sh-2", "setup": "", "ord": 1.0, "what": "Old", "len_s": None, "note": "", "ar": "", "en": "", "brief": "{}", "done": 0, "done_by": None, "done_at": "", "archived": 0, "updated": T},
		],
		"st_shot_piece": [{"shot_id": 1, "piece_id": "cx-2"}, {"shot_id": 1, "piece_id": "cx-nope"}],
		"comp": [
			{"k": "rival", "updated": T, "body": body(name="Rival", group="eg-cafe", market="EG", ig="rival.eg", stats={"followers": 10, "live_ads": 2}, notes=[{"k": "claude", "n": "Claude", "t": "2026-11-11T13:23:15+0000", "c": "A note"}], img={"a": "/review/media/ref-1/c.jpg", "w": 10, "h": 10})},
			{"k": "gone", "updated": T, "body": body(name="Gone", group="oom", removed={"k": "claude", "n": "Claude", "t": "2026-11-11T13:23:15+0000", "why": "closed"})},
		],
		"ref": [
			{"id": "ad-1", "status": "short", "created": T, "updated": T, "body": body(title="A ref", brand="Rival", media="static", comp="rival", src="x", hook=3, format=99, persona="self", made=["i2", "nope"], links=[{"l": "Playbook", "u": "https://example.test/p"}], metrics={"reach": 5, "bogus": 1}, img={"a": "/review/media/ref-1/a.jpg"}, kind="Product")},
			{"id": "ad-2", "status": "weird", "created": T, "updated": T, "body": body(title="B ref", comp="missing-comp")},
		],
		"st_ref_link": [
			{"id": 1, "ref_id": "ad-1", "shot_id": 1, "piece_id": None, "grade": "strong", "real": 1, "judged_by": "claude", "judged_at": "2026-11-12T11:00:00+00:00", "note": ""},
			{"id": 2, "ref_id": "ad-1", "shot_id": None, "piece_id": "cx-2", "grade": "", "real": 1, "judged_by": "", "judged_at": "", "note": ""},
			{"id": 3, "ref_id": "ad-1", "shot_id": 2, "piece_id": None, "grade": "", "real": 1, "judged_by": "", "judged_at": "", "note": ""},
			{"id": 4, "ref_id": "ad-zzz", "shot_id": None, "piece_id": "cx-2", "grade": "", "real": 1, "judged_by": "", "judged_at": "", "note": ""},
		],
		"st_task": [
			_task(1, "todo", "Ring the printer", owner="ali", due="2026-11-20", time="09:00"),
			_task(2, "story", "Stories, evening", owner="reem", due="2026-11-10", time="20:15", done=1, done_by="reem", done_at="2026-11-10T18:30:00+00:00"),
			_task(3, "story", "Stories, noon", owner="reem", due="2026-11-12", time="12:00"),
			_task(4, "story", "Stories, skipped", owner="reem", due="2026-11-13", time="12:00", skipped=1, note="Won't post: no photos"),
			_task(5, "story", "Stories, empty", owner="reem", due="2026-11-14", time="12:00"),
			_task(6, "prep", "Jars for the shoot: 2 Mango Large", owner="abdelrahman", shoot_id="sh-1", src_key="jars:sh-1"),
			_task(7, "prep", "Prep of an archived shoot", shoot_id="sh-2"),
			_task(8, "tick", "tick"),
			_task(9, "story", "No due date", owner="reem"),
		],
		"st_task_media": [
			{"task_id": 2, "media_id": "sty-1", "ord": 0, "status": "posted", "reason": "", "set_by": "reem", "set_at": "2026-11-10T18:30:00+00:00"},
			{"task_id": 2, "media_id": "i4", "ord": 1, "status": "skipped", "reason": "", "set_by": "reem", "set_at": ""},
			{"task_id": 3, "media_id": "sty-1", "ord": 0, "status": "", "reason": "", "set_by": "", "set_at": ""},
			{"task_id": 3, "media_id": "i1", "ord": 1, "status": "", "reason": "", "set_by": "", "set_at": ""},
		],
		"story": [
			{"id": "sty-1", "sha": "a" * 64, "srcsha": "", "status": "used", "created": T, "body": body(kind="photo", a="story/inbox/sty-1.jpg", t="story/inbox/sty-1_t.jpg", bytes=1818, cat="jars", flavour="mango-cheesecake", note="A photo", by="claude", w=1080, h=1920, dur=6.1, sha="a" * 64, statusBy="reem", statusAt="2026-11-10T18:00:00+00:00")},
		],
		"st_round": [{"id": "R1", "launch_date": "2026-11-07", "title": "Round 1", "owner": "abdelrahman", "note": "", "meta": '{"exception": "x"}', "archived": 0, "created": T, "updated": T}],
		"st_ad": [
			{"id": 1, "name": "reel-e08-v3", "piece_id": "cx-2", "media_id": "i2", "round_id": "R1", "adset": "A", "meta_ad_id": "", "state": "cbo", "archived": 0, "created": T, "updated": T, "cbo_on": "2026-11-15"},
			{"id": 2, "name": "other", "piece_id": "cx-2", "media_id": "i3", "round_id": None, "adset": "", "meta_ad_id": "", "state": "", "archived": 0, "created": T, "updated": T, "cbo_on": ""},
		],
		"st_metric": [{"ad_id": 2, "src": "meta", "date": "2026-11-12", "body": body(ads=[{"ad_id": "12025"}])}],
	}


def _piece(pid, title, stage, fmt, **kw) -> dict:
	T = "2026-11-04T10:00:00+00:00"
	r = {"id": pid, "title": title, "title_ar": "", "fmt": fmt, "series": "", "persona": "Household", "situation": "Jars for the house", "layer": "Hub", "level": 1, "use": "Feed + paid", "stage": stage, "owner": None, "team": "claude", "batch": "", "route": "", "no_flavour": 0, "script_len": "", "script_opening": "", "script_screen_ar": "", "script_screen_en": "", "script_block": "", "script_holds": "", "script_notes": "", "own_text": "", "note": "", "flag": "", "why": "", "score": "", "lane": "", "key": "", "archived": 0, "created": T, "updated": "2026-11-07T15:59:42+00:00", "launch_id": None, "parked": "", "parked_by": "", "parked_at": "", "ad_copy": ""}
	r.update(kw)
	return r


def _post(pid, piece, channel, date, time, status, **kw) -> dict:
	T = "2026-11-06T21:24:18+00:00"
	r = {"id": pid, "piece_id": piece, "title": "", "channel": channel, "date": date, "time": time, "status": status, "posted_at": "", "posted_by": "", "owner": None, "team": "creators", "moment_id": None, "offset_days": None, "note": "", "legacy_cal": "", "caption": "Caption", "post_how": "", "archived": 0, "created": T, "updated": T}
	r.update(kw)
	return r


def _task(tid, kind, text, **kw) -> dict:
	r = {"id": tid, "kind": kind, "text": text, "owner": None, "team": "", "due": "", "time": "", "done": 0, "skipped": 0, "done_by": "", "done_at": "", "shoot_id": None, "piece_id": None, "post_id": None, "src_key": "", "note": "", "ord": 0.0, "archived": 0, "created_by": "migration", "created": "2026-11-06T21:24:19+00:00", "auto_post": 0}
	r.update(kw)
	return r


class Synth:
	def __init__(self, test=None, mutate=None):
		self.dir = tempfile.mkdtemp(prefix="jarz-synth-")
		if test is not None:
			test.addCleanup(shutil.rmtree, self.dir, True)
		self.rows = base_rows()
		if mutate:
			mutate(self.rows)
		self.ledgers = {
			"posted.json": {"ev-11": {"media_id": "1789", "permalink": "https://www.instagram.com/reel/X/", "posted_at": "2026-11-13 16:49", "piece_id": "cx-4", "channel": "Trial reel"}},
			"feed_posted.json": {"ev-gone": {"media_id": "1", "permalink": "p", "posted_at": "2026-11-13 16:49"}},
		}
		self.write()

	def add(self, table: str, row: dict) -> None:
		self.rows.setdefault(table, []).append(row)

	def write(self) -> None:
		for t, rows in self.rows.items():
			with open(os.path.join(self.dir, t + ".jsonl"), "w", encoding="utf-8") as fh:
				for r in rows:
					fh.write(json.dumps(r, ensure_ascii=False) + "\n")
		os.makedirs(os.path.join(self.dir, "ledgers"), exist_ok=True)
		for n, d in self.ledgers.items():
			with open(os.path.join(self.dir, "ledgers", n), "w", encoding="utf-8") as fh:
				json.dump(d, fh)
