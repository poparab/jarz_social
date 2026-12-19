# Contract (additive): Studio Requirement, required piece data by stage

Branch `studio/required-fields`. `CONTRACT_VERSION` stays `1.19`; every change is additive (a block `studio-requirements-api` in the vendored `check_fixtures.py`: copy it as it stands into the marketing repo contract). Founder decision, 19 Dec 2026: the data a piece must carry is a table the founder and the bot can change through the API, not code.

## The table

DocType `Studio Requirement` (module Jarz Studio; Founder and System Manager write, Lead and Service read; never deleted, `archived` instead; only the Founder rewrites a saved row). A row: `from_stage`, `format` (null = all), `use` (null = all), `field`, `mode` (`Warn` | `Block`), `valid_from`, `note`, `archived`.

A row applies to its stage and every later stage. Never asked of: a parked, Rejected or archived piece, and `flavours` of a piece with `no_flavour`.

Fields and what they mean:

| field | missing when |
|---|---|
| `persona`, `situation`, `layer` | blank |
| `level` | blank or 0 |
| `flavours` | no flavour row (not asked when `no_flavour`) |
| `title_ar` | blank |
| `script` | no script opening and no script line |
| `caption` | no live post of the piece has a caption (a Paid only piece with no organic post: no ad copy). Judged where the posts are known (the gate, the daily check), never on an edit |

Seed (`jarz_studio/seed/requirements.json`, added by `after_migrate`, never overwrites): persona, situation, layer, level, flavours at Script, `Block`, valid from 2026-12-19. This is exactly the old Idea to Script check. `format` and `use` stay required for the move into Script as structure.

## What it changes

- Moves: moving forward into stage S is refused while a Block row active at S (or earlier) is unmet. Label fields still arrive as one problem, code `labels_missing`; any other field is its own problem, code `requirement_missing`, with an extra `field` key. `Warn` rows never refuse. A move back is not gated. With no table rows (never migrated or seeded) the seed rows apply, so a release is safe before its migrate.
- `pieces.update` / `service.piece_upsert`: refuses an edit that EMPTIES a field that is Block-required at the piece's stage (VALIDATION). An edit that leaves an old gap alone passes ("never make it worse"). `pieces.create` starts at Idea, so only Idea Block rows apply.
- Titles: a title or Arabic title (pieces create and update) and a version title (`versions.add`) that shows Lotus or a delayed launch (Carrot Cheesecake, Apple Pie Crumble, Hot chocolate cups, Cookie Jar) is refused, VALIDATION on `title`. The pattern lives in `services/studio/blocked_terms.py`; the restore job reads the same one.
- Daily check `completeness_check` (07:50 Cairo, Shadow-safe): one `jobs-completeness` signal a day with the count per field, and one per piece at In review, Approved or Scheduled; both Warn and Block rows count; resolved when fixed. Shown on Today warnings for managers.
- Data job `restore_archived` is now `bot_after_preview` (was `founder`).

## Endpoints (new)

- `settings.requirements` (Lead and above, and the bot): `[Requirement]`, archived rows included.
- `settings.requirement_set` (Founder) and `service.requirement_set` (studio-bot): add a row (`from_stage`, `field`, `mode`, `valid_from` needed; `format`, `use`, `note` optional), or give `requirement_id` with `archived` and/or `note` to archive, un-archive or annotate. A saved row's stage, format, use, field, mode and date are never rewritten here: archive it and add a new one. A second active row for one stage, format, use and field is VALIDATION. Returns the `Requirement`.

`Requirement`: `id, from_stage, format?, use?, field, mode, valid_from, note?, archived`. (The request and response key is `from_stage`, not `stage`: no service function may take a `stage` argument.)

## Release steps

`bench migrate` (new DocType; `after_migrate` seeds the five rows). No patch. Scheduler restart picks up the new cron line.
