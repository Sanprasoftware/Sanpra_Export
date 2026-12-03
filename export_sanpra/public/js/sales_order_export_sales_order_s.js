frappe.ui.form.on("Sales Order", {
	onload(frm) {
		copy_quotation_transaction_date(frm);
	},
	refresh(frm) {
		copy_quotation_transaction_date(frm);
		update_export_sales_order_button(frm);
	},
	after_save(frm) {
		update_export_sales_order_button(frm);
	},
});

async function copy_quotation_transaction_date(frm) {
	if (!frm.is_new() || !frm.doc.custom_quotation_id || frm.doc.custom_voucher_date1) {
		return;
	}

	const r = await frappe.db.get_value("Quotation", frm.doc.custom_quotation_id, "transaction_date");
	const transaction_date = r && r.message && r.message.transaction_date;
	if (transaction_date && frm.is_new() && !frm.doc.custom_voucher_date1) {
		await frm.set_value("custom_voucher_date1", transaction_date);
	}
}

async function update_export_sales_order_button(frm) {
	if (frm.is_new()) {
		frm.remove_custom_button("Export Sales Order s");
		return; 
	}

	const order_type = (frm.doc.custom_sales_order_type || frm.doc.order_type || "").trim();
	if (order_type !== "Global") {
		frm.remove_custom_button("Export Sales Order s");
		return;
	}

	const r = await frappe.db.get_value(
		"Export Sales Order s",
		{ sales_order_id: frm.doc.name },
		"name"
	);
	const export_name = r && r.message && r.message.name;
	if (!export_name) {
		frm.remove_custom_button("Export Sales Order s");
		return;
	}

	frm.remove_custom_button("Export Sales Order s");
	frm.add_custom_button("Export Sales Order s", () => {
		open_export_sales_order_popup(export_name);
	});
}

function open_export_sales_order_popup(export_name) {
	if (!export_name) {
		return;
	}

	frappe.model.with_doctype("Export Sales Order s", () => {
		frappe.db.get_doc("Export Sales Order s", export_name).then((doc) => {
			const dialog = new frappe.ui.Dialog({
				title: `Export Sales Order s: ${export_name}`,
				fields: get_export_sales_order_fields(),
				primary_action_label: "Save",
				primary_action(values) {
					if (!values) {
						return;
					}

					const updated = { ...doc, ...values };
					frappe.call({
						method: "frappe.client.save",
						args: { doc: updated },
						callback: (r) => {
							if (!r.exc) {
								frappe.show_alert({
									message: "Export Sales Order s updated",
									indicator: "green",
								});
								dialog.hide();
							}
						},
					});
				},
			});

			dialog.set_values(doc);
			set_dialog_read_only(dialog, ["sales_order_id"]);
			dialog.show();
		});
	});
}

function get_export_sales_order_fields() {
	const meta = frappe.get_meta("Export Sales Order s");
	if (!meta) {
		return [];
	}

	const fields = [];
	let skip_section = false;
	for (const field of meta.fields || []) {
		// Exclude Comparative Statement and the cost breakdown that follows.
		if (field && ["section_break_pbdp", "comparative_statement_section"].includes(field.fieldname)) {
			break;
		}

		if (!field || !field.fieldtype) {
			continue;
		}

		if (field.fieldtype === "Section Break") {
			skip_section = field.fieldname === "section_break_ypoj";
		}
		if (skip_section) {
			continue;
		}

		fields.push({
			fieldname: field.fieldname,
			fieldtype: field.fieldtype,
			label: field.label,
			options: field.options,
			hidden: field.hidden,
			depends_on: field.depends_on,
			description: field.description,
		});
	}

	return fields;
}

// function set_dialog_read_only(dialog, fieldnames) {
// 	if (!Array.isArray(fieldnames)) {
// 		return;
// 	}
// 	(dialog.fields || []).forEach((field) => {
// 		if (!field || !field.df || !field.df.fieldname) {
// 			return;
// 		}
// 		if (fieldnames.includes(field.df.fieldname)) {
// 			field.df.read_only = 1;
// 			field.refresh();
// 		}
// 	});
// }

function set_dialog_read_only(dialog, fieldnames) {
	if (!Array.isArray(fieldnames)) return;

	fieldnames.forEach(fieldname => {
		dialog.set_df_property(fieldname, "read_only", 1);
	});
}
