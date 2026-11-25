"""publisher.publish_post with the real gate: exactly once, crash recovery, host guard, Shadow mode, withdrawn approval."""

import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest import mock

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services import meta_client
from jarz_social.services import publisher as pub
from jarz_social.services.studio.publish import checks, resume
from jarz_social.tests.studio import _facts as F
from jarz_social.tests.studio.test_publish_checks import PROD, STAGING, V1, version_facts

NOW = datetime(2026, 12, 1, 12, 5, 0)


def asset(url="https://x/v.mp4", media_type="VIDEO", idx=1):
	return SimpleNamespace(url=url, media_type=media_type, idx=idx)


def make_doc(**kw):
	base = dict(
		name="SP-1", post_type="Reel", caption="Hello", first_comment="", trial_reel=0, share_to_feed=1, cover_url="",
		thumb_offset=0, location_id="", collaborators="", user_tags="", alt_text="", ai_label=0, audio_name="",
		post_to_instagram=1, post_to_facebook=0, post_to_tiktok=0, approved_by="abdo@example.test",
		content_hash="h1", approval_hash="h1", attempts=0, ig_container_id="", ig_media_id="", ig_permalink="",
		fb_post_id="", assets=[asset()],
	)  # fmt: skip
	base.update(kw)
	return SimpleNamespace(**base)


class Site:
	"""A tiny stand-in for the Social Post row: set_value updates it, get_value reads it."""

	def __init__(self, status="Scheduled", modified=NOW - timedelta(minutes=1)):
		self.row = {"status": status, "modified": modified}
		self.writes = []

	def get_value(self, doctype, name, fields=None, **kw):
		return SimpleNamespace(**self.row)

	def set_value(self, doctype, name, fields, **kw):
		self.writes.append(dict(fields))
		if "status" in fields:
			self.row.update(status=fields["status"], modified=NOW)


class Base(unittest.TestCase):
	host = PROD
	live = True
	kill = True
	outcome = "Approved"
	current = 1

	def setUp(self):
		self.site = Site()
		self.frappe = mock.MagicMock()
		self.frappe.db.get_single_value.return_value = 1 if self.kill else 0
		self.frappe.db.get_value.side_effect = self.site.get_value
		self.frappe.db.set_value.side_effect = self.site.set_value
		self.doc = make_doc()
		self.frappe.get_doc.return_value = self.doc
		mock.patch.object(pub, "frappe", self.frappe).start()
		mock.patch.object(pub, "now_datetime", return_value=NOW).start()
		self.alert = mock.patch.object(pub, "send_alert").start()
		mock.patch.object(pub, "_settings_dict", return_value={"ig_user_id": "IG1", "fb_page_id": "PG1", "max_attempts": 5}).start()
		self.ig = mock.patch.object(pub, "_publish_instagram").start()
		mock.patch.object(pub, "_publish_facebook").start()
		self.tell = mock.patch.object(pub, "tell").start()
		self.logs = []
		mock.patch.object(pub.resume, "write_log", side_effect=lambda *a, **k: self.logs.append((a, k))).start()
		mock.patch.object(pub.resume, "load_rows", return_value=[]).start()
		# the real gate, fed with a Studio post and its facts
		mock.patch.object(pub.publish_config, "conf_value", return_value=self.host).start()
		mock.patch.object(pub.publish_config, "site_name", return_value=PROD).start()
		mock.patch.object(checks, "kill_switch_on", side_effect=lambda: self.frappe.db.get_single_value.return_value == 1).start()
		mock.patch.object(checks, "recompute_hash", side_effect=lambda doc: doc.content_hash).start()
		mock.patch("jarz_social.services.studio.lifecycle_facts.load_post_facts", side_effect=self.load).start()
		self.addCleanup(mock.patch.stopall)

	def load(self, name):
		p = F.post(status="Scheduled", studio_piece="PC-00001", studio_version=V1, approval_hash="h1", content_hash="h1")
		f = F.facts(version=version_facts(self.outcome), studio_live=self.live)
		f["post_version"] = {**f["version"], "is_current": self.current}
		return p, f

	def statuses(self):
		return [w["status"] for w in self.site.writes if "status" in w]

	def codes_logged(self):
		return [k.get("error_code") for a, k in self.logs if a[2] == "refused"]


