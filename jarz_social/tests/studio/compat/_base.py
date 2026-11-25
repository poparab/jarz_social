"""Shared setup: the service-test world, the old token configured, and the site config the route reads."""

from __future__ import annotations

import hashlib
from unittest import mock

import frappe

from jarz_social.services.studio.compat import run
from jarz_social.tests.studio._service_common import BOT_USER, SERVICE, ServiceBase

TOKEN = "old-shared-token-for-tests"
SHA = hashlib.sha256(TOKEN.encode()).hexdigest()


class CompatBase(ServiceBase):
	def setUp(self):
		super().setUp()
		self.conf = {"studio_compat_token_sha256": SHA}
		self.who = {BOT_USER: [SERVICE, "Desk User"]}
		self.users_seen: list[str] = []

		def set_user(user):
			self.users_seen.append(user)
			self.site.user = user
			self.site.roles = list(self.who.get(user, []))
			frappe.session.user = user

		for target, name, value in (
			(frappe, "conf", self.conf),
			(frappe, "set_user", set_user),
			(
				frappe,
				"get_cached_doc",
				lambda *a, **k: frappe._dict(mode=self.site.mode, service_user=self.service_user),
			),
		):
			p = mock.patch.object(target, name, value, create=True)
			p.start()
			self.addCleanup(p.stop)
		self.service_user = BOT_USER
		self.site.login(
			"Guest", []
		)  # the web server calls the route as a guest; the token is the only credential

	def old(self, method, path, body=None, token=TOKEN, query=None, ip="10.0.0.1"):
		"""Run one old-API call; ``(status, body)``."""
		return run.handle(method, path, query or {}, body, token, ip)

	def get(self, path, **query):
		return self.old("GET", path, query=query)

	def post(self, path, body):
		return self.old("POST", path, body)
