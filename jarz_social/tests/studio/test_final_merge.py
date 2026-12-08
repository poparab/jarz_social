"""The final merge: scheduling.advance (B), the fail kind (C), the rule seed (D), the live catalogue, the durable
delivery ledger, the scorecard line without a guess, and the services-never-import-api rule (F)."""

from __future__ import annotations

import json
import re
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

import frappe

from jarz_social.services.studio import approval, calendar_api, catalog, notify, scheduling
from jarz_social.services.studio import flags as studio_flags
from jarz_social.services.studio.jobs import delivery, scorecard_fill
from jarz_social.services.studio.publish import schedule
from jarz_social.tests.studio._stub import FakeSite

ROOT = Path(__file__).resolve().parents[2]
SLOT = datetime(2026, 12, 2, 20, 0)
REPORT_BAD = "### Must fix\n- **Asset 1:** The video is too long. *Fix:* cut it.\n- The caption is empty. *Fix:* write one.\n\n### Check\n- fine"


class Base(unittest.TestCase):
	def setUp(self):
		self.site = FakeSite(self)
		self.site.login("abdelrahman@jarz.test", ["Studio Founder"])
		p = mock.patch.object(studio_flags, "importing", return_value=False)
		p.start()
		self.addCleanup(p.stop)
		self.site.add("Studio Piece", name="PC-1", title="Pick one", assignee=None, assignee_team="creators", stage="Approved")
		self.site.add("Studio Version", name="PC-1-v1", piece="PC-1", review_outcome="Approved", reviewed_by="abdelrahman@jarz.test")
		self.post(name="SP-1")

	def post(self, **kw):
		row = dict(
			title="Pick one", status="Draft", studio_piece="PC-1", studio_version="PC-1-v1", studio_channel="Feed reel",
			posting_mode="By system", slot_time=SLOT, preflight_ok=0, preflight_report=None,
		)
		row.update(kw)
		return self.site.add("Social Post", **row)


class FakePost:
	"""The Social Post document as ``advance`` uses it: preflight is mocked."""

	def __init__(self, ok, report="### All checks passed\n- Nothing to fix."):
		self.name, self.status, self.studio_piece = "SP-1", "Draft", "PC-1"
		self.ok, self.report = ok, report
		self.flags = type("F", (), {})()
		self.saved = []
		self.preflight_ok = 0
		self.preflight_report = None
		self.workflow_state = "Draft"

	def get(self, k, d=None):
		return getattr(self, k, d)

	def _run_preflight(self):
		self.preflight_ok, self.preflight_report = (1 if self.ok else 0), self.report

	def save(self, **kw):
		self.saved.append((self.workflow_state, getattr(self.flags, "studio_preflight_done", False)))