class TestHostGuard(Base):
	host = PROD

	def test_a_staging_site_refuses_and_logs_even_in_live_mode_with_the_switch_on(self):
		pub.publish_config.site_name.return_value = STAGING
		pub.publish_post("SP-1")
		self.ig.assert_not_called()
		self.assertEqual(self.site.writes, [])  # the post is untouched
		self.assertEqual(self.codes_logged(), ["wrong_host"])
		self.assertEqual(self.frappe.db.get_value.call_count, 0)

	def test_no_configured_host_refuses(self):
		pub.publish_config.conf_value.return_value = None
		pub.publish_post("SP-1")
		self.ig.assert_not_called()
		self.assertEqual(self.codes_logged(), ["host_not_configured"])

	def test_the_posting_site_posts(self):
		pub.publish_post("SP-1")
		self.ig.assert_called_once()
		self.assertEqual(self.statuses(), ["Publishing", "Published"])


class TestShadowMode(Base):
	live = False

	def test_shadow_mode_refuses_holds_the_post_and_logs(self):
		pub.publish_post("SP-1")
		self.ig.assert_not_called()
		self.assertEqual(self.codes_logged(), ["shadow_mode"])
		self.assertEqual(self.site.writes, [])  # still Scheduled: it goes out when Studio is Live
		self.alert.assert_not_called()


class TestKillSwitch(Base):
	kill = False

	def test_off_does_nothing_at_all(self):
		pub.publish_post("SP-1")
		self.ig.assert_not_called()
		self.assertEqual(self.site.writes, [])


class TestWithdrawnApproval(Base):
	"""The tick scheduled the job; before the worker ran, the founder sent the version back."""

	outcome = ""

	def test_the_post_is_failed_and_nothing_is_sent(self):
		pub.publish_post("SP-1")
		self.ig.assert_not_called()
		self.assertEqual(self.statuses(), ["Failed"])
		self.assertEqual(self.codes_logged(), ["not_approved"])
		self.alert.assert_called_once()
		self.tell.failed.assert_called_once()


class TestNotCurrent(Base):
	current = 0

	def test_an_old_version_does_not_go_out(self):
		pub.publish_post("SP-1")
		self.ig.assert_not_called()
		self.assertEqual(self.statuses(), ["Failed"])


class TestWithdrawnBetweenClaimAndNetwork(Base):
	def test_the_second_check_stops_a_post_withdrawn_after_the_claim(self):
		calls = {"n": 0}
		real = self.load

		def load(name):
			calls["n"] += 1
			p, f = real(name)
			if calls["n"] >= 2:  # the claim has happened; the founder sends it back now
				f["version"] = f["post_version"] = version_facts("Fix")
			return p, f

		mock.patch("jarz_social.services.studio.lifecycle_facts.load_post_facts", side_effect=load).start()
		pub.publish_post("SP-1")
		self.ig.assert_not_called()
		self.assertEqual(self.statuses(), ["Publishing", "Failed"])
		self.assertEqual(self.codes_logged(), ["not_approved"])


class TestClaimAndExactlyOnce(Base):
	def test_the_claim_is_committed_before_the_network_and_carries_the_approval(self):
		order = []
		self.frappe.db.commit.side_effect = lambda: order.append("commit")
		self.ig.side_effect = lambda *a: order.append("network")
		pub.publish_post("SP-1")
		self.assertEqual(order[:2], ["commit", "network"])
		claim = self.site.writes[0]
		self.assertEqual(claim["status"], "Publishing")
		self.assertTrue(claim["publish_lock"].startswith("h1"))
		self.assertEqual(self.site.writes[-1]["publish_lock"], "")  # released with the result

	def test_a_second_worker_that_finds_the_post_claimed_stops(self):
		inner = []

		def reentrant(*a):
			pub.publish_post("SP-1")  # a second worker arrives while the first is in the network call
			inner.append(1)

		self.ig.side_effect = reentrant
		pub.publish_post("SP-1")
		self.assertEqual(self.ig.call_count, 1)
		self.assertEqual(self.statuses(), ["Publishing", "Published"])

	def test_running_the_job_again_after_it_finished_posts_nothing(self):
		pub.publish_post("SP-1")
		pub.publish_post("SP-1")
		self.assertEqual(self.ig.call_count, 1)

	def test_a_double_enqueue_is_one_job(self):
		fr = mock.MagicMock()
		with mock.patch.object(pub, "frappe", fr):
			pub.enqueue_publish("SP-1", "abc123def4567890")
			pub.enqueue_publish("SP-1", "abc123def4567890")
		ids = {c.kwargs["job_id"] for c in fr.enqueue.call_args_list}
		self.assertEqual(ids, {"social-publish-SP-1-abc123def456"})
		self.assertTrue(all(c.kwargs["deduplicate"] for c in fr.enqueue.call_args_list))

	def test_a_re_approval_is_a_new_job(self):
		self.assertNotEqual(pub.job_id("SP-1", "aaaaaaaaaaaaaaaa"), pub.job_id("SP-1", "bbbbbbbbbbbbbbbb"))
		self.assertEqual(pub.job_id("SP-1", None), "social-publish-SP-1")

	def test_the_hash_is_read_when_the_caller_has_none(self):
		fr = mock.MagicMock()
		fr.db.get_value.return_value = "feedfacecafe1234"
		with mock.patch.object(pub, "frappe", fr):
			pub.enqueue_publish("SP-2")
		self.assertEqual(fr.enqueue.call_args.kwargs["job_id"], "social-publish-SP-2-feedfacecafe")


