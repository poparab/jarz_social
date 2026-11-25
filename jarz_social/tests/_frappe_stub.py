"""The one fake ``frappe`` for the site-less tests.

Every test file calls ``_frappe_stub.install()`` before importing the code under test. Inside the
bench the real frappe imports and nothing is installed. Without it, a single fake is registered
once (idempotent), so test files can no longer clobber each other's modules. Tests change
behaviour per test with ``mock.patch`` / ``patch.object`` on this module's attributes, never by
swapping the module in ``sys.modules``.
"""

from __future__ import annotations

import sys
import types
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

_MARK = "_jarz_social_fake"


def _flt(v, precision=None):
	try:
		r = float(v or 0)
	except (TypeError, ValueError):
		return 0.0
	return round(r, precision) if precision is not None else r


def _cint(v, default=0):
	try:
		return int(float(v or 0))
	except (TypeError, ValueError):
		return default


def _get_datetime(v=None):
	if v is None:
		return datetime.now()
	if isinstance(v, datetime):
		return v
	if isinstance(v, date):
		return datetime(v.year, v.month, v.day)
	return datetime.fromisoformat(str(v).replace("Z", "+00:00"))


def _getdate(v=None):
	if v is None:
		return date.today()
	if isinstance(v, datetime):
		return v.date()
	if isinstance(v, date):
		return v
	return date.fromisoformat(str(v)[:10])


def _add_days(d, n):
	if isinstance(d, str):
		d = _getdate(d)
	return d + timedelta(days=_cint(n))


def _add_to_date(d, years=0, months=0, weeks=0, days=0, hours=0, minutes=0, seconds=0, **kw):
	if isinstance(d, str):
		d = _get_datetime(d)
	return d + timedelta(weeks=weeks, days=days, hours=hours, minutes=minutes, seconds=seconds)


class _Dict(dict):
	def __getattr__(self, k):
		try:
			return self[k]
		except KeyError:
			return None

	def __setattr__(self, k, v):
		self[k] = v


def _whitelist(*a, **k):
	if a and callable(a[0]):
		return a[0]
	return lambda f: f


def _build() -> None:
	fake = types.ModuleType("frappe")
	setattr(fake, _MARK, True)

	class ValidationError(Exception):
		pass

	class PermissionError(Exception):
		pass

	class AuthenticationError(Exception):
		pass

	class DoesNotExistError(ValidationError):
		pass

	class RateLimitExceededError(ValidationError):
		pass

	class TimestampMismatchError(ValidationError):
		pass

	def throw(msg, exc=ValidationError, **kw):
		raise exc(str(msg))

	fake.ValidationError = ValidationError
	fake.PermissionError = PermissionError
	fake.AuthenticationError = AuthenticationError
	fake.DoesNotExistError = DoesNotExistError
	fake.RateLimitExceededError = RateLimitExceededError
	fake.TimestampMismatchError = TimestampMismatchError
	fake.local = SimpleNamespace(response=_Dict())
	fake.defaults = SimpleNamespace(
		get_user_default=MagicMock(return_value=None), set_user_default=MagicMock()
	)
	fake.throw = throw
	fake.whitelist = _whitelist
	fake._ = lambda m, *a, **k: m
	fake._dict = _Dict
	fake.cache = lambda: MagicMock()
	fake.session = SimpleNamespace(user="test@example.com")
	fake.db = MagicMock()
	fake.get_roles = MagicMock(return_value=[])
	fake.get_all = MagicMock(return_value=[])
	fake.get_list = MagicMock(return_value=[])
	fake.get_cached_doc = MagicMock()
	fake.get_traceback = MagicMock(return_value="")
	for name in (
		"get_doc",
		"get_single",
		"enqueue",
		"only_for",
		"sendmail",
		"log_error",
		"has_permission",
		"msgprint",
		"logger",
		"new_doc",
		"publish_realtime",
		"get_value",
	):
		setattr(fake, name, MagicMock())

	utils = types.ModuleType("frappe.utils")
	utils.now_datetime = lambda: datetime.now()
	utils.nowdate = lambda: date.today().isoformat()
	utils.get_datetime = _get_datetime
	utils.getdate = _getdate
	utils.add_days = _add_days
	utils.add_to_date = _add_to_date
	utils.cint = _cint
	utils.flt = _flt
	utils.cstr = lambda v: "" if v is None else str(v)
	utils.get_url = lambda p="": "https://site.test" + p
	utils.escape_html = lambda s: (
		str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
	)
	utils.convert_utc_to_system_timezone = lambda d: d
	fake.utils = utils

	model = types.ModuleType("frappe.model")
	document = types.ModuleType("frappe.model.document")

	class Document:
		def __init__(self, *a, **kw):
			for k, v in kw.items():
				setattr(self, k, v)

	document.Document = Document
	model.document = document
	fake.model = model

	sys.modules.update(
		{
			"frappe": fake,
			"frappe.utils": utils,
			"frappe.model": model,
			"frappe.model.document": document,
		}
	)


def install() -> None:
	"""Register the fake frappe unless real frappe is importable or the fake is already in."""
	existing = sys.modules.get("frappe")
	if existing is not None and getattr(existing, _MARK, False):
		return
	if existing is None:
		try:
			import frappe
			import frappe.model.document
			import frappe.utils

			return
		except Exception:
			pass
	elif not getattr(existing, _MARK, False):
		return  # real (or foreign) frappe already loaded
	_build()
	try:
		import requests
	except Exception:  # pragma: no cover
		sys.modules["requests"] = MagicMock()


install()
