"""The facts loader (services.studio.lifecycle_facts) over the in-memory site: one query per fact."""

import unittest

import frappe

from jarz_social.tests import _frappe_stub

_frappe_stub.install()

from jarz_social.services.studio import gate, lifecycle_facts
from jarz_social.tests.studio import _facts as F
from jarz_social.tests.studio._stub import FakeSite


class TestLoadFacts(unittest.TestCase):
	def setUp(self):
		self.site = FakeSite(self)
		self.site.login("ali@example.test", ["Studio Marketing Lead"])
		row = F.piece(stage="To edit", current_version="PC-00001-v1")
		self.site.add("Studio Piece", **row)
		self.site.add("Studio Piece Flavour", parent="PC-00001", parenttype="Studio Piece", flavour="mango", idx=1)
		self.site.add("Studio Script Line", parent="PC-00001", parenttype="Studio Piece", lang="ar", line="كلمة", idx=1)
		self.site.add("Studio Version", name="PC-00001-v1", piece="PC-00001", is_current=1, review_outcome="", kind="video", locked=0)
		self.site.add("Studio Version", name="PC-00001-v0", piece="PC-00001", is_current=0, review_outcome="Approved", kind="video")
		self.site.add("Studio Version Frame", parent="PC-00001-v1", asset="A1")
		self.site.add("Studio Creative Reading", name="PC-00001-v1::read", version="PC-00001-v1", text_ar="نص", text_en="text", claims_json='["nut free"]')
		self.site.add("Social Post", name="SP-1", studio_piece="PC-00001", status="Scheduled", workflow_state="Scheduled", slot_time="2026-12-01 20:00:00", studio_channel="Feed reel")
		self.site.add("Social Post", name="SP-2", studio_piece="PC-00001", status="Published", slot_time="2026-11-20 20:00:00", studio_channel="Feed reel")
		self.site.add("Post Results", social_post="SP-2", age_bucket="72h")
		self.site.add("Post Results", social_post="SP-1", age_bucket="24h")
		self.site.add("Studio Verdict", piece="PC-00001", phase="script", verdict="FIX", stale=0, judged_on="2026-11-01")
		self.site.add("Studio Verdict", piece="PC-00001", phase="final", verdict="RUN", stale=0, judged_on="2026-11-10", version="PC-00001-v1")
		self.site.add("Studio Gate Check", piece="PC-00001", kind="attest", check_key="facts", ok=0, detail="no", version="PC-00001-v1", caption_hash="a", at="2026-11-11 10:00:00")
		self.site.add("Studio Gate Check", piece="PC-00001", kind="attest", check_key="facts", ok=1, detail="yes", version="PC-00001-v1", caption_hash="a", at="2026-11-12 10:00:00")
		self.site.add("Studio Gate Check", piece="PC-00001", kind="run", check_key="all", ok=1, at="2026-11-12 11:00:00")
		self.site.add("Studio Claim", claim_id="organic", status="RETIRED", text_en="organic", keywords_json='["organic", "nut free"]')
		self.site.add("Studio Claim", claim_id="low-sugar", status="APPROVED", text_en="low sugar", keywords_json='["low sugar"]')
		self.site.add("Studio Shot Piece", parent="SH-1", parenttype="Studio Shot", piece="PC-00001")
		self.site.add("Studio Shot", name="SH-1", archived=0, done=1, what="A spoon", brief_why="")
		self.site.add("Studio Ref Link", shot="SH-1", real=1, grade="weak")
		self.site.add("Studio Flavour", name="mango", status="coming", available_from="2026-12-10", available_to=None)
		self.site.add("Studio Moment", kind="launch", flavour="mango", name="MOM-1")

	def test_facts(self):
		f = lifecycle_facts.load_facts("PC-00001")
		self.assertEqual(f["piece"]["flavours"], ["mango"])
		self.assertEqual(f["piece"]["script_lines"], [{"lang": "ar", "line": "كلمة"}])
		self.assertEqual(f["version"]["name"], "PC-00001-v1")
		self.assertEqual(f["version"]["n_frames"], 1)
		self.assertTrue(f["any_approved"])  # the older version is approved
		self.assertEqual(f["reading"]["claims"], ["nut free"])
		by = {p["name"]: p for p in f["posts"]}
		self.assertFalse(by["SP-1"]["has_72h"])
		self.assertTrue(by["SP-2"]["has_72h"])
		self.assertEqual(f["verdict"]["phase"], "final")  # the newest verdict
		self.assertEqual(f["attestations"]["facts"]["detail"], "yes")  # the newest of a key
		self.assertNotIn("all", f["attestations"])  # a run is not an attestation
		self.assertEqual([c["claim_id"] for c in f["claims"]], ["organic"])  # only HOLD and RETIRED
		self.assertEqual(f["shots"], [{"name": "SH-1", "archived": 0, "done": 1, "has_brief": True, "ref_ok": True}])
		self.assertEqual(f["flavours"][0]["launch_moments"], ["MOM-1"])
		self.assertEqual(f["flavours"][0]["available_from"], "2026-12-10")

	def test_a_shot_without_a_real_graded_reference(self):
		self.site.rows("Studio Ref Link")[0]["real"] = 0
		self.assertFalse(lifecycle_facts.load_facts("PC-00001")["shots"][0]["ref_ok"])

	def test_the_loaded_facts_drive_the_gate(self):
		f = lifecycle_facts.load_facts("PC-00001")
		got = {p["code"] for p in gate.gate_check(f["version"], f)}
		self.assertIn("gate_claims", got)  # the reader saw a held claim
		self.assertIn("gate_caption", got)  # the posts carry no caption

	def test_post_facts_carry_studio_mode_and_the_posts_version(self):
		self.site.rows("Social Post")[0]["studio_version"] = "PC-00001-v0"
		post, facts = lifecycle_facts.load_post_facts("SP-1")
		self.assertEqual(post["studio_piece"], "PC-00001")
		self.assertTrue(facts["studio_live"])
		self.assertEqual(facts["post_version"]["name"], "PC-00001-v0")
		self.assertEqual(facts["version"]["name"], "PC-00001-v1")

	def test_users_with_role_and_owner(self):
		self.site.add("Has Role", role="Studio Founder", parenttype="User", parent="abdo@example.test")
		self.site.add("Has Role", role="Studio Founder", parenttype="User", parent="gone@example.test")
		self.site.add("User", name="abdo@example.test", enabled=1)
		self.site.add("User", name="gone@example.test", enabled=0)
		self.assertEqual(lifecycle_facts.users_with_role("Studio Founder"), ["abdo@example.test"])
		self.assertEqual(lifecycle_facts.users_with_role("Nobody"), [])
		self.site.add("Studio Person", name="ali", user="ali@example.test")
		self.assertEqual(lifecycle_facts.owner_users({"assignee": "ali"}), ["ali@example.test"])
		self.assertEqual(lifecycle_facts.owner_users({"assignee": None, "assignee_team": "claude"}), [])
		self.site.add("Has Role", role="Studio Creator", parenttype="User", parent="sara@example.test")
		self.site.add("User", name="sara@example.test", enabled=1)
		self.assertEqual(lifecycle_facts.owner_users({"assignee": None, "assignee_team": "creators"}), ["sara@example.test"])


if __name__ == "__main__":
	unittest.main()
