"""@studio_endpoint: roles, Shadow mode, coercion, idempotent replay, the error envelope."""

from __future__ import annotations

import unittest
from datetime import date, datetime, time

import frappe

from jarz_social.api.studio._endpoint import UNSET, Json, provided, studio_endpoint
from jarz_social.services.studio import errors as E
from jarz_social.tests.studio._stub import FakeSite
from jarz_social.tests.studio.contract import assert_error_envelope, assert_matches_shape

calls = []


@studio_endpoint(roles=("Studio Founder",))
def read_only(x: int = 0):
	calls.append(("read", x))
	return {"x": x}


@studio_endpoint(roles=("Studio Founder",), write=True)
def write_it():
	return {"ok": True}


@studio_endpoint(roles=("Studio Founder",), write=True, idempotent=True)
def make(name: str = "", request_id: str = ""):
	calls.append(("make", name))
	return {"made": name, "n": len(calls)}


@studio_endpoint()
def typed(
	n: int | None = None,
	f: float | None = None,
	b: bool | None = None,
	d: date | None = None,
	dt: datetime | None = None,
	t: time | None = None,
	items: Json = None,
	ids: list[str] | None = None,
	opt: str | None = UNSET,
):
	return {"n": n, "f": f, "b": b, "d": d, "dt": dt, "t": t, "items": items, "ids": ids, "opt": provided(opt=opt)}


@studio_endpoint(aliases={"from": "from_date"})
def aliased(from_date: date | None = None):
	return {"from": from_date}


@studio_endpoint()
def boom(kind: str = ""):
	raise {
		"perm": frappe.PermissionError("No permission for Studio Rule"),
		"missing": frappe.DoesNotExistError("Studio Rule x not found"),
		"valid": frappe.ValidationError("A value<br>is wrong"),
		"stamp": frappe.TimestampMismatchError("changed"),
		"rate": frappe.RateLimitExceededError("slow down"),
		"auth": frappe.AuthenticationError("sign in"),
		"studio_valid": E.StudioValidationError("Give a reason.", field="reason"),
		"gate": E.StudioGateError([{"code": "needs_verdict", "message": "No verdict yet."}]),
		"stale": E.StudioStaleError({"id": "x"}),
		"done": E.StudioAlreadyDoneError({"id": "y"}),
		"shadow": E.StudioShadowModeError(),
		"notfound": E.StudioNotFoundError(),
		"notperm": E.StudioNotPermittedError("Founder only."),
		"other": RuntimeError("secret internals /srv/app.py line 3"),
	}[kind]


