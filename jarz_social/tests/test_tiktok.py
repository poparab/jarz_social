import unittest
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services import tiktok

NOW = datetime(2026, 10, 21, 12, 0, 0)


def make_settings(**kw):
	vals = {
		"tiktok_enabled": 1, "tiktok_audited": 0, "tiktok_privacy_level": "PUBLIC_TO_EVERYONE",
		"tiktok_client_key": "ck", "tiktok_token_expires_at": NOW + timedelta(hours=5),
	}
	vals.update(kw)
	s = MagicMock()
	s.get.side_effect = lambda k, d=None: vals.get(k, d)
	s.get_password.side_effect = lambda k, raise_exception=True: {
		"tiktok_access_token": "AT", "tiktok_refresh_token": "RT", "tiktok_client_secret": "CS"}.get(k)
	return s


class Row(dict):
	__getattr__ = dict.get


def make_post(caption="hello", duration=30):
	d = MagicMock()
	d.name = "SP-1"
	d.tiktok_publish_id = ""
	vals = {
		"caption": caption, "tiktok_publish_id": "", "ai_label": 0,
		"assets": [Row(media_type="VIDEO", url="https://cdn.example.com/v.mp4", duration_s=duration)],
	}
	d.get.side_effect = lambda k, default=None: vals.get(k, default)
	return d


INFO = {"data": {"privacy_level_options": ["PUBLIC_TO_EVERYONE", "SELF_ONLY"], "max_video_post_duration_sec": 600,
	"comment_disabled": False}, "error": {"code": "ok"}}


class TestPublish(unittest.TestCase):
	def run_publish(self, settings, doc, responses):
		with patch.object(tiktok.frappe, "get_single", return_value=settings), \
			patch.object(tiktok, "_request", side_effect=responses) as rq, \
			patch.object(tiktok, "now_datetime", return_value=NOW), 			patch.object(tiktok, "_log") as log:
			pid = tiktok.publish(doc)
		return pid, rq, log

	def test_forces_self_only_when_unaudited(self):
		doc = make_post("x" * 3000)
		pid, rq, log = self.run_publish(make_settings(), doc, [INFO, {"data": {"publish_id": "v_pub_1"}, "error": {"code": "ok"}}])
		self.assertEqual(pid, "v_pub_1")
		body = rq.call_args_list[1][0][1]
		self.assertEqual(body["post_info"]["privacy_level"], "SELF_ONLY")
		self.assertEqual(len(body["post_info"]["title"]), 2200)
		self.assertEqual(body["source_info"], {"source": "PULL_FROM_URL", "video_url": "https://cdn.example.com/v.mp4"})
		doc.db_set.assert_called_with("tiktok_publish_id", "v_pub_1")
		self.assertEqual(rq.call_args_list[1][0][0], "/v2/post/publish/video/init/")
		self.assertEqual(rq.call_args_list[1][1]["token"], "AT")
		self.assertTrue(log.call_args[0][5])  # ok flag

	def test_audited_uses_configured_level(self):
		_, rq, _ = self.run_publish(make_settings(tiktok_audited=1), make_post(),
			[INFO, {"data": {"publish_id": "p"}, "error": {"code": "ok"}}])
		self.assertEqual(rq.call_args_list[1][0][1]["post_info"]["privacy_level"], "PUBLIC_TO_EVERYONE")

	def test_audited_level_not_offered_falls_back(self):
		s = make_settings(tiktok_audited=1, tiktok_privacy_level="MUTUAL_FOLLOW_FRIENDS")
		self.assertEqual(tiktok.choose_privacy(s, ["SELF_ONLY"]), "SELF_ONLY")
		with self.assertRaises(tiktok.TikTokError):
			tiktok.choose_privacy(s, ["PUBLIC_TO_EVERYONE"])

	def test_disabled_and_idempotent(self):
		with patch.object(tiktok.frappe, "get_single", return_value=make_settings(tiktok_enabled=0)):
			with self.assertRaises(tiktok.TikTokError):
				tiktok.publish(make_post())
		doc = make_post()
		doc.get.side_effect = lambda k, d=None: "already" if k == "tiktok_publish_id" else None
		doc.tiktok_publish_id = "already"
		with patch.object(tiktok.frappe, "get_single", return_value=make_settings()), \
			patch.object(tiktok, "_request") as rq:
			self.assertEqual(tiktok.publish(doc), "already")
		rq.assert_not_called()

	def test_too_long_video_rejected(self):
		with self.assertRaises(tiktok.TikTokError):
			self.run_publish(make_settings(), make_post(duration=900), [INFO])

	def test_init_error_is_logged_and_raised(self):
		err = tiktok.TikTokError("not verified", code="url_ownership_unverified")
		with patch.object(tiktok.frappe, "get_single", return_value=make_settings()), \
			patch.object(tiktok, "_request", side_effect=[INFO, err]), 			patch.object(tiktok, "now_datetime", return_value=NOW), \
			patch.object(tiktok, "_log") as log:
			with self.assertRaises(tiktok.TikTokError):
				tiktok.publish(make_post())
		self.assertEqual(log.call_args[0][1], "init")
		self.assertEqual(log.call_args[0][6], "url_ownership_unverified")


