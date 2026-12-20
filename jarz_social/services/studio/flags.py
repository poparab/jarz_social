"""The two Studio write-mode flags and the uninstall flag, defined once.

``in_import_studio`` is set by the one-off importer (it may write fields a person cannot); ``in_studio_service``
is set by the studio-bot services (they may write [L1] fields a form or REST call cannot). ``in_uninstall``
lets the app remove its own rows. Controllers read the flags only through these helpers.
"""

from __future__ import annotations

from contextlib import contextmanager

import frappe

IMPORT_FLAG = "in_import_studio"
SERVICE_FLAG = "in_studio_service"
UNINSTALL_FLAG = "in_uninstall"
VERSION_ADD_FLAG = "in_studio_version_add"  # set by versions.add while it files a version's media (API_CONTRACT 1.13)
STORY_JOB_FLAG = "in_studio_story_job"  # set by the stories_load data job while it files a story at Idea or Script


def _flag(name: str) -> bool:
	return bool(getattr(frappe.flags, name, False))


def importing() -> bool:
	return _flag(IMPORT_FLAG)


def in_service() -> bool:
	return _flag(SERVICE_FLAG)


def in_version_add() -> bool:
	return _flag(VERSION_ADD_FLAG)


@contextmanager
def version_add():
	"""Set ``in_studio_version_add`` for the block: ``versions.add`` is the one place a finished file may enter the Library."""
	store = getattr(frappe, "flags", None)
	prev = getattr(store, VERSION_ADD_FLAG, False)
	if store is not None:
		setattr(store, VERSION_ADD_FLAG, True)
	try:
		yield
	finally:
		if store is not None:
			setattr(store, VERSION_ADD_FLAG, prev)


def in_story_job() -> bool:
	return _flag(STORY_JOB_FLAG)


@contextmanager
def story_job():
	"""Set ``in_studio_story_job`` for the block: the ``stories_load`` data job files the frames of a story for Stories
	only on an Idea or a Script, because such a story is approved from there by its own rule (``lifecycle.approve_story_by_job``)."""
	store = getattr(frappe, "flags", None)
	prev = getattr(store, STORY_JOB_FLAG, False)
	if store is not None:
		setattr(store, STORY_JOB_FLAG, True)
	try:
		yield
	finally:
		if store is not None:
			setattr(store, STORY_JOB_FLAG, prev)


def early_story_allowed(piece_format, piece_use) -> bool:
	"""A version on an Idea or a Script is allowed only inside the ``stories_load`` job, for a story for Stories only."""
	return in_story_job() and piece_format == "story" and piece_use == "Stories only"


def privileged() -> bool:
	"""The importer or a service: either may write what a form cannot."""
	return importing() or in_service()


def uninstalling() -> bool:
	return _flag(UNINSTALL_FLAG)
