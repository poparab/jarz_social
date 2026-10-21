# Jarz Social runbook

For the owner. Short on purpose: find your symptom, do the steps.

First stop for anything odd: **Jarz Social > Social Account Settings > Run health check**. It tells you in plain
English what is wrong. The workspace card **Failed posts** and the shortcut **Needs attention** list posts that failed
or are stuck.

## Token dead or revoked

Symptoms: health check says "token is not valid", posts fail with Meta code 190, alert "Meta connection FAIL".

1. Meta Business Settings > Users > System users > pick the Jarz system user > Generate token.
2. Pick the app, set expiry to **Never** (or the longest offered), tick the permissions listed under "Missing scope".
3. Paste it into Social Account Settings > Access Token, save, press **Run health check**. It should turn green and
   send a "recovered" alert.

## Missing scope

The health check names them (also shown in "Missing Scopes"). Required: instagram_basic, instagram_content_publish,
instagram_manage_insights, pages_show_list, pages_read_engagement, pages_manage_posts. With comment sync on, also
instagram_manage_comments and pages_manage_engagement. Generate a new token with those ticked (see above). The ads
token only needs ads_read.

## A post failed

1. **Check Instagram first. The post may already be live** (Meta sometimes publishes and then answers with an error).
   Look at the account itself, not just the app.
2. Live already: open the post, set the status to Published by hand or leave it and note the link in a comment.
   Do **not** retry.
3. Not live: read the error in the post (and Publish Log), fix the cause (token, media link, caption), then press
   **Retry**.

## Stuck in "Publishing"

An alert arrives after 30 minutes. Same rule: check Instagram first. If it is live, mark it Published. If it is not,
press **Retry**: the publisher resumes from the saved step and never creates a second copy once Meta returned an id.

## Rate-limit pause

Meta limits how many calls we make. When usage reaches 85%, or Meta answers a rate-limit error, jarz_social pauses
the background reads (insights, comments, ads) for at least 15 minutes. **Publishing is never paused.** Settings show
"Meta Rate Limit Usage %" and "Rate Limit Pause Until". Nothing to do: it resumes alone. If it keeps happening, a
second app or tool is probably using the same token.

## Ads sync numbers look off

1. Run health check: is the ads token valid and the ad account active?
2. Compare one day with Ads Manager. Meta restates the last few days, so the sync re-reads "Ads Lookback Days".
3. Currency and time zone follow the ad account, not Frappe.
4. Press **Sync ads now** and look at the newest Publish Log rows (channel Ads).

## Kill switch

Social Account Settings > **STOP ALL PUBLISHING** (or untick Publishing enabled). Nothing publishes and scheduled
posts wait. Turn it back on only after the health check is green.

## Staging publishes for real

Staging is a clone of production, including the Instagram token. A scheduled post on staging **really publishes**.
Use a test Instagram account on staging, or keep Publishing enabled **off**.

## Staging scheduler is disabled

Scheduled jobs do not run on staging. Trigger one by hand:

    bench --site frontend execute jarz_social.services.health.run_check
    bench --site frontend execute jarz_social.services.insights.pull_due
    bench --site frontend execute jarz_social.services.ads_insights.daily_sync

## Ads Manager URL parameters (sales attribution)

Paste this into the **URL parameters** field of every ad so orders can be tied back to the ad:

    utm_source=meta&utm_medium=paid&utm_campaign={{campaign.id}}&utm_content={{ad.id}}

Organic posts get their links from Social Account Settings (Tracking Base Url and Default utm_campaign).
