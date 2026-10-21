frappe.query_reports["Ad Creative Performance"] = {
	filters: [
		{ fieldname: "from_date", label: __("From"), fieldtype: "Date", default: frappe.datetime.add_days(frappe.datetime.get_today(), -30), reqd: 1 },
		{ fieldname: "to_date", label: __("To"), fieldtype: "Date", default: frappe.datetime.get_today(), reqd: 1 },
		{ fieldname: "campaign", label: __("Campaign contains"), fieldtype: "Data" },
		{ fieldname: "only_matched", label: __("Only ads boosting our posts"), fieldtype: "Check", default: 0 },
		{ fieldname: "min_spend_for_chart", label: __("Min spend for ROAS chart"), fieldtype: "Currency", default: 200 },
	],
	formatter(value, row, column, data, default_formatter) {
		if (column.fieldname === "thumbnail") {
			if (!value) return "";
			const src = frappe.utils.escape_html(value);
			return `<img src="${src}" style="width:48px;height:48px;object-fit:cover;border-radius:4px" loading="lazy">`;
		}
		return default_formatter(value, row, column, data);
	},
};
