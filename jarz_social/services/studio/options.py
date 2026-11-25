"""The option lists the app reads from ``settings.options`` (API_CONTRACT 3.16) so it hard-codes none.

Select values mirror the DocType field options; ``series`` and ``levels`` are not Select fields (a free text and a
1-5 number), so their lists are fixed here.
"""

from __future__ import annotations

SERIES = (
	"How we got here",
	"You asked",
	"Spoon through",
	"Back in colour",
	"Trust",
	"Jarz News",
	"Pick one",
	"Build a jar in 10",
)

LISTS = {
	"series": SERIES,
	"formats": ("reel", "trial", "static", "carousel", "story"),
	"uses": ("Feed only", "Feed + paid", "Trial only", "Trial + paid", "Paid only", "Stories only"),
	"personas": ("Household", "Self-treater"),
	"situations": (
		"Jars for the house",
		"One jar for me",
		"Guests are coming",
		"A gift to send",
		"Office lunch",
		"Other",
	),
	"layers": ("Hero", "Hub", "Hygiene"),
	"levels": ("1", "2", "3", "4", "5"),
	"routes": ("Real shoot", "Flow 3D static", "AI video"),
	"channels": (
		"Feed reel",
		"Trial reel",
		"Trial reel → feed",
		"Feed static",
		"Feed carousel",
		"TikTok",
		"Story",
	),
	"asset_kinds": (
		"Clip",
		"Photo",
		"Template",
		"Story frame",
		"Story photo",
		"Kitchen shot",
		"Customer content",
		"Old creative",
	),
	"asset_categories": ("customers", "delivery", "jars", "kitchen", "other", "team"),
	"shoot_statuses": ("Idea", "Prep", "Ready", "Shot", "Done", "Skipped"),
	"reference_statuses": ("New", "Shortlisted", "For a shoot", "Remade", "Dropped"),
	"ad_states": ("Queued", "Testing", "Winner", "One more round", "Off", "In scale"),
	"verdicts": ("RUN", "FIX", "DROP", "none"),  # the filter on a piece's current final sell verdict
	"piece_sorts": ("recent", "rating"),
}


def options(batches=()) -> dict:
	"""``batches`` (the batch names pieces carry) is read from the site, so the caller passes it."""
	lists = {name: list(values) for name, values in LISTS.items()}
	lists["batches"] = sorted({str(b).strip() for b in batches if b and str(b).strip()})
	return {"lists": lists}
