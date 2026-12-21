#!/usr/bin/env python3
"""Jarz Studio API contract: shape definitions and fixture checker.

This file is the machine-readable twin of API_CONTRACT.md section 2 (shapes) and
section 3 (the result shape of every endpoint). The shape tables in the markdown
are generated from SHAPES below, so the two cannot drift.

Type grammar (one field per line: `name: type  # note`):
  str id int float bool date datetime time json      scalars (json = any value)
  <EnumName>                                        a name from ENUMS
  <ShapeName>                                       a name from SHAPES (an object)
  [T]                                               list of T
  map[T]                                            object with string keys, values T
  Page<T>                                           {items:[T], next:str?}
  Sync<T>                                           {items:[T], next:str?, deleted:[str], server_time:datetime}
  suffix ?                                          the value may be null (the key is still present)
  "+Name" on its own line                           include all fields of shape Name

Every key of a shape must be present; no other key is allowed.

Run:  python check_fixtures.py        (from this folder or anywhere)
Exit code 0 = every fixture parses and matches its shape.
"""
# ---------------------------------------------------------------------------------------------
# VENDORED COPY. Source of truth: systems/studio-rebuild/contract/check_fixtures.py in the Jarz marketing
# repo (API_CONTRACT.md v1.19). Do not edit here: when the contract version changes, copy the file
# again, bump CONTRACT_VERSION and re-copy the fixtures of the groups you touch.
CONTRACT_VERSION = "1.19"
# ---------------------------------------------------------------------------------------------
import json
import re
import sys
from pathlib import Path

# --------------------------------------------------------------------------- enums
ENUMS = {
    "Mode": ["Shadow", "Live"],
    "StudioRole": ["Founder", "Marketing Lead", "Creator", "Story Lead", "Moderator"],
    "Stage": ["Idea", "Script", "To shoot", "To edit", "In review", "Approved", "Scheduled", "Posted", "Read", "Rejected"],
    "Format": ["reel", "trial", "static", "carousel", "story"],
    "Use": ["Feed only", "Feed + paid", "Trial only", "Trial + paid", "Paid only", "Stories only"],
    "Persona": ["Household", "Self-treater"],
    "Situation": ["Jars for the house", "One jar for me", "Guests are coming", "A gift to send", "Office lunch", "Other"],
    "Layer": ["Hero", "Hub", "Hygiene"],
    "Route": ["Real shoot", "Flow 3D static", "AI video"],
    "OwnerTeam": ["creators", "claude"],
    "VersionKind": ["video", "static", "carousel", "story"],
    "ReviewOutcome": ["Approved", "Fix"],
    "VerdictLabel": ["RUN", "FIX", "DROP", "BLOCKED"],
    "VerdictPhase": ["script", "final"],
    "Conf": ["low", "medium", "high"],
    "AdRoute": ["ads + feed", "ad only", "feed only", "hold", "off"],
    "Lang": ["en", "ar"],
    "ScriptLang": ["ar", "en", "broll"],
    "MediaKind": ["image", "video", "audio"],
    "Channel": ["Feed reel", "Trial reel", "Trial reel → feed", "Feed static", "Feed carousel", "TikTok", "Story"],
    "PostState": ["posted", "scheduled", "needs_approval", "being_made", "sending", "missed", "failed", "wont_post"],
    "PostWhere": ["Feed", "Trial reel", "Story", "TikTok only"],
    "PostStatus": ["Draft", "Checked", "Scheduled", "Publishing", "Published", "Failed", "Cancelled"],
    "PostingMode": ["By system", "By hand"],
    "PostedHow": ["system", "hand", "matched"],
    "FrameStatus": ["posted", "skipped"],
    "IdeaStatus": ["Open", "Kept", "Dropped"],
    "IdeaSource": ["claude", "creator", "founder", "reference", "customer", "other"],
    "AssetKind": ["Clip", "Photo", "Template", "Story frame", "Story photo", "Kitchen shot", "Customer content", "Old creative"],
    "AssetStatus": ["New", "Used", "Skipped", "Retired"],
    "AssetCategory": ["customers", "delivery", "jars", "kitchen", "other", "team"],
    "ConsentStatus": ["Not needed", "Asked", "Given", "Refused"],
    "ConsentScope": ["Organic only", "Organic and paid"],
    "ShootStatus": ["Idea", "Prep", "Ready", "Shot", "Done", "Skipped"],
    "TaskKind": ["todo", "prep"],
    "RefStatus": ["New", "Shortlisted", "For a shoot", "Remade", "Dropped"],
    "RefSrcType": ["meta_ad", "tiktok_ad", "ig_post", "ig_reel", "other"],
    "RefMedia": ["static", "reel", "carousel"],
    "Remake": ["ok", "learn"],
    "RefLook": ["Aesthetic", "Founder", "Product", "UGC"],
    "RefPersona": ["household", "self", "both"],
    "RefSituation": ["house", "me", "guests", "gift", "office", "other"],
    "RefLayer": ["hero", "hub", "hygiene"],
    "Feasibility": ["inbox", "can", "needs", "cant", "used"],
    "Grade": ["strong", "weak"],
    "CompGroup": ["eg-dessert", "eg-cafe", "oom"],
    "CompStatus": ["Active", "Removed"],
    "Market": ["EG", "GCC", "MENA", "UK", "EU", "US", "IN", "AU", "TR", "OTHER"],
    "Tier": ["A", "B"],
    "AdState": ["Queued", "Testing", "Winner", "One more round", "Off", "In scale"],
    "ReadWindow": ["d4", "d7"],
    "ReadBucket": ["24h", "72h", "3d", "7d", "manual"],
    "ReadSource": ["api", "hand", "legacy"],
    "ScorecardStatus": ["Filling", "Ready", "Reviewed"],
    "DecisionStatus": ["Open", "Answered", "Superseded", "Withdrawn"],
    "DecisionKind": ["option", "text"],
    "ViewBy": ["claude", "neon", "both"],
    "ReportKind": ["Ads read", "Plan", "Study", "Retro", "Competitor daily", "Reference intake", "Weekly working-now", "Sunday review", "Other"],
    "SignalSection": ["paid", "signals", "ai", "budget"],
    "SignalLevel": ["action", "warn", "stop", "red", "bad", "info", "ok"],
    "MomentKind": ["launch", "hero_window", "budget_step"],
    "LaunchStage": ["teasing", "live", "paused", "done"],
    "JarLabel": ["old", "new"],
    "FlavourStatus": ["live", "paused", "seasonal", "coming"],
    "ClaimStatus": ["APPROVED", "HOLD", "RETIRED"],
    "Level": ["info", "warn", "stop"],
    "CheckSeverity": ["block", "warn"],
    "Platform": ["instagram", "facebook", "tiktok"],
    "ActualKind": ["feed", "reel", "carousel", "story"],
    "ActualMatch": ["", "auto", "hand", "ignored", "history"],
    "TargetType": ["version", "asset"],
    "MoveKind": ["forward", "back"],
    "ChangeKind": ["moved", "wont_post", "put_back", "added"],
    "MoveNeeds": ["", "reason", "skip_shoot_reason"],
    "BlockKey": ["sent_back", "to_approve", "decisions", "ideas", "due_today", "ready_to_post", "stories",
                 "reads_missing", "ads_due", "didnt_go_out", "unplanned", "unconfirmed", "blocked",
                 "shoot_tomorrow", "advice", "warnings", "rules_changed", "day_posts", "day_tasks", "day_shoots"],
    "LineKind": ["piece", "version", "post", "task", "shoot", "decision", "idea", "read", "ad", "signal", "actual", "summary"],
    "PaidDueKind": ["read_d4", "read_d7", "round_launch", "budget_step", "retire", "step_gate"],
    "CampaignKind": ["winners", "test", "other"],
    "AdRun": ["running", "stopped"],
    "AdOutcome": ["scaled", "running", "stopped", "no_purchases"],
    "CppLine": ["within", "above"],
    "ThumbSource": ["studio", "asset", "meta", "none"],
    "PieceMatch": ["post", "plan", "media", "map", "name", "creative", "asset", "none"],
    "ScoreSource": ["system", "person", "missing"],
    "UploadMode": ["single", "multipart"],
    "UploadPurpose": ["version_file", "story_frame", "asset", "consent_proof", "reference_image"],
    "ErrorCode": ["UNAUTHENTICATED", "NOT_PERMITTED", "NOT_FOUND", "VALIDATION", "GATE_FAILED", "STALE",
                  "ALREADY_DONE", "SHADOW_MODE", "RATE_LIMITED", "SERVER_ERROR"],
}

# --------------------------------------------------------------------------- shapes
SHAPES = {}


def S(name, text):
    SHAPES[name] = text.strip("\n")


S("PersonRef", """
key: str            # Studio Person.person_key; "claude" for Claude
full_name: str
""")
S("FlavourRef", """
id: str             # flavour_id slug
name: str           # customer-facing name
""")
S("DocRef", """
doctype: str
name: str
""")
S("Problem", """
code: str           # stable machine code, e.g. needs_verdict, no_real_reference
message: str        # plain words for the person
""")
S("Media", """
id: str
kind: MediaKind
thumb_url: str?
poster_url: str?    # video poster; null for images
feed_url: str?      # rendition sized for posting; null until made
url: str            # CloudFront original (view). Use media.download_link to save the file.
width: int?
height: int?
duration_s: float?  # videos only
""")
S("NavItem", """
key: str            # today | inbox | calendar | pieces | more | shoots | assets | references | paid | results | reports | settings
label: str
route: str
in_bar: bool        # true for the five bottom-bar entries
badge: int?         # count to show on the entry, null = none
""")
S("Me", """
user: str
full_name: str
roles: [str]        # Studio roles only
is_founder: bool
mode: Mode
server_time: datetime
person: PersonRef?  # null when the login has no Studio Person row (studio-bot)
studio_role: StudioRole?
home_route: str     # where the app opens: always /today
nav: [NavItem]      # what this role may open, in order
seen_help: [str]    # help sheets and walkthroughs already seen
csrf_token: str?    # send as header X-Frappe-CSRF-Token on every POST; null for API-key requests and Guest
""")
S("HelpSeen", """
seen_help: [str]
""")
S("Ok", """
ok: bool
""")
S("SkipItem", """
index: int          # position in the request list
reason: str
""")

