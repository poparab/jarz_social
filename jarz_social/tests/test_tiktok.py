"""TikTok Accounts API: requests, tokens, publish, status poll. No network, no site."""

import json
import unittest
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services import tiktok

NOW = datetime(2026, 11, 26, 12, 0, 0)


def make_settings(**kw):
	passwords = {"tiktok_access_token": "AT", "tiktok_refresh_token": "RT", "tiktok_client_secret": "CS"}
	passwords.update(kw.pop("passwords", {}))
	vals = {
		"tiktok_enabled": 1, "tiktok_client_key": "app-1", "tiktok_business_id": "biz-1",
		"tiktok_token_expires_at": NOW + timedelta(hours=5),
	}
	vals.update(kw)
	s = MagicMock()
	s.get.side_effect = lambda k, d=None: vals.get(k, d)
	s.get_password.side_effect = lambda k, raise_exception=True: passwords.get(k)
	return s


class Row(dict):
	__getattr__ = dict.get


def make_post(caption="hello", duration=30, ai=0):
	d = MagicMock()
	d.name = "SP-1"
	d.tiktok_publish_id = ""
	vals = {
		"caption": caption, "tiktok_publish_id": "", "ai_label": ai,
		"assets": [Row(media_type="VIDEO", url="https://cdn.example.com/v.mp4", duration_s=duration)],
	}
	d.get.side_effect = lambda k, default=None: vals.get(k, default)
	return d


def ok(data=None):
	return {"code": 0, "message": "OK", "request_id": "r", "data": data or {}}


class Open:
	"""The three locks open, so a publish can reach the network function (which is mocked)."""

	def __enter__(self):
		from jarz_social.services.studio.publish import checks

		for p in (
			patch.object(checks, "check_publish_action", return_value=[]),
			patch.object(checks, "guard_publish_action"),
			patch.object(tiktok, "posting_host_ok", return_value=True),
			patch.object(tiktok, "now_datetime", return_value=NOW),
			patch.object(tiktok, "_log"),
		):
			p.start()
		return self

	def __exit__(self, *a):
		patch.stopall()


class TestPublish(unittest.TestCase):
	def run_publish(self, settings, doc, responses):
		with Open(), patch.object(tiktok.frappe, "get_single", return_value=settings), \
			patch.object(tiktok, "_request", side_effect=responses) as rq:
			pid = tiktok.publish(doc)
		return pid, rq

	def test_publish_body_and_share_id_stored(self):
		doc = make_post("x" * 3000, ai=1)
		pid, rq = self.run_publish(make_settings(), doc, [ok({"share_id": "v_pub_url~1"})])
		self.assertEqual(pid, "v_pub_url~1")
		args, kw = rq.call_args
		self.assertEqual(args, ("POST", "/business/video/publish/"))
		self.assertEqual(kw["token"], "AT")
		self.assertEqual(kw["body"]["business_id"], "biz-1")
		self.assertEqual(kw["body"]["video_url"], "https://cdn.example.com/v.mp4")
		info = kw["body"]["post_info"]
		self.assertEqual(len(info["caption"]), 2200)
		self.assertIs(info["is_brand_organic"], False)
		self.assertIs(info["is_branded_content"], False)
		self.assertIs(info["is_ai_generated"], True)
		doc.db_set.assert_called_with("tiktok_publish_id", "v_pub_url~1")

	def test_switched_off_and_not_connected(self):
		with Open(), patch.object(tiktok.frappe, "get_single", return_value=make_settings(tiktok_enabled=0)):
			with self.assertRaises(tiktok.TikTokError):
				tiktok.publish(make_post())
		with Open(), patch.object(tiktok.frappe, "get_single", return_value=make_settings(tiktok_business_id="")):
			with self.assertRaises(tiktok.TikTokError):
				tiktok.publish(make_post())

	def test_dedupe_never_posts_twice(self):
		doc = make_post()
		doc.get.side_effect = lambda k, d=None: "already" if k == "tiktok_publish_id" else None
		doc.tiktok_publish_id = "already"
		with Open(), patch.object(tiktok.frappe, "get_single", return_value=make_settings()), \
			patch.object(tiktok, "_request") as rq:
			self.assertEqual(tiktok.publish(doc), "already")
		rq.assert_not_called()

	def test_video_length_rules(self):
		for secs in (1, 900):
			with self.assertRaises(tiktok.TikTokError):
				self.run_publish(make_settings(), make_post(duration=secs), [])

	def test_error_is_logged_and_raised(self):
		err = tiktok.TikTokError("nope", code=40002)
		with Open(), patch.object(tiktok.frappe, "get_single", return_value=make_settings()), \
			patch.object(tiktok, "_request", side_effect=err), patch.object(tiktok, "_log") as log:
			with self.assertRaises(tiktok.TikTokError):
				tiktok.publish(make_post())
		self.assertEqual(log.call_args[0][1], "init")
		self.assertFalse(log.call_args[0][5])


