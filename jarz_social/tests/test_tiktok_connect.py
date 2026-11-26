"""TikTok connect flow and the publish safety layers. No network, no site."""

import unittest
from datetime import datetime
from unittest.mock import MagicMock, patch

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

import frappe

from jarz_social.api import tiktok as api
from jarz_social.services import tiktok
from jarz_social.services.studio import errors
from jarz_social.services.studio import settings as studio_settings
from jarz_social.services.studio.publish import checks, config, resume
from jarz_social.tests.studio._stub import FakeSite
from jarz_social.tests.test_tiktok import ok

PROD = "erp.orderjarz.com"
STAGING = "erpstg.orderjarz.com"
NOW = datetime(2026, 11, 26, 12, 0, 0)


def settings_mock(**kw):
	vals = {"tiktok_enabled": 1, "tiktok_client_key": "app-1", "tiktok_business_id": "biz-1", "tiktok_token_expires_at": None}
	vals.update(kw)
	s = MagicMock()
	s.get.side_effect = lambda k, d=None: vals.get(k, d)
	s.get_password.side_effect = lambda k, raise_exception=True: {"tiktok_client_secret": "CS", "tiktok_access_token": "AT", "tiktok_refresh_token": "RT"}.get(k)
	return s


class TestState(unittest.TestCase):
	def setUp(self):
		self.site = FakeSite(self)

	def test_state_is_single_use_and_names_the_user(self):
		state = tiktok.make_state("founder@x.test")
		self.assertEqual(tiktok.consume_state(state), "founder@x.test")
		self.assertIsNone(tiktok.consume_state(state))  # used

	def test_forged_unknown_and_empty_states_are_refused(self):
		state = tiktok.make_state("f@x.test")
		nonce = state.split(".")[0]
		for bad in (None, "", "abc", nonce, nonce + ".0000000000000000", "x." + state.split(".")[1]):
			self.assertIsNone(tiktok.consume_state(bad), bad)
		self.assertEqual(tiktok.consume_state(state), "f@x.test")  # the real one still works

	def test_state_lasts_ten_minutes(self):
		with patch.object(tiktok.time, "time", return_value=1000.0):
			state = tiktok.make_state("f@x.test")
		with patch.object(tiktok.time, "time", return_value=1000.0 + 601):
			self.assertIsNone(tiktok.consume_state(state))
		self.assertEqual(tiktok.STATE_SECONDS, 600)


class TestAuthorizeUrl(unittest.TestCase):
	def test_pasted_portal_url_keeps_its_parameters_and_gets_state(self):
		s = settings_mock(tiktok_authorize_url="https://www.tiktok.com/v2/auth/authorize?client_key=K&scope=a,b&state=old&redirect_uri=https%3A%2F%2Fx%2F")
		url = tiktok.authorize_url("N.S", s)
		self.assertTrue(url.startswith("https://www.tiktok.com/v2/auth/authorize?"))
		self.assertIn("client_key=K", url)
		self.assertIn("state=N.S", url)
		self.assertNotIn("state=old", url)
		self.assertIn("disable_auto_auth=1", url)

	def test_built_from_app_id_when_nothing_is_pasted(self):
		url = tiktok.authorize_url("N.S", settings_mock(tiktok_authorize_url="", tiktok_redirect_uri=""))
		self.assertIn("client_key=app-1", url)
		self.assertIn("response_type=code", url)
		self.assertIn("redirect_uri=" + "https%3A%2F%2Ferp.orderjarz.com%2Freview%2Fapi%2Ftiktok%2Fcallback", url)

	def test_no_app_id_no_url(self):
		with self.assertRaises(tiktok.TikTokError):
			tiktok.authorize_url("N.S", settings_mock(tiktok_authorize_url="", tiktok_client_key=""))


