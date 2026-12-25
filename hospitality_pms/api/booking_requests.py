"""The reception's page of booking requests sent from outside.

Guarded on `Reservation`, because that is what a yes creates: whoever may write a booking at
the desk may answer a request for one. The staging table itself stays closed to the front
office (`setup/permissions.py`), since it also holds the raw messages of travel sites, so the
rows are read by the service, and the property is always taken from the row.
"""

import frappe
from frappe import _

from hospitality_pms.services import booking_requests as service
from hospitality_pms.services.base import require_permission
from hospitality_pms.services.exceptions import HospitalityPMSError, throw
from hospitality_pms.services.property import require_property_access, resolve_property

RESERVATION_DOCTYPE = "Reservation"


def _of_a_property_of_mine(request: str) -> str:
	"""The request's name, once its property is known to be one the user works in."""
	property_name = frappe.db.get_value(service.REQUEST_DOCTYPE, {"name": request}, "property")
	if not property_name:
		throw(_("This booking request does not exist."), exc=HospitalityPMSError)
	require_property_access(property_name)
	return request


@frappe.whitelist(methods=["GET"])
def board(property: str | None = None) -> dict:
	"""Waiting requests, confirmed guests who are late, messages, numbers that must call."""
	require_permission(RESERVATION_DOCTYPE, "write")

	return service.get_board(resolve_property(property))


@frappe.whitelist(methods=["GET"])
def pending(property: str | None = None) -> dict:
	"""How many wait and which came last: the count in the menu and the signal."""
	require_permission(RESERVATION_DOCTYPE, "write")

	return service.get_pending(resolve_property(property))


@frappe.whitelist(methods=["POST"])
def confirm(request: str, accepted_total: float | str | None = None) -> dict:
	"""Say yes. A room that has gone, a new price and an hour past are answers, not errors."""
	require_permission(RESERVATION_DOCTYPE, "create")

	return service.confirm(_of_a_property_of_mine(request), accepted_total=accepted_total)


@frappe.whitelist(methods=["POST"])
def decline(request: str) -> dict:
	require_permission(RESERVATION_DOCTYPE, "write")

	return service.decline(_of_a_property_of_mine(request))


@frappe.whitelist(methods=["POST"])
def release(request: str) -> dict:
	"""Give back the room of a guest who has not come."""
	require_permission(RESERVATION_DOCTYPE, "write")

	return service.release(_of_a_property_of_mine(request))


@frappe.whitelist(methods=["POST"])
def set_call_only(request: str, call_only: int = 1) -> dict:
	"""Send the number of this request to the telephone, or serve it again."""
	require_permission(RESERVATION_DOCTYPE, "write")

	return service.set_call_only(_of_a_property_of_mine(request), bool(int(call_only or 0)))


@frappe.whitelist(methods=["POST"])
def close_message(request: str) -> dict:
	"""A message has been dealt with."""
	require_permission(RESERVATION_DOCTYPE, "write")

	return service.close_message(_of_a_property_of_mine(request))
