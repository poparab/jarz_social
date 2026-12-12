# Contract note: data fixes (branch studio/data-fixes), contract 1.17

## Changelog row (section 7 and "Changes in v1.17")

1.17, 2026-12-12: new registered data job `rename_flavour` (founder apply, cap 500; params `flavour_id`, `new_name`, `replace_titles` default false). Preview items: the flavour (`kind: flavour`), version titles (`kind: version_title`, `changes` filled when `replace_titles`), and piece titles / script lines as mentions (`kind: piece_title`, `script_line`, empty `changes`, never written). The flavour keeps its id. Why: the founder asked "change lotus to speculoos" (12 Dec 2026); `settings.flavour_set` has no name field.

Additive only: `CONTRACT_VERSION` `1.17`; no shape changed (the job items are `json`).