# --- pieces and versions
S("VerdictBrief", """
label: VerdictLabel
phase: VerdictPhase
stale: bool
sell: float?
pct: float?
""")
S("VersionBrief", """
id: str             # <piece_id>-v<version_no>
version_no: int
kind: VersionKind
review_outcome: ReviewOutcome?
awaiting_review: bool
is_current: bool
thumb: Media?
""")
S("PostBrief", """
id: str
channel: Channel?
slot_time: datetime?
status: PostStatus
posting_mode: PostingMode?
platforms: [str]            # additive (switch fixes): "Instagram", "TikTok" ... the platforms this one post goes to
platform_status: map[str]   # additive: per platform, posted | by hand | failed | planned
post_state: PostState?       # additive 1.12: the one status people read, derived on the server (never Draft or Checked); absent from an older server
post_reason: str?            # additive 1.12: one short line under the chip, in the reader's language; absent from an older server
post_stage: Stage?           # additive 1.12: the piece stage while the post is being made, else null
where: PostWhere?            # additive 1.12: Feed = Instagram and TikTok; Trial reel; Story; TikTok only; null with no channel
""")
S("PieceRef", """
id: str
title: str
format: Format
stage: Stage
""")
S("Blocked", """
waits_on: str       # person key, or "claude"
reason: str
""")
S("PieceSummary", """
id: str
legacy_id: str?     # old cx-NNN
title: str
title_ar: str?
format: Format
use: Use?
stage: Stage
parked: str?        # reason; null = not parked
rejected: str?      # additive 1.13: why it was rejected; set exactly when stage is Rejected (terminal)
persona: Persona?
situation: Situation?
layer: Layer?
level: int?         # awareness 1..5
series: str?
flavours: [FlavourRef]
no_flavour: bool
assignee: PersonRef?
assignee_team: OwnerTeam?
due_date: date?
picture: Media?
verdict: VerdictBrief?
current_version: VersionBrief?
next_post: PostBrief?
paid_state: str?    # Testing | Winner | One more round | Off | In scale | Not set | Not for paid
blocked: Blocked?
modified: datetime
actions: [str]      # edit assign move park unpark add_version reject unreject
""")
S("ScriptLine", """
lang: ScriptLang
t: str?             # time range, e.g. "0-3"
line: str
""")
S("Script", """
length: str?
opening: str?
screen_ar: str?
screen_en: str?
block: str?
holds: [str]
notes: str?
lines: [ScriptLine]
""")
S("AdBrief", """
id: str
name: str
round_code: str?
state: AdState?
thumb: Media?
""")
S("ShotBrief", """
id: str
shoot_id: str
shoot_title: str
shoot_date: date?
what: str
done: bool
""")
S("HistoryItem", """
at: datetime
by: PersonRef
field: str
old: str?
new: str?
summary: str        # one plain-words line
""")
S("Move", """
to: Stage
kind: MoveKind
label: str          # button text, e.g. "Send to review"
enabled: bool
problems: [Problem] # why it is not allowed now; empty when enabled
needs: MoveNeeds    # extra input the move takes
""")
S("GateCheckItem", """
key: str            # file read banned claims ad_copy caption arabic_first jarzegypt format sell voice_en voice_ar facts type
label: str              # in the reader's language
ok: bool
detail: str?            # in the reader's language
""")
S("GateResult", """
ok: bool
version_id: str?
caption_hash: str?
checks: [GateCheckItem]
fails: [str]
""")
S("Verdict", """
id: str
piece_id: str
version_id: str?    # set for phase final
phase: VerdictPhase
verdict: VerdictLabel
sell: float?        # 1..5
pct: float?         # 0..100
conf: Conf?
judged_on: date
why: str?
stops: str?
fixes: [str]        # time-coded lines for reels, element names for statics
stale: bool
by: str
batch: str?
""")
S("RatingStats", """
n: int
avg: float
sd: float
distribution: [int]  # counts for scores 1..5, five numbers
with_comment: int
waiting: [PersonRef] # people with must_rate who have not rated
""")
S("Rating", """
score: int           # 1 Drop it, 2 Weak, 3 Okay, 4 Strong, 5 Run it
comment: str?
person: PersonRef
rated_at: datetime
""")
S("Comment", """
id: str
target_type: TargetType
target_id: str
frame: int?          # story-frame position, null for the whole version
body: str
person: PersonRef
at: datetime
""")
S("CommentResult", """
comment: Comment
comments_count: int
""")
S("RatingsResult", """
stats: RatingStats
items: [Rating]
""")
S("AssetBrief", """
id: str
title: str
kind: AssetKind
media: Media?
""")
S("VersionFile", """
position: int
lang: Lang?
media: Media
""")
S("StoryFrame", """
position: int
asset: AssetBrief
status: FrameStatus?
reason: str?
set_by: PersonRef?
set_at: datetime?
comments_count: int
overlay_text: str?       # 1.18: the line typed on the frame (baked into the clip before the system posts it)
overlay_small: str?      # 1.18: the smaller line under it
bake_key: str?           # 1.18: on a post: the key a rendered clip must be filed under; null = the frame is posted as it is
baked: Media?            # 1.18: on a post: the current rendered clip; null = none yet (or stale)
""")
S("Version", """
id: str
piece: PieceRef
version_no: int
title: str?
kind: VersionKind
files: [VersionFile]    # reel / static / carousel
frames: [StoryFrame]    # story only
is_current: bool
awaiting_review: bool    # current version of a piece In review with no outcome yet
review_outcome: ReviewOutcome?   # null | Approved | Fix
review_reason: str?
reviewed_by: PersonRef?
reviewed_at: datetime?
created_by: PersonRef?
created: datetime
modified: datetime
locked: bool
rating_open: bool
hidden: bool
ready_for_ads: bool
ad_route: AdRoute?
theme: str?
tags: [str]
rate_prompt: str?
team_note: str?
rating: RatingStats
my_rating: Rating?
comments_count: int
verdict: Verdict?       # newest final verdict of this version
post: PostBrief?        # where it will post (the dated post that carries it)
caption: str?
actions: [str]          # approve fix clear_review rate comment edit_meta
""")
S("Piece", """
+PieceSummary
route: Route?
lane: str?
batch: str?
skip_shoot_reason: str?
script: Script
own_text: str?
ad_copy: str?
note: str?
why: str?
score: str?
source_key: str?
launch: MomentRef?
parked_by: PersonRef?
parked_at: datetime?
rejected_by: str?     # additive 1.13: login or person key of who rejected it
rejected_at: datetime?   # additive 1.13
created: datetime
versions: [Version]
posts: [PostSummary]
reads: [Read]
ads: [AdBrief]
shots: [ShotBrief]
verdicts: [Verdict]
gate: GateResult?       # machine gate of the current version, null when no version
next_moves: [Move]
history: [HistoryItem]  # newest 20
history_total: int
""")
S("MomentRef", """
id: str
title: str
kind: MomentKind
effective_date: date?
""")
S("ApproveCard", """
version: Version
piece: PieceSummary
posts: [PostSummary]    # every dated post that will carry this version
caption: str?
gate: GateResult
waiting_since: datetime
position: int           # 1-based place in the feed
total: int              # cards waiting
needs_hard_yes: bool?    # launch or price-or-box post: the founder gives the hard yes
hard_yes_reason: str?   # launch price_or_box
ran_as_trial: bool?      # the piece already ran as a trial reel
for_ads: bool?          # a Paid only piece: no organic post, so no posting day
group_label: str?       # the group heading the app shows it under when for_ads (words, en or ar), else null
""")
S("RateCard", """
target_type: TargetType
version: Version?
asset: Asset?
piece: PieceSummary?
""")
S("InboxCounts", """
to_approve: int
decisions: int
ideas: int
to_rate: int
unread_notifications: int
total: int              # to_approve + decisions + ideas (what the Inbox tab badge shows)
""")
S("BoardColumn", """
stage: Stage
count: int
items: [PieceSummary]
next: str?
""")
S("Board", """
columns: [BoardColumn]
total: int
parked_count: int
rejected_count: int     # additive 1.13: the folded "Rejected · N" group; its pieces come from pieces.list(stage=Rejected)
""")
S("WeekGroup", """
person: PersonRef?      # null = nobody
team: OwnerTeam?
pieces: [PieceSummary]
posts: [PostSummary]
tasks: [Task]
shots: [ShotBrief]
""")
S("PieceListPage", """
items: [PieceSummary]
next: str?
rejected_count: int     # additive 1.13: rejected pieces the same filters would show (0 when the list is the Rejected one)
""")
S("PaidViewItem", """
piece: PieceSummary
verdict: VerdictLabel?  # the newest FINAL sell verdict of the current version
ads: int                # linked ads that spent (0 in ready and needs_fix)
figures: PaidFigures?   # in_ads: the last 7 days; ran_before: the period since 1 Nov; else null
outcome: str?           # ran_before only: scaled | stopped
last_spend: date?       # in_ads and ran_before: the newest day with spend
""")
S("PaidViewGroup", """
count: int              # the full number, whatever the items list holds (at most 200)
items: [PaidViewItem]
""")
S("PaidView", """
since: date             # 1 Nov
week_start: date        # the last 7 days start here (today and the 6 days before)
until: date             # today, Cairo
exclude_format: [str]   # the formats left out (what was asked)
ready: PaidViewGroup    # Approved or later, newest final verdict RUN, used for paid, not in ads, not rejected
in_ads: PaidViewGroup   # a linked ad spent in the last 7 days: 7-day spend, purchases, cost per purchase
ran_before: PaidViewGroup   # spent since 1 Nov but not in the last 7 days: totals and outcome
needs_fix: PaidViewGroup    # newest final verdict FIX, used for paid
""")
S("ReadyPieces", """
count: int              # the full number, whatever the items list holds (at most 200)
items: [PieceSummary]
""")
S("ReadyPosts", """
count: int
items: [PostSummary]
""")
S("ReadyView", """
ready: ReadyPieces      # stage Approved, not parked, not archived
waiting: ReadyPieces    # stage In review, not parked, not archived
next14: ReadyPosts      # posts Scheduled in the next 14 days (today included)
exclude_format: [str]   # the formats left out (what was asked)
from: date
to: date
""")
S("ThisWeek", """
week_start: date
week_end: date
groups: [WeekGroup]
""")

