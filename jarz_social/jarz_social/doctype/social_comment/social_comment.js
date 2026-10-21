// Comment inbox form: Reply / Hide / Assign to me / open the post.
// Actions call jarz_social.api.comments.* (roles: Social Moderator, Social Approver, System Manager).
frappe.ui.form.on("Social Comment", {
	refresh(frm) {
		if (frm.is_new()) return;

		const call = (method, args, done) =>
			frappe.call({
				method: "jarz_social.api.comments." + method,
				args: Object.assign({ name: frm.doc.name }, args || {}),
				freeze: true,
				callback: (r) => {
					if (r && r.message) {
						frm.reload_doc();
						if (done) done(r.message);
					}
				},
			});

		frm.add_custom_button(__("Reply"), () => {
			const d = new frappe.ui.Dialog({
				title: __("Reply to {0}", [frm.doc.username || __("comment")]),
				fields: [
					{ fieldtype: "Small Text", fieldname: "text", label: __("Reply"), reqd: 1, default: frm.doc.reply_text || "" },
					{ fieldtype: "Link", fieldname: "snippet", label: __("Insert snippet"), options: "Social Caption Snippet",
						get_query: () => ({ filters: { active: 1 } }),
						change() {
							const name = d.get_value("snippet");
							if (!name) return;
							frappe.db.get_value("Social Caption Snippet", name, "body").then((r) => {
								const body = (r.message && r.message.body) || "";
								d.set_value("text", ((d.get_value("text") || "") + " " + body).trim());
								d.set_value("snippet", "");
								frappe.call({ method: "jarz_social.api.snippets.bump", args: { name } });
							});
						} },
				],
				primary_action_label: __("Send reply"),
				primary_action(values) {
					d.hide();
					call("reply", { text: values.text });
				},
			});
			d.show();
		}).addClass("btn-primary");

		if (frm.doc.hidden) {
			frm.add_custom_button(__("Unhide"), () => call("hide", { hide: 0 }), __("Moderate"));
		} else {
			frm.add_custom_button(__("Hide"), () => {
				frappe.confirm(__("Hide this comment on {0}?", [frm.doc.channel]), () => call("hide", { hide: 1 }));
			}, __("Moderate"));
		}

		if (frm.doc.assigned_to !== frappe.session.user) {
			frm.add_custom_button(__("Assign to me"), () => call("assign", { user: frappe.session.user }), __("Moderate"));
		}

		if (frm.doc.social_post) {
			frm.add_custom_button(__("Open post on {0}", [frm.doc.channel]), () => {
				frappe.db
					.get_value("Social Post", frm.doc.social_post, ["ig_permalink", "fb_permalink"])
					.then((r) => {
						const v = r.message || {};
						const url = frm.doc.channel === "Facebook" ? v.fb_permalink : v.ig_permalink;
						if (url) window.open(url, "_blank", "noopener");
						else frappe.msgprint(__("This post has no public link yet."));
					});
			}, __("Moderate"));
			frm.add_custom_button(__("Open Social Post"), () => frappe.set_route("Form", "Social Post", frm.doc.social_post), __("Moderate"));
		}

		const colours = { New: "orange", Replied: "green", Hidden: "gray", "No action": "blue" };
		frm.page.set_indicator(__(frm.doc.status), colours[frm.doc.status] || "gray");
	},
});
