"""Who may ask this hotel for a room from outside, and how often.

A website or a messaging line has no Frappe session and gets none. It holds one key, made on
its `Booking Channel` and kept there as a Password field, and names the channel with it. The
key opens the six calls of `api/outside_bookings.py`, on the property of that channel: the
property is read from the channel and is never an argument.
"""

import hmac

import frappe
from frappe import _
from frappe.utils import cint
from frappe.utils.password import get_decrypted_password

from hospitality_pms.services.booking_offer import setting

CHANNEL_DOCTYPE = "Booking Channel"

#: `X-Booking-Key: <channel code>:<key>`. Not `Authorization`, which Frappe reads as a login.
HEADER = "X-Booking-Key"

#: Wrong keys allowed from one address, and the seconds they are remembered.
WRONG_KEYS = 20
WRONG_KEYS_WINDOW = 5 * 60


def authenticate(credential: str | None, address: str | None = None):
	"""The channel this key belongs to, or a refusal that does not say which half was wrong."""
	wrong_keys = f"wrong-key:{address or '-'}"
	if _count(wrong_keys) >= WRONG_KEYS:
		_refuse(frappe.TooManyRequestsError, _("Too many requests."))

	code, _colon, key = (credential or "").rpartition(":")
	channel = _channel(code)
	kept = get_decrypted_password(CHANNEL_DOCTYPE, channel.name, "request_key", raise_exception=False) if channel else None
	# Compared even when there is nothing to compare with, so that the time taken does not
	# tell a channel that exists from one that does not.
	matches = hmac.compare_digest(key.encode(), (kept or "-" * 40).encode())
	if not (channel and kept and matches):
		_add(wrong_keys, WRONG_KEYS_WINDOW)
		_refuse(frappe.AuthenticationError, _("The booking key is not valid."))

	if _add(f"calls:{channel.name}", 60) > cint(setting(channel, "calls_per_minute")):
		_refuse(frappe.TooManyRequestsError, _("Too many requests."))
	return channel


def properties_with_a_caller(names) -> set[str]:
	"""Which of these properties a caller can reach: an active channel that takes requests and has its key.

	The others are shown nothing about booking requests, on any screen.
	"""
	return set(
		frappe.get_all(
			CHANNEL_DOCTYPE,
			filters={
				"property": ("in", list(names)),
				"is_active": 1,
				"takes_requests": 1,
				"request_key": ("is", "set"),                    # stars in this column: the key itself is kept apart
			},
			pluck="property",
		)
	)


def _channel(code: str):
	"""The channel named, when it takes requests for a property that is open."""
	name = frappe.db.get_value(CHANNEL_DOCTYPE, {"name": code, "is_active": 1, "takes_requests": 1}, "name")
	if not name:
		return None
	channel = frappe.get_cached_doc(CHANNEL_DOCTYPE, name)
	return channel if frappe.db.get_value("Property", channel.property, "is_active") else None


def _refuse(exc, message: str):
	frappe.throw(message, exc=exc)


def _count(bucket: str) -> int:
	return cint(frappe.cache.get(_cache_key(bucket)))


def _add(bucket: str, seconds: int) -> int:
	"""One more in this bucket, which empties itself `seconds` after its first."""
	key = _cache_key(bucket)
	frappe.cache.set(key, 0, ex=seconds, nx=True)
	return frappe.cache.incrby(key, 1)


def _cache_key(bucket: str) -> str:
	return frappe.cache.make_key(f"hospitality_pms:booking_callers:{bucket}")