class TestAdvance(Base):
	def run_advance(self, doc):
		with mock.patch.object(frappe, "get_doc", return_value=doc), mock.patch.object(approval, "schedule_post") as sched:
			out = scheduling.advance("SP-1")
		return out, sched

	def test_a_passing_preflight_checks_then_schedules_with_the_approver(self):
		doc = FakePost(ok=True)
		out, sched = self.run_advance(doc)
		self.assertEqual(out, scheduling.SCHEDULED)
		self.assertEqual(doc.saved, [("Checked", True)])  # the controller must not probe the media again
		sched.assert_called_once_with("SP-1", "abdelrahman@jarz.test")

	def test_a_failed_preflight_leaves_a_draft_with_the_problems_and_tells_the_owner(self):
		doc = FakePost(ok=False, report=REPORT_BAD)
		with mock.patch.object(notify, "notify") as tell:
			out, sched = self.run_advance(doc)
		self.assertEqual(out, scheduling.FAILED)
		self.assertEqual(doc.saved, [])
		sched.assert_not_called()
		row = self.site.row("Social Post", "SP-1")
		self.assertEqual((row["status"], row["preflight_ok"]), ("Draft", 0))
		self.assertIn("The video is too long", row["preflight_report"])
		self.assertEqual(tell.call_args.args[0], "post_failed")
		# and they show on calendar.post_get.checks
		items = calendar_api._preflight_items("SP-1")
		self.assertEqual([i["code"] for i in items], ["preflight", "preflight"])
		self.assertEqual(items[0]["message"], "Asset 1: The video is too long. Fix: cut it.")

	def test_nothing_happens_until_the_version_is_approved(self):
		self.site.row("Studio Version", "PC-1-v1")["review_outcome"] = None
		doc = FakePost(ok=True)
		out, sched = self.run_advance(doc)
		self.assertEqual(out, scheduling.WAITING)
		self.assertEqual(doc.saved, [])
		sched.assert_not_called()

	def test_a_hand_posted_story_needs_no_review(self):
		self.site.row("Studio Version", "PC-1-v1")["review_outcome"] = None
		self.site.row("Studio Version", "PC-1-v1")["reviewed_by"] = None
		row = self.site.row("Social Post", "SP-1")
		row.update(studio_channel="Story", posting_mode="By hand")
		out, sched = self.run_advance(FakePost(ok=True))
		self.assertEqual(out, scheduling.SCHEDULED)
		sched.assert_called_once_with("SP-1", scheduling.SYSTEM_APPROVER)  # never empty: the approver check needs one

	def test_the_service_user_moving_an_approved_post_still_schedules_it(self):
		# 8 Dec 2026: the job ran as the service user, the approval came from the import with no reviewer, the
		# controller refused "Only a Social Approver can approve or schedule a post", and the post stayed a Draft.
		self.site.login("studio-bot@jarz.test", ["Studio Service"])
		self.site.row("Studio Version", "PC-1-v1").update(reviewed_by=None, legacy_reviewed_by=None)
		out, sched = self.run_advance(FakePost(ok=True))
		self.assertEqual(out, scheduling.SCHEDULED)
		sched.assert_called_once_with("SP-1", scheduling.SYSTEM_APPROVER)

	def test_an_imported_approval_is_stamped_with_the_old_reviewer_person(self):
		self.site.row("Studio Version", "PC-1-v1").update(reviewed_by=None, legacy_reviewed_by="abdelrahman")
		self.site.add("Studio Person", name="abdelrahman", person_key="abdelrahman", user="abdelrahman@jarz.test")
		out, sched = self.run_advance(FakePost(ok=True))
		sched.assert_called_once_with("SP-1", "abdelrahman@jarz.test")

	def test_an_old_reviewer_with_no_login_falls_back_to_the_system_not_the_service_user(self):
		self.site.login("studio-bot@jarz.test", ["Studio Service"])
		self.site.row("Studio Version", "PC-1-v1").update(reviewed_by=None, legacy_reviewed_by="claude")
		out, sched = self.run_advance(FakePost(ok=True))
		sched.assert_called_once_with("SP-1", scheduling.SYSTEM_APPROVER)

	def test_a_scheduled_or_undated_post_is_left_alone(self):
		for patch in ({"status": "Scheduled"}, {"slot_time": None}, {"status": "Published"}):
			self.site.row("Social Post", "SP-1").update(status="Draft", slot_time=SLOT)
			self.site.row("Social Post", "SP-1").update(patch)
			out, sched = self.run_advance(FakePost(ok=True))
			self.assertEqual(out, scheduling.SKIPPED, patch)
			sched.assert_not_called()

	def test_the_import_flag_skips_it(self):
		with mock.patch.object(studio_flags, "importing", return_value=True):
			self.assertEqual(scheduling.advance("SP-1"), scheduling.SKIPPED)
			self.assertFalse(scheduling.request("SP-1"))


