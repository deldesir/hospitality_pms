"""Guest folio endpoints.

Every mutating endpoint takes an operation key from the caller and refuses the
request without one (HPMS-DEC-031, P2-3).

The key identifies the *user action*, not the HTTP attempt. The client mints it
once when the operator submits, resends it unchanged on every retry of that
submission, and mints a new one only when the operator starts something else.
The server never invents one: a key generated per request is regenerated on
retry, which is precisely how a lost response became a second charge.
"""

import frappe
from frappe import _

from hospitality_pms.services import folio as service
from hospitality_pms.services.base import authorise_document, require_operation_key

FOLIO_DOCTYPE = "Guest Folio"

#: Payment types the ungated `post_payment` front door accepts. Everything else -
#: a `Refund`, a `Credit` - is a correction that moves money back to the guest,
#: and corrections have a gated home (`api.payments.refund`): a role, a reason
#: and a refundable-balance check. `post_payment` grants none of those, so it is
#: held to the two receipt types that only ever bring money *in* (FIN-4).
_UNGATED_PAYMENT_TYPES = ("Payment", "Deposit")


#: Posting fields that describe an ERP document rather than the folio.
#:
#: Front Office holds no permission on `Financial Posting Log`, `Sales Invoice`
#: or `Payment Entry`, and the posting-service identity buys *execution*, not
#: disclosure - it cannot be borrowed by an endpoint to widen a read. So the
#: cashier is told **whether** a row reached the accounting system, which is
#: operational fact it needs to answer "can I close this folio", and the ERP
#: document name only if the caller may read that DocType.
_INVOICE_DOCTYPE = "Sales Invoice"
_PAYMENT_ENTRY_DOCTYPE = "Payment Entry"


def _posting_disclosure() -> dict:
	"""Which ERP document names this caller may be told, asked once per request."""
	return {
		"invoice": frappe.has_permission(_INVOICE_DOCTYPE, "read"),
		"payment_entry": frappe.has_permission(_PAYMENT_ENTRY_DOCTYPE, "read"),
	}


def _charge_source(row) -> dict:
	"""Where a charge came from, when the caller may read that source.

	16.7.4's room service path stamps `reference_doctype`/`reference_name` onto
	the charge it posts, so a cashier can answer "what is this 120 for". The
	link is only disclosed to a caller who may read the source DocType - a
	charge on a folio is not authority over the order that produced it.
	"""
	if not row.reference_doctype or not row.reference_name:
		return {}

	if not frappe.has_permission(row.reference_doctype, "read"):
		return {}

	return {"source_doctype": row.reference_doctype, "source_name": row.reference_name}


@frappe.whitelist(methods=["GET"])
def get_folio(folio: str) -> dict:
	"""One folio with its charges, payments and balance."""
	doc = authorise_document(FOLIO_DOCTYPE, folio, "read")
	may_read = _posting_disclosure()

	return {
		"folio": {
			"name": doc.name,
			"folio_status": doc.folio_status,
			"folio_type": doc.folio_type,
			"guest": doc.guest,
			"guest_name": doc.guest_name,
			"stay": doc.stay,
			"reservation": doc.reservation,
			"room": doc.room,
			"currency": doc.currency,
			"total_charges": doc.total_charges,
			"total_taxes": doc.total_taxes,
			"total_payments": doc.total_payments,
			"total_adjustments": doc.total_adjustments,
			"balance": doc.balance,
			"billing_instructions": doc.billing_instructions,
		},
		"charges": [
			{
				"name": row.name,
				"charge_date": row.charge_date,
				"business_date": row.business_date,
				"charge_type": row.charge_type,
				"description": row.description,
				"quantity": row.quantity,
				"amount": row.amount,
				"tax_amount": row.tax_amount,
				"total_amount": row.total_amount,
				"payer": row.payer,
				"is_reversed": row.is_reversed,
				"reversal_of": row.reversal_of,
				# About the line, not the caller: the role is checked when it is reversed.
				"can_be_reversed": not row.is_reversed
				and not row.reversal_of
				and service.charge_reversal_refusal(row) is None,
				# Whether the revenue reached ERPNext. A boolean, not a
				# document: the folio owns the fact, the accounting system owns
				# the paperwork.
				"is_posted_to_erp": bool(row.is_posted_to_erp),
				**_charge_source(row),
				**({"sales_invoice": row.sales_invoice} if may_read["invoice"] else {}),
			}
			for row in doc.charges
		],
		"payments": [
			{
				"name": row.name,
				"payment_date": row.payment_date,
				"payment_type": row.payment_type,
				"payment_method": row.payment_method,
				"amount": row.amount,
				"reference": row.reference,
				"payer": row.payer,
				"provider_reference": row.provider_reference,
				"is_reversed": bool(row.is_reversed),
				"reversal_reason": row.reversal_reason,
				# About the payment, not the caller: the role is checked when it is reversed.
				"can_be_reversed": not row.is_reversed
				and service.payment_reversal_refusal(doc, row) is None,
				"is_posted_to_erp": bool(row.is_posted_to_erp),
				**({"payment_entry": row.payment_entry} if may_read["payment_entry"] else {}),
			}
			for row in doc.payments
		],
		"payment_methods": service.payment_methods(),
		"allowed_transitions": sorted(service.TRANSITIONS.get(doc.folio_status, set())),
		# So a screen can tell "no invoice on this row" from "you may not be
		# told which invoice".
		"disclosure": dict(may_read),
	}


