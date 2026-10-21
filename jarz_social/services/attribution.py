"""Sales attribution: how many real orders (Sales Invoices) a Social Post or Social Ad produced.

Two layers. The first half is pure (no database): UTM link building, promo-code token matching,
window maths, the match rules and the roll-up, all unit-tested without a site. The second half is
a thin DB layer: one SQL query per source (posts, ads), then an idempotent overwrite of the stored
numbers.

Rules for a POST: a submitted, non-return invoice counts when its posting date is inside
[published date, published date + window days] AND (the post's promo code is one of the invoice's
promo codes, OR ``woo_utm_content`` equals the post name). Each invoice counts once per post; when
both rules hit, the link wins (it is the stronger evidence) and the invoice is counted as "link".

Rules for an AD: ``woo_utm_content`` or ``woo_utm_id`` equals the ad id, inside
[first spend date, last spend date + window days].

An order matched by an ad AND by the post that ad is linked to is counted on both: the ad view and
the post view are different lenses. Anything that adds posts and ads together (reports) must use
``dedupe_total`` so the combined figure never counts that order twice.

Revenue is ``base_net_total`` (net revenue: before VAT, in company currency). Sales Invoice columns
that come from other apps are read only when ``frappe.db.has_column`` says they exist, so the app
also works on a site without them. This app never imports another Jarz app.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from datetime import date, datetime, timedelta
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import frappe
from frappe.utils import cint, flt, getdate

SETTINGS = "Social Account Settings"
DEFAULT_WINDOW_DAYS = 7
DEFAULT_BASE_URL = "https://orderjarz.com"
DEFAULT_CAMPAIGN = "jarz_social"
LOOKBACK_DAYS = 60

RULE_LINK = "link"
RULE_PROMO = "promo code"
RULE_AD = "ad"

# Sales Invoice columns written by other apps (all optional).
COL_PROMO = "custom_promo_codes"
COL_UTM_CONTENT = "woo_utm_content"
COL_UTM_ID = "woo_utm_id"
OPTIONAL_COLS = (COL_PROMO, COL_UTM_CONTENT, COL_UTM_ID)

# custom_promo_codes is written as a JSON list or a comma separated string; people also type
# spaces, semicolons, pipes or newlines. Hyphens and underscores are part of a code.
_SEPARATORS = re.compile(r"[\s,;|]+")


# ---------------------------------------------------------------------------
# Pure: links
# ---------------------------------------------------------------------------


def build_tracking_url(
	landing_url: str | None, source: str, medium: str, campaign: str | None, content: str | None
) -> str:
	"""Landing url + utm_* tags. Existing query params are kept; existing utm_* tags are replaced.

	Returns "" when there is no landing url or no ``content`` (the post has no name yet).
	"""
	landing = (landing_url or "").strip()
	content = (content or "").strip()
	if not landing or not content:
		return ""
	if "://" not in landing:
		landing = "https://" + landing
	parts = urlparse(landing)
	tags = {
		"utm_source": source,
		"utm_medium": medium,
		"utm_campaign": (campaign or "").strip(),
		"utm_content": content,
	}
	kept = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k not in tags]
	query = urlencode(kept + [(k, v) for k, v in tags.items() if v])
	return urlunparse(parts._replace(query=query))


# ---------------------------------------------------------------------------
# Pure: promo codes
# ---------------------------------------------------------------------------


def parse_promo_codes(value) -> set[str]:
	"""Upper-cased set of codes from a JSON list, a CSV / free-text string or a list."""
	if value is None:
		return set()
	if isinstance(value, list | tuple | set):
		raw = [str(v) for v in value]
	else:
		text = str(value).strip()
		if not text:
			return set()
		raw = None
		if text.startswith("["):
			try:
				parsed = json.loads(text)
				if isinstance(parsed, list):
					raw = [str(v) for v in parsed]
			except ValueError:
				pass
		if raw is None:
			raw = _SEPARATORS.split(text)
	out = set()
	for piece in raw:
		code = piece.strip().strip("\"'[]").upper()
		if code:
			out.add(code)
	return out


def promo_matches(code: str | None, invoice_codes) -> bool:
	"""True when ``code`` is one WHOLE code of the invoice (case-insensitive, no substrings)."""
	wanted = (code or "").strip().upper()
	return bool(wanted) and wanted in parse_promo_codes(invoice_codes)


# ---------------------------------------------------------------------------
# Pure: windows and matching
# ---------------------------------------------------------------------------


def _as_date(value) -> date | None:
	if value is None or value == "":
		return None
	if isinstance(value, datetime):
		return value.date()
	if isinstance(value, date):
		return value
	return getdate(value)


def window_bounds(start, end, window_days) -> tuple[date, date] | None:
	"""Inclusive (first day, last day + window). ``end`` defaults to ``start``."""
	first = _as_date(start)
	if first is None:
		return None
	last = _as_date(end) or first
	return first, last + timedelta(days=max(cint(window_days), 0))


def _in_window(posting, bounds) -> bool:
	day = _as_date(posting)
	return bool(bounds and day and bounds[0] <= day <= bounds[1])


def match_post_invoices(
	invoices: Iterable[dict], post_name: str, promo_code: str | None, published_at, window_days: int
) -> list[dict]:
	"""Invoices attributed to one post: ``[{"name", "revenue", "rule"}]``, each invoice once."""
	bounds = window_bounds(published_at, None, window_days)
	if not bounds or not post_name:
		return []
	hits: dict[str, dict] = {}
	for inv in invoices:
		name = inv.get("name")
		if not name or name in hits or not _in_window(inv.get("posting_date"), bounds):
			continue
		if (inv.get(COL_UTM_CONTENT) or "").strip() == post_name:
			rule = RULE_LINK
		elif promo_matches(promo_code, inv.get(COL_PROMO)):
			rule = RULE_PROMO
		else:
			continue
		hits[name] = {"name": name, "revenue": flt(inv.get("base_net_total")), "rule": rule}
	return list(hits.values())


def match_ad_invoices(
	invoices: Iterable[dict], ad_id: str, first_spend, last_spend, window_days: int
) -> list[dict]:
	"""Invoices attributed to one ad (utm_content or utm_id equals the ad id)."""
	bounds = window_bounds(first_spend, last_spend, window_days)
	ad_id = (ad_id or "").strip()
	if not bounds or not ad_id:
		return []
	hits: dict[str, dict] = {}
	for inv in invoices:
		name = inv.get("name")
		if not name or name in hits or not _in_window(inv.get("posting_date"), bounds):
			continue
		if ad_id in ((inv.get(COL_UTM_CONTENT) or "").strip(), (inv.get(COL_UTM_ID) or "").strip()):
			hits[name] = {"name": name, "revenue": flt(inv.get("base_net_total")), "rule": RULE_AD}
	return list(hits.values())


def safe_cost_per_order(spend, orders) -> float:
	"""spend / orders, or 0 when either is not positive."""
	spend, orders = flt(spend), cint(orders)
	return round(spend / orders, 2) if spend > 0 and orders > 0 else 0.0


def summarize(matches: list[dict], spend=0) -> dict:
	"""Roll matches up into the values stored on the document."""
	by_rule: dict[str, int] = {}
	for m in matches:
		by_rule[m["rule"]] = by_rule.get(m["rule"], 0) + 1
	orders = len(matches)
	return {
		"attributed_orders": orders,
		"attributed_revenue": round(sum(m["revenue"] for m in matches), 2),
		"cost_per_order": safe_cost_per_order(spend, orders),
		"attribution_detail": ", ".join(
			f"{by_rule[r]} by {r}" for r in (RULE_PROMO, RULE_LINK, RULE_AD) if by_rule.get(r)
		),
	}


def dedupe_total(*groups: Iterable[dict]) -> dict:
	"""Combined orders and revenue over several match lists (posts, ads), each invoice once.

	Use this wherever posts and ads are added together: an order matched by an ad and by the
	post that ad belongs to appears in both lists but must be counted a single time.
	"""
	seen: dict[str, float] = {}
	for group in groups:
		for m in group or ():
			seen.setdefault(m["name"], flt(m.get("revenue")))
	return {"orders": len(seen), "revenue": round(sum(seen.values()), 2)}


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


def _setting(fieldname: str, default):
	"""A Social Account Settings value, or ``default`` when empty or the field does not exist yet."""
	try:
		value = frappe.db.get_single_value(SETTINGS, fieldname)
	except Exception:
		return default
	return value if value not in (None, "") else default


def window_days() -> int:
	return max(cint(_setting("attribution_window_days", DEFAULT_WINDOW_DAYS)), 0)


def default_landing_url() -> str:
	return str(_setting("tracking_base_url", DEFAULT_BASE_URL))


def default_campaign() -> str:
	return str(_setting("utm_campaign_default", DEFAULT_CAMPAIGN))


def tracking_link(doc, source: str) -> str:
	"""Tracking url of a Social Post (or any object with the same fields) for ``source``."""
	return build_tracking_url(
		doc.get("landing_url") or default_landing_url(),
		source,
		"social",
		doc.get("campaign_tag") or default_campaign(),
		doc.get("name"),
	)


def apply_tracking_defaults(doc) -> None:
	"""Called from Social Post.validate: fill campaign / landing defaults and build tracking_url."""
	if not doc.get("campaign_tag"):
		doc.campaign_tag = default_campaign()
	if not doc.get("landing_url"):
		doc.landing_url = default_landing_url()
	doc.tracking_url = tracking_link(doc, "instagram")


# ---------------------------------------------------------------------------
# DB layer
# ---------------------------------------------------------------------------


def fetch_invoices(start, end) -> list[dict]:
	"""One query: submitted non-return invoices in [start, end] that carry any attribution signal."""
	cols = [c for c in OPTIONAL_COLS if frappe.db.has_column("Sales Invoice", c)]
	if not cols:
		return []
	signal = " OR ".join(f"IFNULL(`{c}`, '') != ''" for c in cols)
	select = "".join(f", `{c}`" for c in cols)
	return frappe.db.sql(
		f"""SELECT name, posting_date, base_net_total{select}
		FROM `tabSales Invoice`
		WHERE docstatus = 1 AND is_return = 0
			AND posting_date BETWEEN %(start)s AND %(end)s
			AND ({signal})""",
		{"start": start, "end": end},
		as_dict=True,
	)


def _write(doctype: str, name: str, values: dict) -> None:
	values = {k: v for k, v in values.items() if frappe.db.has_column(doctype, k)}
	if values:
		frappe.db.set_value(doctype, name, values, update_modified=False)


def recompute_posts(names: Iterable[str] | None = None, days: int = LOOKBACK_DAYS) -> dict[str, list[dict]]:
	"""Recompute the posts in ``names`` (or every post published in the last ``days`` days).

	Returns ``{post: matches}``. Overwrites, never increments, so it is safe to run repeatedly.
	"""
	filters: dict = {"published_at": ["is", "set"]}
	if names is not None:
		filters["name"] = ["in", list(names)]
	else:
		filters["published_at"] = [">=", frappe.utils.add_days(frappe.utils.nowdate(), -days)]
	posts = frappe.get_all(
		"Social Post",
		filters=filters,
		fields=["name", "promo_code", "published_at", "ad_spend"],
		limit_page_length=0,
	)
	posts = [p for p in posts if p.get("published_at")]
	if not posts:
		return {}
	win = window_days()
	starts = [_as_date(p["published_at"]) for p in posts]
	invoices = fetch_invoices(min(starts), min(max(starts) + timedelta(days=win), getdate()))
	now = frappe.utils.now_datetime()
	result = {}
	for p in posts:
		matches = match_post_invoices(invoices, p["name"], p.get("promo_code"), p["published_at"], win)
		values = summarize(matches, p.get("ad_spend"))
		values["attribution_updated_at"] = now
		_write("Social Post", p["name"], values)
		result[p["name"]] = matches
	return result


def recompute_ads(days: int = LOOKBACK_DAYS) -> dict[str, list[dict]]:
	"""Recompute every ad with spend in the last ``days`` days. Returns ``{ad: matches}``."""
	ads = frappe.get_all(
		"Social Ad",
		filters={"last_spend_date": [">=", frappe.utils.add_days(frappe.utils.nowdate(), -days)]},
		fields=["name", "ad_id", "spend", "first_spend_date", "last_spend_date"],
		limit_page_length=0,
	)
	ads = [a for a in ads if a.get("first_spend_date")]
	if not ads:
		return {}
	win = window_days()
	starts = [_as_date(a["first_spend_date"]) for a in ads]
	ends = [_as_date(a.get("last_spend_date")) or s for a, s in zip(ads, starts, strict=True)]
	invoices = fetch_invoices(min(starts), min(max(ends) + timedelta(days=win), getdate()))
	result = {}
	for a in ads:
		matches = match_ad_invoices(
			invoices, a.get("ad_id") or a["name"], a["first_spend_date"], a.get("last_spend_date"), win
		)
		values = summarize(matches, a.get("spend"))
		values.pop("attribution_detail")
		_write("Social Ad", a["name"], values)
		result[a["name"]] = matches
	return result


def run_daily() -> dict:
	"""Scheduler entry (07:00, after the 06:15 ads sync): posts and ads of the last 60 days."""
	posts = recompute_posts()
	ads = recompute_ads()
	frappe.db.commit()
	return {"posts": len(posts), "ads": len(ads)}
