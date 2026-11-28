"""publish.checks: the kill switch, the host guard and the Studio publishable check in front of every post."""

import unittest
from unittest import mock

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services import meta_client
from jarz_social.services.studio.publish import checks, config
from jarz_social.tests.studio import _facts as F
from jarz_social.tests.studio._facts import codes

V1 = "PC-00001-v1"
PROD = "erp.orderjarz.com"
STAGING = "erpstg.orderjarz.com"


def version_facts(outcome="Approved"):
	return {"name": V1, "is_current": 1, "review_outcome": outcome, "review_reason": "", "n_frames": 0}


def good(**post):
	p = F.post(status="Scheduled", studio_piece="PC-00001", studio_version=V1, approval_hash="h1", content_hash="h1", **post)
	f = F.facts(version=version_facts())
	f["post_version"] = f["version"]
	return p, f


class TestEnvironment(unittest.TestCase):
	def test_kill_switch_off(self):
		self.assertEqual(codes(checks.environment_problems(False, PROD, PROD)), ["kill_switch_off"])

	def test_the_posting_site_passes(self):
		self.assertEqual(checks.environment_problems(True, PROD, PROD), [])

	def test_a_staging_host_cannot_post_even_with_the_switch_on(self):
		self.assertEqual(codes(checks.environment_problems(True, PROD, STAGING)), ["wrong_host"])

	def test_a_restored_copy_or_dev_bench_cannot_post(self):
		for site in ("localhost", "jarz.localhost", "erp.orderjarz.com.restored"):
			self.assertEqual(codes(checks.environment_problems(True, PROD, site)), ["wrong_host"], site)

	def test_no_configured_host_means_no_posting_anywhere(self):
		for configured in (None, "", "  "):
			self.assertEqual(codes(checks.environment_problems(True, configured, PROD)), ["host_not_configured"])

	def test_host_compare_ignores_case_scheme_port_and_path(self):
		self.assertEqual(checks.environment_problems(True, "https://ERP.orderjarz.com:443/app", PROD), [])
		self.assertEqual(checks.environment_problems(True, PROD, "ERP.OrderJarz.com"), [])

	def test_environment_refusals_say_nothing_about_the_post(self):
		self.assertTrue(checks.is_environment_only(checks.environment_problems(False, PROD, STAGING)))
		self.assertFalse(checks.is_environment_only([{"code": "not_approved", "message": "x"}]))
		self.assertFalse(checks.is_environment_only([]))


class TestPostProblems(unittest.TestCase):
	def run_checks(self, p, f, on=True, host=PROD, site=PROD):
		return checks.post_problems(p, f, on, host, site)

	def test_everything_holds(self):
		p, f = good()
		self.assertEqual(self.run_checks(p, f), [])

	def test_shadow_mode_refuses_even_with_host_and_switch_right(self):
		p, f = good()
		f["studio_live"] = False
		got = self.run_checks(p, f)
		self.assertEqual(codes(got), ["shadow_mode"])
		self.assertTrue(checks.is_environment_only(got))

	def test_staging_host_with_live_mode_and_switch_on_is_refused(self):
		p, f = good()
		self.assertEqual(codes(self.run_checks(p, f, site=STAGING)), ["wrong_host"])

	def test_withdrawn_approval_is_a_problem_of_the_post(self):
		p, f = good()
		f["version"] = f["post_version"] = version_facts("")
		got = self.run_checks(p, f)
		self.assertIn("not_approved", codes(got))
		self.assertFalse(checks.is_environment_only(got))

	def test_changed_after_approval_and_not_current(self):
		p, f = good()
		p["content_hash"] = "other"
		f["post_version"] = {**f["post_version"], "is_current": 0}
		got = codes(self.run_checks(p, f))
		self.assertIn("changed_after_approval", got)
		self.assertIn("not_current", got)

	def test_problems_are_not_repeated(self):
		p, f = good()
		f["studio_live"] = False
		self.assertEqual(codes(self.run_checks(p, f, on=False, site=STAGING)), ["kill_switch_off", "wrong_host", "shadow_mode"])

	def test_a_pre_studio_post_only_meets_the_environment(self):
		self.assertEqual(self.run_checks({"status": "Scheduled"}, {"studio_live": False}), [])
		self.assertEqual(codes(self.run_checks({"status": "Scheduled"}, {}, site=STAGING)), ["wrong_host"])

	def test_summary_joins_the_messages(self):
		self.assertIn("Shadow", checks.summary([{"code": "shadow_mode", "message": "In Shadow mode."}]))


