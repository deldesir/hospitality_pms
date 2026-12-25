"""The guest's conversation on a real hotel: keep its state, make its calls, one turn at a time.

What is said and what comes next is decided in `hospitality_pms.conversation`, which knows
no database. This module gives it the present, the six calls and a memory.

The memory is the cache, for an hour, under the channel and the number. A conversation left
halfway therefore leaves nothing in the hotel's records, and one that is lost begins again.

One turn at a time
------------------
Two messages of one guest can arrive in the same second. Each would read the same state and
answer the same question, so a turn holds a lock on the number. The state is saved and the
lock released after the transaction has been committed: a turn that waited then finds the
request the one before it has made. It begins by a transaction of its own for the same
reason, because its key was checked, and its view of the tables opened, before it waited.
"""

import hashlib
import json
from contextlib import suppress

import frappe
from redis.exceptions import LockError

from hospitality_pms.conversation import talk as conversation
from hospitality_pms.services import booking_offer, booking_requests
from hospitality_pms.services.base import transaction
from hospitality_pms.services.property import get_local_now, get_time_zone

CALLS = {
	"hello": booking_requests.hello,
	"quote": booking_offer.quote,
	"request": booking_requests.request,
	"status": booking_requests.status,
	"cancel": booking_requests.cancel,
	"message": booking_requests.message,
}

EVENTS = ("message", "tick")

KEPT_SECONDS = 60 * 60

#: The longest a turn can take, and how long another waits for it before giving up.
TURN_SECONDS = 60
PATIENCE_SECONDS = 20

TEXT_LIMIT = 1000


def talk(channel, *, call=None, event=None, number=None, text=None, attachments=None, sent_at=None) -> dict:
	"""Answer one message, or one sign that time has passed.

	`{"text", "choices", "then"}`: what to say, up to three buttons, and whether to wait for
	the guest, call again soon or later, or stop. An empty text says nothing.

	The number of `attachments` is taken and not looked at: a voice note is a message with
	no text, and the caption of a picture is read as any other words.
	"""
	phone = booking_requests.phone_of(number)
	call = str(call or "").strip()
	for field, right in (("call", call), ("event", event in EVENTS), ("number", phone)):
		if not right:
			return {"error": "invalid", "field": field}

	kept_under = memory(channel, phone)
	lock = frappe.cache.lock(kept_under + b":turn", timeout=TURN_SECONDS, blocking_timeout=PATIENCE_SECONDS)
	if not lock.acquire():
		raise TimeoutError("Another turn of this conversation has not ended.")
	frappe.db.rollback()                                         # nothing is written yet: a fresh view

	def release():
		with suppress(LockError):                                # it has run out: another turn may hold it
			lock.release()

	frappe.db.after_rollback.add(release)
	kept = frappe.cache.get(kept_under)
	reply, kept = conversation.turn(
		json.loads(kept) if kept else None,
		{
			# Its own name is also the key of a request sent by this call, whatever its length.
			"call": hashlib.sha256(call.encode()).hexdigest(),
			"event": event,
			"text": str(text or "")[:TEXT_LIMIT],
			"late": event == "message" and booking_requests.sent_long_ago(sent_at, channel.property),
		},
		_caller(channel, number),
		get_local_now(channel.property).replace(tzinfo=get_time_zone(channel.property)),
	)

	def keep():
		frappe.cache.set(kept_under, json.dumps(kept), ex=KEPT_SECONDS)
		release()

	frappe.db.after_commit.add(keep)
	return reply


def memory(channel, phone: str) -> bytes:
	"""Where the conversation of a number with this channel is kept."""
	return frappe.cache.make_key(f"hospitality_pms:booking_talk:{channel.name}:{phone}")


def _caller(channel, number):
	"""The six calls, for this channel and this number only."""

	def ask(name: str, /, **values) -> dict:                    # a request has a `name` of its own
		if name != "quote":
			values["number"] = number
		try:
			with transaction():
				return CALLS[name](channel, **values)
		except Exception as error:
			frappe.log_error(title="Booking conversation: a call failed", message=frappe.get_traceback())
			frappe.clear_messages()
			telephone = frappe.db.get_value("Property", channel.property, "phone")
			raise conversation.NoAnswer(telephone) from error

	return ask
