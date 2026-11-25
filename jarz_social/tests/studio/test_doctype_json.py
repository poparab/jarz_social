"""Shared structural checker for every Studio DocType JSON under jarz_studio/doctype/.

Generic on purpose: other worktrees add DocTypes and rely on this file after merge.
"""

import json
import re
import unittest
from pathlib import Path

PKG = Path(__file__).resolve().parents[2]  # .../jarz_social (inner package)
STUDIO_DIR = PKG / "jarz_studio" / "doctype"
SOCIAL_DIR = PKG / "jarz_social" / "doctype"

FRAPPE_RESERVED = {
	"name", "owner", "creation", "modified", "modified_by", "docstatus", "idx",
	"parent", "parentfield", "parenttype",
}
CORE_DOCTYPES = {
	"User", "Role", "Comment", "Notification Log", "File", "DocType", "Custom Field", "Currency",
	"Item", "Customer", "Company", "Address", "Contact", "Dynamic Link", "Communication",
	"Has Role", "Role Profile", "Module Def", "Workflow", "Workflow State", "Note",
}
MARIADB_RESERVED = {
	"group", "order", "key", "keys", "index", "desc", "asc", "rank", "condition", "read", "write", "usage",
	"range", "row", "rows", "values", "table", "column", "option", "default", "check", "limit", "interval",
	"release", "schema", "groups", "function", "window", "over", "system", "lead", "lag", "sql", "to", "from",
	"by", "in", "is", "as", "on", "or", "and", "not", "like", "references",
}
TEXT_TYPES = {"Text", "Small Text", "Long Text", "Text Editor", "Markdown Editor", "HTML Editor", "Code", "JSON"}
LINKING = ("Link", "Table", "Table MultiSelect")
SNAKE = re.compile(r"^[a-z][a-z0-9_]*$")


def scrub(name: str) -> str:
	return name.lower().replace(" ", "_").replace("-", "_")


def _load_all():
	out = {}
	for folder in sorted(p for p in STUDIO_DIR.iterdir() if p.is_dir() and not p.name.startswith("__")):
		path = folder / f"{folder.name}.json"
		out[folder.name] = (path, json.loads(path.read_text(encoding="utf-8")) if path.exists() else None)
	return out


def _existing_social_doctypes():
	names = set()
	for folder in SOCIAL_DIR.iterdir():
		path = folder / f"{folder.name}.json"
		if path.exists():
			names.add(json.loads(path.read_text(encoding="utf-8"))["name"])
	return names


def _social_docs():
	out = {}
	for folder in SOCIAL_DIR.iterdir():
		path = folder / f"{folder.name}.json"
		if path.exists():
			d = json.loads(path.read_text(encoding="utf-8"))
			out[d["name"]] = d
	return out


def _class_names(py: Path):
	return set(re.findall(r"^class\s+(\w+)", py.read_text(encoding="utf-8"), re.M))


