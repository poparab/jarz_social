frappe.ui.form.on("Social Account Settings", {
	refresh(frm) {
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
