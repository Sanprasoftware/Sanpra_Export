// Copyright (c) 2026, contact@sanpra.co.in and contributors
// For license information, please see license.txt

frappe.ui.form.on("Forward Booking", {
    amount(frm) {
        calculate_currency_amount(frm);
    },

    currency_rate(frm) {
        calculate_currency_amount(frm);
    },

    setup(frm) {
        frm.set_query("sales_order", "items", function() {
            return {
                query: "export_sanpra.export_sanpra.doctype.forward_booking.forward_booking.search_sales_orders",
                filters: {
                    docstatus: 1,
                    custom_sales_order_type: "Global",
                    // Python search_sales_orders also checks:
                    // total - ifnull(custom_forward_booking_amount, 0) != 0
                    // This calculated condition cannot be represented as a simple JS field filter.
                }
                
            };
        });
    },
	refresh(frm) {
		if (frm.doc.docstatus === 1) {
			frm.add_custom_button("FB Cancellation");
		}
	},
});

frappe.ui.form.on("Forward Booking Child", {
	available_amount(frm, cdt, cdn) {
		calculate_pending_amount(cdt, cdn);
	},

	booking_amount(frm, cdt, cdn) {
		calculate_pending_amount(cdt, cdn);
	},

	sales_order(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		if (!row.sales_order) return;

		const sales_order = row.sales_order;
		frappe.db.get_value("Sales Order", sales_order, ["total", "custom_forward_booking_amount"])
			.then(({ message }) => {
				if (locals[cdt][cdn].sales_order !== sales_order) return;
				const available = flt(message.total) - flt(message.custom_forward_booking_amount);
				frappe.model.set_value(cdt, cdn, "available_amount", flt(available, 3));
			});
	}
});

function calculate_pending_amount(cdt, cdn) {
	const row = locals[cdt][cdn];
	frappe.model.set_value(
		cdt,
		cdn,
		"pending_amount",
		flt(flt(row.available_amount) - flt(row.booking_amount), 3)
	);
}

function calculate_currency_amount(frm) {
    const amount = flt(frm.doc.amount);
    const currency_rate = flt(frm.doc.currency_rate);
    frm.set_value("currency_amount", amount * currency_rate);
}
