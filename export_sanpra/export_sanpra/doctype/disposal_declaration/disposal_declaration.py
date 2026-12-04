# Copyright (c) 2026, contact@sanpra.co.in and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document
from frappe.utils import flt


class DisposalDeclaration(Document):
	# DISPOSAL DECLARATION JOURNAL ENTRIES: create all three entries on submit.
	def on_submit(self):
		create_utilised_fw_journal_entry(self)
		create_invoice_details_journal_entry(self)
		create_currency_difference_journal_entry(self)


def create_utilised_fw_journal_entry(doc):
	marker = f"Disposal Declaration {doc.name} - Utilised FW Contract Details"
	if _submit_existing(marker):
		return

	company = _company(doc)
	currency = frappe.db.get_value("Company", company, "default_currency")
	accounts = {row.account for row in doc.transaction_in_accounts if row.account}
	template, debit_rows, credit_row = _utilised_template(company, accounts)
	je = _new_je(doc, company, marker, template)
	remitted = 0

	for row in doc.transaction_in_accounts:
		account_currency = frappe.db.get_value("Account", row.account, "account_currency")
		amount = flt(row.remitted_amt_inr, 2) if account_currency == currency else flt(row.utilized_usd, 2)
		rate = 1 if account_currency == currency else flt(row.currency_rate, 9)
		je.append("accounts", {
			"account": row.account,
			"account_currency": account_currency,
			"exchange_rate": rate,
			"debit_in_account_currency": amount,
			"cost_center": debit_rows[row.account].cost_center,
		})
		remitted += flt(row.remitted_amt_inr, 2)

	je.append("accounts", {
		"account": credit_row.account,
		"account_currency": credit_row.account_currency,
		"exchange_rate": credit_row.exchange_rate,
		"credit_in_account_currency": remitted,
		"cost_center": credit_row.cost_center,
	})
	_save_and_submit(je)


def create_invoice_details_journal_entry(doc):
	marker = f"Disposal Declaration {doc.name} - Invoice Details"
	if _submit_existing(marker):
		return

	company = _company(doc)
	currency = frappe.db.get_value("Company", company, "default_currency")
	template, receivable, charges, remittance = _invoice_template(company)
	je = _new_je(doc, company, marker, template)
	base_received = 0
	charges_total = sum(flt(row.bank_charges_deducted_inr, 2) for row in doc.invoice_details)

	for row in doc.invoice_details:
		invoice = frappe.db.get_value("Sales Invoice", row.invoice_no, ["debit_to", "customer"], as_dict=True)
		account_currency = frappe.db.get_value("Account", invoice.debit_to, "account_currency")
		amount = flt(row.received_amt_inr, 2) if account_currency == currency else flt(row.received_amt_usd, 2)
		rate = 1 if account_currency == currency else flt(row.invoice_currancy_rate, 9)
		je.append("accounts", {
			"account": invoice.debit_to,
			"account_currency": account_currency,
			"exchange_rate": rate,
			"party_type": "Customer",
			"party": invoice.customer or doc.customer_name,
			"reference_type": "Sales Invoice",
			"reference_name": row.invoice_no,
			"credit_in_account_currency": amount,
			"cost_center": receivable.cost_center,
		})
		base_received += amount if account_currency == currency else flt(amount * rate, 3)

	if charges_total:
		je.append("accounts", {
			"account": charges.account,
			"account_currency": charges.account_currency,
			"exchange_rate": charges.exchange_rate,
			"debit_in_account_currency": charges_total,
			"cost_center": charges.cost_center,
		})

	remittance_amount = flt(base_received - charges_total, 3)
	if remittance.account_currency != currency:
		remittance_amount /= flt(remittance.exchange_rate or 1, 9)
	je.append("accounts", {
		"account": remittance.account,
		"account_currency": remittance.account_currency,
		"exchange_rate": remittance.exchange_rate,
		"debit_in_account_currency": remittance_amount,
		"cost_center": remittance.cost_center,
	})
	je.remark = "\n".join(
		f"{flt(row.received_amt_inr, 2)} against Sales Invoice {row.invoice_no}"
		for row in doc.invoice_details
	)
	_save_and_submit(je)


def create_currency_difference_journal_entry(doc):
	amount = abs(flt(doc.currency_rate_diff_inr, 2))
	if not amount:
		return

	marker = f"Disposal Declaration {doc.name} - Currency Rate Diff"
	if _submit_existing(marker):
		return

	company = _company(doc)
	template, debit, credit = _currency_template(company)
	je = _new_je(doc, company, marker, template)
	je.multi_currency = 0
	if flt(doc.currency_rate_diff_inr, 2) > 0:
		debit, credit = credit, debit

	company_currency = frappe.db.get_value("Company", company, "default_currency")
	for row, side in ((debit, "debit"), (credit, "credit")):
		currency = frappe.db.get_value("Account", row.account, "account_currency")
		rate = flt(row.exchange_rate or 1, 9)
		value = amount if currency == company_currency else amount / rate
		je.append("accounts", {
			"account": row.account,
			"account_currency": currency,
			"exchange_rate": 1 if currency == company_currency else rate,
			"debit_in_account_currency": value if side == "debit" else 0,
			"credit_in_account_currency": value if side == "credit" else 0,
			"cost_center": row.cost_center,
		})
	_save_and_submit(je)