class TestRequest(Base):
	def test_a_dated_draft_is_enqueued_once_per_post_as_a_background_job(self):
		with mock.patch.object(frappe, "enqueue", create=True) as enq:
			self.assertTrue(scheduling.request("SP-1"))
		kw = enq.call_args.kwargs
		self.assertEqual((enq.call_args.args[0], kw["job_id"], kw["deduplicate"]), (scheduling.JOB, "studio-advance-SP-1", True))
		self.assertTrue(kw["enqueue_after_commit"])

	def test_scheduled_undated_and_non_studio_posts_are_not_enqueued(self):
		with mock.patch.object(frappe, "enqueue", create=True) as enq:
			for patch in ({"status": "Scheduled"}, {"slot_time": None}, {"studio_channel": None, "studio_piece": None, "studio_version": None}):
				self.site.row("Social Post", "SP-1").update(status="Draft", slot_time=SLOT)
				self.site.row("Social Post", "SP-1").update(patch)
				self.assertFalse(scheduling.request("SP-1"), patch)
		enq.assert_not_called()

	def test_the_hooks_ask_for_it(self):
		from jarz_social.services.studio import lifecycle

		with mock.patch.object(scheduling, "request") as req, mock.patch.object(lifecycle, "restage", return_value=None):
			lifecycle.on_post_changed("SP-1")
		req.assert_called_once_with("SP-1")
		with mock.patch.object(scheduling, "request_for_version") as rv, mock.patch.object(lifecycle, "restage", return_value=None):
			lifecycle.on_review_changed("PC-1-v1")
		rv.assert_called_once_with("PC-1-v1")

	def test_the_preflight_report_is_read_back_as_plain_sentences(self):
		self.assertEqual(
			scheduling.problems_from_report(REPORT_BAD),
			["Asset 1: The video is too long. Fix: cut it.", "The caption is empty. Fix: write one."],
		)
		self.assertEqual(scheduling.problems_from_report("### All checks passed\n- Nothing to fix."), [])


class TestFailKind(Base):
	def test_a_missed_post_is_failed_with_the_kind_missed(self):
		self.site.row("Social Post", "SP-1")["status"] = "Scheduled"
		with mock.patch.object(schedule, "frappe", frappe), mock.patch.object(schedule.resume, "write_log"), mock.patch.object(schedule, "tell"):
			self.assertTrue(schedule.mark_missed("SP-1", 3))
		row = self.site.row("Social Post", "SP-1")
		self.assertEqual((row["status"], row["studio_fail_kind"]), ("Failed", "Missed"))

	def test_the_field_exists_with_its_three_kinds_and_today_reads_it(self):
		doc = json.loads((ROOT / "jarz_social" / "doctype" / "social_post" / "social_post.json").read_text(encoding="utf-8"))
		field = next(f for f in doc["fields"] if f["fieldname"] == "studio_fail_kind")
		self.assertEqual(field["options"].split("\n"), ["", "Error", "Missed", "Refused"])
		from jarz_social.services.studio import today_rules

		self.assertIn("Missed", Path(today_rules.__file__).read_text(encoding="utf-8"))

	def test_the_publisher_sets_error_and_refused(self):
		text = (ROOT / "services" / "publisher.py").read_text(encoding="utf-8")
		self.assertIn('studio_fail_kind="Refused"', text)
		self.assertIn('"Error" if status == "Failed"', text)

	def test_no_code_reads_the_missed_prefix(self):
		for path in (ROOT / "services").rglob("*.py"):
			if path.name in ("schedule.py",):
				continue
			self.assertNotRegex(path.read_text(encoding="utf-8"), r"startswith\(\s*[\"']Missed", str(path))


