"""Whitelisted comment actions. Logic lives in services/comments.py."""

from __future__ import annotations

import frappe

from jarz_social.services import comments

ROLES = ("Social Moderator", "Social Approver", "System Manager")


@frappe.whitelist()
def reply(name, text):
	frappe.only_for(ROLES)
	return comments.reply(name, text)


@frappe.whitelist()
def hide(name, hide=1):
	frappe.only_for(ROLES)
	return comments.hide(name, hide=bool(int(hide)) if not isinstance(hide, bool) else hide)


@frappe.whitelist()
def assign(name, user):
	frappe.only_for(ROLES)
	return comments.assign(name, user)
