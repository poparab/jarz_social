# Contract note: data fixes (branch studio/data-fixes), contract 1.17

## Changelog row (section 7 and "Changes in v1.17")

1.17, 2026-12-12: new registered data job `rename_flavour` (founder apply, cap 500; params `flavour_id`, `new_name`, `replace_titles` default false). Preview items: the flavour (`kind: flavour`), version titles (`kind: version_title`, `changes` filled when `replace_titles`), and piece titles / script lines as mentions (`kind: piece_title`, `script_line`, empty `changes`, never written). The flavour keeps its id. Why: the founder asked "change lotus to speculoos" (12 Dec 2026); `settings.flavour_set` has no name field.

Additive only: `CONTRACT_VERSION` `1.17`; no shape changed (the job items are `json`).

1.17 (same version, more jobs): new registered data jobs `retire_versions` (founder apply, cap 200; params `version_ids`, optional `reason`) and `archive_pieces` (founder apply, cap 200; params `piece_ids`, `reason` needed). Both previews carry `changes` and `thumb` per item. `retire_versions` hides the version and tags it `Retired: <reason>`; `pieces.get` then leaves a hidden, Retired version out of `versions` (unless it is the piece's current version). Nothing is deleted. `archive_pieces` keeps the stage; a piece with an unpublished post or a live ad is refused; `restore_archived` reverses it.

No app change is needed: the Jobs screen renders any job's `changes` and `thumb`, and the pager reads `piece.versions`, which the server now trims.
