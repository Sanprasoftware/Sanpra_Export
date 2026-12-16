# Copyright (c) 2026, contact@sanpra.co.in and contributors
# For license information, please see license.txt

import frappe
from erpnext.accounts.party import get_party_account
from frappe.model.document import Document
from frappe.utils import flt


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def search_customers_by_account(doctype, txt, searchfield, start, page_len, filters):
	"""Return customers whose default account table includes the requested account."""
	if not frappe.has_permission("Customer", "read"):
		return []

	account = (filters or {}).get("account")
	if not account:
		return []

	candidates = frappe.db.sql(
		"""select distinct c.name
		from `tabCustomer` c
		inner join `tabParty Account` pa
			on pa.parent = c.name
			and pa.parenttype = 'Customer'
			and pa.parentfield = 'accounts'
		where pa.account = %(account)s
			and (c.name like %(search)s or c.customer_name like %(search)s)
		order by c.name
		limit %(start)s, %(page_len)s""",
		{
			"account": account,
			"search": f"%{txt or ''}%",
			"start": int(start or 0),
			"page_len": int(page_len or 20),
		},
		as_dict=True,
	)
	names = [row.name for row in candidates]
	if not names:
		return []

	visible = frappe.get_list(
		"Customer",
		filters={"name": ["in", names]},
		fields=["name", "customer_name"],
		limit_page_length=len(names),
	)
	return [[row.name, row.customer_name or row.name] for row in visible]


class DisposalDeclaration(Document):
	def validate(self):
		if self.conversion_type != "Inward Against Order":
			return

		for row in self.order_details or []:
			if not row.order_no:
				continue

			rate = flt(frappe.db.get_value("Sales Order", row.order_no, "conversion_rate"), 9)
			if not rate:
				continue

			row.order_currancy_rate = rate
			if not flt(row.order_amt_usd):
				row.order_amt_usd = get_order_remaining_amount(row.order_no, row.name)
			row.order_amt_inr = flt(flt(row.order_amt_usd, 2) * rate, 2)
			row.received_amt_inr = flt(flt(row.received_amt_usd, 2) * rate, 2)
			row.bank_charges_deducted_inr = flt(flt(row.bank_charges_deducted_usd, 2) * rate, 2)

	# Create the conversion-specific, utilization, and currency-difference entries.
	def on_submit(self):
		_create_conversion_entry(self, include_invoice=True)
		create_utilised_fw_journal_entry(self)
		create_currency_difference_journal_entry(self)

	def on_update_after_submit(self):
		# Backfill missing conversion entries; marker checks prevent duplicates.
		_create_conversion_entry(self)

	def on_cancel(self):
		cancel_linked_journal_entries(self)


def _create_conversion_entry(doc, include_invoice=False):
	handlers = {
		"Inward Against Order": create_order_details_journal_entry,
		"EEFC Transfer": create_eefc_conversion_journal_entry,
	}
	if include_invoice:
		handlers["Inward Against Invoice"] = create_invoice_details_journal_entry
	handler = handlers.get(doc.conversion_type)
	if handler:
		handler(doc)


def cancel_linked_journal_entries(doc):
	journal_entries = frappe.get_all(
		"Journal Entry",
		filters={"custom_disposal_declaration_id": doc.name, "docstatus": 1},
		pluck="name",
	)
	for name in journal_entries:
		journal_entry = frappe.get_doc("Journal Entry", name)
		journal_entry.flags.ignore_permissions = True
		journal_entry.cancel()


