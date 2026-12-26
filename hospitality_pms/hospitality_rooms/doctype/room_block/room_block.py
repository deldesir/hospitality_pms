# Copyright (c) 2026, Globcom Qatar and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate, now_datetime

from hospitality_pms.hospitality_setup.structure_utils import validate_property_matches_parent
from hospitality_pms.services.base import lock_and_find, lock_and_read, lock_document
from hospitality_pms.services.exceptions import AvailabilityError, ConfigurationError
from hospitality_pms.services.rooms import follow_blocks


class RoomBlock(Document):
	"""A room, or a number of rooms of a type, out of sale from one date to another.

	The dates are what sells or closes the room (`services.rooms`). The room's own status only
	shows it on the days of the block, and `follow_blocks` writes it.

	Whoever gives a room holds the lock of the room and then reads its blocks. So a block takes
	the same lock before its own row, which `check_if_latest` locks at every save, submission and
	cancellation. In that order the two never wait for each other.
	"""

	def check_if_latest(self):
		self.lock_room()
		super().check_if_latest()

	def lock_room(self):
		if self.room and frappe.db.exists("Hotel Room", self.room):
			lock_document("Hotel Room", self.room)

	def validate(self):
		self.validate_target()
		self.validate_dates()
		self.validate_rooms_blocked()
		self.validate_property_consistency()

	def before_submit(self):
		# An amended or duplicated block brings the status of the old one, and would close nothing.
		self.status, self.released_on, self.released_by = "Active", None, None

		# Overlap only matters for a specific room: a type-level block is a
		# quantity held back from the pool, and several of those may legitimately
		# stack on the same date range.
		if self.room:
			self.validate_no_overlap()

	def on_submit(self):
		self.show_on_room()

	def on_cancel(self):
		self.db_set("status", "Cancelled")
		self.show_on_room()

	def show_on_room(self):
		if self.room:
			follow_blocks(self.property, [self.room])

	def release(self):
		"""Release an Active block ahead of its To Date.

		Not whitelisted: `rooms.open_by_hand` calls it for somebody who opens the room, and
		`maintenance.verify_and_release` for a repair that is done. Both check who asks.
		"""
		self.lock_active()

		self.db_set("status", "Released")
		self.db_set("released_on", now_datetime())
		self.db_set("released_by", frappe.session.user)
		self.show_on_room()

	def end_on(self, to_date):
		"""Move the last day of an Active block, for a repair that takes more or less time."""
		self.lock_active()

		before = self.to_date
		self.to_date = getdate(to_date)
		self.validate_dates()
		if self.room:
			self.validate_no_overlap()

		self.db_set("to_date", self.to_date)
		self.add_comment("Info", _("Last day moved from {0} to {1}").format(before, self.to_date))
		self.show_on_room()

	def lock_active(self):
		"""Take the room and the block, and refuse a block that somebody ended in the meantime."""
		self.lock_room()
		self.update(lock_and_read(self.doctype, self.name, ["docstatus", "status", "from_date", "to_date"]))

		if self.docstatus != 1:
			frappe.throw(_("Only a submitted block can be released."), exc=ConfigurationError)

		if self.status != "Active":
			frappe.throw(_("Only an Active block can be released."), exc=ConfigurationError)

	def validate_target(self):
		if self.room and self.room_type:
			frappe.throw(
				_("Set either Room or Room Type, not both - a block cannot target both at once."),
				exc=ConfigurationError,
			)

		if not self.room and not self.room_type:
			frappe.throw(
				_("Set either Room or Room Type to define what this block covers."),
				exc=ConfigurationError,
			)

	def validate_dates(self):
		if self.from_date and self.to_date and getdate(self.from_date) > getdate(self.to_date):
			frappe.throw(
				_("From Date {0} cannot be after To Date {1}.").format(self.from_date, self.to_date),
				exc=ConfigurationError,
			)

	def validate_rooms_blocked(self):
		if self.room:
			# A specific room is always exactly one room; the quantity field
			# does not apply, so it is normalised rather than flagged as an error.
			self.rooms_blocked = 1
			return

		if not self.rooms_blocked or self.rooms_blocked < 1:
			frappe.throw(
				_("Rooms Blocked must be at least 1 when blocking by Room Type."),
				exc=ConfigurationError,
			)

	def validate_property_consistency(self):
		validate_property_matches_parent(self, "Hotel Room", "room")
		validate_property_matches_parent(self, "Room Type", "room_type")

	def validate_no_overlap(self):
		overlapping = lock_and_find(
			self.doctype,
			{
				"room": self.room,
				"status": "Active",
				"docstatus": 1,
				"name": ("!=", self.name),
				"from_date": ("<=", self.to_date),
				"to_date": (">=", self.from_date),
			},
			["name"],
		)

		if overlapping:
			frappe.throw(
				_("Room {0} already has active block {1} covering {2} to {3}.").format(
					self.room, overlapping.name, self.from_date, self.to_date
				),
				exc=AvailabilityError,
			)