class TestRulesSeed(unittest.TestCase):
	SEED = ROOT / "jarz_studio" / "seed" / "rules.json"

	def test_every_key_asked_for_is_in_the_seed_with_a_meaning(self):
		seed = {r["rule_key"]: r for r in json.loads(self.SEED.read_text(encoding="utf-8"))}
		keys = (
			"post_max_attempts post_retry_base_min post_retry_cap_min hand_match_before_h hand_late_remind_h hand_remind_until_h "
			"today_line_cap ready_post_lead_min drift_missing_min today_unplanned_days today_task_days today_prep_days "
			"today_shoot_days today_approve_warn_days today_parked_days today_reads_days today_ads_days drift_days drift_late_min "
			"check_back_days check_feed_day_warn check_feed_day_block check_repeat_days remind_version_hours remind_decision_hours "
			"remind_sent_back_days read_fetch_max_tries caption_days"
		).split()
		for k in keys:
			self.assertIn(k, seed)
			self.assertGreater(len(seed[k]["meaning"]), 12, k)
		self.assertEqual(len(seed), len(set(seed)))

	def test_seed_rules_adds_missing_keys_and_leaves_existing_values(self):
		site = FakeSite(self)
		site.tables["Studio Rule"] = [r for r in site.tables["Studio Rule"] if r["name"] != "post_max_attempts"]
		site.row("Studio Rule", "drift_days")["default_value"] = 9  # a changed value
		made = []
		real = frappe.get_doc

		def get_doc(row):
			doc = real(row)
			made.append(row["rule_key"])
			return doc

		with mock.patch.object(frappe, "get_doc", get_doc):
			from jarz_social.services.studio import rules

			out = rules.seed_rules()
		self.assertEqual(out["created"], ["post_max_attempts"])
		self.assertEqual(site.row("Studio Rule", "drift_days")["default_value"], 9)

	def test_after_migrate_seeds_the_rules(self):
		self.assertIn("seed_rules", (ROOT / "setup" / "install.py").read_text(encoding="utf-8"))

	def test_no_code_carries_a_fallback_for_a_rule(self):
		banned = re.compile(r"rule_or\(|RULE_DEFAULTS|DEFAULT_RULES|NEW_RULE_KEYS")
		hits = [str(p.relative_to(ROOT)) for p in (ROOT / "services").rglob("*.py") if banned.search(p.read_text(encoding="utf-8"))]
		self.assertEqual(hits, [])

	def test_a_missing_rule_fails_loudly(self):
		site = FakeSite(self)
		site.tables["Studio Rule"] = []
		from jarz_social.services.studio import rules
		from jarz_social.services.studio.jobs import base

		rules.clear_cache()
		with self.assertRaises(Exception):
			base.rule("remind_version_hours")

	def test_get_many_reads_all_the_rules_in_two_queries(self):
		site = FakeSite(self)
		from jarz_social.services.studio import calendar_checks, rules

		rules.clear_cache()
		counter = mock.Mock(wraps=frappe.get_all)
		with mock.patch.object(frappe, "get_all", counter):
			values = rules.get_many(calendar_checks.RULE_KEYS)
		self.assertEqual(counter.call_count, 2)
		self.assertEqual(values["check_repeat_days"], 14)


class TestCatalog(Base):
	def test_prices_come_from_item_price_and_the_live_bundles_in_three_queries(self):
		self.site.add("Studio Flavour", name="mango", item_code="Mango")
		self.site.add("Item Price", name="IP-1", item_code="Mango Medium", selling=1, price_list_rate=120, valid_from="2026-01-01", modified=datetime(2026, 1, 1))
		self.site.add("Item Price", name="IP-2", item_code="Mango Large", selling=1, price_list_rate=150, valid_from="2026-01-01", modified=datetime(2026, 1, 1))
		self.site.add("Item Price", name="IP-3", item_code="Mango Large", selling=1, price_list_rate=160, valid_from="2026-06-01", modified=datetime(2026, 6, 1))
		self.site.add("Jarz Bundle", name="B1", bundle_name="Jarz Signature Trio", bundle_price=480, disabled=0)
		self.site.add("Jarz Bundle", name="B2", bundle_name="Old", bundle_price=111, disabled=1)
		counter = mock.Mock(wraps=frappe.get_all)
		with mock.patch.object(frappe, "get_all", counter):
			self.assertEqual(catalog.live_prices(), [120.0, 160.0, 480.0])
			self.assertEqual(catalog.live_prices(), [120.0, 160.0, 480.0])  # the second call is the cache
		self.assertEqual(counter.call_count, 3)

	def test_no_price_lives_in_code(self):
		for name in ("calendar_facts.py", "calendar_checks.py", "catalog.py"):
			text = (ROOT / "services" / "studio" / name).read_text(encoding="utf-8")
			self.assertNotRegex(text, r"\b(480|640|960)\b", name)


