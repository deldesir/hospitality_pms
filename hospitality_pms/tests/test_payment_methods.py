"""The payment methods a site adds are offered at the desk and reach the accounts.

A hotel adds its own with Customize Form, which writes a Property Setter on the Select. The
server validates against that list, so the screens have to be sent the same one.
"""

import frappe
from frappe.custom.doctype.property_setter.property_setter import make_property_setter
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days

from hospitality_pms.api import folio as folio_api
from hospitality_pms.api import front_office as front_office_api
from hospitality_pms.services import folio as folio_service
from hospitality_pms.services import posting as posting_service
from hospitality_pms.tests.night_audit_world import NightAuditWorld

ADDED = "WV2 Mobile Money"


class TestPaymentMethods(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.world = NightAuditWorld("PMTH", "PM", rooms=2)
		cls.agent = cls.world.fixtures.user(
			"pm-agent", ["Front Office Agent"], properties=[cls.world.property]
		)
		cls.housekeeper = cls.world.fixtures.user(
			"pm-hk", ["Housekeeping Manager"], properties=[cls.world.property]
		)

		if not frappe.db.exists("Mode of Payment", ADDED):
			frappe.get_doc(
				{"doctype": "Mode of Payment", "mode_of_payment": ADDED, "type": "General", "enabled": 1}
			).insert(ignore_permissions=True)
		cls.world.fixtures.track("Mode of Payment", ADDED)
		cls.departing = cls.world.check_in_guest(0, nights=1)["folio"]
		frappe.db.commit()

	@classmethod
	def tearDownClass(cls):
		cls.world.teardown()
		super().tearDownClass()

	def setUp(self):
		frappe.set_user("Administrator")
		self.folio = self.world.folio()

	def tearDown(self):
		frappe.set_user("Administrator")
		# The rollback also gives back a list the site had already changed.
		frappe.db.rollback()
		frappe.db.delete(
			"Property Setter",
			{"doc_type": "Folio Payment", "field_name": "payment_method", "value": ("like", f"%{ADDED}%")},
		)
		frappe.db.commit()
		frappe.clear_cache(doctype="Folio Payment")

	def _customise(self):
		"""What Customize Form writes, with the blank first line a Select often has."""
		make_property_setter(
			"Folio Payment", "payment_method", "options", f"\nCash\nBank Transfer\n{ADDED}", "Text"
		)
		frappe.clear_cache(doctype="Folio Payment")

	def _departures(self) -> dict:
		return front_office_api.departures(
			property=self.world.property, on_date=str(add_days(self.world.business_date, 1))
		)

	def test_the_folio_carries_the_methods_of_the_site(self):
		self.assertNotIn(ADDED, folio_api.get_folio(self.folio)["payment_methods"])

		self._customise()
		frappe.set_user(self.agent)

		self.assertEqual(folio_api.get_folio(self.folio)["payment_methods"], ["Cash", "Bank Transfer", ADDED])

	def test_the_departures_board_carries_them_with_the_folio_figures(self):
		self._customise()

		frappe.set_user(self.agent)
		board = self._departures()
		self.assertIn(self.departing, [row["folio"] for row in board["rows"]])
		self.assertEqual(board["payment_methods"], ["Cash", "Bank Transfer", ADDED])

		# A role that is not shown the folio takes no payment either.
		frappe.set_user(self.housekeeper)
		self.assertNotIn("payment_methods", self._departures())

	def test_an_added_method_is_accepted_and_posted_under_its_own_name(self):
		self.world.charge(self.folio, "Laundry", 1000, 0, f"{self.folio}:charge")

		with self.assertRaises(frappe.ValidationError):
			self._pay()

		self._customise()
		row = self._pay()["row"]

		self.assertEqual(folio_service.get_balance(self.folio), 0)

		posting_service.post_folio_invoice(self.folio)
		entry = posting_service.post_folio_payment(self.folio, row)["erp_document"]

		self.assertEqual(frappe.db.get_value("Payment Entry", entry, "mode_of_payment"), ADDED)

	def _pay(self) -> dict:
		return folio_api.post_payment(
			folio=self.folio, amount=1000, payment_method=ADDED, idempotency_key=f"{self.folio}:added"
		)
