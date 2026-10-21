frappe.query_reports["Trial Reel Scorecard"] = {
	filters: [
		{
			fieldname: "from_week",
			label: __("From week (any date in the week)"),
			fieldtype: "Date",
			default: frappe.datetime.add_days(frappe.datetime.get_today(), -56),
		},
		{
			fieldname: "to_week",
			label: __("To week (any date in the week)"),
			fieldtype: "Date",
			default: frappe.datetime.get_today(),
		},
		{
			fieldname: "flag",
			label: __("Flag"),
			fieldtype: "Select",
			options: ["", "Graduate", "Not selected", "Unflagged"],
		},
	],
};