def create_utilised_fw_journal_entry(doc):
	marker = f"Disposal Declaration {doc.name} - Utilised FW Contract Details"
	if _submit_existing(marker):
		return

	company = _company(doc)
	currency = frappe.db.get_value("Company", company, "default_currency")
	je = _new_je(doc, company, marker)
	remitted = 0

	for row in doc.transaction_in_accounts:
		if not row.account:
			continue
		account_currency = frappe.db.get_value("Account", row.account, "account_currency")
		amount = flt(row.remitted_amt_inr, 2) if account_currency == currency else flt(row.utilized_usd, 2)
		rate = 1 if account_currency == currency else flt(row.currency_rate, 9)
		je.append("accounts", {
			"account": row.account,
			"account_currency": account_currency,
			"exchange_rate": rate,
			"debit_in_account_currency": amount,
		})
		remitted += flt(row.remitted_amt_inr, 2)

	credit_account = "UNION BANK REMITTANCE ACCOUNT - NFPL - NFPL"
	credit_account_currency = frappe.db.get_value("Account", credit_account, "account_currency")
	if not credit_account_currency:
		frappe.throw(f"Account {credit_account} was not found.")
	credit_amount = remitted
	credit_rate = 1
	if credit_account_currency != currency:
		if credit_account_currency != "USD":
			frappe.throw(f"{credit_account} must use {currency} or USD currency.")
		credit_amount = sum(flt(row.utilized_usd, 2) for row in doc.transaction_in_accounts if row.account)
		if not credit_amount:
			frappe.throw("Utilized USD amount is required for the remittance credit account.")
		credit_rate = flt(remitted / credit_amount, 9)
	je.append("accounts", {
		"account": credit_account,
		"account_currency": credit_account_currency,
		"exchange_rate": credit_rate,
		"credit_in_account_currency": credit_amount,
	})
	_save_and_submit(je)


def create_invoice_details_journal_entry(doc):
	_create_receivable_journal_entry(doc, "invoice_details", "Sales Invoice", "Invoice Details")


def create_order_details_journal_entry(doc):
	_create_receivable_journal_entry(doc, "order_details", "Sales Order", "Order Details")


def _create_receivable_journal_entry(doc, table_field, source_type, label):
	rows = doc.get(table_field)
	marker = f"Disposal Declaration {doc.name} - {label}"
	if _submit_existing(marker):
		return
	if not rows:
		return

	company = _company(doc)
	currency = frappe.db.get_value("Company", company, "default_currency")
	is_order = source_type == "Sales Order"
	if is_order:
		template, receivable_template, charges, remittance = _order_template(company)
	else:
		template, receivable_template, charges, remittance = _invoice_template(company)
	je = _new_je(doc, company, marker, template)
	base_received = 0
	base_conversion_rounding = 0
	charges_total = sum(flt(row.bank_charges_deducted_inr, 2) for row in rows)
	rate_field = "order_currancy_rate" if is_order else "invoice_currancy_rate"

	for row in rows:
		source_name = row.order_no if is_order else row.invoice_no
		source = frappe.db.get_value(
			source_type, source_name,
			["customer", "docstatus", "conversion_rate", "company"] if is_order else ["customer", "docstatus", "debit_to", "company"],
			as_dict=True,
		)
		if not source:
			frappe.throw(f"{source_type} {source_name} was not found.")
		if source.docstatus != 1:
			frappe.throw(f"{source_type} {source_name} must be submitted before creating the Journal Entry.")
		if source.company != company:
			frappe.throw(f"{source_type} {source_name} must belong to company {company}.")
		receivable_account = get_party_account("Customer", source.customer, company) if is_order else source.debit_to
		if not receivable_account:
			frappe.throw(f"Could not determine the receivable account for {source_type} {source_name}.")
		account_currency = frappe.db.get_value("Account", receivable_account, "account_currency")
		amount_usd = flt(row.received_amt_usd, 2) + flt(row.bank_charges_deducted_usd, 2)
		amount_inr = flt(row.received_amt_inr, 2) + flt(row.bank_charges_deducted_inr, 2)
		amount = amount_inr if account_currency == currency else amount_usd
		referenced_amount = flt(row.received_amt_inr, 2) if account_currency == currency else flt(row.received_amt_usd, 2)
		bank_charge_amount = flt(row.bank_charges_deducted_inr, 2) if account_currency == currency else flt(row.bank_charges_deducted_usd, 2)
		row_rate = flt(row.get(rate_field), 9)
		if is_order and not row_rate:
			row_rate = flt(source.conversion_rate, 9)
		rate = 1 if account_currency == currency else row_rate
		if not rate:
			frappe.throw(f"Exchange rate is required for {source_type} {source_name}.")
		if referenced_amount:
			je.append("accounts", {
				"account": receivable_account,
				"account_currency": account_currency,
				"exchange_rate": rate,
				"party_type": "Customer",
				"party": source.customer or doc.customer_name,
				"reference_type": source_type,
				"reference_name": source_name,
				"credit_in_account_currency": referenced_amount,
				"cost_center": receivable_template.cost_center,
			})
		if bank_charge_amount:
			je.append("accounts", {
				"account": receivable_account,
				"account_currency": account_currency,
				"exchange_rate": rate,
				"party_type": "Customer",
				"party": source.customer or doc.customer_name,
				"credit_in_account_currency": bank_charge_amount,
				"cost_center": receivable_template.cost_center,
			})
		if account_currency == currency:
			base_received += amount
		else:
			converted_amount = flt(amount * rate, 2)
			base_received += converted_amount
			base_conversion_rounding += flt(amount * rate, 3) - converted_amount

	if charges_total:
		je.append("accounts", {
			"account": charges.account,
			"account_currency": charges.account_currency,
			"exchange_rate": charges.exchange_rate,
			"debit_in_account_currency": charges_total,
			"cost_center": charges.cost_center,
		})

	remittance_amount = flt(base_received + base_conversion_rounding - charges_total, 3)
	if remittance.account_currency != currency:
		remittance_amount /= flt(remittance.exchange_rate or 1, 9)
	je.append("accounts", {
		"account": remittance.account,
		"account_currency": remittance.account_currency,
		"exchange_rate": remittance.exchange_rate,
		"debit_in_account_currency": remittance_amount,
		"cost_center": remittance.cost_center,
	})
	name_field = "order_no" if is_order else "invoice_no"
	je.remark = "\n".join(f"{flt(row.received_amt_inr, 2)} against {source_type} {row.get(name_field)}" for row in rows)
	_save_and_submit(je)


