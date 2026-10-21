const SOCIAL_POST_CTRL = "jarz_social.jarz_social.doctype.social_post.social_post";
const VIDEO_EXT = ["mp4", "mov", "m4v", "webm", "avi", "mkv"];

frappe.ui.form.on("Social Post", {
	onload(frm) {
		if (frm.is_new()) {
			frappe.call({ method: `${SOCIAL_POST_CTRL}.get_new_post_defaults` }).then((r) => {
				const d = r.message || {};
				if (frm.doc.__islocal) {
					if (d.trial_reel !== undefined && frm.doc.post_type === "Reel") {
						frm.set_value("trial_reel", d.trial_reel);
					}
					if (d.post_to_facebook !== undefined) {
						frm.set_value("post_to_facebook", d.post_to_facebook);
					}
				}
			});
		}
	},

	refresh(frm) {
		social_post.render_preflight(frm);
		if (frm.is_new()) return;

		const is_approver = frappe.user.has_role("Social Approver") || frappe.session.user === "Administrator";
		const state = frm.doc.workflow_state || frm.doc.status;

		frm.add_custom_button(__("Add asset links"), () => social_post.add_asset_links(frm), __("Media"));
		frm.add_custom_button(__("Run checks"), () => social_post.run_checks(frm), __("Pre-flight"));
		frm.add_custom_button(__("Insert snippet"), () => social_post.insert_snippet(frm), __("Caption"));

		social_post.render_attribution(frm);
		frm.add_custom_button(__("Instagram link"), () => social_post.copy_tracking_link(frm, "instagram"), __("Copy tracking link"));
		frm.add_custom_button(__("Facebook link"), () => social_post.copy_tracking_link(frm, "facebook"), __("Copy tracking link"));

		if (state === "Published" || frm.doc.ig_media_id) {
			frm.add_custom_button(__("Pull results"), () => social_post.pull_results(frm), __("Results"));
		}

		if (is_approver && ["Scheduled", "Failed"].includes(state)) {
			frm.add_custom_button(__("Publish now"), () => social_post.publish_now(frm)).addClass("btn-primary");
		}

		if (frm.doc.last_error && ["Failed", "Scheduled"].includes(state)) {
			frm.dashboard.set_headline_alert(
				`<span class="text-danger">${frappe.utils.escape_html(frm.doc.last_error)}</span>`
			);
		}
	},

	post_type(frm) {
		if (frm.doc.post_type !== "Reel") frm.set_value("trial_reel", 0);
	},
});

