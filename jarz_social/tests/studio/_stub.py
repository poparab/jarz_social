"""Test helpers for Studio endpoint tests, on top of ``tests/_frappe_stub.py`` (no bench needed).

    from jarz_social.tests.studio._stub import FakeSite

    class TestThing(unittest.TestCase):
        def setUp(self):
            self.site = FakeSite(self)                       # patches frappe for this test, undone on cleanup
            self.site.login("ali@example.test", ["Studio Marketing Lead"], mode="Live")
            self.site.add("Studio Flavour", name="mango", flavour_id="mango", ...)

``FakeSite`` is a tiny in-memory database behind ``frappe.get_all``, ``frappe.db.*``, ``frappe.get_doc`` /
``new_doc`` (``save``, ``insert``, ``set``, ``append``, child lists), a dict-backed ``frappe.cache()``, user
defaults, the session user, roles and Studio mode. It is faithful enough for filters, ordering and paging; it
does NOT run DocType controllers (``site.validators[doctype] = fn(doc)`` stands in for one that refuses), real
permissions, real SQL, ``Deleted Document`` writes or Redis expiry (staging checks cover those).
"""

from __future__ import annotations

import html
import json
import re
from contextlib import ExitStack
from pathlib import Path
from datetime import date, datetime
from types import SimpleNamespace
from unittest import mock

import frappe

from jarz_social.tests import _frappe_stub

NAME_PREFIX = {"Studio Moment": "MOM", "Notification Log": "nl"}


_APP = Path(__file__).resolve().parents[2]
_JSON: dict = {}


def _doctype_meta(doctype):
	"""The DocType's fields from its real JSON in this app (None for a core DocType the app does not define)."""
	if not _JSON:
		for f in _APP.glob("**/doctype/*/*.json"):
			try:
				j = json.loads(f.read_text(encoding="utf8"))
			except ValueError:
				continue
			if isinstance(j, dict) and j.get("name") and j.get("fields") is not None:
				_JSON[j["name"]] = j
	return _JSON.get(doctype)


def frappe_sanitize(value):
	"""What ``Document._sanitize_content`` does to one string (frappe/model/base_document.py + utils/html_utils.py): a value
	with ``<`` or ``>`` that is not JSON and in which an HTML parser finds a tag loses every tag; the rest is escaped.
	An approximation of nh3 (unknown tags are dropped whole, ``& < >`` become entities), faithful for the cases tested."""
	if not isinstance(value, str) or not value or ("<" not in value and ">" not in value):
		return value
	try:
		json.loads(value)
		return value
	except ValueError:
		pass
	try:
		from bs4 import BeautifulSoup

		has_tag = bool(BeautifulSoup(value, "html.parser").find())
	except ImportError:  # pragma: no cover
		has_tag = re.search(r"<[A-Za-z/][^>]*>", value) is not None
	if not has_tag:
		return value
	return html.escape(re.sub(r"<[A-Za-z/][^>]*>", "", value), quote=False)


def _exempt(df) -> bool:
	return bool(
		df.get("ignore_xss_filter")
		or df.get("fieldtype") in ("Attach", "Attach Image", "Barcode", "Code")
		or (df.get("fieldtype") in ("Data", "Small Text", "Text") and df.get("options") == "Email")
	)


def _norm(v):
	if isinstance(v, datetime):
		return v.isoformat(sep=" ")
	if isinstance(v, date):
		return v.isoformat()
	return v


def _sortkey(v):
	v = _norm(v)
	return (v is not None, str(v) if isinstance(v, str) else (v if v is not None else 0))


def _like(a, b):
	return re.fullmatch(".*".join(re.escape(x) for x in str(b).split("%")), str(a), re.I | re.S) is not None


