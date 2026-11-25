# Studio importer (`jarz_social/migrate`)

One-time import of the old Studio's SQLite export (DATA_MODEL section 13). `python -m jarz_social.migrate.plan_cli <export_dir>`
runs every transform and the pre-flight below WITHOUT Frappe and prints what a real run will do. On a site:
`import_sqlite.run(export_dir, dry_run=True, legacy_media_prefix=...)`.

## What a run does

1. `transform.build_all` turns the export into plain DocType-shaped documents (no Frappe).
2. `preflight.run` applies the audited controller rules as pure checks. A document that fails is NOT inserted and is listed
   with its legacy id and reason (`not_imported` in the run report, "LEFT OUT" in the plan). Nothing is found out by an exception.
3. `apply_docs` writes the kept documents under `frappe.flags.in_import_studio`, in dependency order, as Administrator.
4. A document is found by its `legacy_id`; if there is none, by its natural key (below) and ADOPTED: its `legacy_id` is set and
   the old values are written. Insert is the last resort.
5. `post_import_pass` fills derived fields and CHECKS every piece's stage (`lifecycle.verify_stage`); it never changes one.
6. **Approval of imported posts.** A post the old Studio had approved and planned (its piece at Scheduled, the post carries the
   piece's current version whose review outcome is Approved, the post is Scheduled and posted by the system) gets, in the
   `post_import_pass`, the same three fields a real approve writes (`approval.write_stamp`): `approval_hash` is the content hash of
   what is stored, `approved_by` the old reviewer's user (else the user the import runs as), `approved_at` the old review time.
   Nothing else is stamped (a hand post, a Draft, a version not Approved, a piece not Scheduled), a post that already holds the
   stamp is not written again, and under the import flag the controller no longer sends a changed Scheduled post back to Draft
   (`needs_revert(..., importing)`); outside the flag an edit still withdraws the approval. `plan_cli` lists the posts it will stamp.

## One run is final (a second run changes nothing)

A document is settled in the run that creates it, and `verify.report` ends with `second run would change: N documents`
(a dry run on what is on the site; it must say 0; a non-zero N fails the verdict).
With `seed_dir` the line covers the import and the seed together. A field the controller fills on save (a reference's `remake`,
a decision's `waiting_since` when its page has no date) is not overwritten by an empty value from the data (`import_sqlite.DERIVED`).
The seed run's `predicted` says `update` for a row that exists ("rewritten only if different"); `predicted.against_executed`
puts it next to what the run did (`exists` = updated + skipped, `rewritten` = really changed) and says whether they agree.

- **Text is written so Frappe's save keeps every word.** Frappe sanitises a string that holds an HTML tag and DROPS the tag,
  so `<Two words>` would lose its words. `services/studio/text.py` writes such fragments with `‹ ›` (U+2039, U+203A); the
  importer applies it to every plain-text field and child row of every DocType it writes (`import_sqlite.clean_text`), except
  the fields Frappe itself does not sanitise (Code, Attach, `ignore_xss_filter`, Email, and JSON values).
- **Nullable Selects have a blank first option** (`Studio Reference.market`, `Studio Competitor.market`, `Studio Decision Option.raised_by_view`),
  so Frappe fills nothing in. `import_sqlite.DERIVED` lists fields a controller always derives (a reference's `remake`): an
  export with no value for one is not a reason to save, so a run that changes nothing saves nothing.
- **Defaults and derived values settle inside the run** (a guard for anything the schema or a controller still adds). An insert fills DocField defaults (a Select with no blank first
  option, such as a reference's `market`, takes its first option) and controllers derive fields from them (`remake`). After
  the insert the importer compares again and saves once more, so the old data (no market, no remake) is what stays. A
  save that gives a field back unchanged (a derived `remake`) is not counted as an update.
- **Done tasks.** `done_at` of a done task is the old tick time; the old table has no other stamp than `st_task.created`, so a
  done task with no tick time gets its `created` time (Cairo). Under the import flag `Studio Task` never stamps "now" or
  invents who ticked it (`shoot.task_tick_fields(..., importing=True)`).

## Posts: version, mode and missed slots

- **A post carries the last version of its piece** (`services/studio/current_version.compute_is_current`, the same pure function the
  site runs): the highest `version_no` whose tags do not start with Withdrawn or Retired. `hidden` and the Old version tag do not
  matter (they only keep a version out of the rating feed). A post that carries its version gets no `hist:` copy for it.
- **A Feed static or Feed carousel is always `By hand`**, whoever the old plan names as owner (`publish.schedule.HAND_ONLY_CHANNELS`).
  A live save of "owned by Claude, posted by hand" is refused (`post_rules.hand_posting_errors`); the importer skips it with the
  other who-does-what rules, so the owner stays as it was.
- **A system post whose slot was already past `trial_grace_h` at the moment of the export** and was never posted is imported as
  Failed with `studio_fail_kind = Missed` (no notification is sent on import; the problem `post_missed_at_export` lists each).
  "Now" is the export's own `exported` stamp (`_index.json`, UTC), never the wall clock. Future slots stay Scheduled; a hand post
  keeps whatever status the old plan gave it (a person says "posted", moves the slot or says "won't post"). A piece the old
  system had at Scheduled whose only live slot became Missed is imported at Approved (`gate.live_dated_post` ignores a Missed post).

## Natural keys (upsert, never a blind insert)

| DocType | natural key | on a match |
|---|---|---|
| Studio Rule | `rule_key` | the old dated values replace the seed's value rows; the seed's meaning, unit, source and default stay unless empty; keys only in the old data are added; keys only in the seed stay |
| Studio Flavour | `flavour_id` (then `flavour_name`) | old values written |
| Studio Claim, Competitor, Person, Reference, Round, Ad | `claim_id`, `competitor_key`, `person_key`, `reference_id`, `round_code`, `ad_name` | old values written |
| Studio Media | `s3_key` | old values written; `s3_key`, `sha256`, `bytes` are never overwritten once set (the copy job owns them) |
| Studio Actual, Rating, Creative Reading, Version | the name the app would give (`platform:id`, `target::person`, `target::read`, `piece-vN`) | old values written |

## Policy: history is imported as it happened

Under the import flag a controller skips rules about WHO did something, required notes and reasons, channel/format posting
rules and "may only happen now" rules. Structural integrity stays: a child with no parent and a link with no target are not
inserted and are listed. `skipped` = the controller honours `flags.importing()`; `pre-filtered` = `preflight` checks it and the
row is left out and listed; `enforced` = left to Frappe, nothing in the data can trip it.

Audit totals: 78 checks: 37 skipped, 40 pre-filtered, 1 enforced.
(Frappe's own required / Select / 140-character checks run in the pre-flight for every field and child row of every DocType.)

| DocType | Check | Under import |
|---|---|---|
| Studio Person | key is a slug / never changes | pre-filtered |
| Studio Person | event toggles are JSON of booleans | pre-filtered |
| Studio Person | one login belongs to one person | pre-filtered |
| Studio Person | at least one enabled Founder remains | skipped |
| Studio Person | Frappe roles synced to the login | skipped |
| Studio Flavour | id is a slug, status is one of four, dates in order | pre-filtered |
| Studio Flavour | live with a future 'Out from' date is refused | skipped |
| Studio Claim | id is a slug, status and keywords valid | pre-filtered |
| Studio Rule | dated rows: founder only, date order, no gaps (whole check) | skipped |
| Studio Moment | kind valid; launch has a flavour and a date; one launch per flavour; Hero end after start | pre-filtered |
| Studio Moment | pinned-to loop / pinned to itself | pre-filtered |
| Studio Media | kind, storage, source valid; s3 needs its key; CDN base | pre-filtered |
| Studio Media | kind and write-once fields never change | skipped |
| Studio Piece | stage is one of nine | pre-filtered |
| Studio Piece | stage cannot be typed in | skipped |
| Studio Piece | format against use (reel + Paid only ...) | skipped |
| Studio Piece | awareness level 1 to 5 | pre-filtered |
| Studio Piece | no flavour listed twice | pre-filtered |
| Studio Piece | parked by/at need a parked reason | pre-filtered |
| Studio Piece | gate waiver only on In review or later | pre-filtered |
| Studio Piece | launch is a root launch moment | pre-filtered |
| Studio Piece | flavour dates against planned posts | skipped |
| Studio Asset | customer content needs a consent record; Given needs who, date, scope, proof | pre-filtered |
| Studio Asset | only the team writes consent | skipped |
| Studio Version | belongs to a piece (parent) | pre-filtered |
| Studio Version | frames only on a story version; a story holds frames, not files | pre-filtered |
| Studio Version | kind matches the piece format | skipped |
| Studio Version | an asset fits a story frame (kind) | skipped |
| Studio Version | carousel needs 2 files, story needs a frame | skipped |
| Studio Version | Story Lead writes story versions only | skipped |
| Studio Version | added from To shoot on | skipped |
| Studio Version | review outcome value valid | pre-filtered |
| Studio Version | only the Founder reviews; Fix needs a reason; published lock | skipped |
| Studio Version | locked version cannot change | skipped |
| Studio Version | customer content placed with consent | pre-filtered |
| Studio Rating | exactly one of version / asset; the target exists (parent) | pre-filtered |
| Studio Rating | score 1 to 5 | pre-filtered |
| Studio Rating | one rating per person and target | pre-filtered |
| Studio Rating | your own rating only; the target is open to rate | skipped |
| Studio Verdict | phase, label, scores in range, confidence | pre-filtered |
| Studio Verdict | piece exists (parent); the version belongs to the piece | pre-filtered |
| Studio Verdict | a final verdict names its version | skipped |
| Studio Verdict | a FIX verdict says what to fix | skipped |
| Studio Verdict | never edited | skipped |
| Studio Gate Check | kind and key valid; hash is 12 hex; piece exists (parent) | pre-filtered |
| Studio Gate Check | a failing check needs detail | skipped |
| Studio Gate Check | never edited | skipped |
| Studio Creative Reading | exactly one target; JSON lists; label; one reading per target | pre-filtered |
| Studio Competitor | group and status valid | pre-filtered |
| Studio Competitor | removing needs a reason | skipped |
| Studio Reference | ranges, metrics JSON, made-as rows name one target | pre-filtered |
| Studio Reference | Remade needs a made-as row | skipped |
| Studio Reference | Dropped needs a note; only staff drop | skipped |
| Studio Shoot | status valid; Ready needs a date | pre-filtered |
| Studio Shoot | every shot has a brief when Ready | skipped |
| Studio Shoot | only the Founder changes the share token | skipped |
| Studio Shot | belongs to a shoot (parent); pieces listed once, each named | pre-filtered |
| Studio Shot | ticking needs a Studio Person for the login | skipped |
| Studio Ref Link | exactly one of shot / piece (the target exists); grade valid; one link per target | pre-filtered |
| Studio Ref Link | a graded link needs 'judged by' | skipped |
| Studio Task | kind todo / prep; prep needs a shoot; not both done and skipped | pre-filtered |
| Studio Round | needs a code and a launch date | pre-filtered |
| Studio Ad | queued needs a version and no round; one active ad per version | pre-filtered |
| Studio Ad | a state needs a round with a date | skipped |
| Studio Ad | version belongs to the piece | pre-filtered |
| Studio Actual | a matched actual names its post; an ignored one has none | pre-filtered |
| Studio Report | date, kind, https link, data is JSON | pre-filtered |
| Studio Decision | question, status and every option label present and valid; a pick lies inside the options | pre-filtered |
| Studio Decision | 2 to 4 options (an old decision may have none) | skipped |
| Studio Decision | answer rules: who answers, the pick, frozen fields once answered | skipped |
| Social Post | channel set; the version belongs to the piece | pre-filtered |
| Social Post | channel fits the piece format and use (TikTok, trial reel) | skipped |
| Social Post | Checked / Scheduled / Published need an Approved version | skipped |
| Social Post | a hand post needs a poster, never Claude (the importer clears team claude on a hand post) | pre-filtered |
| Social Post | a cancelled post says why | skipped |
| Social Post | pre-flight media checks; send back to Draft on change | enforced |
| Social Post | lifecycle hooks, approver mail | skipped |
| Post Results | belongs to a post (parent) | pre-filtered |
| Post Results | 72h read: post published, date window, one per post | skipped |
| Publish Log | belongs to a post (parent) | pre-filtered |

## The stage rule

A piece is Scheduled only while its plan is live: an Approved current version and a dated post of that version that will go out
(`gate.live_dated_post`): a hand-posted post whose slot is not Cancelled, or a system-posted post in status Scheduled, Publishing
or Failed. A dated post still in Draft (waiting for or failing its pre-post check), or Checked, or Cancelled leaves the piece
Approved; its "waits on" says why ("Post check failed: ..."). `services/studio/stage_rules.py` holds the pure rule; the importer's
plan, `lifecycle.restage` and the parity script use it. Imported posts keep the status the old data implies: a planned
system-posted post of a piece the old system had at Scheduled is imported Scheduled, every other planned post is a Draft
(`transform/posts.py::legacy_status`). A story task (Approved by its own rule) with frames and a hand-posted slot is Scheduled.

## Posted history

`transform/history.py` rebuilds the old `st/posted-pieces` list from the export and makes every entry a fact (see its docstring):
the real Social Post (Published, `published_at`, permalink), or a historic Published Social Post for a version the post did not
use (hand-posted, `posted_by = legacy`, a Publish Log row `legacy_posted` with the remote id, so the publisher, which only
sends Scheduled posts and checks the Publish Log, never touches it), or the Asset's `status = Used` and `used_count`.
The item field `used` carries more than that list (feed and trial use with no calendar post, Facebook links); that is carried
the same way. Paid-only use of an old ad creative is carried only when a Studio Ad of that file is imported; the rest is listed as
`used_paid_no_ad`. `plan_cli` prints "posted history: N of 101 carried".

## Rows the old Studio no longer has (prune)

The importer never deletes. Two cases leave rows behind: a fixed importer no longer plans a row an earlier run made (the surplus
`hist:` posts and their `legacy_posted` Publish Log rows), and a row was deleted or cancelled away in the old Studio between two
runs. `prune.py` removes such rows, and only those a run of the importer made and nobody has touched since.

**Stale** = a site row that carries a `legacy_id` and is not in the current plan. A row with no `legacy_id` (made in the new app by a
person or the bot) is never stale. Every importer-written DocType is covered except: `Comment` (no key; goes with its document),
`Studio Rule` (the app's own seed owns the rule keys) and `Studio Person` (accounts, roles, "one Founder must remain").

**What it never deletes** (the row stays and the report says why):

- `Studio Rating`, `Studio Verdict`, `Studio Gate Check`, whatever else is true. Ratings are never lost; the other two are append-only.
- A row a rating points at (`owns_ratings`).
- A row the importer only adopted (`adopted`), or that was saved after the import (`changed_since_import`). The importer writes one
  `Studio Import Mark` per row it creates, updates or adopts: the row's `modified` when the run ended, and whether it was adopted. Any
  later save changes `modified`, so "changed" is a comparison, not a guess from dates. A stale row with no mark was imported before
  marks existed (`no_import_mark`): it is kept unless you give `unmarked_untouched_since` (below).
- A row another document that stays still links to (`linked_from_live_documents`; the report counts the linking DocTypes). A kept stale
  row counts as a staying linker, so the chain stops at the first protected row and nothing in it is deleted.
- A row Frappe's own delete check or the DocType's `on_trash` refuses (`refused_by_frappe`, with the message). The delete is not forced.

Deletes go children first (a Publish Log before its post). Deleted rows are archived in Deleted Document, so they can be restored.

**Dry run** (the default; does every step, including the deletes, and rolls back, so it predicts exactly what a real run deletes):

```python
from jarz_social.migrate import prune
rep = prune.run(export_dir, "review/legacy-<16 hex>", seed_dir=None)   # seed_dir only if the import used one
rep["totals"]; rep["per_doctype"]["Social Post"]
```

**A real run** needs all three: `dry_run=False`, Studio Settings mode **Shadow** (it refuses in Live, dry or real), and
`confirm_site` equal to the site's name:

```python
prune.run(export_dir, prefix, seed_dir=None, dry_run=False, confirm_site=frappe.local.site)
```

Rows imported before marks existed (the staging site today) need one more statement from you: the time the last import run ended.
`unmarked_untouched_since="2026-11-25 12:00:00"` means "nothing was saved by hand after this time"; an unmarked stale row whose
`modified` is later than that is kept. Only say it if it is true.

Inside an import run: `import_sqlite.run(export_dir, dry_run=False, legacy_media_prefix=..., prune=True, confirm_site=frappe.local.site)`
prunes after the upserts and the post-import pass, in the same transaction (a dry run rolls both back); the report has a `prune` key.
Without `prune=True` the importer behaves as before. A `seed:` report or decision is judged only when `seed_dir` is given.

`verify.report` prints `stale imported rows: N (run prune)` and, where a DocType holds more rows than the plan by exactly its stale
rows, says so on that line instead of only failing. Prune is not whitelisted, not on any API, and not scheduled: console or bench only.