class TestRequest(unittest.TestCase):
	def resp(self, data, status=200):
		r = MagicMock()
		r.status_code = status
		r.json.return_value = data
		return r

	def test_access_token_header_and_url(self):
		with patch.object(tiktok.requests, "request", return_value=self.resp(ok())) as p:
			tiktok._request("GET", "/business/video/list/", token="TOK", params={"a": 1})
		self.assertEqual(p.call_args[0], ("GET", tiktok.BASE + "/business/video/list/"))
		self.assertEqual(p.call_args[1]["headers"]["Access-Token"], "TOK")
		self.assertNotIn("Authorization", p.call_args[1]["headers"])

	def test_code_error_raises_even_on_http_200(self):
		with patch.object(tiktok.requests, "request", return_value=self.resp({"code": 40105, "message": "m", "request_id": "r1"})):
			with self.assertRaises(tiktok.TikTokError) as cm:
				tiktok._request("GET", "/x", token="t")
		self.assertEqual(cm.exception.code, 40105)
		self.assertEqual(cm.exception.request_id, "r1")
		self.assertIn("Connect TikTok again", str(cm.exception))

	def test_non_json(self):
		r = MagicMock(status_code=502)
		r.json.side_effect = ValueError
		with patch.object(tiktok.requests, "request", return_value=r):
			with self.assertRaises(tiktok.TikTokError):
				tiktok._request("GET", "/x")


class TestRefresh(unittest.TestCase):
	def test_not_renewed_while_fresh(self):
		with Open(), patch.object(tiktok.frappe, "get_single", return_value=make_settings()), patch.object(tiktok, "_request") as rq:
			self.assertEqual(tiktok.refresh_token_if_needed(), "AT")
		rq.assert_not_called()

	def test_renewal_stores_the_newest_refresh_token_and_expiries(self):
		s = make_settings(tiktok_token_expires_at=NOW + timedelta(minutes=5))
		resp = ok({"access_token": "NEW", "refresh_token": "RT2", "expires_in": 86400, "refresh_token_expires_in": 31536000,
			"open_id": "biz-1", "scope": "video.publish,video.list"})
		with Open(), patch.object(tiktok.frappe, "get_single", return_value=s), patch.object(tiktok, "_request", return_value=resp) as rq:
			self.assertEqual(tiktok.refresh_token_if_needed(), "NEW")
		args, kw = rq.call_args
		self.assertEqual(args, ("POST", "/tt_user/oauth2/refresh_token/"))
		self.assertEqual(kw["body"]["grant_type"], "refresh_token")
		self.assertEqual(kw["body"]["refresh_token"], "RT")
		self.assertEqual(kw["body"]["client_id"], "app-1")
		self.assertEqual(s.tiktok_refresh_token, "RT2")
		self.assertEqual(s.tiktok_access_token, "NEW")
		self.assertEqual(s.tiktok_token_expires_at, NOW + timedelta(seconds=86400))
		self.assertEqual(s.tiktok_refresh_expires_at, NOW + timedelta(seconds=31536000))
		s.save.assert_called_once()

	def test_a_site_that_is_not_the_posting_host_never_renews(self):
		s = make_settings(tiktok_token_expires_at=NOW + timedelta(minutes=5))
		s2 = make_settings(tiktok_token_expires_at=NOW - timedelta(hours=1))
		with Open(), patch.object(tiktok, "posting_host_ok", return_value=False), patch.object(tiktok, "_request") as rq:
			with patch.object(tiktok.frappe, "get_single", return_value=s):
				self.assertEqual(tiktok.refresh_token_if_needed(), "AT")  # still valid: used as it is
			with patch.object(tiktok.frappe, "get_single", return_value=s2):
				with self.assertRaises(tiktok.TikTokError):
					tiktok.refresh_token_if_needed()
		rq.assert_not_called()

	def test_no_refresh_token_raises(self):
		s = make_settings(tiktok_token_expires_at=NOW - timedelta(hours=1), passwords={"tiktok_refresh_token": None})
		with Open(), patch.object(tiktok.frappe, "get_single", return_value=s):
			with self.assertRaises(tiktok.TikTokError):
				tiktok.refresh_token_if_needed()