def _utilised_template(company, accounts):
	for name in _templates(company, "Utilised FW Contract Details"):
		template = frappe.get_doc("Journal Entry", name)
		debits = {row.account: row for row in template.accounts if flt(row.debit_in_account_currency) > 0}
		credits = [row for row in template.accounts if flt(row.credit_in_account_currency) > 0]
		if accounts.issubset(debits) and len(credits) == 1:
			return template, debits, credits[0]
	frappe.throw("No matching Utilised FW Contract Journal Entry template found.")


def _invoice_template(company):
	for name in _templates(company, "Invoice Details"):
		template = frappe.get_doc("Journal Entry", name)
		receivable = next((r for r in template.accounts if r.reference_type == "Sales Invoice" and flt(r.credit_in_account_currency) > 0), None)
		charges = next((r for r in template.accounts if r.account_type == "Expense Account" and flt(r.debit_in_account_currency) > 0), None)
		remittance = [r for r in template.accounts if flt(r.debit_in_account_currency) > 0 and r is not charges and r.reference_type != "Sales Invoice"]
		if receivable and charges and len(remittance) == 1:
			return template, receivable, charges, remittance[0]
	frappe.throw("No matching Invoice Details Journal Entry template found.")


def _currency_template(company):
	for name in _templates(company, "Currency Rate Diff"):
		template = frappe.get_doc("Journal Entry", name)
		debits = [r for r in template.accounts if flt(r.debit_in_account_currency) > 0]
		credits = [r for r in template.accounts if flt(r.credit_in_account_currency) > 0]
		if len(debits) == len(credits) == 1:
			return template, debits[0], credits[0]
	frappe.throw("No matching Currency Rate Diff Journal Entry template found.")


def _templates(company, phrase):
	return frappe.get_all(
		"Journal Entry",
		filters={"company": company, "docstatus": ["<", 2], "user_remark": ["like", f"%{phrase}%"]},
		pluck="name",
		order_by="creation desc",
		limit=100,
	)


def _company(doc):
	account = next((r.account for r in doc.transaction_in_accounts if r.account), None)
	return frappe.db.get_value("Account", account, "company")


def _new_je(doc, company, marker, template):
	je = frappe.new_doc("Journal Entry")
	je.voucher_type = "Journal Entry"
	je.naming_series = "E/REM/JV.FY./.#"
	je.company = company
	je.posting_date = doc.voucher_date
	je.multi_currency = 1
	je.custom_cost_center = template.custom_cost_center
	je.custom_disposal_declaration_id = doc.name
	je.user_remark = marker
	return je


def _submit_existing(marker):
	name = frappe.db.get_value("Journal Entry", {"user_remark": marker, "docstatus": ["<", 2]}, "name")
	if not name:
		return False
	je = frappe.get_doc("Journal Entry", name)
	if je.docstatus == 0:
		je.submit()
	return True


def _save_and_submit(je):
	je.set_new_name(force=True)
	while frappe.db.exists("Journal Entry", je.name):
		je.set_new_name(force=True)
	je.save(ignore_permissions=True)
	je.submit()


def _used_amount(booking):
	return flt(
		frappe.db.sql(
			"""SELECT SUM(t.utilized_usd)
			   FROM `tabTransaction in Accounts` t
			   JOIN `tabDisposal Declaration` d ON d.name = t.parent
			   WHERE d.docstatus = 1
			     AND t.parenttype = 'Disposal Declaration'
			     AND t.parentfield = 'transaction_in_accounts'
			     AND t.booking_vouchar_no = %s""",
			(booking,),
		)[0][0],
		2,
	)


@frappe.whitelist()
def get_booking_balance(booking):
	amount = flt(frappe.db.get_value("Forward Booking", booking, "amount"), 2)
	return max(amount - _used_amount(booking), 0)


@frappe.whitelist()
def get_invoice_remaining_amount(invoice_no):
	total = flt(
		frappe.db.sql(
			"""SELECT SUM(amount)
			   FROM `tabSales Invoice Item`
			   WHERE parent = %s AND parenttype = 'Sales Invoice'""",
			(invoice_no,),
		)[0][0],
		2,
	)
	received = flt(
		frappe.db.sql(
			"""SELECT SUM(i.received_amt_usd)
			   FROM `tabInvoice Details` i
			   JOIN `tabDisposal Declaration` d ON d.name = i.parent
			   WHERE d.docstatus = 1
			     AND i.parenttype = 'Disposal Declaration'
			     AND i.parentfield = 'invoice_details'
			     AND i.invoice_no = %s""",
			(invoice_no,),
		)[0][0],
		2,
	)
	return max(total - received, 0)


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def get_available_bookings(doctype, txt, searchfield, start, page_len, filters):
	return frappe.db.sql(
		"""SELECT b.name
		   FROM `tabForward Booking` b
		   LEFT JOIN (
			   SELECT t.booking_vouchar_no, SUM(t.utilized_usd) AS used
			   FROM `tabTransaction in Accounts` t
			   JOIN `tabDisposal Declaration` d ON d.name = t.parent
			   WHERE d.docstatus = 1
			     AND t.parenttype = 'Disposal Declaration'
			     AND t.parentfield = 'transaction_in_accounts'
			   GROUP BY t.booking_vouchar_no
		   ) u ON u.booking_vouchar_no = b.name
		   WHERE (IFNULL(b.amount, 0) <= 0
		      OR ROUND(IFNULL(u.used, 0), 2) < ROUND(b.amount, 2))
		     AND b.name LIKE %(txt)s
		   ORDER BY b.name LIMIT %(page_len)s OFFSET %(start)s""",
		{"txt": f"%{txt}%", "start": start, "page_len": page_len},
	)