class TestExchange(unittest.TestCase):
	def setUp(self):
		here = patch.object(tiktok, "_this_host", return_value=PROD)
		here.start()
		self.addCleanup(here.stop)

	def test_staging_never_trades_a_code_for_tokens(self):
		s = settings_mock()
		with patch.object(tiktok, "_this_host", return_value=STAGING), patch.object(tiktok.frappe, "get_single", return_value=s), \
			patch.object(tiktok, "_request") as rq, patch.object(tiktok, "_log"):
			with self.assertRaises(tiktok.TikTokError):
				tiktok.exchange_code("c")
		rq.assert_not_called()
		s.save.assert_not_called()

	def test_connect_host_follows_the_callback_address_not_the_publish_host(self):
		s = settings_mock(tiktok_redirect_uri="")
		self.assertTrue(tiktok.connect_host_ok(s))  # production while dark: allowed
		with patch.object(tiktok, "_this_host", return_value=STAGING):
			self.assertFalse(tiktok.connect_host_ok(s))
		with patch.object(tiktok, "_this_host", return_value=""):
			self.assertFalse(tiktok.connect_host_ok(s))

	def test_tokens_are_stored_and_the_log_row_holds_none(self):
		s = settings_mock()
		token_resp = ok({"access_token": "NEW-A", "refresh_token": "NEW-R", "expires_in": 86400,
			"refresh_token_expires_in": 31536000, "open_id": "biz-9", "scope": "video.publish,video.list"})
		calls = []

		def fake_request(method, path, **kw):
			calls.append((method, path, kw))
			if path == "/tt_user/oauth2/token/":
				return token_resp
			return ok({"username": "jarzegypt"})

		with patch.object(tiktok.frappe, "get_single", return_value=s), patch.object(tiktok, "_request", side_effect=fake_request), \
			patch.object(tiktok, "now_datetime", return_value=NOW), patch.object(tiktok, "_log") as log:
			out = tiktok.exchange_code("the-code")
		self.assertEqual(out, {"account_name": "jarzegypt"})
		body = calls[0][2]["body"]
		self.assertEqual((body["grant_type"], body["auth_code"], body["client_id"]), ("authorization_code", "the-code", "app-1"))
		self.assertEqual(body["redirect_uri"], tiktok.DEFAULT_REDIRECT)
		self.assertEqual((s.tiktok_access_token, s.tiktok_refresh_token, s.tiktok_business_id), ("NEW-A", "NEW-R", "biz-9"))
		self.assertEqual(s.tiktok_scopes, "video.publish,video.list")
		s.save.assert_called()
		logged = repr(log.call_args_list)
		for secret in ("NEW-A", "NEW-R", "the-code", "CS"):
			self.assertNotIn(secret, logged)

	def test_account_name_failure_does_not_block_connecting(self):
		s = settings_mock()

		def fake_request(method, path, **kw):
			if path == "/tt_user/oauth2/token/":
				return ok({"access_token": "A", "refresh_token": "R", "open_id": "biz"})
			raise tiktok.TikTokError("no")

		with patch.object(tiktok.frappe, "get_single", return_value=s), patch.object(tiktok, "_request", side_effect=fake_request), patch.object(tiktok, "_log"):
			self.assertEqual(tiktok.exchange_code("c"), {"account_name": ""})
		self.assertEqual(s.tiktok_business_id, "biz")

	def test_refused_code_is_remembered_not_stored(self):
		s = settings_mock()
		with patch.object(tiktok.frappe, "get_single", return_value=s), patch.object(tiktok, "_log"), \
			patch.object(tiktok, "_request", side_effect=tiktok.TikTokError("expired", code=40131)):
			with self.assertRaises(tiktok.TikTokError):
				tiktok.exchange_code("c")
		self.assertEqual(s.tiktok_last_error, "expired")

	def test_exchange_raises_no_token_with_keys_not_values(self):
		with patch.object(tiktok.frappe, "get_single", return_value=settings_mock()), \
			patch.object(tiktok, "_request", return_value=ok({"open_id": "OPEN-ID-VALUE", "scope": "s"})):
			with self.assertRaises(tiktok.TikTokError) as cm:
				tiktok.exchange_code("c")
		self.assertEqual((cm.exception.reason, cm.exception.response_keys), ("no_token", ["open_id", "scope"]))

	def test_needs_app_id_and_secret_first(self):
		with patch.object(tiktok.frappe, "get_single", return_value=settings_mock(tiktok_client_key="")), patch.object(tiktok, "_request") as rq:
			with self.assertRaises(tiktok.TikTokError):
				tiktok.exchange_code("c")
		rq.assert_not_called()

	def test_disconnect_forgets_everything(self):
		s = settings_mock()
		with patch.object(tiktok.frappe, "get_single", return_value=s), patch.object(tiktok, "posting_host_ok", return_value=True), \
			patch.object(tiktok, "_request", return_value=ok()) as rq, patch.object(tiktok, "_log"):
			tiktok.disconnect()
		self.assertEqual(rq.call_args[0], ("POST", "/tt_user/oauth2/revoke/"))
		for f in ("tiktok_access_token", "tiktok_refresh_token", "tiktok_business_id", "tiktok_account_name"):
			s.set.assert_any_call(f, "")
		s.save.assert_called_once()


