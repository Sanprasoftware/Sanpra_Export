// Copyright (c) 2026, contact@sanpra.co.in and contributors
// For license information, please see license.txt

frappe.ui.form.on("Disposal Declaration", {
    refresh(frm) {
        frm.set_query("booking_vouchar_no", "transaction_in_accounts", function () {
            return {
                query: "export_sanpra.export_sanpra.doctype.disposal_declaration.disposal_declaration.get_available_bookings"
            };
        });
        set_invoice_query(frm);
        calculate_total_amounts(frm);
    },

    customer_name(frm) {
        set_invoice_query(frm);
        frm.refresh_field("invoice_details");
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

        // Calculate Total Received Amt INR
        (frm.doc.invoice_details || []).forEach(row => {
            total_received += row.received_amt_inr || 0;
        });

        frm.set_value("total_remitted_amt_inr", flt(total_remitted, 2));
        frm.set_value("total_received_amt_inr", flt(total_received, 2));
        frm.set_value("currency_rate_diff_inr", flt(total_remitted - total_received, 2));
    }
