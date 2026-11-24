# Jarz Social

Instagram and Facebook post scheduler for Jarz. A post is drafted, checked, approved, scheduled,
published by a background job, and measured afterwards. Standalone Frappe app: it needs only
`frappe` and never imports `jarz_pos`, `jarz_courier` or `jarz_woocommerce_integration`.

## How a post moves

`Draft` -> `Checked` (pre-flight must pass) -> `Scheduled` (Social Approver only) -> `Publishing`
-> `Published` or `Failed`. `Cancelled` is reachable from any state before publishing.

* **Approval gate.** Approving stores a hash of everything that gets published (type, caption,
  first comment, slot, options, media links). If any of it changes afterwards the post drops
  back to Draft, the approval is cleared and the approvers are emailed.
* **Roles.** `Social Editor` drafts. `Social Approver` approves, edits settings, publishes now.
  `Social Moderator` works the comment inbox.
* **Kill switch.** `Social Account Settings > Publishing enabled` is off by default. While off,
  nothing publishes. The red STOP ALL PUBLISHING button switches it off again.
* **Done in the Instagram app, not here:** graduating a trial reel, Instagram music, story
  stickers and links, editing or deleting a live post.

## Layout

| Path | What |
|---|---|
| `jarz_social/jarz_social/doctype/` | DocTypes (Social Post, Social Account Settings, Publish Log, ...) |
| `jarz_social/services/` | publisher, pre-flight, insights, ads, comments, TikTok |
| `jarz_social/api/` | whitelisted endpoints used by the forms |
| `jarz_social/fixtures/` | roles and the `Social Post Approval` workflow |
| `jarz_social/setup/install.py` | roles on install/migrate; placeholder slots on install only |

## Tests

Pure unittest, no site needed. From this folder:

    python -m unittest discover -s jarz_social/tests -t . -p "test_social_post.py"

Whole suite, including `jarz_social/tests/studio/`:

    python -m unittest discover -s jarz_social/tests -t .

(Inside the bench container the same files run under `bench run-tests`.)