class TestCallback(unittest.TestCase):
	def setUp(self):
		self.site = FakeSite(self).login("Guest", [])
		self.exchange = patch.object(api.tiktok, "exchange_code", return_value={"account_name": "a"}).start()
		self.addCleanup(patch.stopall)
		api.frappe.db.commit = MagicMock()

	def where(self):
		r = frappe.local.response
		self.assertEqual(r.get("type"), "redirect")
		return r.get("location")

	def test_good_state_and_code_connects_and_goes_back_to_settings(self):
		state = tiktok.make_state("founder@x.test")
		api.callback(auth_code="C1", state=state)
		self.exchange.assert_called_once_with("C1")
		self.assertTrue(self.where().endswith("/studio/#/more/settings?tiktok=ok"))

	def test_plain_code_parameter_also_works(self):
		api.callback(code="C2", state=tiktok.make_state("f"))
		self.exchange.assert_called_once_with("C2")

	def test_bad_or_reused_state_never_exchanges(self):
		state = tiktok.make_state("f")
		api.callback(auth_code="C", state="forged.0000")
		self.assertTrue(self.where().endswith("tiktok=bad_state"))
		api.callback(auth_code="C", state=state)
		frappe.local.response.clear()
		api.callback(auth_code="C", state=state)  # second use
		self.assertTrue(self.where().endswith("tiktok=bad_state"))
		self.assertEqual(self.exchange.call_count, 1)

	def test_no_state_at_all(self):
		api.callback(auth_code="C")
		self.assertTrue(self.where().endswith("tiktok=bad_state"))
		self.exchange.assert_not_called()

	def test_user_said_no(self):
		api.callback(error="access_denied", state=tiktok.make_state("f"))
		self.assertTrue(self.where().endswith("tiktok=denied"))
		self.exchange.assert_not_called()

	def test_exchange_failure_says_failed_without_detail(self):
		self.exchange.side_effect = tiktok.TikTokError("secret detail")
		api.callback(auth_code="C", state=tiktok.make_state("f"))
		self.assertTrue(self.where().endswith("tiktok=failed"))
		self.assertNotIn("secret", self.where())

	def test_missing_settings_say_not_configured(self):
		self.exchange.side_effect = tiktok.TikTokError("Enter the TikTok App ID and secret in Social Account Settings first.")
		api.callback(auth_code="C", state=tiktok.make_state("f"))
		self.assertTrue(self.where().endswith("tiktok=not_configured"))

	def test_the_callback_is_open_to_guests_and_the_calls_are_founder_only(self):
		self.assertTrue(getattr(api.callback, "__name__", "") == "callback")
		for fn in (api.connect_url, api.status, api.disconnect):
			self.assertEqual(fn.studio_roles, ("Studio Founder",))


