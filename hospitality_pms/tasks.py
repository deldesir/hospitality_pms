"""Scheduled work.

Each task runs for every active property and is defensive by design: one
property's failure must not stop the others, because these run unattended and a
silent halt is indistinguishable from nothing needing done.
"""

import frappe

from hospitality_pms.services.property import get_active_properties


def _for_each_property(label: str, fn):
	"""Run a job per active property, logging failures without aborting the rest."""
	results = []

	for property_name in get_active_properties():
		try:
			results.append({"property": property_name, "result": fn(property_name)})
		except Exception:  # noqa: BLE001
			frappe.log_error(
				title=f"Hospitality PMS scheduled task failed: {label}",
				message=f"Property {property_name}\n\n{frappe.get_traceback()}",
			)

	return results


def sweep_guest_service_sla():
	"""Escalate guest requests past their due time."""
	from hospitality_pms.services.guest_services import sweep_sla

	return _for_each_property("guest service SLA sweep", sweep_sla)


def expire_booking_requests():
	"""Write down the booking requests nobody answered in time.

	Tidying only. A request reads as expired, and cannot be confirmed, from the minute its
	answer was due, so a late or stopped scheduler changes nothing a guest or the desk sees.
	"""
	from hospitality_pms.services.booking_requests import expire_due

	return _for_each_property("booking request expiry", expire_due)


def follow_room_blocks():
	"""Show on the rooms which of them a block closes today.

	The night audit does it when it moves the date. This is for a date that moved another way, by a
	restored backup for one, and no sale depends on it: those read the dates of the blocks.
	"""
	from hospitality_pms.services.rooms import follow_blocks

	return _for_each_property("room blocks", follow_blocks)


def forget_old_booking_requests():
	"""Delete the booking requests that came to nothing, and the numbers no longer needed.

	By channel and not by active property: what a hotel that has closed its line, or closed
	altogether, knows of a guest is forgotten at the same age.
	"""
	from hospitality_pms.services.booking_requests import CHANNEL_DOCTYPE, forget_old

	for channel in frappe.get_all(CHANNEL_DOCTYPE, pluck="name"):
		try:
			forget_old(channel)
		except Exception:  # noqa: BLE001
			frappe.log_error(
				title="Hospitality PMS scheduled task failed: old booking requests",
				message=f"Channel {channel}\n\n{frappe.get_traceback()}",
			)


def sync_channels():
	"""Push availability to every active channel."""
	from hospitality_pms.services.channel import sync_all

	return _for_each_property("channel sync", sync_all)


def retry_failed_integrations():
	"""Re-run the external operations that are due for another attempt.

	Claims from the durable operation ledger and dispatches a real handler.
	Before Wave 3 this incremented a counter and called nothing.
	"""
	from hospitality_pms.services.retry import retry_due_operations

	return _for_each_property("integration failure retry", retry_due_operations)


def reconcile_ambiguous_operations():
	"""Establish the outcome of operations whose answer never arrived.

	Asks the provider what it did; never re-issues the instruction. Operations
	whose adapter cannot be queried stay where they are, waiting for a person.
	"""
	from hospitality_pms.services.retry import reconcile_due_operations

	return _for_each_property("ambiguous operation reconciliation", reconcile_due_operations)
