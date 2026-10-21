"""Alerts for the post scheduler: email, desk notification, optional WhatsApp template.

``send_alert`` never raises: an alert path that can crash the publisher is worse than none.
"""

from __future__ import annotations

import re

import frappe

from jarz_social.services import meta_client

WHATSAPP_MAX_CHARS = 900


def split_list(text: str | None) -> list[str]:
	"""Comma / semicolon / newline separated string -> clean unique list, order kept."""
	seen, out = set(), []
	for part in re.split(r"[,;\n]+", text or ""):
		part = part.strip()
		if part and part.lower() not in seen:
			seen.add(part.lower())
			out.append(part)
	return out


def truncate(text: str, limit: int = WHATSAPP_MAX_CHARS) -> str:
	text = " ".join(str(text or "").split())  # template body params may not contain newlines
	return text if len(text) <= limit else text[: limit - 1] + "…"


def build_whatsapp_payload(to: str, template: str, lang: str, message: str) -> dict:
	return {
		"messaging_product": "whatsapp",
		"to": str(to).lstrip("+"),
		"type": "template",
		"template": {
			"name": template,
			"language": {"code": lang or "en"},
			"components": [{"type": "body", "parameters": [{"type": "text", "text": truncate(message)}]}],
		},
	}


def collect_recipients(settings) -> tuple[list[str], list[str]]:
	"""Return (alert user ids, email addresses). Users' emails are included in the addresses."""
	users = [r.get("user") for r in (settings.get("alert_users") or []) if r.get("user")]
	emails = split_list(settings.get("alert_emails"))
	for user in users:
		try:
			addr = frappe.db.get_value("User", user, "email") or user
		except Exception:
			addr = user
		if addr and addr.lower() not in {e.lower() for e in emails}:
			emails.append(addr)
	return users, emails


def send_alert(subject, message, social_post=None):
	"""Tell the alert users. Each channel is attempted on its own; nothing is raised."""
	try:
		settings = frappe.get_single("Social Account Settings")
		users, emails = collect_recipients(settings)
		subject = f"[Jarz Social] {subject}"
		body = str(message or "")
		if social_post:
			body += f"\n\nPost: {social_post}"
		_email(emails, subject, body)
		_notification_log(users, subject, body, social_post)
		_whatsapp(settings, subject, body, social_post)
		_log_alert(subject, body, social_post)
	except Exception:
		try:
			frappe.logger("jarz_social").error("send_alert failed", exc_info=True)
		except Exception:
			pass


def _email(emails, subject, body):
	if not emails:
		return
	try:
		frappe.sendmail(recipients=emails, subject=subject, message=body.replace("\n", "<br>"), now=False)
	except Exception:
		_swallow("alert email failed")


def _notification_log(users, subject, body, social_post):
	for user in users:
		try:
			frappe.get_doc(
				{
					"doctype": "Notification Log",
					"for_user": user,
					"type": "Alert",
					"subject": subject,
					"email_content": body.replace("\n", "<br>"),
					"document_type": "Social Post" if social_post else None,
					"document_name": social_post,
				}
			).insert(ignore_permissions=True)
		except Exception:
			_swallow("alert notification failed")


def _whatsapp(settings, subject, body, social_post):
	if not settings.get("whatsapp_enabled"):
		return
	phone_id = settings.get("whatsapp_phone_number_id")
	template = settings.get("whatsapp_template")
	token = settings.get_password("whatsapp_token", raise_exception=False)
	recipients = split_list(settings.get("whatsapp_recipients"))
	if not (phone_id and template and token and recipients):
		return
	for to in recipients:
		try:
			meta_client.graph_post(
				f"{phone_id}/messages",
				build_whatsapp_payload(to, template, settings.get("whatsapp_template_lang") or "en", f"{subject}: {body}"),
				token=token,
				as_json=True,
				channel="Alert",
				step="whatsapp",
				social_post=social_post,
			)
		except Exception:
			_swallow("alert whatsapp failed")


def _log_alert(subject, body, social_post):
	meta_client.log_call(
		social_post=social_post,
		channel="Alert",
		step="alert",
		request_path="send_alert",
		payload={"subject": subject},
		response=body[:2000],
		ok=True,
	)


def _swallow(text):
	try:
		frappe.logger("jarz_social").warning(text)
	except Exception:
		pass