class TestConnectReasons(unittest.TestCase):
	"""Every non-ok callback outcome leaves a fixed reason on the card and one Publish Log row."""

	def setUp(self):
		self.site = FakeSite(self).login("Guest", [])
		self.exchange = patch.object(api.tiktok, "exchange_code", return_value={"account_name": "a"}).start()
		self.s = settings_mock()
		self.s.tiktok_last_error = ""
		self.connected = patch.object(tiktok, "is_connected", return_value=False).start()
		patch.object(tiktok.frappe, "get_single", return_value=self.s).start()
		self.log = patch.object(tiktok, "_log").start()
		self.addCleanup(patch.stopall)
		api.frappe.db.commit = MagicMock()
		self.commit = api.frappe.db.commit

	def where(self):
		r = frappe.local.response
		self.assertEqual(r.get("type"), "redirect")
		return r.get("location")

	def assertLogged(self, slug):
		self.log.assert_called_once()
		args = self.log.call_args[0]
		self.assertEqual((args[0], args[1], args[5], args[6]), (None, "connect", 0, slug))

	def assertCard(self, tail):
		text = self.s.tiktok_last_error
		self.assertRegex(text, r"^\d{2} [A-Z][a-z]{2} \d{2}:\d{2} — Connect failed: ")
		self.assertTrue(text.endswith(tail), text)
		self.s.save.assert_called()
		self.commit.assert_called()

	def test_bad_state_writes_card_and_log(self):
		api.callback(auth_code="C", state="forged.0000")
		self.assertTrue(self.where().endswith("tiktok=bad_state"))
		self.assertCard("the link had expired or was already used. Tap Connect again and finish within 10 minutes.")
		self.assertLogged("bad_state")
		self.exchange.assert_not_called()

	def test_bad_state_on_a_working_connection_only_logs(self):
		self.connected.return_value = True
		self.s.tiktok_last_error = "keep me"
		api.callback(auth_code="C", state="forged.0000")
		self.assertTrue(self.where().endswith("tiktok=bad_state"))
		self.assertEqual(self.s.tiktok_last_error, "keep me")
		self.s.save.assert_not_called()
		self.assertLogged("bad_state")

	def test_denied_names_the_error_only_when_it_is_a_short_word(self):
		api.callback(error="access_denied", state=tiktok.make_state("f"))
		self.assertTrue(self.where().endswith("tiktok=denied"))
		self.assertCard("TikTok reported that access was not allowed (access_denied). Tap Connect again and allow access.")
		self.assertLogged("denied")
		self.assertIn("access_denied", repr(self.log.call_args))

	def test_denied_with_odd_error_text_is_not_copied(self):
		api.callback(error="<script>x</script> tok=SECRET", state=tiktok.make_state("f"))
		self.assertCard("TikTok reported that access was not allowed. Tap Connect again and allow access.")
		self.assertNotIn("SECRET", self.s.tiktok_last_error + repr(self.log.call_args_list))
		self.assertLogged("denied")

	def test_no_code(self):
		api.callback(state=tiktok.make_state("f"))
		self.assertTrue(self.where().endswith("tiktok=failed"))
		self.assertCard("TikTok did not send back an authorisation code. Tap Connect again.")
		self.assertLogged("no_code")

	def test_host_not_allowed(self):
		self.exchange.side_effect = tiktok.TikTokError("x", reason="host_not_allowed")
		api.callback(auth_code="C", state=tiktok.make_state("f"))
		self.assertTrue(self.where().endswith("tiktok=failed"))
		self.assertCard("this site is not the one the TikTok callback address points to. Connect from the main Studio site.")
		self.assertLogged("host_not_allowed")

	def test_not_configured(self):
		self.exchange.side_effect = tiktok.TikTokError("x", reason="not_configured")
		api.callback(auth_code="C", state=tiktok.make_state("f"))
		self.assertTrue(self.where().endswith("tiktok=not_configured"))
		self.assertCard("the TikTok App ID and secret are not entered in Social Account Settings.")
		self.assertLogged("not_configured")

	def test_no_token_logs_response_keys_only(self):
		self.exchange.side_effect = tiktok.TikTokError("x", reason="no_token", response_keys=["open_id", "scope"])
		api.callback(auth_code="C", state=tiktok.make_state("f"))
		self.assertTrue(self.where().endswith("tiktok=failed"))
		self.assertCard("TikTok accepted the code but returned no access token. Tap Connect again.")
		self.assertLogged("no_token")
		self.assertEqual(self.log.call_args[0][4], {"response_keys": ["open_id", "scope"]})

	def test_unexpected_error(self):
		self.exchange.side_effect = RuntimeError("boom SECRET")
		api.callback(auth_code="C", state=tiktok.make_state("f"))
		self.assertTrue(self.where().endswith("tiktok=failed"))
		self.assertCard("something unexpected went wrong on our side. Tap Connect again; if it repeats, tell the developer.")
		self.assertNotIn("SECRET", self.s.tiktok_last_error)
		self.assertLogged("unexpected")

	def test_token_api_refusal_is_not_recorded_twice(self):
		self.exchange.side_effect = tiktok.TikTokError("expired", code=40131)  # exchange_code already remembered and logged it
		api.callback(auth_code="C", state=tiktok.make_state("f"))
		self.assertTrue(self.where().endswith("tiktok=failed"))
		self.log.assert_not_called()

	def test_a_recording_failure_still_redirects(self):
		self.log.side_effect = RuntimeError("db down")
		self.s.save.side_effect = RuntimeError("db down")
		api.callback(auth_code="C", state="forged.0000")
		self.assertTrue(self.where().endswith("tiktok=bad_state"))

	def test_success_records_nothing(self):
		api.callback(auth_code="C", state=tiktok.make_state("f"))
		self.assertTrue(self.where().endswith("tiktok=ok"))
		self.log.assert_not_called()
		self.assertEqual(self.s.tiktok_last_error, "")

	def test_status_hands_the_error_to_the_card(self):
		text = "27 Nov 01:20 — Connect failed: x"
		self.s.get.side_effect = lambda k, d=None: {"tiktok_last_error": text}.get(k, d)
		self.assertEqual(tiktok.status()["error"], text)


