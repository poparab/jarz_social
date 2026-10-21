// Comment inbox list: status indicators and an "Unanswered" shortcut (status = New).
frappe.listview_settings["Social Comment"] = {
	add_fields: ["status", "hidden", "channel", "username", "assigned_to"],
	get_indicator(doc) {
		const map = {
			New: [__("New"), "orange", "status,=,New"],
			Replied: [__("Replied"), "green", "status,=,Replied"],
			Hidden: [__("Hidden"), "gray", "status,=,Hidden"],
			"No action": [__("No action"), "blue", "status,=,No action"],
		};
		return map[doc.status];
	},
	onload(listview) {
		listview.page.add_inner_button(__("Unanswered"), () => {
			listview.filter_area.clear().then(() => {
				listview.filter_area.add([["Social Comment", "status", "=", "New"]]);
			});
		});
		listview.page.add_inner_button(__("Assigned to me"), () => {
			listview.filter_area.clear().then(() => {
				listview.filter_area.add([["Social Comment", "assigned_to", "=", frappe.session.user]]);
			});
		});
	},
};