# --- ideas
S("Idea", """
id: str
title: str
title_ar: str?
hook: str?
format: Format?
angle: str?
source: IdeaSource
source_reference: ReferenceBrief?
flavours: [FlavourRef]
raised_by: PersonRef?   # null when Claude raised it
status: IdeaStatus
drop_reason: str?
decided_at: datetime?
kept_piece_id: str?
created: datetime
modified: datetime
actions: [str]          # keep drop edit
""")
S("IdeaKeepResult", """
idea: Idea
piece: PieceSummary
""")

# --- posts, calendar
S("PostSummary", """
id: str
title: str
piece: PieceRef?
version_id: str?
channel: Channel?
slot_time: datetime?
status: PostStatus
posting_mode: PostingMode?
platforms: [str]            # additive (switch fixes): "Instagram", "TikTok" ... the platforms this one post goes to
platform_status: map[str]   # additive: per platform, posted | by hand | failed | planned
post_state: PostState?       # additive 1.12: the one status people read, derived on the server (never Draft or Checked); absent from an older server
post_reason: str?            # additive 1.12: one short line under the chip, in the reader's language; absent from an older server
post_stage: Stage?           # additive 1.12: the piece stage while the post is being made, else null
where: PostWhere?            # additive 1.12: Feed = Instagram and TikTok; Trial reel; Story; TikTok only; null with no channel
assignee: PersonRef?
assignee_team: OwnerTeam?
thumb: Media?
caption_ready: bool
moment: MomentRef?
posted_at: datetime?
permalink: str?
waits_on: str?          # who holds it back when it cannot go out (blocked derivation)
level: Level?           # warn / stop when it needs attention
modified: datetime
""")
S("CheckItem", """
code: str               # R1..R10
severity: CheckSeverity
message: str            # in the reader's language
""")
S("Post", """
+PostSummary
caption: str?
post_how: str?
skip_reason: str?
note: str?
moment_offset_days: int?
posted_by: str?
posted_how: PostedHow?
last_error: str?
files: [Media]
frames: [StoryFrame]
version: VersionBrief?
checks: [CheckItem]
caption_problems: [Problem]   # message in the reader's language
reads: [Read]
actions: [str]          # edit move wont_post mark_posted retry reopen set_caption
""")
S("PostResult", """
post: Post
warnings: [CheckItem]
""")
S("ReadyPost", """
post: PostSummary
files: [Media]
frames: [StoryFrame]
caption: str?
post_how: str?
due_in_min: int         # minutes until the slot; negative = overdue
route: str
actions: [str]          # mark_posted wont_post frame_set
""")
S("Actual", """
id: str
platform: Platform
kind: ActualKind
ext_id: str
permalink: str?
posted_at: datetime?
caption: str?
thumb_url: str?
post_id: str?
match: ActualMatch
""")
S("DriftItem", """
post: PostSummary
actual: Actual?
minutes_late: int?
""")
S("DriftCounts", """
missing: int
unplanned: int
late: int
closed: int
""")
S("Drift", """
days: int
missing: [DriftItem]
unplanned: [Actual]
late: [DriftItem]
closed: [DriftItem]
counts: DriftCounts
""")
S("CheckRow", """
code: str
severity: CheckSeverity
message: str            # in the reader's language
post_id: str?
piece_id: str?
date: date?
time: time?
channel: Channel?
title: str?
""")
S("Checks", """
at: datetime
block: int
warn: int
items: [CheckRow]
""")
S("ShootBrief", """
id: str
title: str
shoot_date: date?
shoot_time: time?
status: ShootStatus
n_shots: int
n_done: int
""")
S("RoundBrief", """
code: str
title: str?
launch_date: date
d4_date: date
d7_date: date
n_ads: int
""")
S("CalendarChange", """
id: str
kind: ChangeKind
post: PostSummary
old_slot: datetime?     # moved: where it was
new_slot: datetime?     # moved: where it is now; added: its slot
reason: str?            # wont_post: why
by: PersonRef?
at: datetime
text: str               # one line in the reader's language (moved from X to Y, marked won't post: why ...)
""")
S("CalendarChanges", """
since: datetime
items: [CalendarChange]   # newest first, at most 200
server_time: datetime
""")
S("CalendarRange", """
from: date
to: date
posts: [PostSummary]
moments: [Moment]
shoots: [ShootBrief]
rounds: [RoundBrief]
tasks: [Task]
deleted: [str]          # ids removed since modified_since (empty on a full read)
server_time: datetime
""")

# --- shoots, tasks
S("Task", """
id: str
kind: TaskKind
text: str
assignee: PersonRef?
assignee_team: OwnerTeam?
due: date?
due_time: time?
done: bool
skipped: bool
done_by: PersonRef?
done_at: datetime?
shoot_id: str?
piece_id: str?
post_id: str?
note: str?
sort_order: float
modified: datetime
actions: [str]          # tick skip edit
""")
S("Brief", """
why: str?
frame: str?
light: str?
action: str?
sound: str?
copy: str?
avoid: str?
check: str?
takes: str?
""")
S("ShotRef", """
link_id: str
reference: ReferenceBrief
grade: Grade?
real: bool              # false for AI-made (gen-) references
""")
S("Shot", """
id: str
shoot_id: str
setup: str?
sort_order: float
what: str
len_s: float?
note: str?
ar: str?
en: str?
brief: Brief
done: bool
done_by: PersonRef?
done_at: datetime?
pieces: [PieceRef]
refs: [ShotRef]
ref_ok: bool            # a real, graded reference is linked
modified: datetime
actions: [str]          # tick note edit
""")
S("ShootSummary", """
id: str
legacy_id: str?
title: str
shoot_date: date?
shoot_time: time?
status: ShootStatus
place: str?
assignee: PersonRef?
assignee_team: OwnerTeam?
n_shots: int
n_done: int
n_no_ref: int
n_pieces: int
needs: [str]            # plain gaps, e.g. "A real reference on every shot card"
prep_total: int
prep_done: int
modified: datetime
actions: [str]          # edit share tick_shot add_shot
""")
S("Shoot", """
+ShootSummary
people: str?
kit: str?
notes: str?
footage: str?
share_enabled: bool
shots: [Shot]
prep: [Task]
pieces: [PieceRef]
""")
S("TickItem", """
shot_id: str
ok: bool
error: Problem?
""")
S("ShotTickResult", """
results: [TickItem]
shots: [Shot]           # the shots as they are now
pieces_moved: [PieceRef]  # pieces that moved to To edit because of these ticks
""")
S("ShareLink", """
url: str
token: str
message: str            # the WhatsApp text, ready to send
whatsapp_url: str       # https://wa.me/?text=...
regenerated: bool
""")
S("PrepItem", """
text: str
done: bool
""")
S("PublicPrep", """
title: str
shoot_date: date?
shoot_time: time?
place: str?
kit: str?
items: [PrepItem]
""")

# --- assets, media
S("Consent", """
status: ConsentStatus
who: str?
date: date?
scope: ConsentScope?
proof: Media?
logged_by: PersonRef?
paid_ok: bool           # Given and scope Organic and paid
""")
S("Asset", """
id: str
title: str
kind: AssetKind
media: Media?
flavour: FlavourRef?
category: AssetCategory?
tags: [str]
theme: str?
status: AssetStatus
uploaded_by: PersonRef?
used_count: int
rating: RatingStats
my_rating: Rating?
comments_count: int
rating_open: bool
hidden: bool
note: str?
source_ref: str?
consent: Consent?       # customer content only
created: datetime
modified: datetime
actions: [str]          # rate comment edit set_consent mark_used
""")
S("UploadPut", """
method: str             # PUT
url: str
headers: map[str]       # send exactly these headers
""")
S("UploadPart", """
part_no: int            # 1-based
url: str
size: int               # bytes of this part (8 MiB except the last)
""")
S("UploadBegin", """
upload_id: str
mode: UploadMode
media_kind: MediaKind
expires_at: datetime
part_size: int?         # multipart only: 8388608
put: UploadPut?         # single mode
parts: [UploadPart]     # multipart mode
""")
S("MediaGap", """
media: Media
needs_thumb: bool     # 1.19: no real thumb yet (none, or the original's own link)
needs_poster: bool    # 1.19: a video with no real poster yet; always false for an image
""")
S("DownloadLink", """
url: str
expires_at: datetime
filename: str
""")

