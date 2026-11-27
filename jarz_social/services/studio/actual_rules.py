"""Pure rules for Studio Actual (DATA_MODEL 5.7, 12.3, 15.2)."""

from __future__ import annotations

from jarz_social.services.studio import post_rules

PLATFORMS = ("instagram", "facebook", "tiktok")
KINDS = ("feed", "reel", "carousel", "story")
MATCHES = ("", "auto", "hand", "ignored", "history")
HISTORY = "history"  # posted before the switch (Studio Settings.history_cutoff): old, not "ignored by a person"
FACEBOOK_LISTED = False  # Facebook posting is off: a Facebook post on the page is never "posted without a plan"


def is_unplanned(a) -> bool:
	"""Does this actual belong in the "posted without a plan" lists (Today, drift, signals)? Not linked to a post, not
	ignored by a person, not history, and not Facebook while Facebook posting is off."""
	if a.get("post") or a.get("match") in ("ignored", HISTORY):
		return False
	return FACEBOOK_LISTED or a.get("platform") != "facebook"


def actual_name(platform: str, ext_id: str) -> str:
	"""``{platform}:{ext_id}``: unique by construction."""
	return f"{(platform or '').strip()}:{str(ext_id or '').strip()}"


def match_errors(match, post) -> list[str]:
	"""auto / hand need a post; ignored forbids one."""
	if match in ("auto", "hand") and not post:
		return ["A matched actual needs the post it was matched to."]
	if match == "ignored" and post:
		return ["An ignored actual cannot be linked to a post."]
	return []


def platform_fits_channel(platform: str, channel: str | None) -> bool:
	"""Is the platform in the channel family of the post? Instagram: every channel but TikTok;
	TikTok: the TikTok channel; Facebook: the feed channels (it follows the feed post)."""
	if platform == "tiktok":
		return channel == "TikTok"
	if platform == "instagram":
		return channel != "TikTok"
	if platform == "facebook":
		return channel in post_rules.FEED_CHANNELS
	return False


def link_effect(post_status, post_channel, platform) -> str:
	"""What linking an actual does to the post: ``publish`` (planned post, right family),
	``warn`` (TikTok actual on a non-TikTok channel, post left alone) or ``none``."""
	if platform == "tiktok" and post_channel != "TikTok":
		return "warn"
	if post_status in post_rules.PLANNED_STATES and platform_fits_channel(platform, post_channel):
		return "publish"
	return "none"
