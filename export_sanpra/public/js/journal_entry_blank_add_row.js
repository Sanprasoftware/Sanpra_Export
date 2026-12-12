frappe.ui.form.on("Journal Entry", {
	refresh(frm) {
		if (!frm.__journal_entry_totals_patched && frm.cscript.update_totals) {
			// The totals are configured to show two decimal places. Calculate the
			// displayed difference at that same precision to avoid float residue
			// such as -0.004 when the displayed totals are equal.
			const update_totals = frm.cscript.update_totals;
			frm.cscript.update_totals = function (...args) {
				const result = update_totals.apply(this, args);
				const debit = flt(frm.doc.total_debit, 2);
				const credit = flt(frm.doc.total_credit, 2);
				frm.doc.difference = flt(debit - credit, 2);
				frm.refresh_field("difference");
				return result;
			};
			frm.__journal_entry_totals_patched = true;
		}
		frm.doc.difference = flt(
			flt(frm.doc.total_debit, 2) - flt(frm.doc.total_credit, 2),
			2
		);
		frm.refresh_field("difference");

		if (frm.__blank_accounts_add_patched) return;

		// ERPNext normally copies Account, Party and the outstanding difference
		// from existing rows here. Keep a genuinely new row at its defaults.
		frm.cscript.accounts_add = function (doc, cdt, cdn) {
			const row = frappe.get_doc(cdt, cdn);
			if (!row.exchange_rate) row.exchange_rate = 1;
			frm.cscript.update_totals(doc);
		};

		frm.__blank_accounts_add_patched = true;
	},
});
