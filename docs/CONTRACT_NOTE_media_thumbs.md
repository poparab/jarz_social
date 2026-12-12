# Contract note: small thumbs for every Studio media (branch studio/media-thumbs, contract 1.19)

Why (Abdelrahman, 12 Dec 2026, "Yes, build A"): the Studio web app on an iPhone is killed by WebKit when tiles load full originals. A tile must always load `thumb_url` (a 480 px JPEG). Some media have none, or have the original's own link as their "thumb". This release lets the server list those files and file thumbs a job made. The server never reads or resizes a file.

## API changes (additive, `CONTRACT_VERSION` 1.18 to 1.19)

- `media.begin_upload`: new `purpose` value `thumb` (a picture only; a video is refused). Key: `review/<date>-thumb-<12 hex>/<file>`. The uploaded Studio Media row is a plain image; it is never listed as needing a thumb itself.
- New read `media.missing_thumbs(after, limit, kind)` (role V, the bot): `Page<MediaGap>`, name order, `limit` 1 to 200 (default 40), `kind` image or video. `MediaGap` = `{media: Media, needs_thumb: bool, needs_poster: bool}`. A file needs a thumb when `thumb_url` is empty OR equal to its own `url`; a video also needs a poster under the same rule. Audio never appears.
- New write `service.media_thumb_set(media_id, thumb_media_id, poster_media_id, request_id)` (role V, idempotent, returns `Media`). `thumb_media_id` / `poster_media_id` are Studio Media ids returned by an upload with purpose `thumb`; the server copies their CDN links onto the original's `thumb_url` / `poster_url`. At least one is needed; a poster is for a video only; the same picture may serve as both. It only fills gaps: a field that already has a real value is left alone, and when nothing changes the answer is `ALREADY_DONE` (with the current `Media`). Errors: `NOT_FOUND` (not an image or video), `VALIDATION` (`thumb_media_id` / `poster_media_id` missing, not an uploaded picture, poster on an image), `ALREADY_DONE`, `SHADOW_MODE`.
- Shapes: new `MediaGap`. No existing shape changes. The `Media` keys are the same; `thumb_url` is simply filled for more files.

## Which endpoints return media for tiles

Every list and tile endpoint already builds its `Media` from `wire/media.py` (`media()`), which returns `thumb_url` and `poster_url` as stored. Nothing on the server substitutes the original. The app picks which link to load; see the app list in the hand-off (Flutter paths that still load `url` in a tile).

## Renderer (marketing repo, `scripts/jobs/media_thumbs.py`)

Not part of this app. See that repo's branch `studio/media-thumbs`.

## Vendored contract

`tests/studio/contract/check_fixtures.py` bumped to 1.19 (`MediaGap`, two `ENDPOINTS` entries); fixtures `media.missing_thumbs.json` and `service.media_thumb_set.json` are new. The marketing repo's `systems/studio-rebuild/contract/` (source of truth) must get the same files.

## Release

No migrate and no schema change (the new purpose is code only). After the release the `media-thumbs` job fills the gaps, 40 files per 15 minutes by default, so a large backlog takes a while.