class TestCheckPostGlue(unittest.TestCase):
	def doc(self):
		return mock.MagicMock(name="SP-1")

	def test_a_read_error_refuses(self):
		with mock.patch("jarz_social.services.studio.lifecycle_facts.load_post_facts", side_effect=RuntimeError("db down")):
			self.assertEqual(codes(checks.check_post(self.doc())), ["check_failed"])
		self.assertTrue(checks.is_environment_only([{"code": "check_failed"}]))

	def test_the_hash_is_recomputed_from_the_post_not_taken_from_the_stored_field(self):
		p, f = good()
		with (
			mock.patch("jarz_social.services.studio.lifecycle_facts.load_post_facts", return_value=(p, f)),
			mock.patch.object(checks, "recompute_hash", return_value="edited-since-approval"),
			mock.patch.object(checks, "kill_switch_on", return_value=True),
			mock.patch.object(config, "conf_value", return_value=PROD),
			mock.patch.object(config, "site_name", return_value=PROD),
		):
			self.assertEqual(codes(checks.check_post(self.doc())), ["changed_after_approval"])


class TestConfig(unittest.TestCase):
	def test_a_missing_rule_fails_loudly(self):
		with mock.patch("jarz_social.services.studio.rules.get_rule", side_effect=Exception("Unknown rule")):
			with self.assertRaises(Exception):
				config.rule_number("post_max_attempts")

	def test_rule_number_reads_the_rule(self):
		with mock.patch("jarz_social.services.studio.rules.get_rule", return_value=4):
			self.assertEqual(config.grace_hours(), 4)

	def test_a_bad_rule_value_is_refused(self):
		for bad in (0, -1, True, "x", None):
			with mock.patch("jarz_social.services.studio.rules.get_rule", return_value=bad):
				with self.assertRaises(ValueError):
					config.grace_hours()

	def test_graph_base_can_point_at_a_stub(self):
		with mock.patch.object(meta_client.frappe, "conf", {"studio_publish_graph_base": "http://stub.test/v1"}, create=True):
			self.assertEqual(meta_client.build_url("IG1/media"), "http://stub.test/v1/IG1/media")
		with mock.patch.object(meta_client.frappe, "conf", {}, create=True):
			self.assertTrue(meta_client.build_url("IG1/media").startswith("https://graph.facebook.com/"))


if __name__ == "__main__":
	unittest.main()


class TestPublicHostGuard(unittest.TestCase):
	"""The guard compares the PUBLIC host (site config host_name), not frappe.local.site (``frontend`` on every server)."""

	def verdict(self, host_name, studio_publish_host, local_site="frontend"):
		conf = {"host_name": host_name, "studio_publish_host": studio_publish_host}
		fake = mock.MagicMock()
		fake.conf = conf
		fake.local.site = local_site
		with mock.patch.object(config, "frappe", fake):
			return codes(checks.environment_problems(True, config.conf_value(config.HOST_KEY), config.site_name()))

	def test_matching_public_host_passes(self):
		self.assertEqual(self.verdict("https://erp.orderjarz.com", PROD), [])

	def test_staging_with_the_old_frontend_value_is_refused(self):
		self.assertEqual(self.verdict("https://erpstg.orderjarz.com", "frontend"), ["wrong_host"])

	def test_the_old_frontend_value_is_refused_on_production_too(self):
		self.assertEqual(self.verdict("https://erp.orderjarz.com", "frontend"), ["wrong_host"])

	def test_staging_with_the_production_host_is_refused(self):
		self.assertEqual(self.verdict("https://erpstg.orderjarz.com", PROD), ["wrong_host"])

	def test_unset_is_refused(self):
		for configured in (None, "", "  "):
			self.assertEqual(self.verdict("https://erp.orderjarz.com", configured), ["host_not_configured"])

	def test_scheme_port_case_and_path_variants_normalise(self):
		for host_name, configured in (
			("https://ERP.OrderJarz.com/", PROD),
			("erp.orderjarz.com:443", "https://erp.orderjarz.com/"),
			("HTTP://erp.orderjarz.com:8000/desk", "ERP.orderjarz.com"),
		):
			self.assertEqual(self.verdict(host_name, configured), [], (host_name, configured))

	def test_a_missing_host_name_fails_closed(self):
		self.assertEqual(self.verdict(None, PROD), ["wrong_host"])
		self.assertEqual(self.verdict(None, "frontend"), ["wrong_host"])

	def test_works_without_a_request_in_a_background_job(self):
		fake = mock.MagicMock()
		fake.conf = {"host_name": "https://erp.orderjarz.com"}
		fake.local = None  # no request, no local site
		with mock.patch.object(config, "frappe", fake):
			self.assertEqual(config.site_name(), PROD)
