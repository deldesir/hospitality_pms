# Copyright (c) 2026, Globcom Qatar and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document

from hospitality_pms.services.exceptions import ConfigurationError, throw

#: Long enough that nobody guesses it, at whatever rate they are allowed to try.
KEY_LENGTH = 40


class BookingChannel(Document):
	def validate(self):
		if self.takes_requests:
			self.validate_request_settings()
			self.stop_sync_on_a_new_request_channel()
			self.make_request_key()

	def validate_request_settings(self):
		"""Only a channel the hotel owns takes requests: a travel site sends bookings.

		And only for a property with a telephone, which is where the guest is sent whenever the
		line cannot help him.
		"""
		if self.channel_type != "Website":
			throw(
				_("Only a channel of type Website takes booking requests; {0} is of type {1}.").format(
					self.channel_name, _(self.channel_type)
				),
				exc=ConfigurationError,
			)
		if self.property and not frappe.db.get_value("Property", self.property, "phone"):
			throw(
				_("Property {0} has no telephone. Add its number first: the messages to guests ask them to call it.").format(
					self.property
				),
				exc=ConfigurationError,
			)

	def stop_sync_on_a_new_request_channel(self):
		"""A caller asks when a guest does, so nothing is pushed to it.

		The boxes are ticked by default and would send the hotel's availability every half
		hour to an address nobody gave. Cleared once, when requests are switched on; a site
		that also takes a push can have them ticked again.
		"""
		if self.has_value_changed("takes_requests"):
			self.push_availability = self.push_rates = self.pull_reservations = 0

	def make_request_key(self):
		"""Give the caller a key, shown this once: only its encrypted form is kept."""
		if self.request_key:
			typed = not self.is_dummy_password(self.request_key)
			if typed and (len(self.request_key) < KEY_LENGTH or ":" in self.request_key):
				throw(
					_("A caller's key has at least {0} characters and no colon. Leave it empty to have one made.").format(
						KEY_LENGTH
					),
					exc=ConfigurationError,
				)
			return
		self.request_key = frappe.generate_hash(length=KEY_LENGTH)
		frappe.msgprint(
			_("The key of this channel is shown once. Copy it into the caller now: {0}").format(
				f"<br><code>{self.channel_code}:{self.request_key}</code>"
			),
			title=_("Caller's Key"),
		)
