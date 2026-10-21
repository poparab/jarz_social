frappe.query_reports["Best Time to Post"] = {
	filters: [
		{
			fieldname: "from_date",
			label: __("From"),
			fieldtype: "Date",
			default: frappe.datetime.add_days(frappe.datetime.get_today(), -90),
		},
		{ fieldname: "to_date", label: __("To"), fieldtype: "Date", default: frappe.datetime.get_today() },
		{
			fieldname: "post_type",
			label: __("Post type"),
			fieldtype: "Select",
			options: ["", "Reel", "Image", "Carousel", "Story"],
		},
		{
			fieldname: "metric",
			label: __("Chart metric"),
			fieldtype: "Select",
			options: ["Reach", "Shares / reach"],
			default: "Reach",
		},
		{ fieldname: "min_posts", label: __("Min posts per cell"), fieldtype: "Int", default: 1 },
	],
};
