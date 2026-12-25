"""The calls of a website or a messaging line that asks for a room for a guest.

`allow_guest`, because the caller has no Frappe session and is given none. Its key is
checked before any argument is read (`booking_callers.authenticate`), and it opens these
functions for one property and nothing else: there is no way from here to a guest record, a
folio or a reservation, and a request is only read by its code and its number together.

Six of them answer with codes and values, never a sentence: what a guest reads is written by
the caller, in the guest's language. The seventh, `talk`, is for a caller that writes nothing
of its own. It leads the whole conversation with the other six and answers with the words.

An expected refusal is a normal answer carrying `error`; only a wrong key (401), too many
calls (429) and a fault of the app (500, `{"error": "fault"}`) come back with another status.
The administrator's guide describes every call with an example.
"""

import frappe

from hospitality_pms.services import booking_callers, booking_offer, booking_talk
from hospitality_pms.services import booking_requests as service

Value = str | int | float | None


def _answer(call, /, **values) -> dict:
	"""Check the key, make the call, and keep the app's own words away from the guest."""
	channel = booking_callers.authenticate(
		frappe.get_request_header(booking_callers.HEADER), getattr(frappe.local, "request_ip", None)
	)
	try:
		return call(channel, **values)
	except Exception:
		frappe.db.rollback()
		frappe.log_error(title="Outside booking call failed", message=frappe.get_traceback())
		frappe.clear_messages()
		frappe.local.response["http_status_code"] = 500
		return {"error": "fault"}


@frappe.whitelist(allow_guest=True, methods=["POST"])
def hello(number: Value = None, sent_at: Value = None, language: Value = None) -> dict:
	"""The hotel, its prices, and what this number has open."""
	return _answer(service.hello, number=number, sent_at=sent_at, language=language)


@frappe.whitelist(allow_guest=True, methods=["POST"])
def quote(
	kind: Value = None,
	day: Value = None,
	hour: Value = None,
	part: Value = None,
	nights: Value = None,
	language: Value = None,
	number: Value = None,
) -> dict:
	"""Which kinds of room are free for a day and hours, and their totals.

	`number` is accepted because every call carries it, and changes nothing in the answer.
	"""
	return _answer(booking_offer.quote, kind=kind, day=day, hour=hour, part=part, nights=nights, language=language)


@frappe.whitelist(allow_guest=True, methods=["POST"])
def request(
	key: Value = None,
	number: Value = None,
	kind: Value = None,
	day: Value = None,
	start: Value = None,
	nights: Value = None,
	room: Value = None,
	name: Value = None,
	language: Value = None,
	total: Value = None,
) -> dict:
	"""Put a request in front of the reception. Nothing is held until it says yes."""
	return _answer(
		service.request,
		key=key,
		number=number,
		kind=kind,
		day=day,
		start=start,
		nights=nights,
		room=room,
		name=name,
		language=language,
		total=total,
	)


@frappe.whitelist(allow_guest=True, methods=["POST"])
def status(code: Value = None, number: Value = None, shown: Value = None, language: Value = None) -> dict:
	"""What became of a request."""
	return _answer(service.status, code=code, number=number, shown=shown, language=language)


@frappe.whitelist(allow_guest=True, methods=["POST"])
def cancel(code: Value = None, number: Value = None) -> dict:
	"""The guest no longer wants the room."""
	return _answer(service.cancel, code=code, number=number)


@frappe.whitelist(allow_guest=True, methods=["POST"])
def message(number: Value = None, text: Value = None, language: Value = None, code: Value = None) -> dict:
	"""A few words for the reception."""
	return _answer(service.message, number=number, text=text, language=language, code=code)


@frappe.whitelist(allow_guest=True, methods=["POST"])
def talk(
	call: Value = None,
	event: Value = None,
	number: Value = None,
	text: Value = None,
	attachments: Value = None,
	sent_at: Value = None,
) -> dict:
	"""One turn of the conversation in which a guest asks for a room, words included.

	`call` names this very call: sent again after a lost answer, it is answered the same.
	"""
	return _answer(
		booking_talk.talk, call=call, event=event, number=number, text=text, attachments=attachments, sent_at=sent_at
	)
