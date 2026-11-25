"""Every key a transform emits is a field of the DocType it writes (this is the test that would have caught the
missing ``legacy_id`` on Studio Actual). Runs on the synthetic export and, when present, on the real one."""

import json
import os
import unittest

from jarz_social.migrate import transform
from jarz_social.migrate.source import Export
from jarz_social.tests.studio.migrate._export import PREFIX, Synth

PKG = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))  # the jarz_social package folder
CHILD_DT = {  # child table fieldname -> child DocType, for the DocTypes the importer fills
	"Studio Piece": {"script_lines": "Studio Script Line", "flavours": "Studio Piece Flavour"},
	"Studio Version": {"media": "Studio Version Media", "frames": "Studio Version Frame"},
	"Studio Rule": {"dated_values": "Studio Rule Value"},
	"Studio Shot": {"pieces": "Studio Shot Piece"},
	"Social Post": {"assets": "Post Asset"},
}
CORE = {"name", "doctype", "creation", "modified", "owner", "modified_by", "docstatus", "idx", "parent", "parenttype", "parentfield"}


def doctype_json(dt: str) -> dict | None:
	slug = dt.lower().replace(" ", "_")
	for mod in ("jarz_studio", "jarz_social"):
		p = os.path.join(PKG, mod, "doctype", slug, f"{slug}.json")
		if os.path.exists(p):
			with open(p, encoding="utf-8") as fh:
				return json.load(fh)
	return None


def fields_of(dt: str) -> set[str]:
	d = doctype_json(dt)
	return {f["fieldname"] for f in d["fields"]} if d else set()


def unknown_keys(docs) -> dict[str, set[str]]:
	"""``{DocType: keys no field of it has}`` over a list of built documents, children included."""
	out: dict[str, set[str]] = {}
	for d in docs:
		dt = d["doctype"]
		if dt == "Comment" or doctype_json(dt) is None:
			continue
		have = fields_of(dt) | CORE
		for k, v in d.items():
			if k.startswith("_") or k in have:
				continue
			out.setdefault(dt, set()).add(k)
		for k, rows in (CHILD_DT.get(dt) or {}).items():
			cfields = fields_of(rows) | CORE
			for r in d.get(k) or ():
				for ck in r:
					if not ck.startswith("_") and ck not in cfields:
						out.setdefault(rows, set()).add(ck)
	return out


class TestTransformKeysAreFields(unittest.TestCase):
	def test_synthetic_export(self):
		ex = Synth(self)
		built = transform.build_all(Export(ex.dir), PREFIX)
		self.assertEqual(unknown_keys(built.docs()), {})

	def test_every_written_doctype_has_a_json_and_legacy_id(self):
		ex = Synth(self)
		built = transform.build_all(Export(ex.dir), PREFIX)
		for dt in {d["doctype"] for d in built.docs()}:
			if dt == "Comment":
				continue
			self.assertIsNotNone(doctype_json(dt), dt)
			self.assertIn("legacy_id", fields_of(dt), f"{dt} has no legacy_id field")

	def test_real_export_when_present(self):
		real = os.environ.get("JARZ_STUDIO_EXPORT")
		if not real or not os.path.isdir(real):
			self.skipTest("set JARZ_STUDIO_EXPORT to the export folder to run this on the real data")
		built = transform.build_all(Export(real), PREFIX)
		self.assertEqual(unknown_keys(built.docs()), {})