# --- references
S("CompetitorBrief", """
key: str
name: str
""")
S("Link", """
label: str?
url: str
""")
S("MadeItem", """
version_id: str?
asset_id: str?
title: str
""")
S("Note", """
author: PersonRef
at: datetime
text: str
""")
S("ShotLink", """
link_id: str
shot_id: str?
piece_id: str?
grade: Grade?
real: bool
""")
S("ReferenceBrief", """
id: str
title: str
brand: str?
status: RefStatus
media_type: RefMedia?
src_type: RefSrcType?
image: Media?
url: str?
remake: Remake?
""")
S("Reference", """
+ReferenceBrief
competitor: CompetitorBrief?
src: str?
source_date: date?
text: str?
why: str?
take: str?
market: Market?
format_no: int?
hook_no: int?
aware: int?
persona: RefPersona?
situation: RefSituation?
layer: RefLayer?
look: RefLook?
feasibility: Feasibility?
feasibility_block: str?
feasibility_make: str?
metrics: map[float]
locked: bool
added_by: str?
links: [Link]
made: [MadeItem]
notes: [Note]
shot_links: [ShotLink]
created: datetime
modified: datetime
actions: [str]          # shortlist send_to_shoot drop note link edit set_feasibility
""")
S("Competitor", """
key: str
name: str
competitor_group: CompGroup
market: Market?
tier: Tier?
ig_handle: str?
tiktok_handle: str?
site: str?
adlib_url: str?
summary: str?
followers: int?
live_ads: int?
outliers: int?
survivors: int?
image: Media?
status: CompStatus
removed_why: str?
notes: [Note]
references_count: int
modified: datetime
actions: [str]          # remove (an active competitor) or restore (a removed one); Founder and Lead only
""")

# --- ratings roll-up (results.ratings)
S("RatingsThresholds", """
ready_avg: float        # Ready to run: average at least this (4)
drop_avg: float         # Drop or rework: average under this (3)
split_sd: float         # Team is split: spread (population sd) at least this (1.2)
split_min_n: int        # ... and at least this many ratings (2)
min_ratings: int        # ratings a piece needs for Ready to run / Drop or rework: max(1, min(3, required people))
""")
S("RatingsCounts", """
ready_to_run: int
team_split: int
drop_or_rework: int
""")
S("RatedPiece", """
piece: PieceSummary
version_id: str         # the current version the numbers are about
n: int
avg: float
sd: float
waiting: [PersonRef]    # required raters who have not rated it
""")
S("RaterProgress", """
person: PersonRef
required: bool          # must_rate
rated: int              # open pieces this person has rated
left: int               # open pieces still to rate
total: int              # open pieces
""")
S("RatingComment", """
piece: PieceSummary
version_id: str
person: PersonRef
score: int
comment: str
at: datetime
""")
S("RatingsRollup", """
open_count: int         # open pieces: current versions open to rate, piece past Script
fully_rated: int        # open pieces rated by every required person
required_count: int
ratings_count: int      # every version rating, open or not
comments_count: int
thresholds: RatingsThresholds
counts: RatingsCounts   # the full size of the three lists (each list shows at most 25)
ready_to_run: [RatedPiece]
team_split: [RatedPiece]
drop_or_rework: [RatedPiece]
progress: [RaterProgress]   # required people first
latest_comments: [RatingComment]   # newest first, at most 60
""")

# --- paid
S("AdNumbers", """
window_start: date
window_end: date
spend: int              # EGP
impressions: int
reach: int
purchases: int
purchase_value: int     # EGP
cpa: int?               # EGP per purchase, null with 0 purchases
ctr: float?             # percent
frequency: float?
hold3: float?           # percent, diagnostic only
""")
S("AdWindows", """
d4: date?
d7: date?
""")
S("AdHint", """
text: str               # what the rules say about this ad now
level: Level
""")
S("Ad", """
id: str
name: str
piece: PieceRef?
version: VersionBrief?
round_code: str?
adset: str?
social_ad_id: str?      # the synced Meta ad, null until matched
meta_ad_id: str?
state: AdState?         # null = Not set
state_label: str
queue_rank: int?        # set while state is Queued
queue_note: str?
cbo_on: date?
state_set_at: datetime?
headline_ar: str?
headline_en: str?
primary_text: str?
thumb: Media?
numbers: AdNumbers?
windows: AdWindows
read_due: ReadWindow?
hint: AdHint?
note: str?
modified: datetime
actions: [str]          # set_state queue_remove
""")
S("Round", """
code: str
title: str?
launch_date: date
d4_date: date
d7_date: date
assignee: PersonRef?
note: str?
ads: [Ad]
state_counts: map[int]
modified: datetime
actions: [str]
""")
S("PaidDue", """
kind: PaidDueKind
title: str
why: str
due_date: date
level: Level
route: str
ad_id: str?
round_code: str?
""")
S("QueueItem", """
ad_id: str              # the Studio Ad row in state Queued
version: VersionBrief
piece: PieceSummary
queue_rank: int         # 1 = first
queue_note: str?
ready_for_ads: bool
queued_by: PersonRef?   # owner of the row
queued_at: datetime     # creation of the row
actions: [str]          # remove move
""")
S("PaidQueue", """
items: [QueueItem]
""")
S("PaidOverview", """
as_of: datetime         # last Meta sync
rounds: [RoundBrief]
due: [PaidDue]
queue: [QueueItem]
stop_signs: [Signal]
""")

S("PaidFigures", """
spend: int              # EGP
purchases: int
purchase_value: int     # EGP
cpa: int?               # EGP per purchase, null with 0 purchases
roas: float?            # purchase value / spend, null with 0 spend
""")
S("PaidAssetRef", """
id: str                 # Studio Asset id (the Library opens it by this id)
title: str
kind: AssetKind
thumb_url: str?         # the file's picture, null when it has none
""")
S("PaidCreative", """
piece: PieceRef?        # the Studio piece this ad is; null when none matched
matched_by: PieceMatch  # post = Social Post link, plan = Studio Ad link, media = same Instagram media, map = the reviewed evidence map, name = cx-/PC- id in the ad name, creative = same Meta creative as a linked ad, asset = the Library file (no piece), none
asset: PaidAssetRef?    # the Library file this ad is, only when the ad has no piece; null otherwise
thumb_url: str?         # the piece's picture, else the Library file's picture (thumb_source asset), else the Meta ad's thumbnail, else null
thumb_source: ThumbSource
""")
S("PaidAdResult", """
id: str                 # the Meta ad id
name: str
creative: PaidCreative
creative_type: str?     # as Meta reports it: video, share, image
run: AdRun
outcome: AdOutcome
first_spend: date?
last_spend: date?
figures: PaidFigures    # the period, summed from the daily rows
from_lifetime: bool     # true when the ad has no daily rows and figures are its lifetime totals
hook3: float?           # percent, diagnostic only
hold: float?            # percent, diagnostic only
line: CppLine?          # cost per purchase against the winner line; null with 0 purchases
""")
S("PaidCampaign", """
name: str
kind: CampaignKind
run: AdRun
last_spend: date?
figures: PaidFigures
ads: [PaidAdResult]     # ads that spent in the period, most spend first
""")
S("PaidResults", """
since: date
until: date             # today, Cairo
data_until: date?       # the newest day with numbers
week_start: date        # the last 7 days start here (today and the 6 days before)
winner_line: int?       # rule winner_max_cpp, EGP per purchase
totals: PaidFigures     # the period
week: PaidFigures       # the last 7 days, whatever `since` is
campaigns: [PaidCampaign]   # most recent spend first
""")
# --- results
S("Read", """
post_id: str
piece_id: str
bucket: ReadBucket
opens_on: date
due: bool               # window open and not filed
filed: bool
reach: int?
views: int?
shares: int?
saves: int?
likes: int?
comments_count: int?
avg_watch_s: float?     # derived: avg_watch_time_ms / 1000
total_watch_s: float?   # derived: total_watch_time_ms / 1000
skip_rate: float?       # percent
shares_per_reach: float?  # percent
fb_reach: int?
fb_views: int?
hold3_pct: float?
sends: int?
reel_len_s: float?
source: ReadSource?
entered_by: str?
pulled_at: datetime?
missing: [str]          # fields the API could not give and a person may add
""")
S("ScorecardNumber", """
key: str
label: str
value: float?
unit: str
line: float?            # the rule line it is judged against
ok: bool?               # null = no line to judge by
source: ScoreSource
""")
S("ScorecardGate", """
key: str
label: str
ok: bool
detail: str?
""")
S("ScorecardLine", """
label: str
value: str?
source: ScoreSource
by: PersonRef?
at: datetime?
""")
S("Scorecard", """
id: str
week_start: date        # a Sunday
week_end: date
status: ScorecardStatus
numbers: [ScorecardNumber]
gates: [ScorecardGate]
gates_held_weeks: int
lines: [ScorecardLine]
review_notes: str?
actions_agreed: str?
reviewed_by: PersonRef?
reviewed_at: datetime?
modified: datetime
actions: [str]          # note add_line mark_reviewed
""")
S("PieceResult", """
piece: PieceSummary
posts: [PostSummary]
reads: [Read]
ads: [AdBrief]
best_views: int?
best_hold3: float?
""")
S("ResultGroup", """
key: str
label: str
pieces: int
posts: int
reads: int
avg_views: float?
avg_hold3: float?
ads: int
spend: int
purchases: int
""")
S("ResultSummary", """
from: date
to: date
group_by: str
groups: [ResultGroup]
""")

