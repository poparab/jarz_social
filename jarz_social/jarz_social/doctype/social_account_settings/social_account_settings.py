"""Controller for Social Account Settings (Single).

Validation only. Tokens are Password fields and are read with
``settings.get_password("field")`` by the services; nothing here logs them.
"""

from __future__ import annotations

import frappe
from frappe import _
from frappe.model.document import Document

TIKTOK_UNAUDITED_LEVEL = "SELF_ONLY"


def split_csv(value):
	"""Split a comma/semicolon/newline separated string into trimmed non-empty items."""
	if not value:
		return []
	out = []
	for part in str(value).replace(";", ",").replace("\n", ",").split(","):
		part = part.strip()
		if part:
			out.append(part)
	return out


def settings_errors(
	*, max_attempts, graduation_top_n, graduation_day, ads_lookback_days, tiktok_audited, tiktok_privacy_level
):
	"""Plain-function validation so it tests without a site."""
	errors = []
	if int(max_attempts or 0) < 1:
		errors.append("Max publish attempts must be at least 1.")
	if int(graduation_top_n or 0) < 0:
		errors.append("Graduate top N cannot be negative.")
	if int(graduation_day or 0) < 1:
		errors.append("Graduation check must be at least 1 day after publishing.")
	if int(ads_lookback_days or 0) < 1:
		errors.append("Ads look-back must be at least 1 day.")
	if not tiktok_audited and (tiktok_privacy_level or TIKTOK_UNAUDITED_LEVEL) != TIKTOK_UNAUDITED_LEVEL:
		errors.append(
			"TikTok only allows SELF_ONLY until the app is audited. "
			"Tick 'Tiktok Audited' only after TikTok approves it."
		)
	return errors


class SocialAccountSettings(Document):
	def validate(self):
		errors = settings_errors(
			max_attempts=self.max_attempts,
			graduation_top_n=self.graduation_top_n,
			graduation_day=self.graduation_day,
			ads_lookback_days=self.ads_lookback_days,
			tiktok_audited=self.tiktok_audited,
			tiktok_privacy_level=self.tiktok_privacy_level,
		)
		if errors:
			frappe.throw("<br>".join(_(e) for e in errors))
		if self.ad_account_id and not str(self.ad_account_id).strip().startswith("act_"):
			self.ad_account_id = "act_" + str(self.ad_account_id).strip()
		if self.alert_emails:
			self.alert_emails = ", ".join(split_csv(self.alert_emails))
