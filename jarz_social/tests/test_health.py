"""health: scope maths, scoring, status-change alerts, pre-post check window, stuck posts, defaults."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services import health
from jarz_social.services.meta_client import MetaAPIError
from jarz_social.setup import install

NOW = datetime(2026, 10, 21, 12, 0, 0)
NOW_EPOCH = NOW.timestamp()
GOOD_SCOPES = list(health.BASE_SCOPES)
TOKEN = "EAAB-secret-token-123456"


class Settings(dict):
	def get_password(self, field, raise_exception=True):
		return {"access_token": TOKEN, "ads_access_token": "ADS-secret-token-9999"}.get(field, "")

	def __getattr__(self, k):
		return self.get(k)


def settings(**kw):
	base = {"ig_user_id": "17841", "fb_page_id": "555", "comments_sync_enabled": 0, "ads_sync_enabled": 0}
	base.update(kw)
	return Settings(base)


class Scopes(unittest.TestCase):
	def test_required_without_comments(self):
		self.assertEqual(health.required_scopes(False), list(health.BASE_SCOPES))

	def test_required_with_comments(self):
		req = health.required_scopes(True)
		self.assertIn("instagram_manage_comments", req)
		self.assertIn("pages_manage_engagement", req)

	def test_missing_scopes(self):
		self.assertEqual(health.missing_scopes(GOOD_SCOPES, False), [])
		self.assertEqual(
			health.missing_scopes(GOOD_SCOPES, True), ["instagram_manage_comments", "pages_manage_engagement"]
		)
		self.assertEqual(health.missing_scopes(["instagram_basic"], False)[0], "instagram_content_publish")
		self.assertEqual(len(health.missing_scopes(None, False)), 6)


class TokenScoring(unittest.TestCase):
	def data(self, **kw):
		d = {
			"is_valid": True,
			"scopes": GOOD_SCOPES,
			"expires_at": 0,
			"data_access_expires_at": NOW_EPOCH + 90 * 86400,
		}
		d.update(kw)
		return d

	def test_ok_and_never_expires(self):
		self.assertEqual(health.token_check(self.data(), False, NOW_EPOCH)["status"], health.OK)

	def test_invalid_is_fail(self):
		self.assertEqual(
			health.token_check(self.data(is_valid=False), False, NOW_EPOCH)["status"], health.FAIL
		)

	def test_missing_scope_is_fail_and_named(self):
		c = health.token_check(self.data(scopes=["instagram_basic"]), False, NOW_EPOCH)
		self.assertEqual(c["status"], health.FAIL)
		self.assertIn("instagram_content_publish", c["message"])

	def test_comments_scopes_only_needed_when_enabled(self):
		self.assertEqual(health.token_check(self.data(), False, NOW_EPOCH)["status"], health.OK)
		self.assertEqual(health.token_check(self.data(), True, NOW_EPOCH)["status"], health.FAIL)

	def test_expiry_under_seven_days_warns(self):
		c = health.token_check(self.data(expires_at=NOW_EPOCH + 3 * 86400), False, NOW_EPOCH)
		self.assertEqual(c["status"], health.WARN)
		self.assertEqual(
			health.token_check(self.data(expires_at=NOW_EPOCH + 8 * 86400), False, NOW_EPOCH)["status"],
			health.OK,
		)

	def test_days_until_zero_means_never(self):
		self.assertIsNone(health.days_until(0, NOW_EPOCH))
		self.assertAlmostEqual(health.days_until(NOW_EPOCH + 86400, NOW_EPOCH), 1.0)

	def test_ads_token(self):
		ok = health.ads_token_check({"is_valid": True, "scopes": ["ads_read"]}, NOW_EPOCH)
		self.assertEqual(ok["status"], health.OK)
		self.assertEqual(
			health.ads_token_check({"is_valid": True, "scopes": ["ads_management"]}, NOW_EPOCH)["status"],
			health.FAIL,
		)
		write = health.ads_token_check(
			{"is_valid": True, "scopes": ["ads_read", "ads_management"]}, NOW_EPOCH
		)
		self.assertEqual(write["status"], health.WARN)

	def test_debug_ads_falls_back_to_permissions_on_code_100(self):
		def fake_get(path, params, **kw):
			if path == "debug_token":
				raise MetaAPIError("You must provide an app access token", code=100)
			return {"data": [
				{"permission": "ads_read", "status": "granted"},
				{"permission": "ads_management", "status": "declined"},
			]}

		with patch.object(health.meta_client, "graph_get", side_effect=fake_get):
			data = health._debug_ads("tok")
		self.assertEqual(data, {"is_valid": True, "scopes": ["ads_read"]})
		self.assertEqual(health.ads_token_check(data, NOW_EPOCH)["status"], health.OK)

	def test_debug_ads_other_errors_still_raise(self):
		with patch.object(health.meta_client, "graph_get", side_effect=MetaAPIError("Invalid OAuth", code=190)):
			with self.assertRaises(MetaAPIError):
				health._debug_ads("tok")

	def test_ad_account_and_limit(self):
		self.assertEqual(health.ad_account_check({"name": "A", "account_status": 1})["status"], health.OK)
		self.assertEqual(health.ad_account_check({"name": "A", "account_status": 2})["status"], health.FAIL)
		self.assertEqual(health.ad_account_check({"name": "A", "account_status": 9})["status"], health.WARN)
		low = {"data": [{"quota_usage": 10, "config": {"quota_total": 100}}]}
		high = {"data": [{"quota_usage": 80, "config": {"quota_total": 100}}]}
		self.assertEqual(health.limit_check(low)["status"], health.OK)
		self.assertEqual(health.limit_check(high)["status"], health.WARN)
		self.assertEqual(health.limit_check({})["status"], health.OK)


class StatusLogic(unittest.TestCase):
	def test_overall_is_the_worst(self):
		mk = lambda s: {"status": s}  # noqa: E731
		self.assertEqual(health.overall_status([mk("ok"), mk("ok")]), "ok")
		self.assertEqual(health.overall_status([mk("ok"), mk("warn")]), "warn")
		self.assertEqual(health.overall_status([mk("warn"), mk("fail"), mk("ok")]), "fail")

	def test_alert_only_on_change(self):
		f = health.alert_for_change
		self.assertEqual(f("ok", "fail"), "problem")
		self.assertEqual(f("ok", "warn"), "problem")
		self.assertEqual(f(None, "fail"), "problem")
		self.assertEqual(f("warn", "fail"), "problem")
		self.assertEqual(f("fail", "ok"), "recovered")
		self.assertIsNone(f("fail", "fail"))
		self.assertIsNone(f("warn", "warn"))
		self.assertIsNone(f("ok", "ok"))
		self.assertIsNone(f(None, "ok"))
		self.assertIsNone(f("fail", "warn"))
		self.assertIsNone(f("warn", "ok"))


class RunCheck(unittest.TestCase):
	def setUp(self):
		self.fr = MagicMock()
		self.fr.get_single.return_value = settings()
		self.fr.db.get_single_value.return_value = "ok"
		patch.object(health, "frappe", self.fr).start()
		self.mc = patch.object(health, "meta_client").start()
		self.mc.redact = lambda v: v
		self.mc._default_token.return_value = TOKEN
		self.mc.usage_snapshot.return_value = {"usage_pct": 12, "pause_until": None, "paused": False}
		self.mc.graph_get.side_effect = self.graph
		self.alert = patch.object(health, "send_alert").start()
		patch.object(
			health,
			"_check_public_url",
			return_value=health.check("public_url", "Public site URL", "ok", "fine"),
		).start()
		patch.object(health, "now_datetime", lambda: NOW).start()
		patch.object(health, "_cache_once", return_value=True).start()
		self.token_data = {"is_valid": True, "scopes": GOOD_SCOPES, "expires_at": 0}
		self.addCleanup(patch.stopall)

	def graph(self, path, params=None, token=None, **kw):
		if path == "debug_token":
			return {"data": self.token_data}
		if path.endswith("content_publishing_limit"):
			return {"data": [{"quota_usage": 1, "config": {"quota_total": 100}}]}
		if params and params.get("fields") == "access_token":
			return {"access_token": "PAGE-token-abcdefgh"}
		if params and params.get("fields") == "name":
			return {"name": "Jarz"}
		return {"username": "jarz", "followers_count": 10}

	def test_healthy_run_saves_and_stays_quiet(self):
		out = health.run_check()
		self.assertEqual(out["status"], "ok")
		self.alert.assert_not_called()
		saved = self.fr.db.set_value.call_args.args[2]
		self.assertEqual(saved["health_status"], "ok")
		self.assertEqual(saved["rate_limit_usage_pct"], 12)
		self.assertEqual(saved["missing_scopes"], "")

	def test_ok_to_fail_alerts_once_and_names_the_scope(self):
		self.token_data = {"is_valid": True, "scopes": ["instagram_basic"], "expires_at": 0}
		out = health.run_check()
		self.assertEqual(out["status"], "fail")
		self.assertIn("instagram_content_publish", out["missing_scopes"])
		self.assertEqual(self.alert.call_count, 1)
		self.assertIn("FAIL", self.alert.call_args.args[0])

	def test_fail_to_fail_is_silent(self):
		self.fr.db.get_single_value.return_value = "fail"
		self.token_data = {"is_valid": False}
		health.run_check()
		self.alert.assert_not_called()

	def test_fail_to_ok_sends_recovered(self):
		self.fr.db.get_single_value.return_value = "fail"
		health.run_check()
		self.assertEqual(self.alert.call_count, 1)
		self.assertIn("recovered", self.alert.call_args.args[0])

	def test_notify_false_never_alerts(self):
		self.token_data = {"is_valid": False}
		health.run_check(notify=False)
		self.alert.assert_not_called()

	def test_token_expiring_soon_alerts_even_without_change(self):
		self.fr.db.get_single_value.return_value = "warn"
		self.token_data = {"is_valid": True, "scopes": GOOD_SCOPES, "expires_at": time_in(3)}
		out = health.run_check()
		self.assertEqual(out["status"], "warn")
		self.assertEqual(self.alert.call_count, 1)
		self.assertIn("expires soon", self.alert.call_args.args[0])

	def test_meta_error_is_a_fail_row_not_an_exception(self):
		def boom(path, params=None, token=None, **kw):
			raise MetaAPIError("Invalid OAuth access token.", code=190)

		self.mc.graph_get.side_effect = boom
		out = health.run_check(notify=False)
		self.assertEqual(out["status"], "fail")

	def test_no_token_value_in_result(self):
		self.token_data = {"is_valid": False}
		out = health.run_check(notify=False)
		self.assertNotIn(TOKEN, repr(out))
		self.assertNotIn("PAGE-token-abcdefgh", repr(out))

	def test_ads_checks_only_when_enabled(self):
		self.fr.get_single.return_value = settings(ads_sync_enabled=1, ad_account_id="act_1")
		seen = []

		def graph(path, params=None, token=None, **kw):
			seen.append(path)
			if path == "debug_token":
				return {
					"data": self.token_data if token == TOKEN else {"is_valid": True, "scopes": ["ads_read"]}
				}
			if path == "act_1":
				return {"name": "Ads", "account_status": 1}
			return self.graph(path, params, token, **kw)

		self.mc.graph_get.side_effect = graph
		out = health.run_check(notify=False)
		self.assertIn("act_1", seen)
		keys = [c["key"] for c in out["checks"]]
		self.assertIn("ads_token", keys)
		self.assertIn("ad_account", keys)
		self.assertEqual(out["status"], "ok")


def time_in(days):
	return NOW.timestamp() + days * 86400


class Precheck(unittest.TestCase):
	def test_in_window(self):
		self.assertTrue(health.in_window(NOW + timedelta(minutes=10), NOW, 30))
		self.assertTrue(health.in_window(NOW + timedelta(minutes=30), NOW, 30))
		self.assertFalse(health.in_window(NOW + timedelta(minutes=31), NOW, 30))
		self.assertFalse(health.in_window(NOW - timedelta(minutes=1), NOW, 30))
		self.assertFalse(health.in_window(None, NOW, 30))

	def test_needs_recheck(self):
		self.assertTrue(health.needs_recheck(None, "ok", NOW))
		self.assertTrue(health.needs_recheck(NOW - timedelta(hours=1), "fail", NOW))
		self.assertTrue(health.needs_recheck(NOW - timedelta(hours=7), "ok", NOW))
		self.assertFalse(health.needs_recheck(NOW - timedelta(hours=5), "ok", NOW))

	def run_precheck(self, *, enabled=1, rows=(), last_at=None, last_status="ok", result=None):
		fr = MagicMock()
		values = {
			"publishing_enabled": enabled,
			"health_check_before_post_min": 30,
			"health_checked_at": last_at,
			"health_status": last_status,
		}
		fr.db.get_single_value.side_effect = lambda dt, f: values[f]
		fr.get_all.return_value = list(rows)
		with (
			patch.object(health, "frappe", fr),
			patch.object(health, "now_datetime", lambda: NOW),
			patch.object(health, "run_check", return_value=result or {"status": "ok", "checks": []}) as rc,
			patch.object(health, "send_alert") as alert,
			patch.object(health, "_cache_once", side_effect=[True, False, True, True]) as once,
		):
			out = health.precheck_upcoming()
		return out, rc, alert, once

	def test_publishing_off_skips_everything(self):
		out, rc, alert, _ = self.run_precheck(
			enabled=0, rows=[{"name": "P1", "slot_time": NOW + timedelta(minutes=5)}]
		)
		self.assertIn("skipped", out)
		rc.assert_not_called()

	def test_no_post_in_window_no_check(self):
		out, rc, _, _ = self.run_precheck(rows=[{"name": "P1", "slot_time": NOW + timedelta(hours=2)}])
		self.assertEqual(out["posts"], 0)
		rc.assert_not_called()

	def test_fresh_ok_check_is_not_repeated(self):
		out, rc, alert, _ = self.run_precheck(
			rows=[{"name": "P1", "slot_time": NOW + timedelta(minutes=5)}], last_at=NOW - timedelta(hours=1)
		)
		rc.assert_not_called()
		alert.assert_not_called()

	def test_stale_check_runs_and_failure_alerts_once_per_post(self):
		failing = {
			"status": "fail",
			"checks": [{"label": "Access token", "status": "fail", "message": "expired"}],
		}
		rows = [
			{"name": "P1", "slot_time": NOW + timedelta(minutes=5)},
			{"name": "P2", "slot_time": NOW + timedelta(minutes=10)},
			{"name": "P3", "slot_time": NOW + timedelta(minutes=15)},
		]
		out, rc, alert, once = self.run_precheck(rows=rows, last_at=NOW - timedelta(hours=9), result=failing)
		rc.assert_called_once()
		# the cache says P2 was already alerted
		self.assertEqual([c.args[0].split()[1] for c in alert.call_args_list], ["P1", "P3"])
		self.assertIn("will fail: Access token: expired", alert.call_args_list[0].args[0])
		self.assertEqual(out["alerted"], ["P1", "P3"])

	def test_not_ok_last_status_triggers_check(self):
		_, rc, _, _ = self.run_precheck(
			rows=[{"name": "P1", "slot_time": NOW + timedelta(minutes=5)}],
			last_at=NOW - timedelta(minutes=20),
			last_status="warn",
		)
		rc.assert_called_once()


class Stuck(unittest.TestCase):
	def test_one_alert_per_stuck_post(self):
		fr = MagicMock()
		fr.get_all.return_value = [
			{"name": "P1", "modified": NOW - timedelta(minutes=45)},
			{"name": "P2", "modified": NOW - timedelta(hours=3)},
		]
		with (
			patch.object(health, "frappe", fr),
			patch.object(health, "now_datetime", lambda: NOW),
			patch.object(health, "send_alert") as alert,
			patch.object(health, "_cache_once", side_effect=[True, False]),
		):
			out = health.stuck_publishing_alert()
		self.assertEqual(out["alerted"], ["P1"])
		self.assertEqual(alert.call_count, 1)
		self.assertEqual(alert.call_args.kwargs["social_post"], "P1")
		flt = fr.get_all.call_args.kwargs["filters"]
		self.assertEqual(flt["status"], "Publishing")
		self.assertEqual(flt["modified"][1], NOW - timedelta(minutes=30))


class NewSettingDefaults(unittest.TestCase):
	def test_missing_rows_get_every_default(self):
		self.assertEqual(set(install.defaults_to_apply({})), set(install.NEW_DEFAULTS))

	def test_owner_values_are_kept(self):
		stored = {
			"fatigue_enabled": "0",
			"attribution_window_days": "14",
			"tracking_base_url": "https://x.example",
			"weekly_digest_enabled": "0",
		}
		out = install.defaults_to_apply(stored)
		for f in stored:
			self.assertNotIn(f, out)
		self.assertIn("fatigue_recent_days", out)

	def test_zero_number_is_kept_but_empty_text_is_filled(self):
		out = install.defaults_to_apply(
			{
				"fatigue_min_spend": "0",
				"tracking_base_url": "",
				"weekly_digest_day": None,
				"utm_campaign_default": "  ",
			}
		)
		self.assertNotIn("fatigue_min_spend", out)
		self.assertEqual(out["tracking_base_url"], "https://orderjarz.com")
		self.assertEqual(out["weekly_digest_day"], "Monday")
		self.assertEqual(out["utm_campaign_default"], "jarz_social")

	def test_defaults_match_the_spec(self):
		d = {k: v[0] for k, v in install.NEW_DEFAULTS.items()}
		self.assertEqual(d["health_check_before_post_min"], 30)
		self.assertEqual(d["fatigue_min_frequency"], 2.5)
		self.assertEqual(d["fatigue_ctr_drop_pct"], 25)
		self.assertEqual(d["weekly_digest_day"], "Monday")

	def test_fill_new_defaults_writes_only_missing(self):
		fr = MagicMock()
		fr.db.sql.return_value = [(f, "1") for f in install.NEW_DEFAULTS if f != "fatigue_recent_days"]
		with patch.dict("sys.modules", {"frappe": fr}):
			todo = install.fill_new_defaults()
		self.assertEqual(todo, {"fatigue_recent_days": 3})
		fr.db.set_single_value.assert_called_once_with("Social Account Settings", "fatigue_recent_days", 3)

	def test_fill_new_defaults_covers_every_meta_default(self):
		# A half-written Single (after_migrate before after_install) must still get the old fields.
		fr = MagicMock()
		fr.get_meta.return_value.fields = [
			SimpleNamespace(fieldname="max_publish_attempts", fieldtype="Int", default="3"),
			SimpleNamespace(fieldname="graph_api_version", fieldtype="Data", default="v23.0"),
			SimpleNamespace(fieldname="slots", fieldtype="Table", default=None),
			SimpleNamespace(fieldname="notes", fieldtype="Small Text", default=""),
		]
		fr.db.sql.return_value = [(f, "1") for f in install.NEW_DEFAULTS]
		with patch.dict("sys.modules", {"frappe": fr}):
			todo = install.fill_new_defaults()
		self.assertEqual(todo, {"max_publish_attempts": 3, "graph_api_version": "v23.0"})


if __name__ == "__main__":
	unittest.main()
