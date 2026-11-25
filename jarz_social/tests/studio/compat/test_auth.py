"""Token, rate limit, acting user and Shadow mode of the old-API route."""

from __future__ import annotations

import frappe

from jarz_social.services.studio.compat import auth
from jarz_social.tests.studio._service_common import BOT_USER
from jarz_social.tests.studio.compat._base import SHA, TOKEN, CompatBase


class TestToken(CompatBase):
	def test_unset_key_refuses_everything(self):
		self.conf.pop("studio_compat_token_sha256")
		status, body = self.get("st/pieces")
		self.assertEqual(status, 503)
		self.assertIn("error", body)
		self.assertEqual(self.users_seen, [])  # never acted as anyone

	def test_wrong_token_is_the_old_401(self):
		status, body = self.old("GET", "st/pieces", token="nope")
		self.assertEqual((status, body), (401, {"error": "Wrong token."}))

	def test_missing_token_is_refused(self):
		self.assertEqual(self.old("GET", "st/pieces", token=None)[0], 401)

	def test_right_token_reads(self):
		status, body = self.get("st/pieces")
		self.assertEqual(status, 200)
		self.assertTrue(body["live"])

	def test_the_config_holds_a_hash_never_the_token(self):
		self.assertNotIn(TOKEN, str(self.conf))
		self.assertEqual(self.conf["studio_compat_token_sha256"], SHA)

	def test_an_upper_case_hash_in_config_still_matches(self):
		self.conf["studio_compat_token_sha256"] = SHA.upper()
		self.assertEqual(self.get("st/pieces")[0], 200)

	def test_rate_limit_stops_the_guesses_even_for_the_right_token(self):
		for _ in range(auth.MAX_FAILURES):
			self.assertEqual(self.old("GET", "st/pieces", token="bad")[0], 401)
		status, body = self.get("st/pieces")
		self.assertEqual(status, 429)
		self.assertIn("error", body)

	def test_the_limit_is_per_address(self):
		for _ in range(auth.MAX_FAILURES):
			self.old("GET", "st/pieces", token="bad", ip="9.9.9.9")
		self.assertEqual(self.old("GET", "st/pieces", ip="10.0.0.2")[0], 200)

	def test_no_identity_comes_from_the_request(self):
		self.old("GET", "st/pieces", query={"user": "administrator", "sid": "x"})
		self.assertEqual(self.users_seen[0], BOT_USER)


class TestActingUser(CompatBase):
	def test_the_call_runs_as_the_service_user_and_the_caller_comes_back(self):
		self.get("st/pieces")
		self.assertEqual(self.users_seen, [BOT_USER, "Guest"])
		self.assertEqual(frappe.session.user, "Guest")

	def test_restored_after_a_failed_call_too(self):
		self.post("st/piece/set", {"id": "nope", "set": {}})
		self.assertEqual(frappe.session.user, "Guest")

	def test_no_service_user_in_settings_refuses(self):
		self.service_user = ""
		self.assertEqual(self.get("st/pieces")[0], 503)

	def test_a_user_without_the_service_role_is_refused(self):
		self.who[BOT_USER] = ["Desk User"]
		self.assertEqual(self.get("st/pieces")[0], 503)


class TestShadow(CompatBase):
	def test_reads_still_work_and_writes_are_refused(self):
		self.site.mode = "Shadow"
		self.assertEqual(self.get("st/pieces")[0], 200)
		status, body = self.post("st/post/set", {"id": "SP-2026-00218", "caption": "x"})
		self.assertEqual(status, 423)
		self.assertIn("Shadow", body["error"])
		self.assertNotEqual(self.site.row("Social Post", "SP-2026-00218")["caption"], "x")

	def test_a_refusal_answers_even_in_shadow(self):
		self.site.mode = "Shadow"
		self.assertEqual(self.post("st/piece/approve", {"id": "cx-163"})[0], 403)


class TestUnknownPath(CompatBase):
	def test_old_404(self):
		self.assertEqual(self.get("st/nothing"), (404, {"error": "not found"}))

	def test_a_known_path_with_the_other_method_is_404(self):
		self.assertEqual(self.old("POST", "st/pieces", {})[0], 404)

	def test_a_not_carried_old_path_is_404(self):
		self.assertEqual(self.get("people")[0], 404)

	def test_leading_api_and_slashes_are_the_same_path(self):
		self.assertEqual(self.get("/api/st/pieces")[0], 200)
