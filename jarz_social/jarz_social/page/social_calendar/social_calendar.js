frappe.pages["social-calendar"].on_page_load = function (wrapper) {
	new jarz_social.SocialCalendar(wrapper);
};

frappe.provide("jarz_social");

jarz_social.STATUS_COLORS = {
	Draft: "#8d99a6",
	Checked: "#2490ef",
	Scheduled: "#ff9f1c",
	Publishing: "#e6c200",
	Published: "#29a35a",
	Failed: "#e24c4c",
	Cancelled: "#4c5a67",
};

jarz_social.TYPE_ICONS = { Reel: "▶", Image: "▣", Carousel: "❐", Story: "◔" };

jarz_social.SLOT_KIND_TO_TYPE = { Reel: "Reel", "Static or Carousel": "Image", Story: "Story" };

jarz_social.SocialCalendar = class SocialCalendar {
	constructor(wrapper) {
		this.wrapper = wrapper;
		this.start = null; // server decides the week start; null = today's week
		this.request_id = 0;
		this.make();
		this.refresh();
	}

	make() {
		this.page = frappe.ui.make_app_page({
			parent: this.wrapper,
			title: __("Social Calendar"),
			single_column: true,
		});
		this.page.set_primary_action(__("New post"), () => this.new_post(), "add");
		this.page.add_button(__("Previous week"), () => this.shift(-7));
		this.page.add_button(__("Today"), () => {
			this.start = null;
			this.refresh();
		});
		this.page.add_button(__("Next week"), () => this.shift(7));
		this.body = $('<div class="sc-wrap"></div>').appendTo(this.page.main);
	}

	shift(days) {
		if (!this.data) return;
		this.start = frappe.datetime.add_days(this.data.start, days);
		this.refresh();
	}

	refresh() {
		const id = ++this.request_id;
		this.body.html(`<div class="sc-loading">${__("Loading...")}</div>`);
		frappe.call({
			method: "jarz_social.api.calendar.get_week",
			args: { start_date: this.start },
			callback: (r) => {
				if (id !== this.request_id || !r.message) return;
				this.data = r.message;
				this.start = this.data.start;
				this.render();
			},
			error: () => {
				if (id === this.request_id) this.body.html(`<div class="sc-loading">${__("Could not load the calendar")}</div>`);
			},
		});
	}

	new_post(slot) {
		const values = {};
		if (slot) {
			values.slot_time = `${slot.date} ${slot.time}:00`;
			const type = jarz_social.SLOT_KIND_TO_TYPE[slot.kind];
			if (type) values.post_type = type;
		}
		frappe.new_doc("Social Post", values);
	}

	render() {
		const d = this.data;
		const esc = frappe.utils.escape_html;
		this.page.set_title(`${__("Social Calendar")}: ${frappe.datetime.str_to_user(d.start)} - ${frappe.datetime.str_to_user(d.end)}`);
		const today = frappe.datetime.get_today();

		let html = '<div class="sc-scroll"><div class="sc-grid">';
		html += '<div class="sc-cell sc-head"></div>';
		d.days.forEach((day) => {
			html += `<div class="sc-cell sc-head ${day.date === today ? "sc-today" : ""}">${esc(__(day.weekday))}<span class="sc-date">${esc(frappe.datetime.str_to_user(day.date))}</span></div>`;
		});

		const slot_by_key = {};
		d.slots.forEach((s) => (slot_by_key[s.key] = s));

		d.times.forEach((time) => {
			html += `<div class="sc-cell sc-time">${esc(time)}</div>`;
			d.days.forEach((day) => {
				const key = `${day.date} ${time}`;
				const slot = slot_by_key[key];
				if (!slot) {
					html += '<div class="sc-cell sc-noslot"></div>';
					return;
				}
				const posts = d.cells[key] || [];
				html += `<div class="sc-cell sc-slot" data-key="${esc(key)}" data-date="${esc(day.date)}" data-time="${esc(time)}" data-kind="${esc(slot.kind)}">`;
				html += `<span class="sc-kind">${esc(slot.label || slot.kind)}</span>`;
				posts.forEach((p) => (html += this.card_html(p)));
				if (!posts.length && d.can_create) {
					html += `<button type="button" class="sc-add" title="${esc(__("New post"))}" aria-label="${esc(__("New post"))}">+</button>`;
				}
				html += "</div>";
			});
		});

		const has_other = Object.keys(d.other).length > 0;
		if (has_other) {
			html += `<div class="sc-cell sc-time sc-time-other">${esc(__("Other times"))}</div>`;
			d.days.forEach((day) => {
				const posts = d.other[day.date] || [];
				html += '<div class="sc-cell sc-other">';
				posts.forEach((p) => (html += this.card_html(p, true)));
				html += "</div>";
			});
		}
		html += "</div></div>";

		html += '<div class="sc-legend">';
		Object.keys(jarz_social.STATUS_COLORS).forEach((st) => {
			html += `<span><i style="background:${jarz_social.STATUS_COLORS[st]}"></i>${esc(__(st))}</span>`;
		});
		html += "</div>";

		this.body.html(html);
		this.bind();
	}

	card_html(p, show_time) {
		const esc = frappe.utils.escape_html;
		const color = jarz_social.STATUS_COLORS[p.status] || "#8d99a6";
		const locked = ["Publishing", "Published"].includes(p.status) || !this.data.can_write;
		const icon = jarz_social.TYPE_ICONS[p.post_type] || "";
		const chips = [];
		if (p.trial_reel && p.post_type === "Reel") chips.push(`<span class="sc-chip sc-trial">${esc(__("Trial"))}</span>`);
		if (p.post_to_facebook) chips.push('<span class="sc-chip sc-fb">FB</span>');
		if (p.graduation_flag) chips.push(`<span class="sc-chip sc-grad">${esc(__(p.graduation_flag))}</span>`);
		if (p.status === "Failed") chips.push(`<span class="sc-chip sc-err" title="${esc(p.last_error || "")}">${esc(__("Failed"))}</span>`);
		const time = show_time ? `<span class="sc-chip">${esc(p.time)}</span>` : "";
		return `<div class="sc-card ${locked ? "sc-locked" : ""}" ${locked ? "" : 'draggable="true"'} data-name="${esc(p.name)}" data-status="${esc(p.status)}" style="--sc-color:${color}; --sc-bg:${color}1f">
			<span class="sc-icon" title="${esc(__(p.post_type))}">${icon}</span><a href="/desk/social-post/${encodeURIComponent(p.name)}">${esc(p.title || p.name)}</a>
			<div class="sc-meta">${time}<span class="sc-status">${esc(__(p.status))}</span>${chips.join("")}</div>
		</div>`;
	}

	bind() {
		const me = this;
		const body = this.body;

		body.find(".sc-add").on("click", function () {
			const cell = $(this).closest(".sc-slot");
			me.new_post({ date: cell.data("date"), time: String(cell.data("time")), kind: cell.data("kind") });
		});

		body.find(".sc-card[draggable=true]").on("dragstart", function (e) {
			me.dragged = { name: $(this).data("name"), status: $(this).data("status"), key: $(this).closest(".sc-slot").data("key") || null };
			$(this).addClass("sc-dragging");
			e.originalEvent.dataTransfer.effectAllowed = "move";
			e.originalEvent.dataTransfer.setData("text/plain", me.dragged.name);
		});
		body.find(".sc-card").on("dragend", function () {
			$(this).removeClass("sc-dragging");
			body.find(".sc-drop").removeClass("sc-drop");
			me.dragged = null;
		});

		const slots = body.find(".sc-slot");
		slots.on("dragover", function (e) {
			if (!me.dragged) return;
			e.preventDefault();
			e.originalEvent.dataTransfer.dropEffect = "move";
			$(this).addClass("sc-drop");
		});
		slots.on("dragleave", function (e) {
			if (!this.contains(e.originalEvent.relatedTarget)) $(this).removeClass("sc-drop");
		});
		slots.on("drop", function (e) {
			e.preventDefault();
			$(this).removeClass("sc-drop");
			if (!me.dragged) return;
			const target_key = String($(this).data("key"));
			if (target_key === me.dragged.key) return;
			me.move(me.dragged, `${$(this).data("date")} ${$(this).data("time")}:00`);
		});
	}

	move(card, new_slot_time) {
		const go = () =>
			frappe.call({
				method: "jarz_social.api.calendar.move_post",
				args: { name: card.name, new_slot_time: new_slot_time },
				freeze: true,
				callback: (r) => {
					const res = r.message || {};
					if (res.sent_back) {
						frappe.show_alert({ message: __("{0} moved and sent back for approval", [res.name]), indicator: "orange" }, 7);
					} else {
						frappe.show_alert({ message: __("{0} moved", [res.name]), indicator: "green" });
					}
					this.refresh();
				},
				error: () => this.refresh(),
			});

		if (card.status === "Scheduled") {
			frappe.confirm(__("Moving it sends it back for approval. Move this post?"), go, () => this.refresh());
		} else {
			go();
		}
	}
};