class TestRefreshJob(unittest.TestCase):
	def test_skips_when_not_connected(self):
		s = make_settings(tiktok_business_id="", passwords={"tiktok_refresh_token": None, "tiktok_access_token": None})
		with Open(), patch.object(tiktok.frappe, "get_single", return_value=s), patch.object(tiktok, "refresh_token_if_needed") as r:
			self.assertEqual(tiktok.refresh_job(), {"skipped": "not connected"})
		r.assert_not_called()

	def test_skips_when_fresh_or_not_posting_host(self):
		with Open(), patch.object(tiktok.frappe, "get_single", return_value=make_settings()), patch.object(tiktok, "refresh_token_if_needed") as r:
			self.assertEqual(tiktok.refresh_job(), {"skipped": "fresh"})
			with patch.object(tiktok, "posting_host_ok", return_value=False):
				self.assertEqual(tiktok.refresh_job(), {"skipped": "not the posting host"})
		r.assert_not_called()

	def test_renews_in_the_last_hour(self):
		s = make_settings(tiktok_token_expires_at=NOW + timedelta(minutes=20))
		with Open(), patch.object(tiktok.frappe, "get_single", return_value=s), patch.object(tiktok, "refresh_token_if_needed", return_value="N") as r:
			self.assertEqual(tiktok.refresh_job(), {"refreshed": 1})
		r.assert_called_once_with(force=True)

	def test_failure_is_contained(self):
		s = make_settings(tiktok_token_expires_at=NOW + timedelta(minutes=20))
		with Open(), patch.object(tiktok.frappe, "get_single", return_value=s), \
			patch.object(tiktok, "refresh_token_if_needed", side_effect=tiktok.TikTokError("x")):
			self.assertEqual(tiktok.refresh_job(), {"error": "refresh"})

	def test_scheduled_every_five_minutes(self):
		import pathlib
		import re

		hooks = (pathlib.Path(__file__).resolve().parents[1] / "hooks.py").read_text(encoding="utf8")
		block = re.search(r'"\*/5 \* \* \* \*": \[(.*?)\]', hooks, re.S).group(1)
		self.assertIn("jarz_social.services.tiktok.refresh_job", block)


class TestNoSecretsInLogs(unittest.TestCase):
	def test_scrub_hides_every_secret_looking_key(self):
		out = tiktok._scrub({"access_token": "A", "client_secret": "S", "auth_code": "C", "nested": {"refresh_token": "R", "ok": 1}, "x": [{"token": "T"}]})
		self.assertEqual(json.dumps(out).count("***"), 5)
		self.assertEqual(out["nested"]["ok"], 1)

	def test_status_has_no_secret_fields(self):
		with patch.object(tiktok.frappe, "get_single", return_value=make_settings()):
			st = tiktok.status()
		self.assertEqual(set(st), {"configured", "connected", "account_name", "expires_at", "refresh_expires_at", "scopes", "error"})
		self.assertNotIn("AT", json.dumps(st).replace("account_name", ""))


class TestPollStatus(unittest.TestCase):
	def run_poll(self, statuses, done=()):
		posts = [{"name": f"SP-{i}", "tiktok_publish_id": f"p{i}"} for i in range(len(statuses))]
		with Open(), patch.object(tiktok.frappe, "get_single", return_value=make_settings()), \
			patch.object(tiktok.frappe, "get_all", side_effect=[posts, list(done)]), \
			patch.object(tiktok, "refresh_token_if_needed", return_value="AT"), \
			patch.object(tiktok, "fetch_status", side_effect=statuses) as fs, \
			patch.object(tiktok, "_log") as log, patch.object(tiktok, "_alert_failed") as alert:
			res = tiktok.poll_status()
		return res, fs, log, alert

	def test_failed_alerts_and_logs_final(self):
		res, fs, log, alert = self.run_poll([{"status": "FAILED", "reason": "frame_rate_check_failed"}, {"status": "PROCESSING_DOWNLOAD"}])
		self.assertEqual(res, {"checked": 2, "failed": 1})
		alert.assert_called_once_with("SP-0", "frame_rate_check_failed")
		self.assertEqual(log.call_count, 1)
		self.assertEqual(log.call_args[0][1], "status_final")
		self.assertEqual(fs.call_args_list[0][0], ("AT", "biz-1", "p0"))

	def test_complete_logs_final_no_alert(self):
		_, _, log, alert = self.run_poll([{"status": "PUBLISH_COMPLETE", "post_ids": ["1"]}])
		alert.assert_not_called()
		self.assertTrue(log.call_args[0][5])

	def test_already_final_not_refetched(self):
		posts = [{"name": "SP-0", "tiktok_publish_id": "p0"}]
		with patch.object(tiktok.frappe, "get_single", return_value=make_settings()), \
			patch.object(tiktok.frappe, "get_all", side_effect=[posts, ["SP-0"]]), patch.object(tiktok, "fetch_status") as fs:
			self.assertEqual(tiktok.poll_status(), {"checked": 0})
		fs.assert_not_called()

	def test_skipped_when_disabled_or_not_connected(self):
		with patch.object(tiktok.frappe, "get_single", return_value=make_settings(tiktok_enabled=0)):
			self.assertEqual(tiktok.poll_status(), {"skipped": True})
		with patch.object(tiktok.frappe, "get_single", return_value=make_settings(tiktok_business_id="")):
			self.assertEqual(tiktok.poll_status(), {"skipped": True})


class TestListVideos(unittest.TestCase):
	def test_params(self):
		with patch.object(tiktok, "_request", return_value=ok({"videos": [{"item_id": "1"}]})) as rq:
			out = tiktok.list_videos("AT", "biz-1", ["item_id", "caption"], max_count=99)
		self.assertEqual(out, [{"item_id": "1"}])
		self.assertEqual(rq.call_args[0], ("GET", "/business/video/list/"))
		params = rq.call_args[1]["params"]
		self.assertEqual(params["max_count"], 20)
		self.assertEqual(json.loads(params["fields"]), ["item_id", "caption"])
		self.assertEqual(params["business_id"], "biz-1")


if __name__ == "__main__":
	unittest.main()
