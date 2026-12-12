# Contract note: multi-clip stories by system (branch studio/story-multiclip)

No API shape changes, so `CONTRACT_VERSION` stays `1.17` and no fixtures change. Behaviour only (posting rules, section on stories):

- A Story post is posted `By system` when EVERY frame is a 9:16 video of 60 s or less, there are 1 to 10 frames (`post_rules.STORY_AUTO_MAX_FRAMES`), and none of its files was already posted as a Published or Publishing story on another post. A post with a photo frame, or a mix of photos and videos, or 11 to 20 frames, is routed `By hand` with the reason (`route_story_to_hand`, the Publish Log `story_by_hand` row). The data-entry limit of 1 to 20 frames is unchanged.
- The system publishes clip by clip in frame order (container with `media_type STORIES` and `video_url`, wait for FINISHED, `media_publish`), 3 s between items. The post becomes Published only when the last clip is out. `ig_media_id` / `ig_permalink` on the post hold the FIRST clip's id and permalink; the others are on the Post Asset rows.
- A failure leaves the post Failed (permanent error or attempts used up) or Scheduled with a backoff (transient error); `last_error` starts `Clip N of M:`. A retry skips every clip already live.
- TikTok never receives a story.
- Schema: Post Asset gains `ig_container_id`, `ig_media_id`, `ig_posted_url` (read-only Data). Needs `bench migrate` on release. Not in any API result.
