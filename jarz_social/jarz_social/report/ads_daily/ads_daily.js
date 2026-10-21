frappe.query_reports["Ads Daily"] = {
	filters: [
		{ fieldname: "from_date", label: __("From"), fieldtype: "Date", default: frappe.datetime.add_days(frappe.datetime.get_today(), -30), reqd: 1 },
		{ fieldname: "to_date", label: __("To"), fieldtype: "Date", default: frappe.datetime.get_today(), reqd: 1 },
		{ fieldname: "campaign", label: __("Campaign contains"), fieldtype: "Data" },
		{ fieldname: "ad", label: __("Ad"), fieldtype: "Link", options: "Social Ad" },
	],
};
