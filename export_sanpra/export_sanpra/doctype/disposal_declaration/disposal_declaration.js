// Copyright (c) 2026, contact@sanpra.co.in and contributors
// For license information, please see license.txt

frappe.ui.form.on("Disposal Declaration", {
    refresh(frm) {
        frm.set_query("customer_name", function () {
            return {
                query: "export_sanpra.export_sanpra.doctype.disposal_declaration.disposal_declaration.search_customers_by_account",
                filters: { account: "Debtors - (USD) - NFPL" }
            };
        });

        frm.set_query("account", function () {
            return {
                filters: { account_currency: "USD" }
            };
        });

        const booking_field = frappe.meta.get_docfield("Transaction in Accounts", "booking_vouchar_no");
        if (booking_field) {
            booking_field.filter_description = "Docstatus is Submitted and Amount is greater than 0";
        }

        frm.set_query("booking_vouchar_no", "transaction_in_accounts", function () {
            return {
                query: "export_sanpra.export_sanpra.doctype.disposal_declaration.disposal_declaration.get_available_bookings"
            };
        });
        frm.set_query("journal_entry", "eefc_conversion", function () {
            return {
                query: "export_sanpra.export_sanpra.doctype.disposal_declaration.disposal_declaration.get_available_eefc_journal_entries",
                filters: { account: frm.doc.account }
            };
        });
        set_invoice_query(frm);
        set_order_query(frm);
        calculate_total_convert_amt_inr(frm);
        calculate_total_amounts(frm);
    },

    customer_name(frm) {
        set_invoice_query(frm);
        set_order_query(frm);
        frm.refresh_field("invoice_details");
        frm.refresh_field("order_details");
    },

    conversion_type(frm) {
        calculate_total_convert_amt_inr(frm);
        calculate_total_amounts(frm);
    }
});

function set_invoice_query(frm) {
    const statuses = ["Overdue", "Unpaid", "Return", "Partly Paid"];
    const customer = frm.doc.customer_name;
    const customer_description = customer
        ? `Customer equals "${frappe.utils.escape_html(customer)}" and `
        : "";
    const filter_description = `${customer_description}Status is one of "${statuses.join('", "')}"`;

    const invoice_field = frappe.meta.get_docfield("Invoice Details", "invoice_no");
    if (invoice_field) invoice_field.filter_description = filter_description;

    frm.set_query("invoice_no", "invoice_details", function () {
        return {
            filters: {
                customer: customer || "__no_customer_selected__",
                status: ["in", statuses]
            }
        };
    });
}

function set_order_query(frm) {
    const customer = frm.doc.customer_name;
    const order_field = frappe.meta.get_docfield("Order Details", "order_no");
    if (order_field) {
        order_field.filter_description = customer
            ? `Customer equals "${frappe.utils.escape_html(customer)}"`
            : "Select a customer to see its sales orders";
    }

    frm.set_query("order_no", "order_details", function () {
        return {
            filters: {
                customer: customer || "__no_customer_selected__"
            }
        };
    });
}

// *********************************************************************************************
frappe.ui.form.on("Transaction in Accounts", {
    booking_vouchar_no(frm, cdt, cdn) {
        const row = locals[cdt][cdn];
        if (!row.booking_vouchar_no) return;

        frappe.call({
            method: "export_sanpra.export_sanpra.doctype.disposal_declaration.disposal_declaration.get_booking_balance",
            args: { booking: row.booking_vouchar_no }
        }).then(r => frappe.model.set_value(cdt, cdn, "booked_available_balance", r.message));
    },

    utilized_usd(frm, cdt, cdn) {
        calculate_amount(frm, cdt, cdn);
    },

    currency_rate(frm, cdt, cdn) {
        calculate_amount(frm, cdt, cdn);
    }
});