class TestCrashRecovery(Base):
	"""The worker died after the claim. The next tick finds the post Publishing and stale."""

	def setUp(self):
		super().setUp()
		self.site.row.update(status="Publishing", modified=NOW - timedelta(minutes=30))

	def test_a_crash_before_any_network_call_is_retried_once(self):
		pub.resume.load_rows.return_value = []
		pub.publish_post("SP-1")
		self.assertEqual(self.ig.call_count, 1)
		self.assertEqual(self.statuses(), ["Publishing", "Published"])

	def test_a_crash_after_the_publish_was_started_but_never_answered_never_posts_again(self):
		pub.resume.load_rows.return_value = [{"channel": "Instagram", "step": "publish_started", "ok": 1, "response": "about to publish", "ext_id": None}]
		pub.publish_post("SP-1")
		self.ig.assert_not_called()
		self.assertEqual(self.statuses(), ["Failed"])
		self.assertIn("may be live", self.site.writes[-1]["last_error"].lower())
		self.alert.assert_called_once()
		self.tell.failed.assert_called_once()

	def test_a_crash_after_instagram_answered_recovers_the_id_and_does_not_post_again(self):
		pub.resume.load_rows.return_value = [
			{"channel": "Instagram", "step": "publish_started", "ok": 1, "response": "", "ext_id": None},
			{"channel": "Instagram", "step": "publish", "ok": 1, "response": '{"id": "MEDIA9"}', "ext_id": None},
		]
		pub.publish_post("SP-1")
		self.assertEqual(self.doc.ig_media_id, "MEDIA9")
		self.assertIn({"ig_media_id": "MEDIA9"}, [w for w in self.site.writes if "ig_media_id" in w])
		self.assertEqual(self.statuses(), ["Publishing", "Published"])


class TestRealInstagramStepsAfterRecovery(unittest.TestCase):
	def test_the_resumed_post_makes_no_media_publish_call(self):
		doc = make_doc(ig_media_id="MEDIA9", ig_permalink="https://ig/p/9")
		with (
			mock.patch.object(meta_client, "graph_post") as gp,
			mock.patch.object(pub, "frappe", mock.MagicMock()),
			mock.patch.object(pub, "now_datetime", return_value=NOW),
			mock.patch.object(pub.resume, "mark_started") as ms,
		):
			pub._publish_instagram(doc, {"ig_user_id": "IG1"}, 2)
		gp.assert_not_called()
		ms.assert_not_called()

	def test_the_started_marker_is_written_before_media_publish(self):
		doc = make_doc(ig_container_id="C7")
		order = []
		with (
			mock.patch.object(meta_client, "graph_post", side_effect=lambda *a, **k: order.append("media_publish") or {"id": "M7"}),
			mock.patch.object(meta_client, "graph_get", side_effect=lambda p, *a, **k: {"status_code": "FINISHED"} if p == "C7" else {}),
			mock.patch.object(pub, "frappe", mock.MagicMock()),
			mock.patch.object(pub, "now_datetime", return_value=NOW),
			mock.patch.object(pub.resume, "mark_started", side_effect=lambda *a, **k: order.append("started")),
		):
			pub.frappe.db.get_single_value.return_value = 1
			pub._publish_instagram(doc, {"ig_user_id": "IG1"}, 1)
		self.assertEqual(order, ["started", "media_publish"])

	def test_a_post_that_cannot_be_protected_is_not_sent(self):
		doc = make_doc(ig_container_id="C7")
		with (
			mock.patch.object(meta_client, "graph_post") as gp,
			mock.patch.object(meta_client, "graph_get", return_value={"status_code": "FINISHED"}),
			mock.patch.object(pub, "frappe", mock.MagicMock()),
			mock.patch.object(pub.resume, "mark_started", side_effect=RuntimeError("log down")),
		):
			pub.frappe.db.get_single_value.return_value = 1
			with self.assertRaises(RuntimeError):
				pub._publish_instagram(doc, {"ig_user_id": "IG1"}, 1)
		gp.assert_not_called()