# --- reports, decisions, signals, notifications
S("ReportBrief", """
id: str
title: str
kind: ReportKind
report_date: date
url: str
""")
S("DecisionBrief", """
id: str
question: str
status: DecisionStatus
waiting_since: datetime
""")
S("Report", """
+ReportBrief
summary: str?
created_by: str
decisions_open: int
decisions: [DecisionBrief]
data: json?
actions: [str]
""")
S("DecisionOption", """
index: int              # 1-based, what decisions.answer takes
label: str
pros: str?
cons: str?
main_risk: str?
when_right: str?
recommended: bool
raised_by_view: ViewBy?
""")
S("Decision", """
id: str
question: str
context: str?
status: DecisionStatus
answer_kind: DecisionKind   # option: answered by option_index; text: no options, answered by text
options: [DecisionOption]
recommended_index: int?
raised_by: str
report: ReportBrief?
picked_index: int?
pick_note: str?
answer_text: str?       # text kind only, once answered
answered_by: PersonRef?
answered_at: datetime?
changed: DocRef?
waiting_since: datetime
modified: datetime
actions: [str]          # answer
""")
S("Signal", """
id: str
signal_date: date
section: SignalSection
src: str
key: str
level: SignalLevel
text: str
owner_name: str?
ids: [str]
resolved: bool
route: str?
actions: [str]          # resolve
""")
S("NotificationItem", """
id: str
event: str              # studio_<event> code
title: str
body: str?
route: str
doctype: str?
docname: str?
read: bool
created: datetime
""")
S("UnreadCount", """
unread: int
""")
S("EventInfo", """
event: str
label: str
audience: str
""")
S("NotificationPrefs", """
quiet_from: time?
quiet_to: time?
digest_enabled: bool
digest_time: time?
lang: Lang?              # v1.3: the language of the lines the server words for this person (null: English)
events: [EventInfo]     # what this person is told about, read-only
""")

# --- today
S("TodayLine", """
id: str
kind: LineKind
title: str
subtitle: str?
level: Level
due: datetime?
route: str              # exact route this line opens
thumb: Media?
ref: DocRef?
badge: str?
actions: [str]          # inline actions: tick posted approve fix open
post_state: PostState?  # additive 1.12: set on the lines of a post, null on every other line
post_reason: str?       # additive 1.12
post_stage: Stage?      # additive 1.12
where: PostWhere?       # additive 1.12
""")
S("TodayBlock", """
key: BlockKey
title: str
count: int              # total items, lines may be capped at 10
level: Level
more_route: str?        # "see all" route when lines are capped
lines: [TodayLine]
""")
S("Today", """
date: date
role: StudioRole
generated_at: datetime
counts: InboxCounts
blocks: [TodayBlock]    # already in this role's order; empty blocks omitted
viewing_as: PersonRef?  # set when a Founder or Lead asked for another person's Today (as); every line then has no actions
""")

# --- settings
S("RuleValue", """
valid_from: date
value: float
note: str?
archived: bool
""")
S("Rule", """
key: str
unit: str?
meaning: str
default_value: float
value: float            # resolved for today
value_since: date?      # valid_from of the row in force; null = the default
source: str?
values: [RuleValue]
actions: [str]          # set
""")
S("Prices", """
medium: int?            # EGP, read live from ERPNext
large: int?
""")
S("Flavour", """
id: str
name: str
status: FlavourStatus
available_from: date?
available_to: date?
item_code: str?
note: str?
keywords: [str]
prices: Prices?
sort_order: int
modified: datetime
actions: [str]          # edit
""")
S("FlavourSetResult", """
flavour: Flavour
warnings: [CheckRow]
""")
S("Claim", """
id: str
text_en: str
text_ar: str?
status: ClaimStatus
registry_ref: str?
synced_at: datetime?
""")
S("Moment", """
id: str
kind: MomentKind
title: str
date: date?
end_date: date?
effective_date: date?
parent: MomentRef?
offset_days: int?
flavour: FlavourRef?
assignee: PersonRef?
note: str?
reveal_time: time?
launch_stage: LaunchStage?
label: JarLabel?
name_rule: bool?
approved_lines: [str]
modified: datetime
actions: [str]          # edit move
""")
S("MomentSetResult", """
moment: Moment
warnings: [CheckRow]
""")
S("Person", """
key: str
full_name: str
studio_role: StudioRole
user: str?
has_login: bool
must_rate: bool
enabled: bool
sort_order: int
quiet_from: time?
quiet_to: time?
digest_enabled: bool
digest_time: time?
actions: [str]         # edit
""")
S("Options", """
lists: map[[str]]       # series, formats, uses, personas, situations, layers, levels, routes, asset_kinds, asset_categories, channels, ...
""")

# --- service results
S("IdeasBulk", """
created: [Idea]
skipped: [SkipItem]
""")
S("UpsertSummary", """
created: int
updated: int
skipped: [SkipItem]
ids: [str]              # ids of every created or updated row, in request order
""")
S("SignalsWritten", """
written: int
replaced: int
resolved: int
""")
S("DecisionAsk", """
decision: Decision
created: bool           # false when dedupe_key already existed: the existing decision is returned
""")
S("ClaimsSynced", """
created: int
updated: int
deleted: int
""")

# --------------------------------------------------------------------------- endpoints: result shape
# key = "<group>.<function>" ; value = result type (see grammar). Every key has a fixture file.
ENDPOINTS = {
    "session.me": "Me",
    "session.help_seen": "HelpSeen",
    # today
    "today.get": "Today",
    "today.tasks": "Page<Task>",
    "today.task_create": "Task",
    "today.task_update": "Task",
    "today.task_tick": "Task",
    # inbox
    "inbox.counts": "InboxCounts",
    "inbox.to_approve": "Page<ApproveCard>",
    "inbox.to_rate": "Page<RateCard>",
    # ideas
    "ideas.list": "Page<Idea>",
    "ideas.get": "Idea",
    "ideas.propose": "Idea",
    "ideas.update": "Idea",
    "ideas.keep": "IdeaKeepResult",
    "ideas.drop": "Idea",
    # pieces
    "pieces.board": "Board",
    "pieces.list": "PieceListPage",
    "pieces.this_week": "ThisWeek",
    "pieces.ready": "ReadyView",
    "pieces.get": "Piece",
    "pieces.create": "Piece",
    "pieces.update": "Piece",
    "pieces.assign": "Piece",
    "pieces.park": "Piece",
    "pieces.unpark": "Piece",
    "pieces.reject": "Piece",
    "pieces.unreject": "Piece",
    "pieces.paid_view": "PaidView",
    "pieces.move": "Piece",
    "pieces.history": "Page<HistoryItem>",
    # versions
    "versions.get": "Version",
    "versions.add": "Version",
    "versions.approve": "Version",
    "versions.fix": "Version",
    "versions.rate": "Version",
    "versions.comment": "CommentResult",
    "versions.comments": "Page<Comment>",
    "versions.ratings": "RatingsResult",
    "versions.set_meta": "Version",
    "versions.clear_review": "Version",
    # calendar
    "calendar.range": "CalendarRange",
    "calendar.changes": "CalendarChanges",
    "calendar.post_get": "Post",
    "calendar.post_set": "PostResult",
    "calendar.post_move": "PostResult",
    "calendar.post_wont_post": "Post",
    "calendar.post_mark_posted": "Post",
    "calendar.post_retry": "Post",
    "calendar.post_approve_all": "Post",
    "calendar.frame_set": "Post",
    "calendar.ready_to_post": "Page<ReadyPost>",
    "calendar.drift": "Drift",
    "calendar.actual_match": "Actual",
    "calendar.actual_ignore": "Actual",
    "calendar.checks": "Checks",
    # shoots
    "shoots.list": "Sync<ShootSummary>",
    "shoots.get": "Shoot",
    "shoots.sync": "Sync<Shoot>",
    "shoots.create": "Shoot",
    "shoots.update": "Shoot",
    "shoots.shot_set": "Shot",
    "shoots.shot_tick": "ShotTickResult",
    "shoots.shot_note": "Shot",
    "shoots.prep_tick": "Task",
    "shoots.share_link": "ShareLink",
    "shoots.public_prep": "PublicPrep",
    # assets
    "assets.list": "Page<Asset>",
    "assets.get": "Asset",
    "assets.create": "Asset",
    "assets.update": "Asset",
    "assets.set_consent": "Asset",
    "assets.mark_used": "Asset",
    "assets.rate": "Asset",
    "assets.comment": "CommentResult",
    # media
    "media.begin_upload": "UploadBegin",
    "media.complete_upload": "Media",
    "media.abort_upload": "Ok",
    "media.download_link": "DownloadLink",
    "media.missing_thumbs": "Page<MediaGap>",  # 1.19
    # references
    "references.list": "Page<Reference>",
    "references.get": "Reference",
    "references.create": "Reference",
    "references.update_status": "Reference",
    "references.link": "Reference",
    "references.note": "Reference",
    "references.competitors": "Page<Competitor>",
    "references.competitor_get": "Competitor",
    "references.competitor_add": "Competitor",
    "references.competitor_remove": "Competitor",
    "references.competitor_restore": "Competitor",
    "references.set_feasibility": "Reference",
    # paid
    "paid.overview": "PaidOverview",
    "paid.round_get": "Round",
    "paid.round_set": "Round",
    "paid.ad_set_state": "Ad",
    "paid.queue_add": "PaidQueue",
    "paid.queue_remove": "PaidQueue",
    "paid.queue_reorder": "PaidQueue",
    "paid.results": "PaidResults",
    # results
    "results.scorecard": "Scorecard",
    "results.scorecard_note": "Scorecard",
    "results.by_piece": "Page<PieceResult>",
    "results.summary": "ResultSummary",
    "results.read_set": "Read",
    "results.ratings": "RatingsRollup",
    # reports
    "reports.list": "Page<Report>",
    "reports.get": "Report",
    # decisions
    "decisions.list": "Page<Decision>",
    "decisions.get": "Decision",
    "decisions.answer": "Decision",
    # settings
    "settings.options": "Options",
    "settings.rules": "[Rule]",
    "settings.rule_set": "Rule",
    "settings.flavours": "[Flavour]",
    "settings.flavour_set": "FlavourSetResult",
    "settings.claims": "Page<Claim>",
    "settings.moments": "[Moment]",
    "settings.moment_set": "MomentSetResult",
    "settings.people": "[Person]",
    "settings.person_set": "Person",
    "settings.my_notifications": "NotificationPrefs",
    "settings.set_my_notifications": "NotificationPrefs",
    # notifications
    "notifications.list": "Page<NotificationItem>",
    "notifications.mark_read": "UnreadCount",
    "notifications.unread_count": "UnreadCount",
    # service
    "service.ideas_propose": "IdeasBulk",
    "service.piece_upsert": "Piece",
    "service.version_add": "Version",
    "service.verdict_add": "Verdict",
    "service.gate_attest": "GateResult",
    "service.creative_reading_set": "Ok",
    "service.post_set": "PostResult",
    "service.references_upsert": "UpsertSummary",
    "service.competitors_upsert": "UpsertSummary",
    "service.signals_write": "SignalsWritten",
    "service.report_add": "Report",
    "service.decision_ask": "DecisionAsk",
    "service.claims_sync": "ClaimsSynced",
    "service.read_file": "Read",
    "service.ad_plan_set": "Ad",
    "service.rule_set": "Rule",
    "service.shoot_upsert": "Shoot",
    "service.assets_upsert": "UpsertSummary",
    "service.task_create": "Task",
    "service.scorecard_set": "Scorecard",  # v1.1
    "service.story_frame_overlay_set": "Post",  # 1.18
    "service.story_frame_bake_set": "Post",  # 1.18
    "service.media_thumb_set": "Media",  # 1.19
}