class TestEndpoints(unittest.TestCase):
	def setUp(self):
		self.site = FakeSite(self)
		self.addCleanup(patch.stopall)

	def test_founder_gets_the_url_and_state_is_held(self):
		self.site.login("f@x.test", ["Studio Founder"], "Live")
		patch.object(api.tiktok, "authorize_url", side_effect=lambda st: "https://t.example/a?state=" + st).start()
		out = api.connect_url()
		self.assertTrue(out["url"].startswith("https://t.example/a?state="))
		self.assertEqual(tiktok.consume_state(out["url"].split("state=")[1]), "f@x.test")

	def test_not_the_founder_is_refused(self):
		for roles in (["Studio Marketing Lead"], ["Studio Creator"], ["Studio Service"]):
			self.site.login("x@x.test", roles, "Live")
			for fn in (api.connect_url, api.status, api.disconnect):
				self.site.response.clear()
				self.assertIsNone(fn())
				self.assertEqual(self.site.error["error"]["code"], "NOT_PERMITTED")

	def test_guest_is_refused(self):
		self.site.login("Guest", [], "Live")
		self.assertIsNone(api.connect_url())
		self.assertEqual(self.site.error["error"]["code"], "UNAUTHENTICATED")

	def test_connecting_and_disconnecting_work_while_dark(self):
		self.site.login("f@x.test", ["Studio Founder"], "Shadow")
		patch.object(api.tiktok, "status", return_value={"connected": False}).start()
		patch.object(api.tiktok, "disconnect", return_value={"connected": False}).start()
		patch.object(api.tiktok, "authorize_url", return_value="https://t.example/a").start()
		self.assertEqual(api.status(), {"connected": False})
		self.assertEqual(api.disconnect(), {"connected": False})
		self.assertEqual(api.connect_url(), {"url": "https://t.example/a"})


class Site:
	"""Kill switch, host, site name and Shadow/Live set as asked; the network and the log are mocked."""

	def __init__(self, on=True, host=PROD, site=PROD, live=True):
		self.on, self.host, self.site, self.live = on, host, site, live

	def __enter__(self):
		patch.object(checks, "kill_switch_on", return_value=self.on).start()
		patch.object(config, "conf_value", return_value=self.host).start()
		patch.object(config, "site_name", return_value=self.site).start()
		patch.object(studio_settings, "is_live", return_value=self.live).start()
		patch.object(tiktok.frappe, "get_single", return_value=settings_mock()).start()
		patch.object(tiktok, "refresh_token_if_needed", return_value="AT").start()
		self.request = patch.object(tiktok, "_request", return_value=ok({"share_id": "s1"})).start()
		self.write_log = patch.object(resume, "write_log").start()
		patch.object(tiktok, "_log").start()
		return self

	def __exit__(self, *a):
		patch.stopall()


def post():
	d = MagicMock()
	d.name = "SP-1"
	d.tiktok_publish_id = ""
	vals = {"caption": "hello", "tiktok_publish_id": "", "ai_label": 0,
		"assets": [MagicMock(media_type="VIDEO", url="https://cdn.example.com/v.mp4", duration_s=20, get=lambda k, dflt=None: {"media_type": "VIDEO", "url": "https://cdn.example.com/v.mp4", "duration_s": 20}.get(k, dflt))]}
	d.get.side_effect = lambda k, default=None: vals.get(k, default)
	return d