frappe.ui.form.on("EEFC Conversion", {
    bank_charges_deducted_usd(frm, cdt, cdn) {
        calculate_eefc_bank_charges_inr(cdt, cdn);
    },

    jv_amt_usd(frm, cdt, cdn) {
        calculate_eefc_jv_amt_inr(cdt, cdn);
        calculate_eefc_bank_charges_inr(cdt, cdn);
    },

    convert_amt_usd(frm, cdt, cdn) {
        calculate_eefc_convert_amt_inr(cdt, cdn);
    },

    convert_amt_inr(frm) {
        calculate_total_convert_amt_inr(frm);
        calculate_total_amounts(frm);
    },

    jv_currancy_rate(frm, cdt, cdn) {
        calculate_eefc_jv_amt_inr(cdt, cdn);
        calculate_eefc_convert_amt_inr(cdt, cdn);
        calculate_eefc_bank_charges_inr(cdt, cdn);
    },

    journal_entry(frm, cdt, cdn) {
        const row = locals[cdt][cdn];
        if (!row.journal_entry || !frm.doc.account) {
            frappe.model.set_value(cdt, cdn, "jv_currancy_rate", null);
            frappe.model.set_value(cdt, cdn, "jv_amt_usd", null);
            return;
        }

        const journal_entry = row.journal_entry;
        frappe.call({
            method: "export_sanpra.export_sanpra.doctype.disposal_declaration.disposal_declaration.get_eefc_journal_entry_details",
            args: { journal_entry, account: frm.doc.account }
        }).then(r => {
            if (row.journal_entry !== journal_entry) return;

            const details = r.message || {};
            frappe.model.set_value(cdt, cdn, "jv_currancy_rate", details.exchange_rate || 0);
            frappe.model.set_value(cdt, cdn, "jv_amt_usd", details.debit_in_account_currency || 0);
        });
    }
});

function calculate_eefc_bank_charges_inr(cdt, cdn) {
    const row = locals[cdt][cdn];
    const amount_inr = flt(row.bank_charges_deducted_usd || 0) * flt(row.jv_currancy_rate || 0);
    frappe.model.set_value(cdt, cdn, "bank_charges_deducted_inr", flt(amount_inr, 2));
}

function calculate_eefc_jv_amt_inr(cdt, cdn) {
    const row = locals[cdt][cdn];
    const amount_inr = flt(row.jv_amt_usd || 0) * flt(row.jv_currancy_rate || 0);
    frappe.model.set_value(cdt, cdn, "jv_amt_inr", flt(amount_inr, 2));
}

function calculate_eefc_convert_amt_inr(cdt, cdn) {
    const row = locals[cdt][cdn];
    const amount_inr = flt(row.convert_amt_usd || 0) * flt(row.jv_currancy_rate || 0);
    frappe.model.set_value(cdt, cdn, "convert_amt_inr", flt(amount_inr, 2));
}

function calculate_total_convert_amt_inr(frm) {
    const total = (frm.doc.eefc_conversion || []).reduce(
        (sum, row) => sum + flt(row.convert_amt_inr || 0),
        0
    );
    frm.set_value("total_convert_amt_inr", flt(total, 2));
}

// Calculate Remitted Amt INR
function calculate_amount(frm, cdt, cdn) {
    let row = locals[cdt][cdn];

    row.remitted_amt_inr = (row.utilized_usd || 0) * (row.currency_rate || 0);

    frm.refresh_field("transaction_in_accounts");
    calculate_total_amounts(frm);
}
// *********************************************************************************************

