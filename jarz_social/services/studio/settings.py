"""Studio Settings helpers: mode gate and role checks used by every Studio API."""

from __future__ import annotations

import frappe

SETTINGS = "Studio Settings"

STUDIO_ROLES = (
	"Studio Founder",
	"Studio Marketing Lead",
	"Studio Creator",
	"Studio Story Lead",
	"Studio Moderator",
	"Studio Service",
	"Studio Uploader",
)


def get_settings():
	"""The Studio Settings single, cached per request by frappe."""
	return frappe.get_cached_doc(SETTINGS)


def is_live() -> bool:
	return (get_settings().get("mode") or "Shadow") == "Live"


def assert_live() -> None:
	"""Every Studio write API calls this first; Shadow mode refuses."""
	if not is_live():
		frappe.throw(
			"Jarz Studio is in Shadow mode: writes are refused. Set Studio Settings > Mode to Live.",
			frappe.ValidationError,
		)