class TestDocTypeJson(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.docs = _load_all()
		cls.present = {d["name"] for _, d in cls.docs.values() if d}
		cls.by_name = {d["name"]: d for _, d in cls.docs.values() if d}
		cls.social_by_name = _social_docs()
		cls.known = cls.present | CORE_DOCTYPES | _existing_social_doctypes()

	def test_there_are_doctypes(self):
		self.assertTrue(self.docs)

	def test_no_two_doctypes_scrub_to_the_same_folder(self):
		scrubbed = [scrub(d["name"]) for d in self.by_name.values()]
		self.assertEqual(len(scrubbed), len(set(scrubbed)))
		self.assertEqual(len(self.by_name), len(self.docs), "DocType name count differs from folder count")

	def test_every_doctype_has_a_controller_class_with_the_matching_name(self):
		for folder, (path, d) in self.docs.items():
			with self.subTest(doctype=folder):
				py = path.parent / f"{folder}.py"
				self.assertTrue(py.exists())
				expected = d["name"].replace(" ", "").replace("-", "")
				self.assertIn(expected, _class_names(py), f"{py.name}: no class {expected}")

	def test_naming_rule_matches_autoname(self):
		"""Frappe 16 swaps the names: ``format:`` is 'Expression (old style)', a series is 'Expression'."""
		for folder, (path, d) in self.docs.items():
			if d.get("istable") or d.get("issingle"):
				continue
			auto = d.get("autoname") or ""
			with self.subTest(doctype=folder):
				if auto.startswith("format:"):
					want = "Expression (old style)"
				elif ".#" in auto:
					want = "Expression"
				elif auto.startswith("field:"):
					want = "By fieldname"
				else:
					want = "By script"
				self.assertEqual(d.get("naming_rule"), want)

	def test_piece_has_due_date_next_to_the_assignee(self):
		d = self.by_name["Studio Piece"]
		f = {x["fieldname"]: x for x in d["fields"]}
		self.assertEqual((f["due_date"]["fieldtype"], f["due_date"]["label"]), ("Date", "Due date"))
		self.assertFalse(f["due_date"].get("reqd"))
		order = d["field_order"]
		self.assertEqual(order.index("due_date"), order.index("assignee_team") + 1)

	def test_every_doctype(self):
		for folder, (path, d) in self.docs.items():
			with self.subTest(doctype=folder):
				self.assertIsNotNone(d, f"{path} is missing or does not parse")
				self._check(folder, path, d)

	def _check(self, folder, path, d):
		self.assertEqual(scrub(d["name"]), folder, "name must match the folder")
		self.assertTrue((path.parent / "__init__.py").exists(), "missing __init__.py")
		self.assertTrue((path.parent / f"{folder}.py").exists(), "missing controller .py")
		self.assertEqual(d.get("module"), "Jarz Studio")
		fields = d.get("fields", [])
		names = [f["fieldname"] for f in fields]
		self.assertEqual(len(names), len(set(names)), "duplicate fieldnames")
		for n in names:
			self.assertRegex(n, SNAKE, f"{n}: not snake_case")
			self.assertLessEqual(len(n), 64, f"{n}: longer than 64 characters")
			self.assertNotIn(n, FRAPPE_RESERVED, f"{n}: reserved by Frappe")
			self.assertNotIn(n, MARIADB_RESERVED, f"{n}: MariaDB reserved word")
		self.assertEqual(sorted(d.get("field_order", [])), sorted(names), "field_order must list exactly the fields")
		self.assertEqual(len(d["field_order"]), len(set(d["field_order"])))
		for f in fields:
			ft = f["fieldtype"]
			if ft in TEXT_TYPES:
				self.assertFalse(f.get("unique"), f"{f['fieldname']}: unique on a text column fails migrate")
				self.assertFalse(f.get("search_index"), f"{f['fieldname']}: index on a text column fails migrate")
			if ft == "Select" and f.get("default") not in (None, ""):
				self.assertIn(f["default"], f["options"].split(chr(10)), f"{f['fieldname']}: default not in options")
			if ft == "Dynamic Link":
				self.assertIn(f.get("options"), names, f"{f['fieldname']}: Dynamic Link without its doctype field")
			if ft == "Table MultiSelect":
				kids = [x for x in (self.by_name.get(f.get("options")) or {}).get("fields", []) if x["fieldtype"] == "Link"]
				self.assertEqual(len(kids), 1, f"{f['fieldname']}: a Table MultiSelect child needs exactly one Link field")
			if f.get("permlevel", 0) > 0 and not d.get("istable"):
				levels = {p.get("permlevel", 0) for p in d.get("permissions", [])}
				self.assertIn(f["permlevel"], levels, f"{f['fieldname']}: no role is granted permlevel {f['permlevel']}")
			if ft == "Select":
				self.assertTrue(f.get("options"), f"{f['fieldname']}: Select without options")
			if ft in LINKING:
				opt = f.get("options")
				self.assertTrue(opt, f"{f['fieldname']}: {ft} without options")
				self.assertIn(opt, self.known, f"{f['fieldname']}: {ft} points at unknown DocType {opt!r}")
				if ft in ("Table", "Table MultiSelect"):
					child = self.by_name.get(opt) or self.social_by_name.get(opt)
					self.assertIsNotNone(child, f"{f['fieldname']}: child {opt!r} not found")
					self.assertEqual(child.get("istable"), 1, f"{f['fieldname']}: child {opt!r} is not istable")
		perms = [(p["role"], p.get("permlevel", 0), p.get("if_owner", 0)) for p in d.get("permissions", [])]
		self.assertEqual(len(perms), len(set(perms)), "duplicate permission rows")
		if d.get("istable"):
			self.assertEqual(d["istable"], 1)
			self.assertFalse(d.get("permissions"), "a child table has no permissions")
		else:
			self.assertTrue(d.get("permissions"), "a normal DocType needs permissions")
			roles = {p["role"] for p in d["permissions"]}
			self.assertIn("System Manager", roles)


if __name__ == "__main__":
	unittest.main()