class TestDecorator(unittest.TestCase):
	def setUp(self):
		calls.clear()
		self.site = FakeSite(self).login("a@x.test", ["Studio Founder"])

	def test_ok_returns_plain_result(self):
		self.assertEqual(read_only(x="3"), {"x": 3})
		self.assertEqual(self.site.response.get("error"), None)

	def test_role_refused(self):
		self.site.login("c@x.test", ["Studio Creator"])
		self.assertIsNone(read_only())
		self.assertEqual(calls, [])
		self.assertEqual(self.site.response["http_status_code"], 403)
		assert_error_envelope(self.site.error, "NOT_PERMITTED")

	def test_moderator_has_no_access(self):
		self.site.login("m@x.test", ["Studio Moderator"])
		self.assertIsNone(read_only())
		assert_error_envelope(self.site.error, "NOT_PERMITTED")

	def test_system_manager_passes(self):
		self.site.login("s@x.test", ["System Manager"])
		self.assertEqual(read_only(), {"x": 0})

	def test_guest_is_unauthenticated(self):
		self.site.login("Guest", ["Guest"])
		self.assertIsNone(read_only())
		self.assertEqual(self.site.response["http_status_code"], 401)
		assert_error_envelope(self.site.error, "UNAUTHENTICATED")

	def test_shadow_refuses_writes_but_not_reads(self):
		self.site.login("a@x.test", ["Studio Founder"], mode="Shadow")
		self.assertEqual(read_only(), {"x": 0})
		self.assertIsNone(write_it())
		self.assertEqual(self.site.response["http_status_code"], 423)
		assert_error_envelope(self.site.error, "SHADOW_MODE")

	def test_live_write_runs(self):
		self.assertEqual(write_it(), {"ok": True})

	def test_coercion_from_json_strings(self):
		out = typed(
			n="7", f="2.5", b="true", d="2026-11-25", dt="2026-11-25T14:05:00+02:00", t="09:30",
			items='[{"a": 1}]', ids='["x", "y"]',
		)  # fmt: skip
		self.assertEqual(out["n"], 7)
		self.assertEqual(out["f"], 2.5)
		self.assertIs(out["b"], True)
		self.assertEqual(out["d"], date(2026, 11, 25))
		self.assertEqual(out["dt"], datetime(2026, 11, 25, 14, 5))
		self.assertEqual(out["t"], time(9, 30))
		self.assertEqual(out["items"], [{"a": 1}])
		self.assertEqual(out["ids"], ["x", "y"])
		self.assertEqual(out["opt"], {})  # not sent stays UNSET

	def test_real_json_values_pass_and_blank_is_none(self):
		out = typed(n="", d="", items=[1, 2], ids=["a"], opt=None)
		self.assertIsNone(out["n"])
		self.assertIsNone(out["d"])
		self.assertEqual(out["items"], [1, 2])
		self.assertEqual(out["opt"], {"opt": None})  # sent null is kept (null clears)

	def test_aware_datetime_becomes_cairo_wall_time(self):
		self.assertEqual(typed(dt="2026-11-25T12:05:00+00:00")["dt"], datetime(2026, 11, 25, 14, 5))

	def test_bad_values_are_validation_with_field(self):
		for kwargs, field in (({"n": "x"}, "n"), ({"n": "1.5"}, "n"), ({"b": "maybe"}, "b"), ({"d": "soon"}, "d"),
		                      ({"items": "[oops"}, "items"), ({"ids": '{"a": 1}'}, "ids"), ({"t": "9am"}, "t")):  # fmt: skip
			self.site.response.clear()
			self.assertIsNone(typed(**kwargs))
			self.assertEqual(self.site.response["http_status_code"], 422)
			self.assertEqual(self.site.error["error"]["field"], field, kwargs)
			assert_error_envelope(self.site.error, "VALIDATION")

	def test_alias_renames_wire_name(self):
		self.assertEqual(aliased(**{"from": "2026-11-01"}), {"from": date(2026, 11, 1)})

	def test_unknown_arguments_are_dropped(self):
		self.assertEqual(read_only(x=1, cmd="jarz_social.api.x", junk=2), {"x": 1})

	def test_idempotent_needs_request_id(self):
		self.assertIsNone(make(name="a"))
		self.assertEqual(self.site.error["error"]["field"], "request_id")
		self.site.response.clear()
		self.assertIsNone(make(name="a", request_id="x" * 65))
		self.assertEqual(self.site.error["error"]["field"], "request_id")

	def test_idempotent_replay_returns_same_result_without_rerun(self):
		first = make(name="a", request_id="req-1")
		again = make(name="a", request_id="req-1")
		self.assertEqual(first, again)
		self.assertEqual(len([c for c in calls if c[0] == "make"]), 1)
		self.assertEqual(self.site.cache.last_expiry, 24 * 60 * 60)

	def test_replay_is_per_user_and_per_id(self):
		make(name="a", request_id="req-1")
		make(name="a", request_id="req-2")
		self.site.login("b@x.test", ["Studio Founder"])
		make(name="a", request_id="req-1")
		self.assertEqual(len([c for c in calls if c[0] == "make"]), 3)

	def test_same_request_id_other_values_is_validation(self):
		make(name="a", request_id="req-1")
		self.assertIsNone(make(name="b", request_id="req-1"))
		self.assertEqual(self.site.response["http_status_code"], 422)
		self.assertEqual(self.site.error["error"]["field"], "request_id")

	def test_failed_call_is_not_stored(self):
		self.site.login("a@x.test", ["Studio Founder"], mode="Shadow")
		make(name="a", request_id="req-9")
		self.site.login("a@x.test", ["Studio Founder"], mode="Live")
		self.site.response.clear()
		self.assertEqual(make(name="a", request_id="req-9")["made"], "a")

	def test_idempotent_without_request_id_parameter_is_a_coding_error(self):
		with self.assertRaises(TypeError):

			@studio_endpoint(idempotent=True)
			def nope():
				pass

	def test_every_exception_maps_to_its_envelope_and_status(self):
		table = {
			"perm": (403, "NOT_PERMITTED"),
			"missing": (404, "NOT_FOUND"),
			"valid": (422, "VALIDATION"),
			"stamp": (409, "STALE"),
			"rate": (429, "RATE_LIMITED"),
			"auth": (401, "UNAUTHENTICATED"),
			"studio_valid": (422, "VALIDATION"),
			"gate": (422, "GATE_FAILED"),
			"stale": (409, "STALE"),
			"done": (409, "ALREADY_DONE"),
			"shadow": (423, "SHADOW_MODE"),
			"notfound": (404, "NOT_FOUND"),
			"notperm": (403, "NOT_PERMITTED"),
			"other": (500, "SERVER_ERROR"),
		}
		for kind, (status, code) in table.items():
			self.site.response.clear()
			self.assertIsNone(boom(kind=kind))
			self.assertEqual(self.site.response["http_status_code"], status, kind)
			assert_error_envelope(self.site.error, code)
			self.assertNotIn("message", self.site.response)

	def test_envelope_extras(self):
		boom(kind="studio_valid")
		self.assertEqual(self.site.error["error"]["field"], "reason")
		boom(kind="gate")
		self.assertEqual(self.site.error["error"]["problems"], [{"code": "needs_verdict", "message": "No verdict yet."}])
		boom(kind="stale")
		self.assertEqual(self.site.error["error"]["current"], {"id": "x"})
		boom(kind="done")
		self.assertEqual(self.site.error["error"]["current"], {"id": "y"})

	def test_html_is_stripped_from_frappe_messages(self):
		boom(kind="valid")
		self.assertEqual(self.site.error["error"]["message"], "A value is wrong")

	def test_unexpected_error_is_logged_and_never_leaks(self):
		boom(kind="other")
		self.assertNotIn("secret", str(self.site.error))
		self.assertNotIn("Traceback", str(self.site.error))
		frappe.log_error.assert_called_once()
		boom(kind="valid")  # expected errors are not logged
		frappe.log_error.assert_called_once()

	def test_failure_rolls_back(self):
		boom(kind="valid")
		frappe.db.rollback.assert_called()

	def test_error_example_fixture_statuses_agree(self):
		from jarz_social.tests.studio.contract import load_fixture

		for code, ex in load_fixture("errors").items():
			assert_matches_shape(ex, "ErrorExample")
		self.assertEqual(
			{c: e["http_status"] for c, e in load_fixture("errors").items() if c in ("SHADOW_MODE", "STALE", "NOT_FOUND")},
			{"SHADOW_MODE": 423, "STALE": 409, "NOT_FOUND": 404},
		)


if __name__ == "__main__":
	unittest.main()
