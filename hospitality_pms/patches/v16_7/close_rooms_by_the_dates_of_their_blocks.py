"""Tell the rooms a Room Block closed from those somebody closed by hand.

A block wrote `Blocked` on its room when it was submitted, for every date, and nothing on the room
said that a block had done it. The room now names the block that closes it (`room_block`), is
`Blocked` on the days of the block only, and is sold on the others.

The status log says who closed a room last: a block signed its entry. A room that names one is
handed over to the dates of its blocks, which open it when none covers today. A room closed by
hand stays closed. One without any entry is a block's when it has a block still active.
"""

import frappe

from hospitality_pms.services.rooms import BLOCK_DOCTYPE, INVENTORY, LOG_DOCTYPE, ROOM_DOCTYPE, follow_blocks


def execute():
	properties = set()
	for room in frappe.get_all(
		ROOM_DOCTYPE,
		filters={"inventory_status": "Blocked", "room_block": ("is", "not set")},
		fields=["name", "property"],
		limit_page_length=0,
	):
		block = _closed_by(room.name)
		if block:
			frappe.db.set_value(ROOM_DOCTYPE, room.name, "room_block", block, update_modified=False)
			properties.add(room.property)

	# Every hotel, and not only those above: a block may cover today whose room was opened by hand.
	for property_name in {*properties, *frappe.get_all("Property", filters={"is_active": 1}, pluck="name")}:
		follow_blocks(property_name)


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