class TestRequest(unittest.TestCase):
	def resp(self, data, status=200):
		r = MagicMock()
		r.status_code = status
		r.json.return_value = data
		return r

	def test_business_error_friendly(self):
		with patch.object(tiktok.requests, "post", return_value=self.resp({"error": {"code": "url_ownership_unverified", "message": "m"}})):
			with self.assertRaises(tiktok.TikTokError) as cm:
				tiktok._request("/x", {}, token="t")
		self.assertIn("verified", str(cm.exception))
		self.assertEqual(cm.exception.code, "url_ownership_unverified")

	def test_token_endpoint_string_error(self):
		with patch.object(tiktok.requests, "post", return_value=self.resp({"error": "invalid_grant", "error_description": "bad"}, 400)):
			with self.assertRaises(tiktok.TikTokError) as cm:
				tiktok._request("/v2/oauth/token/", form={"a": "b"})
		self.assertEqual(cm.exception.code, "invalid_grant")

	def test_bearer_header(self):
		with patch.object(tiktok.requests, "post", return_value=self.resp({"error": {"code": "ok"}, "data": {}})) as p:
			tiktok._request("/x", {"a": 1}, token="TOK")
		self.assertEqual(p.call_args[1]["headers"]["Authorization"], "Bearer TOK")


class TestRefresh(unittest.TestCase):
	def test_not_refreshed_when_fresh(self):
		with patch.object(tiktok.frappe, "get_single", return_value=make_settings()), \
			patch.object(tiktok, "_request") as rq, patch.object(tiktok, "now_datetime", return_value=NOW):
			self.assertEqual(tiktok.refresh_token_if_needed(), "AT")
		rq.assert_not_called()

	def test_refresh_stores_rotated_refresh_token(self):
		s = make_settings(tiktok_token_expires_at=NOW + timedelta(minutes=5))
		resp = {"access_token": "NEW", "refresh_token": "RT2", "expires_in": 86400}
		with patch.object(tiktok.frappe, "get_single", return_value=s), \
			patch.object(tiktok, "now_datetime", return_value=NOW), \
			patch.object(tiktok, "_log"), \
			patch.object(tiktok, "_request", return_value=resp) as rq:
			self.assertEqual(tiktok.refresh_token_if_needed(), "NEW")
		self.assertEqual(rq.call_args[1]["form"]["grant_type"], "refresh_token")
		self.assertEqual(rq.call_args[1]["form"]["refresh_token"], "RT")
		self.assertEqual(s.tiktok_refresh_token, "RT2")
		self.assertEqual(s.tiktok_access_token, "NEW")
		self.assertEqual(s.tiktok_token_expires_at, NOW + timedelta(seconds=86400))
		s.save.assert_called_once()

	def test_no_refresh_token_raises(self):
		s = make_settings(tiktok_token_expires_at=NOW - timedelta(hours=1))
		s.get_password.side_effect = lambda k, raise_exception=True: "AT" if k == "tiktok_access_token" else None
		with patch.object(tiktok.frappe, "get_single", return_value=s), patch.object(tiktok, "now_datetime", return_value=NOW):
			with self.assertRaises(tiktok.TikTokError):
				tiktok.refresh_token_if_needed()


class TestPollStatus(unittest.TestCase):
	def run_poll(self, statuses, done=()):
		posts = [{"name": f"SP-{i}", "tiktok_publish_id": f"p{i}"} for i in range(len(statuses))]
		with patch.object(tiktok.frappe, "get_single", return_value=make_settings()), \
			patch.object(tiktok.frappe, "get_all", side_effect=[posts, list(done)]), \
			patch.object(tiktok, "refresh_token_if_needed", return_value="AT"), \
			patch.object(tiktok, "fetch_status", side_effect=statuses) as fs, \
			patch.object(tiktok, "_log") as log, \
			patch.object(tiktok, "_alert_failed") as alert:
			res = tiktok.poll_status()
		return res, fs, log, alert

	def test_failed_alerts_and_logs_final(self):
		res, _, log, alert = self.run_poll([{"status": "FAILED", "fail_reason": "video_pull_failed"}, {"status": "PROCESSING_DOWNLOAD"}])
		self.assertEqual(res, {"checked": 2, "failed": 1})
		alert.assert_called_once_with("SP-0", "video_pull_failed")
		self.assertEqual(log.call_count, 1)
		self.assertEqual(log.call_args[0][1], "status_final")

	def test_complete_logs_final_no_alert(self):
		_, _, log, alert = self.run_poll([{"status": "PUBLISH_COMPLETE"}])
		alert.assert_not_called()
		self.assertTrue(log.call_args[0][5])

	def test_already_final_not_refetched(self):
		res, fs, _, _ = self.run_poll([], done=[])
		self.assertEqual(res, {"checked": 0})
		posts = [{"name": "SP-0", "tiktok_publish_id": "p0"}]
		with patch.object(tiktok.frappe, "get_single", return_value=make_settings()), \
			patch.object(tiktok.frappe, "get_all", side_effect=[posts, ["SP-0"]]), \
			patch.object(tiktok, "fetch_status") as fs2:
			self.assertEqual(tiktok.poll_status(), {"checked": 0})
		fs2.assert_not_called()

	def test_skipped_when_disabled(self):
		with patch.object(tiktok.frappe, "get_single", return_value=make_settings(tiktok_enabled=0)):
			self.assertEqual(tiktok.poll_status(), {"skipped": True})


if __name__ == "__main__":
	unittest.main()
