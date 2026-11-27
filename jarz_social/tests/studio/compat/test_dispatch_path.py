"""The compat door reads ``path`` from the query string when Frappe does not pass it as an argument (a POST)."""

from __future__ import annotations

import types
import unittest
from unittest import mock

from jarz_social.api import compat


class TestDispatchPath(unittest.TestCase):
	def _call(self, method, args, path=None, body=""):
		request = types.SimpleNamespace(
			method=method, args=args, remote_addr="1.2.3.4", get_data=lambda as_text=True: body
		)
		local = types.SimpleNamespace(request=request, response={}, request_ip="1.2.3.4")
		with (
			mock.patch.object(compat.frappe, "local", local, create=True),
			mock.patch.object(compat.frappe, "get_request_header", lambda *_: "tok", create=True),
			mock.patch.object(compat.run, "handle", return_value=(200, {"ok": 1})) as handle,
		):
			compat.dispatch(path=path)
		return handle.call_args.args

	def test_post_takes_the_path_from_the_query(self):
		args = self._call("POST", {"path": "st/task/set"}, body='{"text": "x"}')
		self.assertEqual(args[0], "POST")
		self.assertEqual(args[1], "st/task/set")

	def test_an_argument_still_wins(self):
		self.assertEqual(self._call("GET", {"path": "st/other"}, path="st/pieces")[1], "st/pieces")