_OPS = {
	"=": lambda a, b: _norm(a) == _norm(b),
	"!=": lambda a, b: _norm(a) != _norm(b),
	"<": lambda a, b: a is not None and _norm(a) < _norm(b),
	">": lambda a, b: a is not None and _norm(a) > _norm(b),
	"<=": lambda a, b: a is not None and _norm(a) <= _norm(b),
	">=": lambda a, b: a is not None and _norm(a) >= _norm(b),
	"in": lambda a, b: a in list(b),
	"not in": lambda a, b: a not in list(b),
	"like": lambda a, b: a is not None and _like(a, b),
	"not like": lambda a, b: a is None or not _like(a, b),
}


def _triples(filters):
	if not filters:
		return []
	if isinstance(filters, dict):
		out = []
		for k, v in filters.items():
			if isinstance(v, (list, tuple)) and len(v) == 2 and isinstance(v[0], str):
				out.append((k, v[0], v[1]))
			else:
				out.append((k, "=", v))
		return out
	out = []
	for f in filters:
		f = list(f)
		if len(f) == 4:
			f = f[1:]
		out.append(tuple(f))
	return out


def _match(row, field, op, value) -> bool:
	have = row.get(field)
	op = op.lower()
	if op == "is":
		return (have in (None, "")) if str(value).lower() == "not set" else (have not in (None, ""))
	if op == "between":
		return have is not None and _norm(value[0]) <= _norm(have) <= _norm(value[1])
	return _OPS[op](have, value)


class FakeDoc:
	"""A document over one row of ``FakeSite``: attribute access, ``set``/``get``, child rows, ``save``, ``insert``."""

	def __init__(self, site, doctype, row, new=False):
		object.__setattr__(self, "_site", site)
		object.__setattr__(self, "_row", row)
		object.__setattr__(self, "_new", new)
		object.__setattr__(self, "_before", None if new else dict(row))
		self._row["doctype"] = doctype
		self.flags = SimpleNamespace()

	def __getattr__(self, k):
		return self._row.get(k)

	def __setattr__(self, k, v):
		if k == "flags":
			object.__setattr__(self, k, v)
		else:
			self._row[k] = v

	def get(self, k, default=None):
		v = self._row.get(k, default)
		return [FakeChild(c) for c in v] if isinstance(v, list) else v

	def set(self, k, v):
		self._row[k] = [dict(x) for x in v] if isinstance(v, list) else v

	def append(self, k, value):
		self._row.setdefault(k, []).append(dict(value))

	def is_new(self):
		return self._new

	def get_doc_before_save(self):
		return None if self._before is None else FakeDoc(self._site, self._row["doctype"], dict(self._before))

	def _validate(self):
		if self._site.frappe_saves:
			self._frappe_defaults()
		hook = self._site.validators.get(self._row["doctype"])
		if hook:
			hook(self)
		if self._site.frappe_saves:
			self._frappe_sanitize()

	def _meta_rows(self):
		"""``(DocType, row)`` of this document and of each child row, with the real JSON of each DocType."""
		meta = _doctype_meta(self._row["doctype"]) or {"fields": []}
		yield meta, self._row
		for df in meta["fields"]:
			if df.get("fieldtype") == "Table":
				child = _doctype_meta(df.get("options")) or {"fields": []}
				for r in self._row.get(df["fieldname"]) or []:
					yield child, r

	def _frappe_defaults(self):
		"""``Document._set_defaults`` on a new document: a field that is None takes the DocField default, or the first option
		of a Select (create_new.get_static_default_value). Blank-first Selects get an empty string."""
		for meta, row in self._meta_rows():
			if row is not self._row and row.get("name"):
				continue  # only new child rows
			if row is self._row and not self._new:
				continue
			for df in meta["fields"]:
				k = df.get("fieldname")
				if row.get(k) is not None or df.get("fieldtype") in ("Table", "Section Break", "Column Break"):
					continue
				if df.get("default"):
					row[k] = df["default"]
				elif df.get("fieldtype") == "Select" and df.get("options"):
					row[k] = df["options"].split("\n", 1)[0]

	def _frappe_sanitize(self):
		for meta, row in self._meta_rows():
			by_name = {df.get("fieldname"): df for df in meta["fields"]}
			for k, v in list(row.items()):
				df = by_name.get(k)
				if df is not None and isinstance(v, str) and not _exempt(df):
					row[k] = frappe_sanitize(v)

	def save(self, **kw):
		self._validate()
		self._row["modified"] = self._site.tick()
		self._site.flush_children(self._row)
		stored = self._site.row(self._row["doctype"], self._row.get("name"))
		if stored is not None and stored is not self._row:
			stored.update(self._row)
		self._controller_hooks(False)
		return self

	def _controller_hooks(self, inserted: bool):
		"""What the real controllers add after a save: they tell the lifecycle (``lifecycle.fire``). Mirrored here
		because the stub runs no controllers; ``test_lifecycle_hooks`` proves each real controller makes this call."""
		from jarz_social.services.studio import lifecycle

		kind = self._row["doctype"]
		if kind == "Studio Verdict" and inserted:
			lifecycle.fire(lifecycle.on_verdict_added, self)
		elif kind == "Studio Gate Check" and inserted:
			lifecycle.fire(lifecycle.on_gate_check_added, self)
		elif kind == "Studio Version" and inserted:
			lifecycle.fire(lifecycle.on_version_added, self)
		elif kind == "Post Results" and inserted and self._row.get("age_bucket") == "72h":
			lifecycle.fire(lifecycle.on_read_filed, self._row.get("social_post"))
		elif kind == "Social Post":
			lifecycle.fire(lifecycle.on_post_changed, self)

	def insert(self, **kw):
		self._validate()
		if not self._row.get("name"):
			self._row["name"] = self._site.next_name(self._row["doctype"])
		self._row["creation"] = self._row["modified"] = self._site.tick()
		self._site.tables.setdefault(self._row["doctype"], []).append(self._row)
		self._site.flush_children(self._row)
		object.__setattr__(self, "_new", False)
		self._controller_hooks(True)
		return self

	def as_dict(self):
		return dict(self._row)


