"""Tell the rooms a Room Block closed from those somebody closed by hand.

A block wrote `Blocked` on its room when it was submitted, for every date, and nothing on the room
said that a block had done it. The room now names the block that closes it (`room_block`), is
`Blocked` on the days of the block only, and is sold on the others.

The status log says who closed a room last: a block signed its entry. A room that names one is
handed over to the dates of its blocks, which open it when none covers today. A room closed by
hand stays closed. One without any entry is a block's when it has a block still active.

A room out of service stayed closed until its repair was verified, whatever the date said, and is
now sold from the day after. A repair whose date has passed keeps its room closed for some more
days, so that the hotel sees the date before anybody books the room. A room put back in service
under a ticket that still closed it goes back to what the ticket says.
"""

import frappe
from frappe import _
from frappe.utils import add_days, getdate

from hospitality_pms.services.maintenance import REPAIR_DAYS
from hospitality_pms.services.rooms import (
	BLOCK_DOCTYPE,
	BLOCKING_MAINTENANCE,
	INVENTORY,
	LOG_DOCTYPE,
	MAINTENANCE,
	ROOM_DOCTYPE,
	TICKET_DOCTYPE,
	follow_blocks,
	latest_day,
	open_repairs,
	set_status,
)


def execute():
	hotels = frappe.get_all("Property", filters={"business_date": ("is", "set")}, pluck="name")
	for room in frappe.get_all(
		ROOM_DOCTYPE,
		filters={"inventory_status": "Blocked", "room_block": ("is", "not set"), "property": ("in", hotels)},
		pluck="name",
		limit_page_length=0,
	):
		block = _closed_by(room)
		if block:
			_back_under_repair(room)
			frappe.db.set_value(ROOM_DOCTYPE, room, "room_block", block, update_modified=False)

	for room in frappe.get_all(
		ROOM_DOCTYPE,
		filters={"maintenance_status": ("in", tuple(BLOCKING_MAINTENANCE)), "property": ("in", hotels)},
		pluck="name",
		limit_page_length=0,
	):
		_give_time(room)

	# Every hotel: a block may cover today whose room was opened by hand.
	for property_name in hotels:
		follow_blocks(property_name)


def _back_under_repair(room: str):
	"""A room somebody put back in service while the block of an open ticket still closed it."""
	repairs = open_repairs([room]).get(room)
	if not repairs or frappe.db.get_value(ROOM_DOCTYPE, room, "maintenance_status") in BLOCKING_MAINTENANCE:
		return

	ticket = repairs[-1].reference_name
	kept = frappe.db.get_value(TICKET_DOCTYPE, ticket, "out_of_service_status")
	set_status(
		room,
		MAINTENANCE,
		kept if kept in BLOCKING_MAINTENANCE else "Out of Service",
		reason=_("Maintenance ticket {0} is not verified").format(ticket),
		reference_doctype=TICKET_DOCTYPE,
		reference_name=ticket,
		force=True,
	)


def _give_time(room: str):
	"""Move the last day of a repair that is late, whatever the inventory status of its room."""
	repairs = open_repairs([room]).get(room)
	if not repairs:
		return

	block = repairs[-1]
	day = latest_day(frappe.db.get_value(ROOM_DOCTYPE, room, "property"))
	if getdate(block.to_date) < day:
		until = add_days(day, REPAIR_DAYS)
		frappe.db.set_value(BLOCK_DOCTYPE, block.name, "to_date", until)
		frappe.get_doc(BLOCK_DOCTYPE, block.name).add_comment(
			"Info", _("Last day moved from {0} to {1}").format(block.to_date, until)
		)


def _closed_by(room: str) -> str | None:
	"""The block that closed the room, or None when somebody did."""
	last = frappe.get_all(
		LOG_DOCTYPE,
		filters={"room": room, "dimension": INVENTORY},
		fields=["reference_doctype", "reference_name"],
		order_by="changed_at desc, creation desc",
		limit=1,
	)
	if last:
		return last[0].reference_name if last[0].reference_doctype == BLOCK_DOCTYPE else None

	return frappe.db.get_value(BLOCK_DOCTYPE, {"room": room, "docstatus": 1, "status": "Active"}, "name")
