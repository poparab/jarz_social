# Contract note: story clips baked by the system (branch studio/story-bake, contract 1.18)

Rule (Abdelrahman, 12 Dec 2026): the system posts every video story on Instagram; the team posts photo-only stories and every TikTok story. The Instagram API cannot type text or add a sticker, and cannot post a mix of photos and videos, so a frame that is a photo, or a video with a typed line, is rendered into its own clip first (the `story-bake` job in the review-jobs container) and the publisher posts the clip.

## API changes (additive, `CONTRACT_VERSION` 1.17 to 1.18)

- `StoryFrame` gains four keys, present on every frame (`calendar.post_get`, `calendar.frame_set`, `versions.*`, `pieces.get`, `inbox.*`, `review.item`, `paid.creative_decide`):
  - `overlay_text: str?` the line typed on the frame; `overlay_small: str?` the smaller line under it.
  - `bake_key: str?` on a post: the key a rendered clip must be filed under; `null` = the frame is posted as it is (a video with no line). On a version it is always `null`.
  - `baked: Media?` on a post: the CURRENT clip (made from this file, these lines and this renderer version); `null` = none yet, or the stored one is stale. On a version it is always `null`.
- `version_add` / `versions.add`: each entry of `frames` is an asset id (as before) or `{"asset", "overlay_text", "overlay_small"}`.
- New bot-only writes (role V, idempotent, return `Post`): `service.story_frame_overlay_set(post_id, position, overlay_text, overlay_small)` (a blank clears; a smaller line needs a main line; the same lines again is `ALREADY_DONE`; a clip made under other lines is cleared at once) and `service.story_frame_bake_set(post_id, position, media_id, bake_key)` (files the rendered clip on the Post Asset of that frame; `STALE` when `bake_key` is not the key the server computes now, `VALIDATION` when the frame needs no clip or the clip is not a 9:16 video of 60 s or less, `ALREADY_DONE` on a repeat).
- New registered data job `story_overlay_from_notes` (policy `bot_after_preview`, cap 200; params `days` 30, `overwrite` false, `post_ids`): copies the typed lines out of each upcoming story's note onto its frames. A frame that already has a line is kept unless `overwrite`. A sticker named in the note (poll, question, quiz, link, slider) is dropped, and its text is in the item (`sticker`) so the run log records it. Items are frames (`id` = `SP-...#position`) with `changes` (was, now).

## Behaviour

- Key: `bake_key = sha256(source media id | overlay_text | overlay_small | renderer version)[:24]`, lines whitespace-normalised. Changing a frame's source media, either line, or `story_bake.RENDERER_VERSION` makes a stored clip stale; it is never posted and the renderer makes a new one. `story_frame_overlay_set` and the data job also clear stale clips (`baked_media`, `bake_key`) on every post that carries the version.
- Eligibility (`post_rules.story_auto_problems`, `schedule.story_problems`): a frame is postable when it is a 9:16 video of 60 s or less with no typed line, or when it has a current clip. A photo or texted frame with no current clip gives the reason "Waiting for the bake" (`post_rules.is_bake_wait`): the post stays Scheduled (it is not sent By hand), the next tick looks again, and it is Missed only when its window ends. Any other reason still routes the story By hand as before. At least one video frame is needed: a story of photos only goes By hand. Limit stays 10 frames.
- Publisher: a frame with a current clip posts the clip (`video_url`), else its file. `ig_posted_url` stays the SOURCE url, so a retry never reposts a live clip.
- Default mode (`post_rules.default_posting_mode(..., story_has_video)`, used by `calendar.post_set` for a new post or a changed channel): a Story with at least one video frame is By system; a story of photos only, or with no frames yet, is By hand. Feed rules are unchanged. Stories already stored keep their mode (changing those is a data change for the founder, not part of this release).
- Approval: a story post's content hash includes a digest of its frames' lines (`story_lines`, only when some frame has a line, so every hash that exists today is unchanged). A line edited after approval sends an approved or checked post back to Draft ("Changed after approval"), the way a changed file does (`service.story_frame_overlay_set` saves the posts of the version). The `story_overlay_from_notes` first fill (frames with no line before) re-stamps the stored hashes of a post that was in sync, so it stays approved; overwriting existing lines is an edit.
- Look: renderer version 2 sets each line in a rounded near-black box (about 70% opacity, 18 px padding) with white text; the small line has its own smaller box; the main block starts at about y 300 to 340.
- A Social Post rebuilt from its version keeps a frame's clip when the source media is the same.

## Schema (needs `bench migrate` on release)

- Studio Version Frame: `overlay_text`, `overlay_small` (Small Text). A locked or rated version may still change them (only the members and order of frames are frozen).
- Post Asset: `baked_media` (Link Studio Media, read-only), `bake_key` (Data, read-only). A Studio Media row is not deleted while a Post Asset points at it as a clip (`media.REFERENCED_BY`).

## Renderer (marketing repo, `scripts/jobs/story_bake.py`)

Not part of this app. Reads Story posts in the next 72 h that are By system, renders each frame with a `bake_key` and no `baked` (1080x1920 H.264 yuv420p, AAC, photo as a 5 s still, Tajawal Bold line with shadow in the upper-middle safe area), uploads the mp4 (purpose `story_frame`) and files it with `story_frame_bake_set`. It never posts.

## Vendored contract

`tests/studio/contract/check_fixtures.py` is bumped to 1.18 (`StoryFrame`, two `service.*` entries); every fixture frame gains the four keys; `service.story_frame_overlay_set.json` and `service.story_frame_bake_set.json` are new. The marketing repo's `systems/studio-rebuild/contract/` (source of truth) must get the same files.