def create_eefc_conversion_journal_entry(doc):
	marker = f"EEFC Convertion Table\n{doc.name}"
	if _submit_existing(marker):
		return
	if not doc.eefc_conversion:
		return

	company = _company(doc)
	company_currency = frappe.db.get_value("Company", company, "default_currency")
	je = frappe.new_doc("Journal Entry")
	je.voucher_type = "Journal Entry"
	je.company = company
	je.posting_date = doc.voucher_date
	je.multi_currency = 1
	je.custom_disposal_declaration_id = doc.name
	je.user_remark = marker

	charges_account = None
	for row in doc.eefc_conversion:
		if not row.journal_entry:
			frappe.throw("Select the source Journal Entry in each EEFC Conversion row.")
		source = frappe.get_doc("Journal Entry", row.journal_entry)
		if source.docstatus != 1 or source.company != company:
			frappe.throw(f"Journal Entry {row.journal_entry} must be submitted and belong to {company}.")

		eefc_account_row = next(
			(
				account_row for account_row in source.accounts
				if account_row.account == doc.account and flt(account_row.debit_in_account_currency) > 0
			),
			None,
		)
		if not eefc_account_row:
			frappe.throw(f"Journal Entry {row.journal_entry} has no debit entry for EEFC account {doc.account}.")
		if not je.custom_cost_center:
			je.custom_cost_center = eefc_account_row.cost_center

		remittance_account = eefc_account_row.against_account
		if not remittance_account:
			credit_rows = [account_row for account_row in source.accounts if flt(account_row.credit_in_account_currency) > 0]
			if len(credit_rows) != 1:
				frappe.throw(f"Could not identify the remittance account in Journal Entry {row.journal_entry}.")
			remittance_account = credit_rows[0].account

		rate = flt(row.jv_currancy_rate, 9)
		converted_usd = flt(row.convert_amt_usd, 2)
		converted_inr = flt(row.convert_amt_inr, 2)
		charges_usd = flt(row.bank_charges_deducted_usd, 2)
		charges_inr = flt(row.bank_charges_deducted_inr, 2)
		if not rate:
			frappe.throw(f"Exchange rate is missing for EEFC conversion from {row.journal_entry}.")
		if charges_inr and not charges_account:
			_, _, charges_account, _ = _invoice_template(company)
		cost_center = eefc_account_row.cost_center or je.custom_cost_center or (charges_account.cost_center if charges_account else None)

		remittance_currency = frappe.db.get_value("Account", remittance_account, "account_currency")
		remittance_amount = converted_inr if remittance_currency == company_currency else converted_usd
		je.append("accounts", {
			"account": remittance_account,
			"account_currency": remittance_currency,
			"exchange_rate": 1 if remittance_currency == company_currency else rate,
			"debit_in_account_currency": remittance_amount,
			"cost_center": cost_center,
		})
		je.append("accounts", {
			"account": doc.account,
			"account_currency": eefc_account_row.account_currency,
			"exchange_rate": rate,
			"credit_in_account_currency": converted_usd + charges_usd,
			"cost_center": cost_center,
		})
		if charges_inr:
			je.append("accounts", {
				"account": charges_account.account,
				"account_currency": charges_account.account_currency,
				"exchange_rate": charges_account.exchange_rate,
				"debit_in_account_currency": charges_inr,
				"cost_center": cost_center,
			})

	je.remark = "\n".join(
		f"{flt(row.convert_amt_usd, 2)} USD converted from Journal Entry {row.journal_entry}"
		for row in doc.eefc_conversion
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
		account = row.account
		if side == "debit":
			account = frappe.db.get_value(
				"Account",
				{"account_name": "CURRENCY RATE DIFFERENCE", "company": company, "is_group": 0},
				"name",
			)
			if not account:
				frappe.throw(f"Account CURRENCY RATE DIFFERENCE - {company} not found.")
		elif side == "credit":
			account = "UNION BANK REMITTANCE ACCOUNT - NFPL - NFPL"
		currency = frappe.db.get_value("Account", account, "account_currency")
		rate = flt(row.exchange_rate or 1, 9)
		value = amount if currency == company_currency else amount / rate
		je.append("accounts", {
			"account": account,
			"account_currency": currency,
			"exchange_rate": 1 if currency == company_currency else rate,
			"debit_in_account_currency": value if side == "debit" else 0,
			"credit_in_account_currency": value if side == "credit" else 0,
			"cost_center": row.cost_center,
		})
	_save_and_submit(je)


def _invoice_template(company):
	for name in _templates(company):
		template = frappe.get_doc("Journal Entry", name)
		receivable = next((r for r in template.accounts if r.account_type == "Receivable" and flt(r.credit_in_account_currency) > 0), None)
		charges = next((r for r in template.accounts if r.account_type == "Expense Account" and flt(r.debit_in_account_currency) > 0), None)
		remittance = [r for r in template.accounts if flt(r.debit_in_account_currency) > 0 and r is not charges and r.reference_type != "Sales Invoice"]
		if receivable and charges and len(remittance) == 1:
			return template, receivable, charges, remittance[0]
	frappe.throw("No matching Invoice Details Journal Entry template found.")


def _order_template(company):
	for name in _templates(company, include_cancelled=True):
		template = frappe.get_doc("Journal Entry", name)
		receivable = next((r for r in template.accounts if r.account_type == "Receivable" and flt(r.credit_in_account_currency) > 0), None)
		charges = next((r for r in template.accounts if r.account_type == "Expense Account" and flt(r.debit_in_account_currency) > 0), None)
		remittance = [r for r in template.accounts if flt(r.debit_in_account_currency) > 0 and r is not charges and r.reference_type != "Sales Order"]
		if receivable and charges and len(remittance) == 1:
			return template, receivable, charges, remittance[0]
	frappe.throw("No matching Order Details Journal Entry template found.")


def _currency_template(company):
	for name in _templates(company):
		if frappe.db.get_value("Journal Entry", name, "custom_disposal_declaration_id"):
			continue
		template = frappe.get_doc("Journal Entry", name)
		debits = [r for r in template.accounts if flt(r.debit_in_account_currency) > 0]
		credits = [r for r in template.accounts if flt(r.credit_in_account_currency) > 0]
		if len(debits) == len(credits) == 1:
			if any(
				frappe.db.get_value("Account", row.account, "account_type") in ("Receivable", "Payable")
				for row in (debits[0], credits[0])
			):
				continue
			if not debits[0].cost_center or not credits[0].cost_center:
				continue
			return template, debits[0], credits[0]
	frappe.throw("No matching Currency Rate Diff Journal Entry template found.")


def _templates(company, include_cancelled=False):
	return frappe.get_all(
		"Journal Entry",
		filters={
			"company": company,
			"docstatus": ["<", 3 if include_cancelled else 2],
		},
		pluck="name",
		order_by="creation desc",
		limit=100,
	)


def _company(doc):
	account = next((r.account for r in doc.transaction_in_accounts if r.account), None)
	return frappe.db.get_value("Account", account, "company")


def _new_je(doc, company, marker, template=None):
	je = frappe.new_doc("Journal Entry")
	je.voucher_type = "Journal Entry"
	je.company = company
	je.posting_date = doc.voucher_date
	je.multi_currency = 1
	je.custom_cost_ccodenter = template.custom_cost_center if template else None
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
	je.naming_series = "E/REM/JV.FY./.#"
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
	return _remaining_amount("Sales Invoice", "Invoice Details", "invoice_details", "invoice_no", invoice_no)


@frappe.whitelist()
def get_order_remaining_amount(order_no, current_row=None):
	return _remaining_amount(
		"Sales Order", "Order Details", "order_details", "order_no", order_no,
		exclude_row=current_row,
	)


def _remaining_amount(source_type, detail_type, table_field, link_field, source_name, include_drafts=False, exclude_row=None):
	total = frappe.db.sql(
		f"SELECT SUM(amount) FROM `tab{source_type} Item` WHERE parent = %s AND parenttype = %s",
		(source_name, source_type),
	)[0][0]
	status_filter = "d.docstatus < 2" if include_drafts else "d.docstatus = 1"
	exclude_row_filter = "AND x.name != %s" if exclude_row else ""
	params = [table_field, source_name]
	if exclude_row:
		params.append(exclude_row)
	received = frappe.db.sql(
		f"""SELECT SUM(x.received_amt_usd) FROM `tab{detail_type}` x
			JOIN `tabDisposal Declaration` d ON d.name = x.parent
			WHERE {status_filter} AND x.parenttype = 'Disposal Declaration'
			  AND x.parentfield = %s AND x.{link_field} = %s {exclude_row_filter}""",
		params,
	)[0][0]
	return max(flt(total, 2) - flt(received, 2), 0)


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
		   WHERE b.docstatus = 1
		     AND IFNULL(b.amount, 0) > 0
		     AND ROUND(IFNULL(u.used, 0), 2) < ROUND(b.amount, 2)
		     AND b.name LIKE %(txt)s
		   ORDER BY b.name LIMIT %(page_len)s OFFSET %(start)s""",
		{"txt": f"%{txt}%", "start": start, "page_len": page_len},
	)


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def get_available_eefc_journal_entries(doctype, txt, searchfield, start, page_len, filters):
	account = (filters or {}).get("account")
	if not account:
		return []

	return frappe.db.sql(
		"""SELECT DISTINCT je.name
		   FROM `tabJournal Entry` je
		   JOIN `tabJournal Entry Account` jea ON jea.parent = je.name
		   WHERE je.docstatus = 1
		     AND jea.account = %(account)s
		     AND IFNULL(jea.debit_in_account_currency, 0) > 0
		     AND je.naming_series = 'E/REM/JV.FY./.#'
		     AND je.name LIKE %(txt)s
		   ORDER BY je.name
		   LIMIT %(page_len)s OFFSET %(start)s""",
		{
			"account": account,
			"txt": f"%{txt}%",
			"start": start,
			"page_len": page_len,
		},
	)


@frappe.whitelist()
def get_eefc_journal_entry_details(journal_entry, account):
	if not journal_entry or not account:
		return {}

	if frappe.db.get_value("Journal Entry", journal_entry, "docstatus") != 1:
		return {}

	source_row = frappe.db.get_value(
		"Journal Entry Account",
		{"parent": journal_entry, "parenttype": "Journal Entry", "account": account},
		["exchange_rate", "debit_in_account_currency"],
		as_dict=True,
	)
	if not source_row:
		return {}

	converted_amount = flt(
		frappe.db.sql(
			"""SELECT SUM(e.convert_amt_usd)
			   FROM `tabEEFC Conversion` e
			   JOIN `tabDisposal Declaration` d ON d.name = e.parent
			   WHERE d.docstatus = 1
			     AND e.parenttype = 'Disposal Declaration'
			     AND e.parentfield = 'eefc_conversion'
			     AND e.journal_entry = %s""",
			(journal_entry,),
		)[0][0],
		2,
	)
	return {
		"exchange_rate": flt(source_row.exchange_rate, 2),
		"debit_in_account_currency": max(
			flt(source_row.debit_in_account_currency, 2) - converted_amount,
			0,
		),
	}
