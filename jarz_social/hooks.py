app_name = "jarz_social"
app_title = "Jarz Social"
app_publisher = "Abdelrahman Mamdouh"
app_description = "Instagram and Facebook post scheduler for Jarz: draft, check, approve, schedule, publish, measure."
app_email = "abdelrahmanmamdouh1996@gmail.com"
app_license = "mit"

# No required_apps beyond frappe. This app never imports jarz_pos, jarz_courier or
# jarz_woocommerce_integration.

# Fixtures
# --------
# Roles and the approval workflow ship as fixtures. The files live in
# jarz_social/fixtures/ (role.json, workflow.json, workflow_state.json,
# workflow_action_master.json) and are filtered to exactly the records below.
fixtures = [
	{
		"dt": "Role",
		"filters": [
			[
				"name",
				"in",
				[
					"Social Editor",
					"Social Approver",
					"Social Moderator",
					"Studio Founder",
					"Studio Marketing Lead",
					"Studio Creator",
					"Studio Story Lead",
					"Studio Moderator",
					"Studio Service",
					"Studio Uploader",
				],
			]
		],
	},
	{
		"dt": "Custom Field",
		"filters": [["name", "in", ["Notification Log-studio_event", "Notification Log-studio_delivered_at", "Comment-studio_frame"]]],
	},
	{"dt": "Workflow", "filters": [["name", "=", "Social Post Approval"]]},
	{
		"dt": "Workflow State",
		"filters": [
			[
				"name",
				"in",
				["Draft", "Checked", "Scheduled", "Publishing", "Published", "Failed", "Cancelled"],
			]
		],
	},
	{
		"dt": "Workflow Action Master",
		"filters": [
			[
				"name",
				"in",
				["Mark Checked", "Approve", "Send back", "Unschedule", "Retry", "Cancel", "Reopen", "Back to draft"],
			]
		],
	},
]

# Install / migrate
# -----------------
# after_install: roles + the placeholder posting slots (only when the slots table is empty).
# after_migrate: roles only. Slots are never re-seeded, so emptying the table is respected.
after_install = "jarz_social.setup.install.after_install"
after_migrate = ["jarz_social.setup.install.after_migrate"]

# Scheduler
# ---------
# Times are the site timezone (Africa/Cairo).
scheduler_events = {
	"cron": {
		"*/30 * * * *": [
			"jarz_social.services.insights.pull_due",
			"jarz_social.services.studio.jobs.health.run",
			# Studio assistant nudges (phase 5): light, bounded queries, skipped in Shadow; services/studio_assistant/nudges.py
			"jarz_social.services.studio_assistant.nudges.run",
		],
		"0 6 * * *": ["jarz_social.services.health.daily_check"],
		"*/10 * * * *": [
			"jarz_social.services.health.precheck_upcoming",
			"jarz_social.services.health.stuck_publishing_alert",
			"jarz_social.services.studio.jobs.delivery.run",
		],
		"15 6 * * *": ["jarz_social.services.ads_insights.daily_sync"],
		"0 7 * * *": ["jarz_social.services.attribution.run_daily"],
		"30 9 * * *": ["jarz_social.services.digest.weekly"],
		"0 9 * * *": ["jarz_social.services.graduation.run_daily"],
		"*/15 * * * *": [
			"jarz_social.services.comments.poll",
			"jarz_social.services.studio.jobs.actuals_pull.run",
		],
		# Publisher was every minute; five is enough for posts slotted on round
		# times and spares the worker 48 runs an hour (2026-10-28 CPU credits).
		"*/5 * * * *": [
			"jarz_social.services.publisher.run_due",
			"jarz_social.services.tiktok.poll_status",
			"jarz_social.services.tiktok.refresh_job",
			"jarz_social.services.tiktok_photo.send_due",
		],
		# Jarz Studio jobs (services/studio/jobs, README there). Each takes its own lock and records its health;
		# none runs more often than every 5 minutes. Cairo time.
		"5 * * * *": ["jarz_social.services.studio.jobs.reminders.run"],
		"20 * * * *": ["jarz_social.services.studio.jobs.reads72.run"],
		"50 * * * *": ["jarz_social.services.studio.jobs.reconcile.run"],
		"30 6 * * *": ["jarz_social.services.studio.jobs.ads_match.run"],
		"0 8,20 * * *": ["jarz_social.services.studio.jobs.paid_rules.run"],  # after the 06:15 ads sync; the old 08:00 and 20:00 runs
		"30 3 * * *": ["jarz_social.services.studio.jobs.repair.run"],
		"15 5 * * *": ["jarz_social.services.studio.jobs.used_check.run"],
		"40 6 * * *": ["jarz_social.services.studio.jobs.scorecard_fill.run"],
		"45 7 * * *": ["jarz_social.services.studio.jobs.caption_check.run"],
		"50 7 * * *": ["jarz_social.services.studio.jobs.completeness_check.run"],
		"10 * * * *": ["jarz_social.services.studio.jobs.post_watch.run"],
	}
}
