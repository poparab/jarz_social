frappe.query_reports["Creative Scorecard"] = {
	filters: [
		{
			fieldname: "from_date",
			label: __("From"),
			fieldtype: "Date",
			default: frappe.datetime.add_days(frappe.datetime.get_today(), -28),
			reqd: 1,
		},
		{ fieldname: "to_date", label: __("To"), fieldtype: "Date", default: frappe.datetime.get_today(), reqd: 1 },
		{
			fieldname: "post_type",
			label: __("Post type"),
			fieldtype: "Select",
			options: ["", "Reel", "Image", "Carousel", "Story"],
		},
		{ fieldname: "campaign_tag", label: __("Campaign tag"), fieldtype: "Data" },
		{ fieldname: "only_with_paid", label: __("Only with paid"), fieldtype: "Check", default: 0 },
	],
};