class TestResumeDecision(unittest.TestCase):
	def row(self, channel, step, ok=1, response="", ext_id=None):
		return {"channel": channel, "step": step, "ok": ok, "response": response, "ext_id": ext_id}

	def test_nothing_sent(self):
		self.assertEqual(resume.decide("", "", [])["action"], resume.FRESH)

	def test_a_container_is_resumed_not_recreated(self):
		self.assertEqual(resume.decide("", "C1", [])["action"], resume.RESUME)

	def test_a_stored_media_id_always_resumes(self):
		rows = [self.row("Instagram", "publish_started")]
		self.assertEqual(resume.decide("M1", "C1", rows)["action"], resume.RESUME)

	def test_started_then_refused_by_meta_is_safe_to_retry(self):
		rows = [self.row("Instagram", "publish_started"), self.row("Instagram", "publish", ok=0)]
		self.assertEqual(resume.decide("", "C1", rows)["action"], resume.RESUME)

	def test_a_later_started_marker_after_an_old_failure_is_not_safe(self):
		rows = [
			self.row("Instagram", "publish_started"), self.row("Instagram", "publish", ok=0),
			self.row("Instagram", "publish_started"),
		]  # fmt: skip
		self.assertEqual(resume.decide("", "C1", rows)["action"], resume.NEEDS_PERSON)

	def test_facebook_started_without_an_answer_needs_a_person(self):
		rows = [self.row("Facebook", "fb_publish_started")]
		self.assertEqual(resume.decide("M1", "", rows)["action"], resume.RESUME)  # IG id stored wins: Facebook has its own id check
		self.assertEqual(resume.decide("", "", rows)["action"], resume.NEEDS_PERSON)

	def test_the_id_comes_from_ext_id_or_the_response(self):
		a = resume.decide("", "C1", [self.row("Instagram", "publish", ext_id="X1")])
		b = resume.decide("", "C1", [self.row("Instagram", "publish", response='{"id": "X2"}')])
		self.assertEqual((a["action"], a["media_id"], b["media_id"]), (resume.RECOVER, "X1", "X2"))

	def test_an_ok_publish_without_an_id_needs_a_person(self):
		self.assertEqual(resume.decide("", "C1", [self.row("Instagram", "publish", response="garbage")])["action"], resume.NEEDS_PERSON)


class TestRetryPolicyFromRules(Base):
	def test_backoff_uses_the_rule_values(self):
		self.assertEqual(pub.next_backoff(1), 2)
		self.assertEqual(pub.next_backoff(3), 8)
		self.assertEqual(pub.next_backoff(1, base=5, cap=60), 5)
		self.assertEqual(pub.next_backoff(6, base=5, cap=60), 60)

	def test_a_transient_failure_waits_by_the_rule_and_a_cap_gives_up(self):
		from jarz_social.services.meta_client import MetaAPIError

		pub._settings_dict.return_value = {"ig_user_id": "IG1", "fb_page_id": "PG1", "max_attempts": 2, "retry_base_min": 10, "retry_cap_min": 60}
		self.ig.side_effect = MetaAPIError("rate", code=4)
		pub.publish_post("SP-1")
		last = self.site.writes[-1]
		self.assertEqual((last["status"], last["next_attempt_at"]), ("Scheduled", NOW + timedelta(minutes=10)))
		self.assertFalse(self.alert.called)
		self.doc.attempts = 1  # this run is attempt 2 of 2
		pub.publish_post("SP-1")
		self.assertEqual(self.statuses()[-1], "Failed")
		self.tell.failed.assert_called_once()


class TestPostedAndFailedNotify(Base):
	def test_posted_tells_through_the_lifecycle(self):
		pub.publish_post("SP-1")
		self.tell.posted.assert_called_once_with("SP-1")
		self.assertEqual(self.site.writes[-1]["posted_by"], "claude")
		self.assertEqual(self.site.writes[-1]["posted_how"], "system")


if __name__ == "__main__":
	unittest.main()