frappe.ui.form.on("Invoice Details", {
    invoice_no(frm, cdt, cdn) {
        let row = locals[cdt][cdn];
        if (!row.invoice_no) return;

        const invoice_no = row.invoice_no;
        frappe.call({
            method: "export_sanpra.export_sanpra.doctype.disposal_declaration.disposal_declaration.get_invoice_remaining_amount",
            args: { invoice_no }
        }).then(r => {
            if (row.invoice_no === invoice_no) {
                frappe.model.set_value(cdt, cdn, "invoice_amt_usd", r.message || 0);
            }
        });
    },
    invoice_amt_usd(frm, cdt, cdn) {
        calculate_bank_charges(frm, cdt, cdn);
        calculate_bank_charges_inr(frm, cdt, cdn);
    },

    received_amt_usd(frm, cdt, cdn) {
        calculate_bank_charges(frm, cdt, cdn);
        calculate_received_amt_inr(frm, cdt, cdn);
        calculate_bank_charges_inr(frm, cdt, cdn);
    },
    bank_charges_deducted_usd(frm, cdt, cdn) {
        calculate_bank_charges_inr(frm, cdt, cdn);
    },
    invoice_currancy_rate(frm, cdt, cdn) {
        calculate_invoice_amt_inr(frm, cdt, cdn);
        calculate_received_amt_inr(frm, cdt, cdn);
        calculate_bank_charges_inr(frm, cdt, cdn);
    }

    });

    // Calculate Bank Charges Deducted USD
    function calculate_bank_charges(frm, cdt, cdn) {
        let row = locals[cdt][cdn];

        row.bank_charges_deducted_usd = (row.invoice_amt_usd || 0) - (row.received_amt_usd || 0);

        frm.refresh_field("invoice_details");

    }

    // Calculate Invoice Amt INR
    function calculate_invoice_amt_inr(frm, cdt, cdn) {
        let row = locals[cdt][cdn];

        row.invoice_amt_inr = (row.invoice_currancy_rate || 0) * (row.invoice_amt_usd || 0);

        frm.refresh_field("invoice_details");
        calculate_total_amounts(frm);

    }

    // Calculate Received Amt INR
    function calculate_received_amt_inr(frm, cdt, cdn) {
        let row = locals[cdt][cdn];

        row.received_amt_inr = (row.received_amt_usd || 0) * (row.invoice_currancy_rate || 0);

        frm.refresh_field("invoice_details");

        calculate_total_amounts(frm);
    }

    // Calculate Bank Charges Deducted INR
    function calculate_bank_charges_inr(frm, cdt, cdn) {
        let row = locals[cdt][cdn];

        row.bank_charges_deducted_inr = (row.bank_charges_deducted_usd || 0) * (row.invoice_currancy_rate || 0);

        frm.refresh_field("invoice_details");
    }

    // Calculate Total Amounts
    function calculate_total_amounts(frm) {
        if (frm.doc.docstatus === 1) return;

        let total_remitted = 0;
        let total_received = 0;

        // Calculate Total Remitted Amt INR
        (frm.doc.transaction_in_accounts || []).forEach(row => {
            total_remitted += row.remitted_amt_inr || 0;
        });

        // Sum the received amount for both invoice and order modes.
        if (frm.doc.conversion_type === "Inward Against Invoice") {
            (frm.doc.invoice_details || []).forEach(row => {
                total_received += flt(row.received_amt_inr || 0);
            });
        } else if (frm.doc.conversion_type === "Inward Against Order") {
            (frm.doc.order_details || []).forEach(row => {
                total_received += flt(row.received_amt_inr || 0);
            });
        }

        frm.set_value("total_remitted_amt_inr", flt(total_remitted, 2));
        frm.set_value("total_received_amt_inr", flt(total_received, 2));
        const total_received_or_converted = frm.doc.conversion_type === "EEFC Transfer"
            ? flt(frm.doc.total_convert_amt_inr || 0)
            : total_received;
        frm.set_value("currency_rate_diff_inr", flt(total_remitted - total_received_or_converted, 2));
    }

frappe.ui.form.on("Order Details", {
    order_no(frm, cdt, cdn) {
        const row = locals[cdt][cdn];
        if (!row.order_no) return;

        const order_no = row.order_no;
        frappe.db.get_value("Sales Order", order_no, "conversion_rate").then(({ message }) => {
            if (locals[cdt][cdn].order_no !== order_no) return;
            frappe.model.set_value(cdt, cdn, "order_currancy_rate", flt(message && message.conversion_rate));
            calculate_order_inr(frm, cdt, cdn);
        });
        frappe.call({
            method: "export_sanpra.export_sanpra.doctype.disposal_declaration.disposal_declaration.get_order_remaining_amount",
            args: { order_no, current_row: row.name }
        }).then(r => {
            if (locals[cdt][cdn].order_no !== order_no) return;
            frappe.model.set_value(cdt, cdn, "order_amt_usd", flt(r.message));
            calculate_order_bank_charges(frm, cdt, cdn);
            calculate_order_inr(frm, cdt, cdn);
        });
    },
    order_amt_usd(frm, cdt, cdn) {
        calculate_order_bank_charges(frm, cdt, cdn);
        calculate_order_inr(frm, cdt, cdn);
    },
    received_amt_usd(frm, cdt, cdn) {
        calculate_order_bank_charges(frm, cdt, cdn);
        calculate_order_inr(frm, cdt, cdn);
    },
    bank_charges_deducted_usd(frm, cdt, cdn) {
        calculate_order_inr(frm, cdt, cdn);
    },
    order_currancy_rate(frm, cdt, cdn) {
        calculate_order_inr(frm, cdt, cdn);
    }
});

function calculate_order_bank_charges(frm, cdt, cdn) {
    const row = locals[cdt][cdn];
    frappe.model.set_value(cdt, cdn, "bank_charges_deducted_usd",
        flt(row.order_amt_usd) - flt(row.received_amt_usd));
}

function calculate_order_inr(frm, cdt, cdn) {
    const row = locals[cdt][cdn];
    const rate = flt(row.order_currancy_rate);
    frappe.model.set_value(cdt, cdn, "order_amt_inr", flt(row.order_amt_usd) * rate);
    frappe.model.set_value(cdt, cdn, "received_amt_inr", flt(row.received_amt_usd) * rate);
    frappe.model.set_value(cdt, cdn, "bank_charges_deducted_inr", flt(row.bank_charges_deducted_usd) * rate);
    calculate_total_amounts(frm);
}
