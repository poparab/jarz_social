frappe.listview_settings["Social Post"] = {
	add_fields: ["status", "trial_reel", "post_type", "slot_time"],
	get_indicator: function (doc) {
		const colors = {
			Draft: "gray",
			Checked: "blue",
			Scheduled: "orange",
			Publishing: "yellow",
			Published: "green",
			Failed: "red",
			Cancelled: "darkgrey",
		};
		let label = __(doc.status);
		if (doc.trial_reel && doc.post_type === "Reel") {
			label += " · " + __("Trial");
		}
		return [label, colors[doc.status] || "gray", "status,=," + doc.status];
	},
	formatters: {
		post_type: function (value, df, doc) {
			const badge = doc.trial_reel && value === "Reel"
				? ` <span class="indicator-pill purple" title="${__("Trial reel")}">${__("Trial")}</span>`
				: "";
			return frappe.utils.escape_html(__(value || "")) + badge;
		},
	},
};
