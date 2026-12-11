# Contract 1.14 (additive): language data (restructure C, drop 3)

Changelog lines for `API_CONTRACT.md` section 7 (the 1.14 row is shared with drop 1; merge these into it):

| Change | Detail |
|---|---|
| `Version.langs` | `ar`, `en`, `ar+en` or null. Derived from the language of the file rows; stored on `Studio Version.langs` and kept up to date on every save. |
| `Version.lang`, `Version.variant_group`, `Version.siblings` | `lang` (`ar` / `en` / null) and `variant_group` (text / null) are set by the service; `siblings` is the list of the other version ids in the same group (empty when none). |
| `versions.add` and `service.version_add` | New optional `variant_group` (text, at most 140; a group holds versions of one piece only) and `lang` (`ar` / `en`). `langs` (parallel to `media_ids`) is unchanged. |
| `PostSummary` and `Post` | New `lang` (`ar` / `en` / `both`, default `both`), `caption_ar`, `caption_en`. `caption` is unchanged and stays what the publisher and the caption gate read. |
| `calendar.post_set` and `service.post_set` | Accept `lang`, `caption_ar`, `caption_en`. When the parts are sent, `caption` is rebuilt as Arabic, a blank line, English. When only `caption` is sent (old clients, the compat route `st/post/set`) the server splits it with the migration rule and fills the parts and `lang`. `lang` `ar` with an English caption (or `en` with an Arabic one) is refused (VALIDATION, field `lang`). |

All new request params are optional and all new response fields are additions; a 1.13 client works unchanged.

## The split rule (also the migration rule)

A caption is split into paragraphs at blank lines. A paragraph is Arabic when at least 40% of its letters are Arabic, English when at most 10% are, otherwise (or when its lines are in both languages) it is mixed. Hashtags, mentions and links carry no language; a paragraph with no letters follows the block before it. Result:

- one language: the whole text goes to `caption_ar` or `caption_en`, `lang` = `ar` or `en`;
- an Arabic block then an English block divided by exactly one blank line (`\n\n`): the parts, `lang` = `both`;
- anything else (mixed paragraph, English first, three blocks, another separator) is "needs a human split".

A split is accepted only when re-joining it (Arabic, `\n\n`, English) gives back the original text exactly, so a rebuild never changes what was approved (`content_hash` includes `caption`).

## Migration (staging first, never in `patches.txt`)

`jarz_social.patches.restructure_c.run_language` (steps A versions, B captions). Dry run is the default and writes only the report file. Fills empty fields only; `caption` is never written; the original goes to `caption_legacy` in the same write as the parts; no controller runs, so no `modified`, no state and no hash changes. Safe to run again.

    bench --site <site> execute jarz_social.patches.restructure_c.run_language --kwargs "{'dry_run': True}"

Apply (after reading the report): `--kwargs "{'dry_run': False}"`. The function returns the report path (default: the site's `private/files/restructure_c_language_<time>.json`).

## Notes

- `Social Post.studio_lang` (en / ar, which file language a bilingual static sends) is a different, older field and is untouched. Whether `lang` should drive it is open.
- Per-language caption checks: `language.caption_language_problems` exists and is tested, but is not wired into a read: the banned-word rows are loaded by the gate facts, not by `calendar.post_get`. The machine gate still checks the whole joined caption.
- `caption_problems` still asks for an Arabic first letter, so an English-only post (`lang` en) is flagged `arabic_first`. Left as it is until the founder says English-only posts are allowed.
