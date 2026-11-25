"""The two Studio write-mode flags and the uninstall flag, defined once.

``in_import_studio`` is set by the one-off importer (it may write fields a person cannot); ``in_studio_service``
is set by the studio-bot services (they may write [L1] fields a form or REST call cannot). ``in_uninstall``
lets the app remove its own rows. Controllers read the flags only through these helpers.
"""

from __future__ import annotations

import frappe

IMPORT_FLAG = "in_import_studio"
SERVICE_FLAG = "in_studio_service"
UNINSTALL_FLAG = "in_uninstall"


def _flag(name: str) -> bool:
	return bool(getattr(frappe.flags, name, False))


def importing() -> bool:
	return _flag(IMPORT_FLAG)


def in_service() -> bool:
	return _flag(SERVICE_FLAG)


def privileged() -> bool:
	"""The importer or a service: either may write what a form cannot."""
	return importing() or in_service()


def uninstalling() -> bool:
	return _flag(UNINSTALL_FLAG)
