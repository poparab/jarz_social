"""Campaigns (API_CONTRACT 1.22): make sure the new DocTypes and fields exist before anything reads them.

New DocTypes ``Studio Campaign`` and ``Studio Campaign Shoot``; new nullable fields ``campaign``, ``idea_group`` and ``hook_no``
on Studio Piece and ``round`` on Studio Version. Every existing piece and version keeps them empty: a piece with no campaign
behaves as it did before (the In review gate still asks for a dated post). This patch only reloads the DocTypes so the
tables and columns exist on a site that runs the patch before its model sync. It writes no Studio data. Idempotent.
"""

from __future__ import annotations

import frappe


def execute():
	for doctype in ("studio_campaign_shoot", "studio_campaign", "studio_piece", "studio_version"):
		frappe.reload_doc("jarz_studio", "doctype", doctype, force=True)
