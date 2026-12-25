"""A payment typed by mistake is taken back on the folio.

The worked example throughout: a guest owes 1 000 and pays it, and 10 000 is typed as
well. The folio then reads -10 000, and taking the 10 000 back brings it to 0.

What is defended besides that figure: the row stays, with its reason and who took it back;
a payment recorded elsewhere too (in the accounts, or with a payment provider) is not
taken back here while it still stands there; and a payment taken back is never posted
afterwards, nor holds the folio or the business date open.
"""

import json
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import flt

from hospitality_pms.api import checkout as checkout_api
from hospitality_pms.api import folio as folio_api
from hospitality_pms.services import durability
from hospitality_pms.services import folio as folio_service
from hospitality_pms.services import posting as posting_service
from hospitality_pms.services.exceptions import (
	ConfigurationError,
	FolioError,
	PermissionDeniedError,
	PostingError,
)
from hospitality_pms.tests.posting_world import PostingWorld, payment_totals

REASON = "Typed 10 000 instead of 1 000"


class PaymentReversalTestCase(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.world = PostingWorld("PREV", "PV")
		cls.finance = cls.world.fixtures.user(
			"rev-finance", ["Finance Manager"], properties=[cls.world.property]
		)
		cls.agent = cls.world.fixtures.user(
			"rev-agent", ["Front Office Agent"], properties=[cls.world.property]
		)
		frappe.db.commit()

	@classmethod
	def tearDownClass(cls):
		cls.world.teardown()
		super().tearDownClass()

	def setUp(self):
		frappe.set_user("Administrator")
		durability.purge_operations(property_name=self.world.property)
		self.folio = self.world.folio()

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		durability.purge_operations(property_name=self.world.property)

	# -- the worked example ------------------------------------------------

	def _owe(self, amount: float = 1000):
		# Laundry carries no tax here, so what is owed is the amount itself.
		self.world.charge(self.folio, "Laundry", amount, 0, f"{self.folio}:charge")

	def _pay(self, amount: float, key: str = "paid") -> str:
		return self.world.payment(self.folio, amount, f"{self.folio}:{key}")["row"]

	def _overpaid(self) -> tuple[str, str]:
		"""Owes 1 000, paid 1 000, and 10 000 typed by mistake."""
		self._owe()

		return self._pay(1000), self._pay(10000, "mistake")

	def _reverse(self, row: str, reason: str = REASON) -> dict:
		frappe.set_user(self.finance)

		return folio_api.reverse_payment(folio=self.folio, payment_row=row, reason=reason)

	def _payment(self, payload: dict, row: str) -> dict:
		return next(line for line in payload["payments"] if line["name"] == row)

	def _balance(self) -> float:
		return flt(frappe.db.get_value("Guest Folio", self.folio, "balance"), 2)

	def _assert_refused(self, row: str, words: str) -> str:
		"""No button for it, a refusal that says why, and nothing changed."""
		before = self._balance()

		self.assertFalse(self._payment(folio_api.get_folio(self.folio), row)["can_be_reversed"])

		with self.assertRaises(FolioError) as caught:
			self._reverse(row)

		self.assertIn(words, str(caught.exception))
		self.assertFalse(frappe.db.get_value("Folio Payment", row, "is_reversed"))
		self.assertEqual(self._balance(), before)

		return str(caught.exception)


class TestTakingAPaymentBack(PaymentReversalTestCase):
	def test_the_balance_no_longer_counts_it_and_the_row_stays(self):
		paid, mistake = self._overpaid()
		self.assertEqual(self._balance(), -10000)

		payload = self._reverse(mistake)

		self.assertEqual(flt(payload["folio"]["balance"], 2), 0)
		self.assertEqual(flt(payload["folio"]["total_payments"], 2), 1000)
		self.assertEqual(self._balance(), 0)

		row = self._payment(payload, mistake)
		self.assertEqual(flt(row["amount"]), 10000)
		self.assertTrue(row["is_reversed"])
		self.assertEqual(row["reversal_reason"], REASON)
		self.assertFalse(row["can_be_reversed"])

		other = self._payment(payload, paid)
		self.assertFalse(other["is_reversed"])
		self.assertTrue(other["can_be_reversed"])

	def test_a_reason_is_required(self):
		_, mistake = self._overpaid()

		for reason in ("", "   "):
			with self.subTest(reason=reason), self.assertRaises(FolioError):
				self._reverse(mistake, reason)

		self.assertEqual(self._balance(), -10000)

	def test_the_front_desk_role_is_refused(self):
		_, mistake = self._overpaid()
		frappe.set_user(self.agent)

		with self.assertRaises(PermissionDeniedError):
			folio_api.reverse_payment(folio=self.folio, payment_row=mistake, reason=REASON)

		self.assertEqual(self._balance(), -10000)

	def test_a_second_call_is_refused_and_changes_nothing(self):
		_, mistake = self._overpaid()
		self._reverse(mistake)

		with self.assertRaises(FolioError) as caught:
			self._reverse(mistake)

		self.assertIn("already been reversed", str(caught.exception))
		self.assertEqual(self._balance(), 0)
		self.assertEqual(len(self._log()), 1)

	def test_the_log_says_what_who_and_why(self):
		_, mistake = self._overpaid()
		self._reverse(mistake)

		(entry,) = self._log()
		self.assertEqual(flt(entry["amount"]), -10000)
		self.assertEqual(entry["reason"], REASON)
		self.assertEqual(entry["changed_by"], self.finance)
		self.assertEqual(json.loads(entry["details"])["payment_row"], mistake)

	def _log(self) -> list[dict]:
		return frappe.get_all(
			"Folio Log",
			filters={"folio": self.folio, "action": "Payment reversed"},
			fields=["amount", "reason", "changed_by", "details"],
		)

	def test_a_deposit_with_a_typed_reference_can_be_taken_back(self):
		"""A cheque number is not a payment provider's reference."""
		row = folio_service.post_payment(
			self.folio,
			10000,
			"Cheque",
			payment_type="Deposit",
			reference="CHQ-0042",
			idempotency_key=f"{self.folio}:cheque",
		)["row"]

		self.assertEqual(flt(self._reverse(row)["folio"]["balance"], 2), 0)


class TestPaymentsThatAreNotTakenBackHere(PaymentReversalTestCase):
	def test_a_payment_in_the_accounts_waits_for_its_document(self):
		self._owe()
		row = self._pay(1000)
		posting_service.post_folio_invoice(self.folio)
		entry = posting_service.post_folio_payment(self.folio, row)["erp_document"]

		message = self._assert_refused(row, "its own document in the accounts")

		self.assertNotIn(entry, message, msg="the refusal disclosed a Payment Entry name")
		self.assertEqual(payment_totals(entry)["docstatus"], 1)

		# Finance withdraws the document: the folio may now follow.
		frappe.set_user("Administrator")
		document = frappe.get_doc("Payment Entry", entry)
		document.flags.ignore_permissions = True
		document.cancel()

		self.assertTrue(self._payment(folio_api.get_folio(self.folio), row)["can_be_reversed"])
		self.assertEqual(flt(self._reverse(row)["folio"]["balance"], 2), 1000)

	def test_a_payment_through_a_provider_is_refunded_instead(self):
		self._owe()
		row = folio_service.post_payment(
			self.folio,
			1000,
			"Online Gateway",
			reference="TXN-0001",
			provider_reference="ch_0001",
			idempotency_key=f"gateway:{self.folio}",
		)["row"]

		self._assert_refused(row, "Refund it instead")

	def test_money_given_back_is_not_taken_back(self):
		self._owe()
		self._pay(1000)
		row = folio_service.post_payment(
			self.folio, 200, "Cash", payment_type="Refund", idempotency_key=f"{self.folio}:refund"
		)["row"]

		self._assert_refused(row, "given back to the guest")

	def test_a_settled_or_closed_folio_is_put_back_under_review_first(self):
		self._owe()
		posting_service.post_folio_invoice(self.folio)
		row = self._pay(1000)

		for status in (folio_service.UNDER_REVIEW, folio_service.READY, folio_service.SETTLED):
			folio_service.transition(self.folio, status, reason="Checkout")
		self._assert_refused(row, "under review")

		frappe.set_user("Administrator")
		folio_service.transition(self.folio, folio_service.CLOSED, reason="Checkout")
		self._assert_refused(row, "under review")

		frappe.set_user("Administrator")
		folio_service.transition(self.folio, folio_service.UNDER_REVIEW, reason="Correction")
		self.assertEqual(flt(self._reverse(row)["folio"]["balance"], 2), 1000)

	def test_a_disputed_folio_can_be_corrected(self):
		_, mistake = self._overpaid()
		folio_service.transition(self.folio, folio_service.DISPUTED, reason="Guest disagrees")

		self.assertEqual(flt(self._reverse(mistake)["folio"]["balance"], 2), 0)

	def test_a_cancelled_till_receipt_still_takes_its_payment_back(self):
		"""The till's own path: the document is leaving the accounts in the same step."""
		self._owe()
		row = self._pay(1000)
		posting_service.post_folio_invoice(self.folio)
		posting_service.post_folio_payment(self.folio, row)

		folio_service.reverse_payment(self.folio, row, "Receipt cancelled", check_role=False)

		self.assertEqual(self._balance(), 1000)


class TestAReversedPaymentAndTheAccounts(PaymentReversalTestCase):
	def test_it_is_not_posted_and_the_folio_still_reconciles(self):
		_, mistake = self._overpaid()
		self._reverse(mistake)

		frappe.set_user("Administrator")
		checkout_api.post_folio(self.folio)

		(entry,) = posting_service.folio_erp_documents(self.folio, "Payment Entry")
		self.assertEqual(flt(payment_totals(entry)["paid_amount"]), 1000)

		report = posting_service.reconcile_folio(self.folio)
		self.assertEqual(report["unposted_payments"], [])
		self.assertEqual(report["payment_variance"], 0)
		self.assertTrue(report["is_reconciled"], msg=report)

	def test_posting_it_by_name_is_refused(self):
		_, mistake = self._overpaid()
		self._reverse(mistake)

		frappe.set_user("Administrator")
		with self.assertRaises(PostingError):
			posting_service.post_folio_payment(self.folio, mistake)

		self.assertEqual(posting_service.folio_erp_documents(self.folio, "Payment Entry"), [])

	def test_a_posting_that_had_failed_is_not_retried(self):
		"""It would otherwise be attempted again, and keep the business date open."""
		_, mistake = self._overpaid()
		frappe.db.commit()

		with (
			patch.object(
				posting_service, "_build_and_submit_payment", side_effect=ConfigurationError("no account")
			),
			self.assertRaises(ConfigurationError),
		):
			posting_service.post_folio_payment(self.folio, mistake)

		frappe.db.rollback()
		self.assertEqual(self._failed_postings(), [self.folio])

		self._reverse(mistake)

		self.assertEqual(self._failed_postings(), [])

	def _failed_postings(self) -> list[str]:
		return [row["reference_name"] for row in durability.failed_posting_operations(self.world.property)]
