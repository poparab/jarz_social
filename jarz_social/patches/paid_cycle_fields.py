"""Paid cycle (API_CONTRACT 1.15): make sure Studio Piece carries the new nullable fields before anything reads them.

The fields are additive and empty on every existing piece: ``ad_decision``, ``ad_decision_reason``, ``ad_decision_by``,
``ad_decision_at``, ``ad_decision_version``, ``origin``, ``parent_piece``, ``reference``, ``why_it_won``, ``angle``, ``hook``.
An empty ``origin`` reads as ``new`` on the wire, so no piece is rewritten here: this patch only reloads the DocType so the
columns exist on a site that runs the patch before its model sync. It writes no Studio data (those go through the Studio
API only). Idempotent.
"""

from __future__ import annotations

import frappe


def execute():
	frappe.reload_doc("jarz_studio", "doctype", "studio_piece", force=True)