# ==== BEGIN studio-jobs-api (additive; docs/CONTRACT_NOTE_jobs.md). Marketing repo: copy this block as it stands. ====
ENUMS.update({
    "JobPolicy": ["bot_after_preview", "founder"],
    "JobMode": ["Preview", "Apply"],
    "JobStatus": ["Done", "Failed"],
})
S("JobParam", """
name: str
type: str               # str int float bool date list (1.16: list = a JSON array, e.g. label_angle_hook rows)
required: bool
default: json?          # null when none
choices: [json]?       # null, or the list of allowed values
""")
S("Job", """
key: str
title: str
description: str
apply_policy: JobPolicy # bot_after_preview: the studio-bot may apply after a matching preview; founder: only the founder
max_items: int          # a job that finds more is previewed but never applied
params: [JobParam]
""")
S("JobRun", """
run_id: str
job: str
job_title: str
mode: JobMode
status: JobStatus
by: str                 # the login that made the call
at: datetime
params: json
counts: json
item_count: int         # found (preview) or changed (apply)
items: json             # [{id, ...}] cut at max_items
truncated: bool
apply_policy: JobPolicy
max_items: int
preview_run: str?       # on an apply: the preview that allowed it
valid_until: datetime?  # on a preview: until when an apply may use it (2 hours)
expired?: bool          # additive 1.16: on a preview, true once valid_until has passed (an apply would be refused); false on an apply
report_file: str?
error: str?
""")
ENDPOINTS.update({
    "jobs.list": "[Job]",
    "jobs.preview": "JobRun",
    "jobs.apply": "JobRun",
    "jobs.runs": "Page<JobRun>",
})
# ==== END studio-jobs-api ====

# ==== BEGIN studio-requirements-api (additive; docs/CONTRACT_NOTE_requirements.md). Marketing repo: copy this block as it stands. ====
ENUMS.update({
    "RequirementField": ["persona", "situation", "layer", "level", "flavours", "title_ar", "script", "caption"],
    "RequirementMode": ["Warn", "Block"],
    "RequirementScope": ["From this stage on", "Only entering this stage"],
})
S("Requirement", """
id: str
from_stage: Stage       # required from this stage and every later one
format: str?            # null = every format
use: str?               # null = every use
field: RequirementField
scope: RequirementScope # From this stage on: that stage and every later one; Only entering this stage: the move into it only
mode: RequirementMode   # Warn shows on Today; Block also refuses the move and an edit that empties the field
valid_from: date
note: str?
archived: bool
""")
ENDPOINTS.update({
    "settings.requirements": "[Requirement]",
    "settings.requirement_set": "Requirement",
    "service.requirement_set": "Requirement",
})
# ==== END studio-requirements-api ====

# ==== BEGIN studio-bot-reject-api (additive, proposed 1.20; docs/CONTRACT_NOTE_bot_reject.md). Marketing repo: copy this block as it stands. ====
ENDPOINTS.update({
    "service.piece_reject": "Piece",  # V only; reason stored as "Claude: <reason>"; never Scheduled/Posted/Read or a live post
})
# ==== END studio-bot-reject-api ====

# Fixtures that are not endpoint results: file -> type
EXTRA_FIXTURES = {
    "errors.json": "map[ErrorExample]",
    "me.founder.json": "Me",
    "me.lead.json": "Me",
    "me.creator.json": "Me",
    "me.story.json": "Me",
    "push.payloads.json": "[PushExample]",
}
S("ErrorBody", """
code: ErrorCode
message: str
field: str?
problems: [Problem]?
current: json?
""")
S("ErrorEnvelope", """
error: ErrorBody
""")
S("ErrorExample", """
http_status: int
frappe_exception: str
body: ErrorEnvelope
""")
S("PushPayload", """
type: str               # studio_<event>
route: str
notification_id: str
title: str
body: str
doctype: str            # empty string when none (push data values are strings)
docname: str
""")
S("PushExample", """
event: str
audience: str
payload: PushPayload
""")

# =============================================================================================
# BEGIN v1.14 (restructure C, Drop 1): additive. Review queue, Library, derived fields. Kept in one block so a merge with
# the language drop (Drop 3) touches other lines. A field written ``name?: Type`` is an OPTIONAL KEY: a fixture of an older
# server may leave the key out, a current server always sends it (the checker below allows both).
# =============================================================================================
ENUMS.update({
    "WaitingFor": ["founder", "creator", "ali"],   # ali is reserved: no table records his test-batch yes, so it is never sent in 1.14
    "UseLane": ["organic", "paid", "both"],
    "ReviewQueueKey": ["approve", "decisions", "ideas", "rate"],
    "ReviewKind": ["version", "decision", "idea", "asset"],
})
SHAPES["PieceSummary"] += """
use_lane?: UseLane?          # additive 1.14: organic | paid | both, from use (Feed only, Trial only, Stories only: organic; Paid only: paid; Feed + paid, Trial + paid: both); null while use is not set. Named use_lane because Piece.lane is the old production lane
waiting_for?: WaitingFor?    # additive 1.14: founder (In review, no outcome yet) | creator (sent back: To edit with outcome Fix) | null
"""
SHAPES["Version"] += """
waiting_for?: WaitingFor?    # additive 1.14: the same rule for a version (a version that is not the current one waits on nobody)
"""
SHAPES["InboxCounts"] += """
waiting_for_me?: int         # additive 1.14: the Review tab badge. Founder: to_approve + decisions + ideas. Anyone else: own pieces sent back. Never Rate
rate_open?: int              # additive 1.14: what the default Rate view lists (to_rate minus what is older than the rate_park_days rule)
"""
SHAPES["Me"] += """
features?: [str]             # additive 1.14: switches this login has; "studio_restructure" when the Studio Settings switch allows it for this person (off, founder only, everyone)
"""
S("LibraryCounts", """
all: int
posted: int
scheduled: int
in_ads: int
ran_before: int
ready: int
not_used: int
""")
SHAPES["Today"] += """
library_snapshot?: LibraryCounts   # additive 1.14: the Library chip counts with no filter (zeros when a day other than today was asked)
pipeline_counts?: map[int]         # additive 1.14: pieces per stage of the path (Idea .. Read), not archived, not Rejected; empty for another day
"""
S("UsageFlags", """
posted: bool         # a post of the piece has status Published
scheduled: bool      # a post is Scheduled or Publishing (a Draft or Checked post does not count)
in_ads: bool         # a linked Social Ad spent in the last 7 days (the in_ads group of pieces.paid_view)
ran_before: bool     # a linked ad spent since 1 Nov and none in the last 7 days
ready: bool          # stage Approved, use set and not Stories only, and not posted, scheduled or in_ads
not_used: bool       # ready, no ad ever spent, approved more than library_not_used_days (14) days ago
""")
S("LibraryRow", """
piece: PieceSummary
usage_flags: UsageFlags
unused_since: date?    # the day it was approved, while ready or not_used; else null
posted_at: datetime?   # when the newest Published post went out
""")
S("LibraryPage", """
items: [LibraryRow]
next: str?
counts: LibraryCounts  # every chip with the filters but the flag applied: pick a chip and this many show
""")
S("ReviewCounts", """
approve: int           # the founder's waiting versions (0 for anyone else)
decisions: int
ideas: int
rate: int              # what the default Rate view lists
rate_parked: int       # older than the rate_park_days rule: behind the parked filter
waiting_for_me: int    # the badge: approve + decisions + ideas for the founder; own sent-back pieces for anyone else; never rate
""")
S("ReviewRow", """
queue: ReviewQueueKey
kind: ReviewKind
id: str                # the version id, decision id, idea id or asset id
title: str
piece: PieceSummary?   # version rows
version: VersionBrief? # version rows
asset: AssetBrief?     # asset rows (Rate)
waiting_for: WaitingFor?
sell: float?           # sell score of the piece's newest verdict
verdict: VerdictLabel?
next_slot: datetime?   # the earliest dated open post of the version (approve)
waiting_since: datetime?
wait_hours: int?
for_ads: bool          # a Paid only piece: no organic post
""")
S("ReviewQueue", """
queue: ReviewQueueKey
items: [ReviewRow]
next: str?
counts: ReviewCounts
""")
S("ReviewItem", """
queue: ReviewQueueKey  # the queue the previous and next ids walk (approve or rate)
version: Version
piece: PieceSummary
posts: [PostSummary]   # every non-cancelled post that carries this version
caption: str?
verdict: Verdict?      # the newest final verdict of this version (also inside version)
gate: GateResult?      # machine gate problems of the current version; null for an older version
comments_count: int
waiting_for: WaitingFor?
waiting_since: datetime?
wait_hours: int?
next_slot: datetime?
needs_hard_yes: bool
hard_yes_reason: str?
for_ads: bool
position: int?         # 1-based place in the queue; null when the version is not in it
total: int
prev_id: str?
next_id: str?
""")
S("RateDeferred", """
version_id: str
deferred: bool         # true after rate_defer, false after undo
""")
ENDPOINTS.update({
    "review.queue": "ReviewQueue",
    "review.item": "ReviewItem",
    "pieces.library": "LibraryPage",
    "versions.rate_defer": "RateDeferred",
})
# =============================================================================================
# END v1.14
# =============================================================================================

