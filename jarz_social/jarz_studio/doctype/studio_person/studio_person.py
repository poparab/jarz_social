"""Controller for Studio Person (section 3.1). Rules live in services/studio/settings_checks.py."""

from __future__ import annotations

import frappe
from frappe.model.document import Document

from jarz_social.services.studio import flags
from jarz_social.services.studio.common import blank_to_none
from jarz_social.services.studio.words import lang as words_lang
from jarz_social.services.studio.settings_checks import (
	check_person_json,
	check_person_key,
	default_digest_time,
	ROLE_MAP,
	founder_remains,
	profile_changes,
	role_changes,
)


def _ensure_studio_profile(name: str, roles) -> None:
	"""Make the one Studio Role Profile ``name`` with exactly the role map's roles, when it is missing."""
	if frappe.db.exists("Role Profile", name):
		return
	doc = frappe.new_doc("Role Profile")
	doc.role_profile = name
	for role in roles:
		doc.append("roles", {"role": role})
	doc.insert(ignore_permissions=True)


def _throw(errors):
	if errors:
		frappe.throw("<br>".join(errors), frappe.ValidationError)


class StudioPerson(Document):
	def validate(self):
		self.legacy_id = blank_to_none(self.legacy_id)
		self.user = blank_to_none(self.user)
		before = self.get_doc_before_save()
		_throw(check_person_key(self.person_key, before.person_key if before else None))
		_throw(check_person_json(self.event_toggles_json))
		self.digest_time = default_digest_time(self.digest_enabled, self.digest_time)
		self._check_user_unique()
		self._check_founder_remains(before)

	def _check_user_unique(self):
		if not self.user:
			return
		other = frappe.db.get_value("Studio Person", {"user": self.user, "name": ["!=", self.name]}, "name")
		if other:
			frappe.throw(f"{self.user} already belongs to {other}: a login can belong to one person only.")

	def _is_enabled_founder(self) -> bool:
		return self.studio_role == "Founder" and bool(self.enabled)

	def _other_enabled_founders(self) -> int:
		return frappe.db.count(
			"Studio Person", {"studio_role": "Founder", "enabled": 1, "name": ["!=", self.name]}
		)

	def _check_founder_remains(self, before):
		if not founder_remains(self._other_enabled_founders(), self._is_enabled_founder()):
			frappe.throw("At least one enabled Founder must remain.", frappe.ValidationError)

	def on_update(self):
		before = self.get_doc_before_save()
		for user in {self.user, before.user if before else None}:
			if user:
				words_lang.forget(user)  # the language is read again from this row, however it was edited
		if before and before.user and before.user != self.user:
			self._sync_roles(before.user, None)  # the old login loses every Studio role
		if self.user:  # every save re-syncs, so flipping only "Also Marketing Lead" is picked up too
			self._sync_roles(self.user, self.studio_role, bool(self.get("also_marketing_lead")))

	def _sync_roles(self, user, studio_role, also_lead=False):
		"""Give ``user`` the Frappe roles of ``studio_role`` (plus Marketing Lead when ``also_lead``) and strip every
		other Studio role.

		Only ever adds Studio roles and Social Approver / Social Editor: never a role on any ERPNext
		or POS DocType.
		"""
		if flags.importing() or not frappe.db.exists("User", user):
			return
		u = frappe.get_doc("User", user)
		if u.get("role_profiles") or u.get("role_profile_name"):
			self._sync_profiles(u, studio_role, also_lead)
			return
		current = [r.role for r in u.get("roles")]
		add, remove = role_changes(studio_role, current, also_lead)
		if not add and not remove:
			return
		if add:
			u.add_roles(*add)
		if remove:
			u.remove_roles(*remove)

	def _sync_profiles(self, u, studio_role, also_lead=False):
		"""A login whose roles come from role profiles gets the Studio role through a ``Studio <role>`` profile beside
		its own (``settings_checks.profile_changes``); the profile is made from the role map when it is missing. When
		no profile is left, Frappe stops rebuilding the roles, so leftover Studio roles are stripped directly."""
		add, remove = profile_changes(studio_role, [r.role_profile for r in u.get("role_profiles") or []], also_lead)
		for name in add:
			_ensure_studio_profile(name, ROLE_MAP[name.removeprefix("Studio ")])
		if add or remove:
			u.set("role_profiles", [r for r in u.get("role_profiles") or [] if r.role_profile not in remove])
			for name in add:
				u.append("role_profiles", {"role_profile": name})
			u.save(ignore_permissions=True)
		if not u.get("role_profiles"):
			_, leftover = role_changes(studio_role, [r.role for r in u.get("roles")], also_lead)
			if leftover:
				u.remove_roles(*leftover)

	def on_trash(self):
		if not founder_remains(self._other_enabled_founders(), False):
			frappe.throw("At least one enabled Founder must remain.", frappe.ValidationError)
		if self.user:
			words_lang.forget(self.user)
			self._sync_roles(self.user, None)