class TestPublishLayers(unittest.TestCase):
	CASES = (
		("kill_switch_off", {"on": False}),
		("host_not_configured", {"host": None}),
		("wrong_host", {"site": STAGING}),
		("shadow_mode", {"live": False}),
	)

	def test_each_layer_refuses_before_any_call(self):
		for code, kw in self.CASES:
			with self.subTest(code=code), Site(**kw) as s:
				doc = post()
				with self.assertRaises(errors.StudioGateError) as cm:
					tiktok.publish(doc)
				self.assertEqual([p["code"] for p in cm.exception.problems], [code])
				s.request.assert_not_called()
				doc.db_set.assert_not_called()
				args, kwargs = s.write_log.call_args
				self.assertEqual(args[:4], ("SP-1", "Alert", "refused", False))
				self.assertEqual(kwargs["error_code"], code)
				self.assertEqual(kwargs["response"]["action"], "tiktok_publish")

	def test_staging_without_a_host_can_never_publish(self):
		with Site(host=None, site=STAGING) as s:
			with self.assertRaises(errors.StudioGateError) as cm:
				tiktok.publish(post())
			self.assertEqual([p["code"] for p in cm.exception.problems], ["host_not_configured"])
			s.request.assert_not_called()

	def test_the_network_function_itself_refuses_on_every_layer(self):
		for code, kw in self.CASES + (("host_not_configured", {"host": None, "site": STAGING}),):
			with self.subTest(code=code), Site(**kw) as s:
				with self.assertRaises(tiktok.TikTokError) as cm:
					tiktok._post_publish("AT", {"business_id": "b"})
				self.assertEqual(cm.exception.code, "refused")
				s.request.assert_not_called()

	def test_a_failed_check_refuses_too(self):
		with Site() as s, patch.object(checks, "kill_switch_on", side_effect=RuntimeError("db down")):
			with self.assertRaises(errors.StudioGateError):
				tiktok.publish(post())
			s.request.assert_not_called()

	def test_open_site_publishes_once_and_dedupes(self):
		with Site() as s:
			doc = post()
			self.assertEqual(tiktok.publish(doc), "s1")
			self.assertEqual(s.request.call_args[0], ("POST", "/business/video/publish/"))
			doc.db_set.assert_called_once_with("tiktok_publish_id", "s1")
			s.write_log.assert_not_called()
			s.request.reset_mock()
			again = post()
			again.get.side_effect = lambda k, d=None: "s1" if k == "tiktok_publish_id" else None
			again.tiktok_publish_id = "s1"
			self.assertEqual(tiktok.publish(again), "s1")
			s.request.assert_not_called()

	def test_the_publish_request_is_sent_from_one_place(self):
		import inspect

		src = inspect.getsource(tiktok)
		self.assertEqual(src.count('"/business/video/publish/"'), 2)  # the path constant in publish() and the call in _post_publish
		body = inspect.getsource(tiktok._post_publish)
		self.assertLess(body.index("check_publish_action"), body.index("_request("))
		pub = inspect.getsource(tiktok.publish)
		self.assertLess(pub.index("guard_publish_action"), pub.index("_settings()"))

	def test_the_publisher_still_passes_its_own_gate_first(self):
		import inspect

		from jarz_social.services import publisher

		body = inspect.getsource(publisher.publish_post)
		self.assertLess(body.index("_gate(doc)"), body.index("_publish_tiktok(doc)"))


class TestActualsUsesTheAccountsApi(unittest.TestCase):
	def test_video_list_fields_map_to_an_actual(self):
		from jarz_social.services.studio.jobs import actuals_pull as ap

		item = ap.normalize_tiktok({"item_id": "77", "create_time": "1764072000", "share_url": "https://t/x", "caption": "c", "thumbnail_url": "https://t/i"}, convert=lambda d: d.replace(tzinfo=None))
		self.assertEqual((item["ext_id"], item["permalink"], item["caption"], item["thumb_url"]), ("77", "https://t/x", "c", "https://t/i"))

	def test_fetch_reads_through_list_videos_with_the_business_id(self):
		from jarz_social.services.studio.jobs import actuals_pull as ap

		with patch.object(checks, "environment_problems", return_value=[]), patch.object(ap, "_settings", return_value=settings_mock()), 			patch.object(tiktok, "refresh_token_if_needed", return_value="AT"), 			patch.object(tiktok, "list_videos", return_value=[]) as lv:
			self.assertEqual(ap.fetch_tiktok(NOW), [])
		lv.assert_called_once_with("AT", "biz-1", ap.TT_FIELDS, max_count=20)


if __name__ == "__main__":
	unittest.main()