# --------------------------------------------------------------------------- parser + checker
SCALARS = {"str", "id", "int", "float", "bool", "date", "datetime", "time", "json"}
RE_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# >>> restructure-c drop 3 (language data, contract 1.14): additive fields, written as optional keys like the Drop 1 block; keep this block in one place
SHAPES["Version"] += """
langs?: str?               # additive 1.14: ar | en | ar+en, derived from the file rows (null when no file has a language)
lang?: str?                # additive 1.14: ar | en when this version is one language of a variant group
variant_group?: str?       # additive 1.14: set by the service; versions of one piece that are one creative in two languages share it
siblings?: [str]           # additive 1.14: the other version ids of the same variant group (empty when none)
"""
SHAPES["PostSummary"] += """
lang?: str                # additive 1.14: ar | en | both (the language of the caption), default both
caption_ar?: str?          # additive 1.14: the Arabic part of the caption
caption_en?: str?          # additive 1.14: the English part of the caption; caption stays Arabic, a blank line, English
"""
# <<< restructure-c drop 3


# =============================================================================================
# BEGIN v1.15 (paid cycle): additive. Ali's call on a ready creative, results on the creative, variation and remake,
# what is winning. Optional keys (``name?``) as in the 1.14 block. Spec: systems/studio-rebuild/PAID_CYCLE_CONTRACT.md.
# =============================================================================================
ENUMS["WaitingFor"] = ["founder", "creator", "maker", "ali"]   # additive 1.15: maker = Ali asked for an edit, so its maker (creator or Claude) waits
ENUMS["ErrorCode"] = ENUMS["ErrorCode"] + ["NOT_FOR_ADS", "REASON_REQUIRED", "REMAKE_FROM_ORIGINAL"]
ENUMS.update({
    "AdDecide": ["take", "refuse", "ask_edit"],          # the creative_decide param
    "AdDecision": ["taken", "refused", "edit_asked"],    # what is stored on the piece
    "PaidVerdict": ["winner", "one_more", "off", "too_early"],
    "PieceOrigin": ["new", "variation", "remake"],
    "WinningBy": ["angle", "hook", "format", "flavour", "persona", "origin"],
})
S("AdDecisionInfo", """
decision: AdDecision
reason: str?           # required for refused and edit_asked; optional for taken
by: PersonRef?
at: datetime?
""")
S("PaidResult", """
ads_count: int         # linked Meta ads that spent
spend: int             # EGP
purchases: int
cost_per_purchase: int?   # null with no purchase
first_ran: date?
last_ran: date?
in_ads_now: bool       # a linked ad spent in the last 7 days
verdict: PaidVerdict   # read from the live rule table (winner line, one-more-round line, off line, minimum spend)
verdict_line: str      # the rule in words, e.g. 7+ purchases at 150 EGP or less
""")
S("VariationBrief", """
id: str
title: str
stage: Stage
format: Format
""")
SHAPES["PieceSummary"] += """
ad_decision?: AdDecisionInfo?   # additive 1.15: Ali's call on the creative; null while none
paid_result?: PaidResult?       # additive 1.15: null = never ran. Present on pieces.get, pieces.library, pieces.paid_view, review.queue, review.item, inbox.to_approve; left out elsewhere
origin?: PieceOrigin?           # additive 1.15: how the piece began (always sent; an older piece is new)
parent_piece?: str?             # additive 1.15: the piece a variation was made from
reference?: str?                # additive 1.15: the reference a remake was made from
why_it_won?: str?               # additive 1.15: why the competitor original worked (remakes)
angle?: str?                    # additive 1.15: optional label (the ad-creative hook angles)
hook?: str?                     # additive 1.15: optional label (one of the 12 hook types)
"""
SHAPES["Piece"] += """
variations?: [VariationBrief]   # additive 1.15: the pieces made as variations of this one
"""
SHAPES["UsageFlags"] += """
refused?: bool        # additive 1.15: Ali refused the creative for ads (the Library chip "Refused for ads")
"""
SHAPES["LibraryCounts"] += """
refused?: int         # additive 1.15
"""
S("LinkHealth", """
ads_total: int        # Meta ads that spent in the last 60 days
ads_linked: int       # of those, ads that carry a piece
unlinked: [str]       # ad names with no piece id (biggest spend first, at most 200)
""")
S("WinningTop", """
piece_id: str
title: str
thumb: str?
cost_per_purchase: int
""")
S("WinningGroup", """
key: str
label: str
pieces: int           # pieces with ad spend in the window
spend: int
purchases: int
cost_per_purchase: int?
winners: int          # pieces whose numbers of the window pass the winner rule
top_pieces: [WinningTop]   # at most 3, cheapest cost per purchase first, pieces with a purchase only
""")
S("Winning", """
days: int
by: WinningBy
since: date
until: date
groups: [WinningGroup]    # groups with spend, cheapest cost per purchase first
""")
ENDPOINTS.update({
    "paid.creative_decide": "Piece",
    "pieces.variation_from": "Piece",
    "references.remake": "Piece",
    "results.link_health": "LinkHealth",
    "results.winning": "Winning",
})
# =============================================================================================
# END v1.15
# =============================================================================================


# ==== BEGIN studio-campaigns-api (additive, proposed 1.22; docs/CONTRACT_NOTE_campaigns.md). Marketing repo: copy this block as it stands. ====
# One Campaign per shoot topic (a launch, a tease, a shoot batch, a series season); every new piece belongs to one.
# New group ``campaigns`` (list, get, topics, create, update, close, reopen); new optional keys on the piece and version
# shapes (``name?`` as in the 1.14 and 1.15 blocks). Spec: systems/studio-rebuild/CAMPAIGNS_SPEC.md.
ENUMS["StudioCampaignKind"] = ["Launch", "Tease", "Shoot batch", "Series season", "Seasonal", "One-offs"]
ENUMS["StudioCampaignStatus"] = ["Making", "In review", "Ready", "Live", "Done"]
S("CampaignTotals", """
pieces: int         # pieces in play: not rejected and not marked Not used
approved: int
waiting: int        # current version In review, waiting for the founder
posted: int
in_ads: int
not_used: int       # marked "Campaign closed: not used" plus the Library's Not used
idea_groups: int    # distinct idea_group values among the pieces in play
""")
S("CampaignShoot", """
id: str
title: str
shoot_date: date?
""")
S("CampaignVersion", """
id: str
number: int
round: int?          # the campaign round the version was made in; null for a piece with no campaign
thumb: Media?
outcome: ReviewOutcome?   # null while it waits | Approved | Fix
""")
S("CampaignSell", """
score: float?
verdict: VerdictLabel
""")
S("CampaignPiece", """
id: str
title: str
format: Format
flavour: FlavourRef?      # the piece's first flavour
idea_group: str?          # the idea a hook belongs to, e.g. "Pour reveal"
hook: str?                # h1, h2, h3 (Studio Piece.hook_no; the piece's own ``hook`` stays the hook-type label)
stage: Stage
use: Use?
parked: str?              # reason; null = not parked
rejected: str?
current_version: CampaignVersion?
waiting: bool             # current version In review with no outcome yet
posted: bool
in_ads: bool
sell: CampaignSell?       # newest verdict of the piece; null = never judged
""")
S("CampaignRow", """
id: str
title: str                # built by the server: <topic> · <kind> · <Mon YYYY>
topic: str
kind: StudioCampaignKind
month: date?
flavour: FlavourRef?
launch: MomentRef?
launch_date: date?
no_date: bool             # on hold with no date: a launch with no date, or a Launch / Tease campaign with no launch
status: StudioCampaignStatus    # derived: Done | In review | Making | Live | Ready
closed: bool
owner: PersonRef?
drive_folder: str?
current_round: int
last_activity: datetime?
totals: CampaignTotals
cover_thumb: Media?       # the picture of the newest version
""")
S("Campaign", """
+CampaignRow
note: str?
shoots: [CampaignShoot]
rounds: [int]             # 1..current_round
pieces: [CampaignPiece]   # every piece that is not archived, grouped by idea_group then hook
""")
S("CampaignList", """
items: [CampaignRow]      # newest activity first
next_cursor: str?
""")
S("CampaignTopics", """
topics: [str]             # the controlled list: flavours, the series, Brand, One-offs
kinds: [StudioCampaignKind]
""")
S("CampaignSimilar", """
similar: [CampaignRow]    # campaigns.create answer when an open campaign with the same topic and kind exists and confirm_new is not set; nothing was created
""")
SHAPES["PieceSummary"] += """
campaign?: str?           # additive 1.22: the Studio Campaign id; null on a piece made before campaigns
campaign_title?: str?     # additive 1.22
idea_group?: str?         # additive 1.22: the idea a hook belongs to
hook_no?: str?            # additive 1.22: h1, h2, h3 (``hook`` stays the hook-type label of 1.15)
"""
SHAPES["VersionBrief"] += """
round?: int?              # additive 1.22: the campaign round the version was made in
"""
SHAPES["Version"] += """
round?: int?              # additive 1.22
"""
ENDPOINTS.update({
    "campaigns.list": "CampaignList",
    "campaigns.get": "Campaign",
    "campaigns.topics": "CampaignTopics",
    "campaigns.create": "Campaign",     # or CampaignSimilar (fixture campaigns.create.similar.json)
    "campaigns.update": "Campaign",
    "campaigns.close": "Campaign",
    "campaigns.reopen": "Campaign",
})
# A variant fixture <group>.<fn>.<variant>.json is checked against its endpoint's type unless it is listed here.
VARIANT_TYPES = {"campaigns.create.similar": "CampaignSimilar"}
# ==== END studio-campaigns-api ====


