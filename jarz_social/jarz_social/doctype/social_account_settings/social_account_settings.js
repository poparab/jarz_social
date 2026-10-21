frappe.ui.form.on("Social Account Settings", {
	refresh(frm) {
		// Chrome reads "account id + password field" as a login form and autofills the desk
		// user's email and password into them (seen on staging, 2026-10-21). One Save would
		// then store the email as the Instagram id and the desk password as the Meta token.
		[
			"ig_user_id", "fb_page_id", "access_token", "whatsapp_phone_number_id", "whatsapp_token",
			"ad_account_id", "ads_access_token", "tiktok_access_token", "tiktok_refresh_token",
		].forEach((f) => {
			const input = frm.get_field(f)?.$input;
			input && input.attr("autocomplete", f.endsWith("token") ? "new-password" : "off");
		});

		if (!frm.doc.publishing_enabled) {
			frm.dashboard.set_headline_alert(
				`<span class="text-danger">${__("Publishing is OFF. Nothing will be posted until it is switched on.")}</span>`
			);
		}

		frm.add_custom_button(__("Test connection"), () => {
			frappe
				.call({
					method: "jarz_social.api.settings.test_connection",
					freeze: true,
					freeze_message: __("Asking Meta..."),
				})
				.then((r) => {
					const m = r.message;
					frappe.msgprint({
						title: __("Connection"),
						message: typeof m === "string" ? frappe.utils.escape_html(m) : `<pre>${frappe.utils.escape_html(JSON.stringify(m, null, 2))}</pre>`,
						indicator: "blue",
					});
					frm.reload_doc();
				});
		});

		const colours = { ok: "green", warn: "orange", fail: "red" };
		const labels = { ok: __("Healthy"), warn: __("Warning"), fail: __("Problem") };
		if (frm.doc.health_status) {
			frm.dashboard.add_indicator(
				__("Connection health: {0}", [labels[frm.doc.health_status] || frm.doc.health_status]),
				colours[frm.doc.health_status] || "grey"
			);
		}
		frm.get_field("health_status") &&
			frm.set_df_property("health_status", "description", labels[frm.doc.health_status] || "");

		frm.add_custom_button(__("Run health check"), () => {
			frappe
				.call({
					method: "jarz_social.api.settings.run_health_check",
					freeze: true,
					freeze_message: __("Checking token, Instagram, Page and ads..."),
				})
				.then((r) => {
					const m = r.message || {};
					const icon = { ok: "OK", warn: "WARN", fail: "FAIL" };
					const rows = (m.checks || [])
						.map(
							(c) =>
								`<tr><td><span class="indicator-pill ${colours[c.status] || "grey"}">${icon[c.status] || c.status}</span></td>` +
								`<td><b>${frappe.utils.escape_html(c.label)}</b><br>${frappe.utils.escape_html(c.message)}</td></tr>`
						)
						.join("");
					frappe.msgprint({
						title: __("Health check: {0}", [labels[m.status] || m.status]),
						message: `<table class="table table-bordered">${rows}</table>`,
						indicator: colours[m.status] || "blue",
						wide: true,
					});
					frm.reload_doc();
				});
		});

		frm.add_custom_button(__("Sync ads now"), () => {
			frappe
				.call({
					method: "jarz_social.api.ads.sync_now",
					freeze: true,
					freeze_message: __("Pulling ad insights..."),
				})
				.then(() => {
					frappe.show_alert({ message: __("Ads sync finished"), indicator: "green" });
					frm.reload_doc();
				});
		});

		frm.add_custom_button(__("Pull results now"), () => {
			frappe
				.call({
					method: "jarz_social.api.results.pull_now",
					freeze: true,
					freeze_message: __("Pulling results..."),
				})
				.then(() => frappe.show_alert({ message: __("Results updated"), indicator: "green" }));
		});

		frm.add_custom_button(__("STOP ALL PUBLISHING"), () => {
			frappe.prompt(
				[{ fieldname: "reason", label: __("Why are you stopping?"), fieldtype: "Small Text" }],
				(values) => {
					frappe
						.call({
							method: "jarz_social.services.publisher.stop_all",
							args: { reason: values.reason || "" },
							freeze: true,
						})
						.then(() => {
							frappe.show_alert({ message: __("Publishing is now OFF"), indicator: "red" });
							frm.reload_doc();
						});
				},
				__("Stop all publishing?"),
				__("Stop now")
			);
		}).addClass("btn-danger");
	},
});
