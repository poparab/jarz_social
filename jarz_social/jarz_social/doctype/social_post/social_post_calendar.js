// Standard Frappe calendar view for Social Post, placed on slot_time and coloured by status.
frappe.views.calendar["Social Post"] = {
	field_map: {
		start: "slot_time",
		end: "slot_time",
		id: "name",
		title: "title",
		allDay: "all_day",
		status: "status",
	},
	order_by: "slot_time",
	gantt: false,
	get_css_class: function (doc) {
		const map = {
			Draft: "default",
			Checked: "default",
			Scheduled: "warning",
			Publishing: "warning",
			Published: "success",
			Failed: "danger",
			Cancelled: "default",
		};
		return map[doc.status] || "default";
	},
};