@frappe.whitelist(methods=["POST"])
def post_charge(
	folio: str,
	charge_type: str,
	description: str,
	amount: float,
	idempotency_key: str,
	quantity: float = 1,
	tax_amount: float = 0,
	payer: str = "Guest",
) -> dict:
	"""Post a charge, once per operation key however many times it is sent."""
	authorise_document(FOLIO_DOCTYPE, folio, "write")

	# `SIGNED_CHARGE_TYPES` (Adjustment, Discount) are corrections, not trading:
	# their whole point is a negative line that moves the balance, and the service
	# permits that sign *only* because the workflows that reach them -
	# `post_adjustment`, `reverse_charge` - already demand an elevated role and a
	# recorded reason. This front door demands neither, so an ordinary agent could
	# post `Adjustment -100` and drain the balance with no approval and nothing in
	# the audit trail to tell it from a real charge. Those types belong to the
	# gated adjustment endpoint; refuse them here (FIN-3).
	if charge_type in service.SIGNED_CHARGE_TYPES:
		frappe.throw(
			_(
				"A {0} is a correction and cannot be posted as a charge. Use the "
				"adjustment endpoint (folio.post_adjustment), which records who "
				"approved it and why."
			).format(_(charge_type)),
			frappe.ValidationError,
		)

	return service.post_charge(
		folio,
		charge_type,
		description,
		float(amount),
		quantity=float(quantity or 1),
		tax_amount=float(tax_amount or 0),
		payer=payer,
		idempotency_key=require_operation_key(idempotency_key, "Posting a charge"),
	)


@frappe.whitelist(methods=["POST"])
def post_payment(
	folio: str,
	amount: float,
	payment_method: str,
	idempotency_key: str,
	payment_type: str = "Payment",
	reference: str | None = None,
	payer: str = "Guest",
) -> dict:
	authorise_document(FOLIO_DOCTYPE, folio, "write")

	# A `Refund` flips the sign into a cash-out and is exempt from the closed-day
	# fence; a `Credit` reduces what the guest owes without money arriving. Both
	# are corrections that belong to the gated refund path (api.payments.refund) -
	# a role, a reason, a refundable-balance check - none of which this front door
	# applies. Hold it to the receipt types that only bring money in (FIN-4).
	if payment_type not in _UNGATED_PAYMENT_TYPES:
		frappe.throw(
			_(
				"A {0} cannot be recorded here. Returning money to a guest is a "
				"correction: use the refund endpoint (payments.refund), which "
				"records who approved it and why."
			).format(_(payment_type)),
			frappe.ValidationError,
		)

	return service.post_payment(
		folio,
		float(amount),
		payment_method,
		payment_type=payment_type,
		reference=reference,
		payer=payer,
		idempotency_key=require_operation_key(idempotency_key, "Recording a payment"),
	)


@frappe.whitelist(methods=["POST"])
def reverse_charge(folio: str, charge_row: str, reason: str) -> dict:
	"""Reverse a charge. Finance authority and a reason are enforced by the service."""
	authorise_document(FOLIO_DOCTYPE, folio, "write")

	service.reverse_charge(folio, charge_row, reason)

	return get_folio(folio)


@frappe.whitelist(methods=["POST"])
def reverse_payment(folio: str, payment_row: str, reason: str) -> dict:
	"""Reverse a payment recorded by mistake. Finance authority and a reason are enforced by the service."""
	authorise_document(FOLIO_DOCTYPE, folio, "write")

	service.reverse_payment(folio, payment_row, reason)

	return get_folio(folio)


@frappe.whitelist(methods=["POST"])
def post_adjustment(
	folio: str, amount: float, description: str, reason: str, idempotency_key: str, payer: str = "Guest"
) -> dict:
	authorise_document(FOLIO_DOCTYPE, folio, "write")

	service.post_adjustment(
		folio,
		float(amount),
		description,
		reason,
		payer=payer,
		idempotency_key=require_operation_key(idempotency_key, "Posting an adjustment"),
	)

	return get_folio(folio)


@frappe.whitelist(methods=["POST"])
def split_folio(folio: str, charge_rows: list | str, payer: str = "Company") -> dict:
	"""Move selected charges onto a new folio for company-pay separation."""
	authorise_document(FOLIO_DOCTYPE, folio, "write")

	rows = frappe.parse_json(charge_rows) if isinstance(charge_rows, str) else list(charge_rows)

	if not rows:
		frappe.throw(_("Select at least one charge to move."))

	target = service.split_folio(folio, rows, payer=payer)

	return {"source": get_folio(folio), "target": get_folio(target)}


@frappe.whitelist(methods=["POST"])
def transition(folio: str, target: str, reason: str | None = None) -> dict:
	authorise_document(FOLIO_DOCTYPE, folio, "write")

	service.transition(folio, target, reason=reason)

	return get_folio(folio)