# ==== BEGIN studio-review-open (additive, proposed 1.23; docs/CONTRACT_NOTE_review_open.md). Marketing repo: copy this block as it stands. ====
# Review is open, Approve stays guarded (founder, 21 Dec 2026): a piece enters In review with only a version; the sell
# verdict and the machine gate are checked when the founder approves. The review item and the to-approve rows say why
# Approve is off, with the same check Approve runs.
S("ApproveProblem", """
code: str              # waiting_for_judge | gate_sell | gate_<key> | not_in_review | not_current | archived | parked
line: str              # the reason in the caller's language (EN or AR)
""")
SHAPES["ReviewRow"] += """
approve_problems?: [ApproveProblem]   # additive 1.23: approve rows; empty = Approve is allowed
judged?: bool                          # additive 1.23: a final, not stale verdict exists for the current version
"""
SHAPES["ReviewItem"] += """
approve_problems?: [ApproveProblem]   # additive 1.23: empty = Approve is allowed
judged?: bool                          # additive 1.23
"""
SHAPES["ApproveCard"] += """
approve_problems?: [ApproveProblem]   # additive 1.23
judged?: bool                          # additive 1.23
"""
# ==== END studio-review-open ====


RE_DT = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?[+-]\d{2}:\d{2}$")
RE_TIME = re.compile(r"^\d{2}:\d{2}(:\d{2})?$")


def parse_shape(name, _seen=None):
    """Return ordered list of (field, typeexpr, note) with includes resolved."""
    out = []
    for raw in SHAPES[name].splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("+"):
            out.extend(parse_shape(line[1:].strip()))
            continue
        note = ""
        if "#" in line:
            line, note = line.split("#", 1)
            note = note.strip()
        field, typ = line.split(":", 1)
        out.append((field.strip(), typ.strip(), note))
    return out


def type_ok(value, typ, path, errs):
    nullable = typ.endswith("?")
    if nullable:
        typ = typ[:-1]
        if value is None:
            return
    if value is None:
        errs.append(f"{path}: null not allowed for {typ}")
        return
    m = re.match(r"^(Page|Sync)<(.+)>$", typ)
    if m:
        if not isinstance(value, dict):
            errs.append(f"{path}: expected object for {typ}")
            return
        want = {"items", "next"} | ({"deleted", "server_time"} if m.group(1) == "Sync" else set())
        for k in want - set(value):
            errs.append(f"{path}: missing key {k}")
        for k in set(value) - want:
            errs.append(f"{path}: unexpected key {k}")
        if isinstance(value.get("items"), list):
            for i, it in enumerate(value["items"]):
                type_ok(it, m.group(2), f"{path}.items[{i}]", errs)
        else:
            errs.append(f"{path}.items: expected list")
        type_ok(value.get("next"), "str?", f"{path}.next", errs)
        if m.group(1) == "Sync":
            type_ok(value.get("deleted"), "[str]", f"{path}.deleted", errs)
            type_ok(value.get("server_time"), "datetime", f"{path}.server_time", errs)
        return
    if typ.startswith("[") and typ.endswith("]"):
        if not isinstance(value, list):
            errs.append(f"{path}: expected list")
            return
        for i, it in enumerate(value):
            type_ok(it, typ[1:-1], f"{path}[{i}]", errs)
        return
    if typ.startswith("map[") and typ.endswith("]"):
        if not isinstance(value, dict):
            errs.append(f"{path}: expected object")
            return
        for k, v in value.items():
            type_ok(v, typ[4:-1], f"{path}.{k}", errs)
        return
    if typ in ENUMS:
        if value not in ENUMS[typ]:
            errs.append(f"{path}: {value!r} not in {typ} {ENUMS[typ]}")
        return
    if typ in SCALARS:
        ok = {
            "str": isinstance(value, str), "id": isinstance(value, str),
            "int": isinstance(value, int) and not isinstance(value, bool),
            "float": isinstance(value, (int, float)) and not isinstance(value, bool),
            "bool": isinstance(value, bool),
            "date": isinstance(value, str) and bool(RE_DATE.match(value)),
            "datetime": isinstance(value, str) and bool(RE_DT.match(value)),
            "time": isinstance(value, str) and bool(RE_TIME.match(value)),
            "json": True,
        }[typ]
        if not ok:
            errs.append(f"{path}: {value!r} is not a {typ}")
        return
    if typ in SHAPES:
        if not isinstance(value, dict):
            errs.append(f"{path}: expected object for {typ}")
            return
        fields = parse_shape(typ)
        names = {f.rstrip("?") for f, _, _ in fields}  # v1.14: ``name?`` is an optional key
        for f, t, _ in fields:
            optional = f.endswith("?")
            f = f.rstrip("?")
            if f not in value:
                if not optional:
                    errs.append(f"{path}: missing key {f} ({typ})")
            else:
                type_ok(value[f], t, f"{path}.{f}", errs)
        for k in set(value) - names:
            errs.append(f"{path}: unexpected key {k} ({typ})")
        return
    errs.append(f"{path}: unknown type {typ}")


def skeleton(typ):
    """A complete default value for a type, used by the fixture builder."""
    if typ.endswith("?"):
        return None
    m = re.match(r"^(Page|Sync)<(.+)>$", typ)
    if m:
        d = {"items": [], "next": None}
        if m.group(1) == "Sync":
            d.update({"deleted": [], "server_time": "2026-11-25T14:05:00+02:00"})
        return d
    if typ.startswith("["):
        return []
    if typ.startswith("map["):
        return {}
    if typ in ENUMS:
        return ENUMS[typ][0]
    if typ in SHAPES:
        return {f.rstrip("?"): skeleton(t) for f, t, _ in parse_shape(typ)}  # v1.14: optional keys are in the skeleton too
    return {"str": "", "id": "", "int": 0, "float": 0.0, "bool": False, "date": "2026-11-25",
            "datetime": "2026-11-25T14:05:00+02:00", "time": "09:00", "json": None}[typ]


def main(base=None):
    base = Path(base) if base else Path(__file__).resolve().parent / "fixtures"
    errors = 0
    seen = set()
    for fx in sorted(base.glob("*.json")):
        try:
            data = json.loads(fx.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            print(f"FAIL {fx.name}: does not parse: {e}")
            errors += 1
            continue
        key = fx.stem
        if key not in ENDPOINTS and fx.name not in EXTRA_FIXTURES:
            key = ".".join(key.split(".")[:2])  # variants: <group>.<fn>.<variant>.json
        typ = EXTRA_FIXTURES.get(fx.name) or VARIANT_TYPES.get(fx.stem) or ENDPOINTS.get(key)
        if fx.name == "errors.json":
            typ = "map[ErrorExample]"
        if fx.name == "push.payloads.json":
            typ = "[PushExample]"
        if typ is None:
            print(f"FAIL {fx.name}: no shape registered")
            errors += 1
            continue
        seen.add(fx.name if fx.name in EXTRA_FIXTURES else key + ".json")
        errs = []
        type_ok(data, typ, key, errs)
        if errs:
            errors += 1
            print(f"FAIL {fx.name} ({typ}):")
            for e in errs[:8]:
                print("   ", e)
        else:
            print(f"ok   {fx.name} ({typ})")
    missing = [k for k in ENDPOINTS if f"{k}.json" not in seen]
    for k in missing:
        print(f"FAIL {k}.json: missing fixture")
        errors += 1
    for need in EXTRA_FIXTURES:
        if need not in seen:
            print(f"FAIL {need}: missing fixture")
            errors += 1
    # every shape referenced must exist
    for name in SHAPES:
        for f, t, _ in parse_shape(name):
            base_t = re.sub(r"[\[\]?]|map|Page<|Sync<|>", " ", t).split()
            for tok in base_t:
                if tok not in SCALARS and tok not in ENUMS and tok not in SHAPES:
                    print(f"FAIL shape {name}.{f}: unknown type {tok}")
                    errors += 1
    print(f"\n{len(seen)} fixtures checked, {len(ENDPOINTS)} endpoints, {len(SHAPES)} shapes, {errors} problem(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else None))