window.social_post = {
	_busy: false,

	async ensure_saved(frm) {
		if (frm.is_new() || frm.is_dirty()) {
			await frm.save();
		}
	},

	render_attribution(frm) {
		const orders = frm.doc.attributed_orders || 0;
		if (orders <= 0) return;
		const revenue = format_currency(frm.doc.attributed_revenue || 0);
		const cpo = frm.doc.cost_per_order > 0 ? `, ${__("cost per order")} ${format_currency(frm.doc.cost_per_order)}` : "";
		const detail = frm.doc.attribution_detail ? ` (${frappe.utils.escape_html(frm.doc.attribution_detail)})` : "";
		frm.dashboard.add_comment(`${__("Attribution")}: ${orders} ${__("orders")}, ${revenue} ${__("net revenue")}${cpo}${detail}`, "blue", true);
	},

	copy_tracking_link(frm, source) {
		frappe
			.call({ method: "jarz_social.api.attribution.get_tracking_links", args: { post: frm.doc.name } })
			.then((r) => {
				const url = (r.message || {})[source];
				if (!url) {
					frappe.show_alert({ message: __("No tracking link yet. Save the post first."), indicator: "orange" });
					return;
				}
				return navigator.clipboard.writeText(url).then(
					() => frappe.show_alert({ message: __("Tracking link copied"), indicator: "green" }),
					() => frappe.msgprint({ title: __("Copy this link"), message: frappe.utils.escape_html(url) })
				);
			});
	},

	run_checks(frm) {
		if (this._busy) return;
		this._busy = true;
		this.ensure_saved(frm)
			.then(() =>
				frappe.call({
					method: `${SOCIAL_POST_CTRL}.run_preflight_for`,
					args: { name: frm.doc.name },
					freeze: true,
					freeze_message: __("Checking the media and caption..."),
				})
			)
			.then((r) => {
				const res = r.message || {};
				frappe.show_alert({
					message: res.ok ? __("Pre-flight passed") : __("Pre-flight found problems"),
					indicator: res.ok ? "green" : "red",
				});
				return frm.reload_doc();
			})
			.finally(() => {
				this._busy = false;
			});
	},

	render_preflight(frm) {
		const field = frm.fields_dict.preflight_view;
		if (!field) return;
		const report = frm.doc.preflight_report;
		if (!report) {
			field.$wrapper.html(`<div class="text-muted small">${__("Not checked yet. Press Pre-flight > Run checks.")}</div>`);
			return;
		}
		const esc = frappe.utils.escape_html;
		const badge = frm.doc.preflight_ok
			? `<span class="indicator-pill green">${__("Passed")}</span>`
			: `<span class="indicator-pill red">${__("Not passed")}</span>`;
		const items = report
			.split("\n")
			.map((l) => l.trim())
			.filter(Boolean)
			.map((l) => {
				const text = esc(l.replace(/^[-*]\s*/, "")).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>");
				return `<li>${text}</li>`;
			})
			.join("");
		const when = frm.doc.preflight_at ? `<div class="text-muted small">${frappe.datetime.str_to_user(frm.doc.preflight_at)}</div>` : "";
		field.$wrapper.html(`${badge}${when}<ul style="margin-top:8px;padding-left:18px">${items}</ul>`);
	},

	insert_snippet(frm) {
		const d = new frappe.ui.Dialog({
			title: __("Insert snippet"),
			fields: [
				{ fieldname: "target", label: __("Insert into"), fieldtype: "Select", options: "Caption\nFirst comment", default: "Caption" },
				{
					fieldname: "kind",
					label: __("Kind"),
					fieldtype: "Select",
					options: "\nSign-off\nHashtag set\nFirst comment\nCaption template",
					onchange: () => load(),
				},
				{
					fieldname: "language",
					label: __("Language"),
					fieldtype: "Select",
					options: "\nArabic\nEnglish\nBoth",
					onchange: () => load(),
				},
				{ fieldname: "snippet", label: __("Snippet"), fieldtype: "Select", options: [], onchange: () => preview() },
				{ fieldname: "preview", label: __("Preview"), fieldtype: "Small Text", read_only: 1 },
			],
			primary_action_label: __("Insert"),
			primary_action(values) {
				const body = (rows[values.snippet] || {}).body;
				if (!body) {
					frappe.show_alert({ message: __("Pick a snippet first"), indicator: "orange" });
					return;
				}
				const field = values.target === "First comment" ? "first_comment" : "caption";
				const current = frm.doc[field] || "";
				frm.set_value(field, current ? `${current}\n\n${body}` : body);
				frappe.call({ method: "jarz_social.api.snippets.bump", args: { name: values.snippet } });
				d.hide();
			},
		});
		let rows = {};
		const preview = () => d.set_value("preview", (rows[d.get_value("snippet")] || {}).body || "");
		const load = () => {
			frappe
				.call({
					method: "jarz_social.api.snippets.list_snippets",
					args: { kind: d.get_value("kind") || null, language: d.get_value("language") || null },
				})
				.then((r) => {
					rows = {};
					const options = [{ label: "", value: "" }];
					(r.message || []).forEach((s) => {
						rows[s.name] = s;
						options.push({ label: `${s.snippet_name || s.name} (${s.kind || ""})`, value: s.name });
					});
					d.fields_dict.snippet.df.options = options;
					d.fields_dict.snippet.refresh();
					d.set_value("snippet", "");
					d.set_value("preview", "");
				});
		};
		d.show();
		load();
	},

	pull_results(frm) {
		frappe
			.call({
				method: "jarz_social.api.results.pull_now",
				args: { post: frm.doc.name },
				freeze: true,
				freeze_message: __("Pulling results from Instagram..."),
			})
			.then(() => {
				frappe.show_alert({ message: __("Results updated"), indicator: "green" });
				frm.reload_doc();
			});
	},

	publish_now(frm) {
		frappe.confirm(
			__("Publish this post to Instagram now, ignoring its slot time?"),
			() => {
				frappe
					.call({
						method: "jarz_social.api.publish.publish_now",
						args: { name: frm.doc.name },
						freeze: true,
						freeze_message: __("Queuing the post..."),
					})
					.then(() => {
						frappe.show_alert({ message: __("Publishing started"), indicator: "green" });
						frm.reload_doc();
					});
			}
		);
	},

	add_asset_links(frm) {
		const d = new frappe.ui.Dialog({
			title: __("Add asset links"),
			fields: [
				{
					fieldname: "links",
					label: __("Links (one per line)"),
					fieldtype: "Small Text",
					reqd: 1,
					description: __("Paste public https links. Videos and images are told apart by the file ending."),
				},
			],
			primary_action_label: __("Add"),
			primary_action(values) {
				const urls = (values.links || "")
					.split(/\r?\n/)
					.map((u) => u.trim())
					.filter(Boolean);
				const bad = urls.filter((u) => !/^https:\/\//i.test(u));
				if (bad.length) {
					frappe.msgprint(__("These are not https links: {0}", [bad.map(frappe.utils.escape_html).join("<br>")]));
					return;
				}
				urls.forEach((url) => {
					const ext = url.split("?")[0].split("#")[0].split(".").pop().toLowerCase();
					frm.add_child("assets", {
						url: url,
						media_type: VIDEO_EXT.includes(ext) ? "VIDEO" : "IMAGE",
					});
				});
				frm.refresh_field("assets");
				frm.dirty();
				d.hide();
			},
		});
		d.show();
	},
};