class TestDeliveryLedgerIsDurable(Base):
	def test_a_delivered_notification_is_marked_on_its_row_and_not_picked_up_again(self):
		self.site.add("Notification Log", name="nl-1", for_user="a@x.test", studio_event="studio_version_waiting", creation=datetime(2026, 11, 25, 13, 0), read=0)
		now = datetime(2026, 11, 25, 14, 0)
		self.assertEqual([r["name"] for r in delivery.load_pending(now)], ["nl-1"])
		delivery._mark("nl-1", "pushed")
		self.assertIsNotNone(self.site.row("Notification Log", "nl-1").get("studio_delivered_at"))
		self.site.cache.store.clear()  # the cache is only a speed-up
		self.assertEqual(delivery.load_pending(now), [])

	def test_the_custom_field_is_a_fixture(self):
		names = [f["name"] for f in json.loads((ROOT / "fixtures" / "custom_field.json").read_text(encoding="utf-8"))]
		self.assertIn("Notification Log-studio_delivered_at", names)
		self.assertIn("Notification Log-studio_delivered_at", (ROOT / "hooks.py").read_text(encoding="utf-8"))

	def test_an_unset_push_sender_neither_errors_nor_retries(self):
		self.site.add("Notification Log", name="nl-2", for_user="a@x.test", studio_event="studio_version_waiting", creation=datetime(2026, 11, 25, 13, 0), read=0)
		with mock.patch.object(delivery.transport, "sender", return_value=None):
			self.assertEqual(delivery._push({"name": "nl-2", "user": "a@x.test", "event": "version_waiting", "title": "t", "body": "", "route": "/x", "doctype": "", "docname": ""}), "no transport")
		self.assertEqual(delivery.load_pending(datetime(2026, 11, 25, 14, 0)), [])  # handled: never retried


class TestScorecard(unittest.TestCase):
	def test_no_entered_hold_leaves_the_number_empty_and_says_so(self):
		out = scorecard_fill.compute(datetime(2026, 11, 15).date(), [], {}, [], [], 0)
		self.assertIsNone(out["values"]["hold3_avg"])
		self.assertIn((scorecard_fill.LINE_HOLD, "not available from the API"), out["lines"])

	def test_an_entered_hold_is_averaged_and_the_line_is_absent(self):
		reads = [{"hold3_pct": 70}, {"hold3_pct": 80}]
		out = scorecard_fill.compute(datetime(2026, 11, 15).date(), [], {}, reads, [], 0)
		self.assertEqual(out["values"]["hold3_avg"], 75.0)
		self.assertNotIn(scorecard_fill.LINE_HOLD, [label for label, _ in out["lines"]])

	def test_a_read_with_a_skip_rate_but_no_stored_hold_counts_through_the_one_function(self):
		out = scorecard_fill.compute(datetime(2026, 11, 15).date(), [], {}, [{"skip_rate": 20}, {"hold3_pct": 70}], [], 0)
		self.assertEqual(out["values"]["hold3_avg"], 75.0)

	def test_the_event_has_its_own_code(self):
		self.assertEqual(notify.wire_event("scorecard_ready"), "studio_scorecard_ready")


class TestLayering(unittest.TestCase):
	def test_no_service_imports_an_api_module(self):
		offenders = []
		for path in (ROOT / "services").rglob("*.py"):
			for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
				if re.match(r"\s*(from|import)\s+jarz_social\.api(\.|\s)", line):
					offenders.append(f"{path.relative_to(ROOT)}:{n}")
		self.assertEqual(offenders, [], "endpoint functions are never called from other server code; services are")


if __name__ == "__main__":
	unittest.main()