class FakeChild(dict):
	def __getattr__(self, k):
		return self.get(k)


class FakeCache:
	def __init__(self):
		self.store = {}

	def get_value(self, key, **kw):
		return self.store.get(key)

	def set_value(self, key, val, user=None, expires_in_sec=None, **kw):
		self.store[key] = val
		self.last_expiry = expires_in_sec

	def delete_value(self, key, **kw):
		self.store.pop(key, None)


class FakeSite:
	def __init__(self, test=None):
		self.tables: dict[str, list[dict]] = {}
		self.validators: dict = {}
		# Opt in (``site.emulate_frappe_saves()``): inserts fill DocField defaults and every save sanitises string fields,
		# using the real DocType JSON; off by default so no other test changes.
		self.frappe_saves = False
		self.cache = FakeCache()
		self.defaults: dict = {}
		self.clock = datetime(2026, 11, 25, 14, 0, 0)
		self._counters: dict = {}
		# parent DocType -> {child table fieldname: child DocType}: documents load and save these as child rows
		self.children = {
			"Studio Rule": {"dated_values": "Studio Rule Value"},
			"Studio Moment": {"approved_lines": "Studio Approved Line"},
		}
		self.user = "test@example.com"
		self._seed_rules()
		self.roles: list = []
		self.mode = "Live"
		self._stack = ExitStack()
		self.start()
		if test is not None:
			test.addCleanup(self.stop)

	def _seed_rules(self):
		"""The Studio rule table as a migrate leaves it (every rule lives there; code has no fallback). A test that
		wants another value sets it with ``site.add("Studio Rule", ...)`` / ``set_value`` on the same name."""
		import json
		from pathlib import Path

		seed = Path(__file__).resolve().parents[2] / "jarz_studio" / "seed" / "rules.json"
		for r in json.loads(seed.read_text(encoding="utf8")):
			self.tables.setdefault("Studio Rule", []).append(
				{"doctype": "Studio Rule", "name": r["rule_key"], "rule_key": r["rule_key"], "unit": r["unit"],
				 "default_value": r["default_value"], "meaning": r["meaning"]}
			)

	# ---- data -----------------------------------------------------------------------------
	def tick(self):
		from datetime import timedelta

		self.clock += timedelta(seconds=1)
		return self.clock

	def next_name(self, doctype):
		n = self._counters[doctype] = self._counters.get(doctype, 0) + 1
		return f"{NAME_PREFIX.get(doctype, doctype.split()[-1][:3].upper())}-{n:05d}"

	def add(self, doctype, **row):
		row.setdefault("name", row.get("name") or self.next_name(doctype))
		row.setdefault("modified", self.tick())
		row.setdefault("creation", row["modified"])
		if doctype == "Studio Rule":  # a test's own rule replaces the seeded one of the same key
			self.tables["Studio Rule"] = [r for r in self.rows(doctype) if r.get("name") != row["name"]]
		self.tables.setdefault(doctype, []).append(row)
		return row

	def emulate_frappe_saves(self):
		self.frappe_saves = True
		self._stack.enter_context(mock.patch.object(frappe, "get_meta", self.get_meta, create=True))
		# the real Studio Decision controller: under the import flag it fills an empty ``waiting_since`` with the current time
		from jarz_social.jarz_studio.doctype.studio_decision.studio_decision import StudioDecision

		self.validators.setdefault("Studio Decision", lambda doc: StudioDecision.validate(doc))
		return self

	def get_meta(self, doctype):
		j = _doctype_meta(doctype) or {"fields": []}
		return SimpleNamespace(fields=[frappe._dict(f) for f in j["fields"]])

	def rows(self, doctype):
		return self.tables.get(doctype, [])

	def row(self, doctype, name):
		return next((r for r in self.rows(doctype) if r.get("name") == name), None)

	def login(self, user, roles=(), mode="Live"):
		self.user, self.roles, self.mode = user, list(roles), mode
		frappe.session.user = user  # patched copy, see start()
		return self

	# ---- frappe surface -------------------------------------------------------------------
	def get_all(self, doctype, filters=None, or_filters=None, fields=None, order_by=None,
	            limit_page_length=None, pluck=None, **kw):  # fmt: skip
		rows = [r for r in self.rows(doctype) if all(_match(r, *t) for t in _triples(filters))]
		ors = _triples(or_filters)
		if ors:
			rows = [r for r in rows if any(_match(r, *t) for t in ors)]
		for token in reversed([t for t in str(order_by or "").split(",") if t.strip()]):
			parts = token.replace("`", "").split()
			rows.sort(key=lambda r, f=parts[0]: _sortkey(r.get(f)), reverse=len(parts) > 1 and parts[1].lower() == "desc")
		if limit_page_length:
			rows = rows[: int(limit_page_length)]
		if pluck:
			return [r.get(pluck) for r in rows]
		want = list(fields or ["name"])
		if want == ["*"]:
			return [frappe._dict(dict(r)) for r in rows]
		return [frappe._dict({f: r.get(f) for f in want}) for r in rows]

	def _find(self, doctype, filters):
		if isinstance(filters, str):
			filters = {"name": filters}
		return next(iter(self.get_all(doctype, filters, fields=["*"], limit_page_length=1)), None)

	def exists(self, doctype, filters=None, *a):
		return (self._find(doctype, filters) or {}).get("name")

	def get_value(self, doctype, filters, fieldname="name", as_dict=False, **kw):
		row = self._find(doctype, filters)
		if row is None:
			return None
		if isinstance(fieldname, (list, tuple)):
			out = frappe._dict({f: row.get(f) for f in fieldname})
			return out if as_dict else tuple(out.values())
		return row.get(fieldname)

	def count(self, doctype, filters=None, **kw):
		return len(self.get_all(doctype, filters, fields=["name"]))

	def set_value(self, doctype, name, field, val=None, update_modified=True, **kw):
		row = self.row(doctype, name)
		values = field if isinstance(field, dict) else {field: val}
		row.update(values)
		if update_modified:
			row["modified"] = self.tick()

	def flush_children(self, row):
		"""Write a document's child lists (``row[fieldname]``) into the child DocType tables, as Frappe does on save."""
		for fieldname, child in self.children.get(row["doctype"], {}).items():
			if fieldname not in row:
				continue
			kept = [c for c in self.tables.get(child, []) if c.get("parent") != row["name"]]
			for i, c in enumerate(row[fieldname], 1):
				kept.append({**c, "parent": row["name"], "parenttype": row["doctype"], "idx": i, "name": f"{row['name']}-{child}-{i}"})
			self.tables[child] = kept

	def _load_children(self, doctype, row):
		for fieldname, child in self.children.get(doctype, {}).items():
			rows = [c for c in self.tables.get(child, []) if c.get("parent") == row["name"]]
			row[fieldname] = [dict(c) for c in sorted(rows, key=lambda c: c.get("idx", 0))]

	def get_doc(self, doctype, name=None, **kw):
		if isinstance(doctype, dict):
			data = dict(doctype)
			return FakeDoc(self, data.pop("doctype"), data, new=True)
		row = self.row(doctype, name)
		if row is None:
			raise frappe.DoesNotExistError(f"{doctype} {name} not found")
		row = dict(row)  # a document is a copy; save() writes it back
		self._load_children(doctype, row)
		return FakeDoc(self, doctype, row)

	def new_doc(self, doctype, **kw):
		return FakeDoc(self, doctype, {}, new=True)

	# ---- transactions (opt in with ``site.honour_rollback()``) -------------------------------
	def honour_rollback(self):
		"""From now on ``frappe.db.rollback()`` restores the tables as of the last ``frappe.db.commit()`` (or of this call),
		as a real transaction would; off by default so older tests keep their MagicMock rollback."""
		import copy

		self._copy = copy.deepcopy
		self._committed = self._copy(self.tables)
		return self

	def _commit(self, *a, **k):
		if getattr(self, "_committed", None) is not None:
			self._committed = self._copy(self.tables)

	def _rollback(self, *a, **k):
		if getattr(self, "_committed", None) is not None:
			self.tables = self._copy(self._committed)

	# ---- install --------------------------------------------------------------------------
	def start(self):
		s = self._stack
		patch = lambda target, name, value: s.enter_context(mock.patch.object(target, name, value))  # noqa: E731
		patch(frappe, "get_all", self.get_all)
		patch(frappe, "get_list", self.get_all)
		patch(frappe, "get_doc", self.get_doc)
		patch(frappe, "new_doc", self.new_doc)
		patch(frappe, "cache", lambda: self.cache)
		patch(frappe, "session", SimpleNamespace(user=self.user))
		patch(frappe, "get_roles", lambda user=None: list(self.roles))
		patch(frappe, "get_cached_doc", lambda *a, **k: frappe._dict(mode=self.mode))
		patch(frappe, "local", SimpleNamespace(response=frappe._dict()))
		patch(frappe, "log_error", mock.MagicMock())
		patch(frappe.utils, "nowdate", lambda: self.clock.date().isoformat())
		patch(frappe.db, "exists", self.exists)
		patch(frappe.db, "get_value", self.get_value)
		patch(frappe.db, "count", self.count)
		patch(frappe.db, "set_value", self.set_value)
		patch(frappe.db, "rollback", mock.MagicMock(side_effect=self._rollback))
		patch(frappe.db, "commit", mock.MagicMock(side_effect=self._commit))
		patch(
			frappe,
			"defaults",
			SimpleNamespace(
				get_user_default=lambda key, user=None: self.defaults.get((user, key)),
				set_user_default=lambda key, value, user=None: self.defaults.__setitem__((user, key), value),
			),
		)

	def stop(self):
		self._stack.close()

	@property
	def response(self):
		return frappe.local.response

	@property
	def error(self):
		"""The error envelope body the client would read, or None after a success."""
		e = frappe.local.response.get("error")
		return {"error": e} if e else None
