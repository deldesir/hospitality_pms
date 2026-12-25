"""A room asked for from outside, and the reception's answer.

A request is a row of `Channel Reservation`, the staging table of bookings that arrive from
elsewhere. A booking from a travel site is confirmed on arrival (`services.channel`), since
the site has already sold it. A request has been sold by nobody: it holds no room, makes no
guest record and is on no board until the reception says yes. Only then does it become a
Reservation, through `reservations.confirm` and so under the same lock and the same current
read of free rooms as a booking taken at the desk.

Two sides
---------
The first half of this module answers the caller (`hello`, `request`, `status`, `cancel`,
`message`; `quote` is in `booking_offer`). Its answers are codes and values. An expected
refusal is an answer with an `error`, never an exception, and a row is only ever read with
the channel, the code and the number together, so a caller cannot reach another number's
request. The second half is the reception's page.

The clock is the app's
----------------------
A request is expired from the minute its answer was due, whether or not the scheduled job
has been by: `_state` works it out at every read and `confirm` reads it under the row's
lock. The job writes down what was already true.

Datetimes are stored in the site's zone, as everywhere, and leave as ISO in the property's.
"""

import datetime as dt
import re
import secrets
from collections import Counter
from zoneinfo import ZoneInfo

import frappe
from frappe import _
from frappe.utils import add_to_date, cint, flt, get_datetime, get_system_timezone, getdate, now_datetime

from hospitality_pms.services import booking_callers, booking_offer, short_stay
from hospitality_pms.services import channel as channel_service
from hospitality_pms.services import reservations as reservation_service
from hospitality_pms.services.base import lock_and_find, lock_and_get_doc, lock_document, transaction
from hospitality_pms.services.booking_offer import MOMENT, NIGHT, STAY_KINDS, setting
from hospitality_pms.services.exceptions import AvailabilityError, HospitalityPMSError
from hospitality_pms.services.guests import assert_not_blacklisted
from hospitality_pms.services.property import get_business_date, get_local_now, get_property, get_time_zone
from hospitality_pms.utils.spoken_time import SMALL_HOURS, day_in_progress, read_name

CHANNEL_DOCTYPE = "Booking Channel"
REQUEST_DOCTYPE = "Channel Reservation"
RESERVATION_DOCTYPE = reservation_service.RESERVATION_DOCTYPE

#: `request_state`, as stored.
WAITING = "Waiting"
CONFIRMED = "Confirmed"
DECLINED = "Declined"
EXPIRED = "Expired"
CANCELLED = "Cancelled"
RELEASED = "Released"

#: What a confirmed request has become, read from its reservation.
AFTER_CONFIRMATION = {
	reservation_service.CONFIRMED: "confirmed",
	reservation_service.GUARANTEED: "confirmed",
	reservation_service.CHECKED_IN: "arrived",
	reservation_service.CHECKED_OUT: "arrived",
	reservation_service.CLOSED: "arrived",
	reservation_service.CANCELLED: "cancelled",
	reservation_service.NO_SHOW: "no_show",
}

#: The reservation statuses in which the room waits for its guest.
HOLDS_A_ROOM = (reservation_service.CONFIRMED, reservation_service.GUARANTEED)

#: Answers a guest may not have seen, and how long they are still worth telling.
ANSWERS = ("declined", "expired", "released")
ANSWER_KEPT_HOURS = 24

#: A message delivered later than this is told apart, so an old "now" is not taken for now.
LATE_MESSAGE_MINUTES = 10

#: No vowel and no figure that is read as a letter: a code is said aloud at a desk.
CODE_LETTERS = "CDFGHJKLMNPQRTVWXY34679"
CODE_LENGTH = 5

#: A number whose confirmed room was left empty this many times lately is asked to call.
UNCLAIMED_ROOMS = 2
UNCLAIMED_DAYS = 90

KEY_LIMIT = 100
MESSAGE_LIMIT = 500

LANGUAGES = {"ht": "ht", "hat": "ht", "kr": "ht", "fr": "fr", "fra": "fr", "en": "en", "eng": "en"}

ROW_FIELDS = [
	"name",
	"property",
	"channel",
	"channel_reservation_id",
	"idempotency_key",
	"request_state",
	"guest_name",
	"guest_phone",
	"arrival_date",
	"departure_date",
	"stay_kind",
	"arrival_time",
	"departure_time",
	"room_type_code",
	"rate_code",
	"adults",
	"children",
	"total_amount",
	"confirmed_total",
	"currency",
	"language",
	"answer_due_by",
	"held_until",
	"decline_reason",
	"shown_state",
	"call_only",
	"reservation",
	"received_on",
]


# ---------------------------------------------------------------------------
# The caller's side
# ---------------------------------------------------------------------------


def hello(channel, *, number=None, sent_at=None, language=None) -> dict:
	"""What a conversation needs before its first word: the hotel, its prices, this number."""
	phone = phone_of(number)
	if not phone:
		return _invalid("number")
	property_doc = get_property(channel.property)
	rows = _rows_of(channel, phone)
	last_language = next((row.language for row in rows if row.language), None)
	language = _language(language) or last_language
	open_row = _open(rows) or _unread_answer(rows)
	now = get_local_now(channel.property)
	return {
		"hotel": {
			"name": property_doc.property_name,
			"address": _address(property_doc.address),
			"map_link": channel.map_link,
			"telephone": property_doc.phone,
		},
		"desk": {
			"answering": int(_desk_answers(channel, now)),
			"from": short_stay.clock(setting(channel, "desk_from")),
			"until": short_stay.clock(setting(channel, "desk_until")),
		},
		"offer": {
			"moment_hours": booking_offer.moment_hours(channel),
			"departure_hour": short_stay.clock(short_stay.as_time(short_stay.house_hours(channel.property)[1])),
			"currency": property_doc.currency,
			"prices": booking_offer.price_list(channel, language),
			"days_ahead": cint(setting(channel, "days_ahead")),
		},
		"number": {
			"standing": "call_only" if _must_call(channel, phone, rows) else "served",
			"language": last_language,
			"open": _facts(channel, open_row, language) if open_row else None,
		},
		"late": int(sent_long_ago(sent_at, channel.property)),
	}


def request(
	channel,
	*,
	key=None,
	number=None,
	kind=None,
	day=None,
	start=None,
	nights=None,
	room=None,
	name=None,
	language=None,
	total=None,
) -> dict:
	"""Put one request in front of the reception.

	`day`, `start`, `room` and `total` are the values of a quote. `key` is the caller's own
	name for this request: sent twice, after a lost answer, it is the same request.
	"""
	key = str(key or "").strip()
	phone = phone_of(number)
	stay_kind = STAY_KINDS.get(kind)
	day, start = _iso_date(day), _hour(start)
	offered = booking_offer.kind_of_room(channel, room)
	name_given, name = bool(str(name or "").strip()), read_name(name)
	by_the_hour = stay_kind == short_stay.HOURLY
	nights = 0 if by_the_hour else cint(nights or 1)
	for field, right in (
		("key", key and len(key) <= KEY_LIMIT),
		("number", phone),
		("kind", stay_kind),
		("day", day),
		("start", start is not None or not by_the_hour),
		("nights", nights > 0 or by_the_hour),
		("room", offered),
		("name", name or (by_the_hour and not name_given)),
		("total", flt(total) > 0),
	):
		if not right:
			return _invalid(field)

	# One request at a time through a channel: the limits below count rows, and two requests
	# of one number arriving together would each count without the other.
	lock_document(CHANNEL_DOCTYPE, channel.name)
	own_key = f"request:{channel.name}:{key}"
	sent_before = lock_and_find(REQUEST_DOCTYPE, {"idempotency_key": own_key}, ROW_FIELDS)
	if sent_before:
		return _facts(channel, sent_before) if sent_before.guest_phone == phone else _invalid("key")

	rows = _rows_of(channel, phone, current=True)
	if _is_call_only(channel.property, phone):
		return {"error": "call_only"}
	open_row = _open(rows)
	if open_row:
		return {"error": "open_request_exists", "request": _facts(channel, open_row)}
	if _over_the_day(channel, rows):
		return {"error": "call_only"}

	now = get_local_now(channel.property)
	refusal = _gone(channel, day, start, now) or booking_offer.out_of_reach(channel, day, nights, now)
	if refusal:
		return {"error": refusal}
	offer = booking_offer.price(channel, offered, stay_kind, day, start, nights)
	if not offer:
		return {"error": "closed"}
	if not booking_offer.is_free(channel.property, offered.room_type, stay_kind, day, start, offer.end, nights):
		return {"error": "none_free"}
	if _differs(offer.total, total):
		return {"error": "price_changed", "total": offer.total, "currency": offer.currency}

	row = _insert(
		channel,
		phone,
		message_type="New",
		request_state=WAITING,
		idempotency_key=own_key,
		guest_name=name,
		language=_language(language),
		stay_kind=stay_kind,
		arrival_date=day,
		departure_date=day + dt.timedelta(days=nights),
		arrival_time=short_stay.as_time(offer.start) if by_the_hour else None,
		departure_time=short_stay.as_time(offer.end) if by_the_hour else None,
		room_type_code=offered.code,
		rate_code=offer.rate_plan,
		total_amount=offer.total,
		currency=offer.currency,
		answer_due_by=_stored(_answer_due_by(channel, stay_kind, day, start, now), channel.property),
	)
	return _facts(channel, row)


def status(channel, *, code=None, number=None, shown=None, language=None) -> dict:
	"""What became of a request. `shown` is the state the guest has just been told."""
	row = _own(channel, code, number)
	if not row:
		return {"error": "not_found"}
	facts = _facts(channel, row, _language(language))
	if shown and shown == facts["state"] and shown != row.shown_state:
		frappe.db.set_value(REQUEST_DOCTYPE, row.name, "shown_state", shown, update_modified=False)
	return facts


def cancel(channel, *, code=None, number=None) -> dict:
	"""The guest changes his mind, before the answer or after a yes."""
	found = _own(channel, code, number)
	if not found:
		return {"error": "not_found"}
	row = lock_and_get_doc(REQUEST_DOCTYPE, found.name)
	state = _state(row)
	if state == "waiting":
		_settle(row, CANCELLED)
	elif state == "confirmed":
		if not _cancel_reservation(row):
			return {"error": "too_late"}
		_settle(row, CANCELLED)
	elif state != "cancelled":
		return {"error": "too_late"}
	return {"state": "cancelled", "code": row.channel_reservation_id}


def message(channel, *, number=None, text=None, language=None, code=None) -> dict:
	"""A few words for the reception, from a guest who wants a person."""
	phone = phone_of(number)
	text = str(text or "").strip()[:MESSAGE_LIMIT]
	if not phone:
		return _invalid("number")
	if not text:
		return _invalid("text")
	if _is_call_only(channel.property, phone):
		return {"error": "call_only"}

	lock_document(CHANNEL_DOCTYPE, channel.name)
	sent = frappe.db.get_values(
		REQUEST_DOCTYPE,
		{"channel": channel.name, "guest_phone": phone, "message_type": "Message", "received_on": (">", _a_day_ago())},
		["message", "processing_status"],
		as_dict=True,
		for_update=True,
	)
	if any(row.message == text and row.processing_status == "Received" for row in sent or []):
		return {"received": 1}                                   # the same words, sent again
	if len(sent or []) >= cint(setting(channel, "requests_per_day")):
		return {"error": "too_many"}

	about = _own(channel, code, number) if code else None
	latest = next(iter(_rows_of(channel, phone)), None)
	_insert(
		channel,
		phone,
		message_type="Message",
		message=text,
		language=_language(language),
		guest_name=(about or latest or {}).get("guest_name"),
		code=about.channel_reservation_id if about else None,
	)
	return {"received": 1}


# ---------------------------------------------------------------------------
# The reception's side
# ---------------------------------------------------------------------------


def properties_to_show(names) -> set[str]:
	"""At which of these properties the screens speak of booking requests.

	Where a caller can reach the hotel, and also where its channel has been switched off
	while something it sent still wants a person. Everywhere else no screen changes.
	"""
	shown = booking_callers.properties_with_a_caller(names)
	return shown | {name for name in names if name not in shown and _has_open_business(name)}


def _has_open_business(property_name: str) -> bool:
	"""Whether a request waits, a confirmed room is held or a message is unread."""
	here = {"property": property_name}
	return bool(
		frappe.db.exists(REQUEST_DOCTYPE, {**here, "request_state": WAITING, "answer_due_by": (">", now_datetime())})
		or frappe.db.exists(REQUEST_DOCTYPE, {**here, "message_type": "Message", "processing_status": "Received"})
		or _held(property_name)
	)


def get_board(property_name: str) -> dict:
	"""Everything that waits for the reception: requests, late guests, messages."""
	rows = _find({"property": property_name, "request_state": WAITING, "answer_due_by": (">", now_datetime())}, "answer_due_by asc")
	late = _find({"name": ("in", _late(property_name) or [""])}, "held_until asc")
	messages = frappe.get_all(
		REQUEST_DOCTYPE,
		filters={"property": property_name, "message_type": "Message", "processing_status": "Received"},
		fields=["name", "channel_reservation_id as code", "guest_name", "guest_phone", "message", "received_on"],
		order_by="received_on asc",
		limit_page_length=0,
	)
	return {
		"property": property_name,
		"waiting": [_board_row(row) for row in rows],
		"late": [_board_row(row) for row in late],
		"messages": [
			{
				"name": row.name,
				"code": row.code,
				"guest_name": row.guest_name,
				"number": row.guest_phone,
				"message": row.message,
				"received_at": _told(row.received_on, property_name),
			}
			for row in messages
		],
		"call_only": _numbers_that_must_call(property_name),
	}


def get_pending(property_name: str) -> dict:
	"""What the screens ask every half minute: how many wait, and which came last."""
	waiting = _find({"property": property_name, "request_state": WAITING, "answer_due_by": (">", now_datetime())}, "received_on desc")
	messages = frappe.db.count(
		REQUEST_DOCTYPE, {"property": property_name, "message_type": "Message", "processing_status": "Received"}
	)
	late = len(_late(property_name))
	return {
		"property": property_name,
		"count": len(waiting) + late + messages,
		"waiting": len(waiting),
		"late": late,
		"messages": messages,
		"newest": _board_row(waiting[0]) if waiting else None,
	}


def confirm(name: str, *, accepted_total=None) -> dict:
	"""Say yes: make the reservation, or say why there cannot be one.

	The price is worked out again. When it is no longer what the guest was shown nothing is
	booked, and the reception confirms a second time with the new total in `accepted_total`;
	the guest then reads that the price has changed. When the last room has gone the request
	is declined for that reason, so the guest is told at once rather than left to wait.
	"""
	row = lock_and_get_doc(REQUEST_DOCTYPE, name)
	state = _state(row)
	if state != "waiting":
		return {"error": "expired" if state == "expired" else "already_answered", "state": state}

	channel = frappe.get_cached_doc(CHANNEL_DOCTYPE, row.channel)
	kind = booking_offer.kind_of_room(channel, row.room_type_code)
	start, end = _hours(row)
	nights = (getdate(row.departure_date) - getdate(row.arrival_date)).days
	offer = kind and booking_offer.price(
		channel, kind, row.stay_kind, getdate(row.arrival_date), start, nights, rate_plan=row.rate_code
	)
	if not offer:
		return {"error": "closed"}
	if _differs(offer.total, row.total_amount) and _differs(offer.total, accepted_total):
		return {"error": "price_changed", "total": offer.total, "shown_total": flt(row.total_amount), "currency": offer.currency}

	try:
		with transaction():
			reservation = _book(row, channel, kind)
	except AvailabilityError:
		# Written for the desk, with a count of rooms in it; the answer here is the code.
		frappe.clear_last_message()
		_settle(row, DECLINED, decline_reason="none_free")
		return {"error": "none_free", "state": "declined"}

	_settle(
		row,
		CONFIRMED,
		reservation=reservation.name,
		confirmed_total=flt(reservation.total_amount),
		held_until=_stored(_held_until(channel, row, start), row.property),
	)
	return {"state": "confirmed", "reservation": reservation.name}


def decline(name: str) -> dict:
	row = lock_and_get_doc(REQUEST_DOCTYPE, name)
	state = _state(row)
	if state != "waiting":
		return {"error": "expired" if state == "expired" else "already_answered", "state": state}
	_settle(row, DECLINED)
	return {"state": "declined"}


def release(name: str) -> dict:
	"""Give back the room of a guest who has not come by the hour it was held until.

	Through the ordinary cancellation, with the receptionist's own rights: the reservation
	keeps its history, and a policy the hotel has put on it still applies.
	"""
	row = lock_and_get_doc(REQUEST_DOCTYPE, name)
	state = _state(row)
	if state != "confirmed":
		return {"error": "already_answered", "state": state}
	if get_datetime(row.held_until) > now_datetime():
		return {"error": "still_held", "state": state}
	reservation_service.cancel(row.reservation, _("The guest had not come by the hour the room was held until."))
	_settle(row, RELEASED)
	return {"state": "released"}


def set_call_only(name: str, call_only: bool) -> dict:
	"""Send a number to the telephone, or serve it again.

	Kept on the requests of the number and not on a list of its own. Lifting it clears every
	one of them, or a mark on an older request would keep the number out, and the rooms the
	number left empty until now no longer count.
	"""
	row = lock_and_get_doc(REQUEST_DOCTYPE, name)
	if call_only:
		frappe.db.set_value(REQUEST_DOCTYPE, row.name, "call_only", 1)
	else:
		frappe.db.set_value(
			REQUEST_DOCTYPE, {"property": row.property, "guest_phone": row.guest_phone, "call_only": 1}, "call_only", 0
		)
		for unclaimed in _unclaimed(row.property, row.guest_phone):
			frappe.db.set_value(REQUEST_DOCTYPE, unclaimed.name, "forgiven", 1)
	return {"number": row.guest_phone, "call_only": int(call_only)}


def close_message(name: str) -> dict:
	row = lock_and_get_doc(REQUEST_DOCTYPE, name)
	if row.message_type == "Message":
		frappe.db.set_value(
			REQUEST_DOCTYPE,
			row.name,
			{"processing_status": "Processed", "processed_on": now_datetime(), "answered_by": frappe.session.user},
		)
	return {"closed": 1}


def expire_due(property_name: str) -> int:
	"""Write down the requests nobody answered in time. The scheduled job's whole work."""
	due = {"property": property_name, "request_state": WAITING, "answer_due_by": ("<=", now_datetime())}
	count = frappe.db.count(REQUEST_DOCTYPE, due)
	if count:
		# The condition is in the update itself: a request answered since the count is not touched
		frappe.db.set_value(
			REQUEST_DOCTYPE, due, {"request_state": EXPIRED, "processing_status": "Ignored", "processed_on": now_datetime()}
		)
	return count


def forget_old(channel_name: str) -> dict:
	"""Delete what came to nothing, and take the number and the words off the rest.

	Run once a day for every channel, open or not. After `keep_days` a request that never
	became a reservation and a message somebody closed are deleted. `frappe.db.delete`, and
	not `delete_doc`, which would keep a copy of each in Deleted Document.

	The row of a reservation stays, as the trace of where it came from, without the number
	and the message. Its days count from the end of the stay, since the guest asks about it
	by its code and number until then. A room left empty keeps its number for as long as it
	counts against it (`_unclaimed`), and a number that must call for as long as it must.
	"""
	channel = frappe.get_cached_doc(CHANNEL_DOCTYPE, channel_name)
	expire_due(channel.property)
	keep = cint(setting(channel, "keep_days"))
	ended = {
		"channel": channel.name,
		"reservation": ("is", "not set"),
		"call_only": 0,
		"processed_on": ("<", add_to_date(now_datetime(), days=-keep)),
	}
	came_to_nothing = frappe.get_all(
		REQUEST_DOCTYPE, filters={**ended, "request_state": ("in", (DECLINED, EXPIRED, CANCELLED))}, pluck="name"
	)
	closed = frappe.get_all(
		REQUEST_DOCTYPE, filters={**ended, "message_type": "Message", "processing_status": "Processed"}, pluck="name"
	)
	deleted = came_to_nothing + closed
	if deleted:
		frappe.db.delete(REQUEST_DOCTYPE, {"name": ("in", deleted)})

	over = _stays_over(channel.name, keep)
	if over:
		frappe.db.set_value(
			REQUEST_DOCTYPE, {"name": ("in", over)}, {"guest_phone": None, "message": None}, update_modified=False
		)
	return {"deleted": len(deleted), "cleared": len(over)}


def _stays_over(channel_name: str, keep: int) -> list[str]:
	"""The requests whose reservation is behind us by `keep` days, and still carry a number."""
	today = now_datetime().date()
	rows = frappe.db.sql(
		"""
		select request.name, request.departure_date, request.request_state, reservation.reservation_status
		from `tabChannel Reservation` request
		join `tabReservation` reservation on reservation.name = request.reservation
		where request.channel = %s
		  and request.request_state != ''
		  and request.call_only = 0
		  and (coalesce(request.guest_phone, '') != '' or coalesce(request.message, '') != '')
		  and request.departure_date < %s
		  and reservation.reservation_status not in (%s, %s, %s)
		""",
		(channel_name, today - dt.timedelta(days=keep), *reservation_service.HOLDING_STATES),
		as_dict=True,
	)
	counted_since = today - dt.timedelta(days=UNCLAIMED_DAYS)
	return [
		row.name
		for row in rows
		if row.departure_date < counted_since
		or not (row.request_state == RELEASED or row.reservation_status == reservation_service.NO_SHOW)
	]


# ---------------------------------------------------------------------------
# Rows
# ---------------------------------------------------------------------------


def phone_of(number) -> str | None:
	"""A number as it is kept: its digits after a plus."""
	digits = re.sub(r"\D", "", str(number or ""))
	return f"+{digits}" if 8 <= len(digits) <= 15 else None


def _rows_of(channel, phone: str, *, current: bool = False) -> list[dict]:
	"""The requests of one number on one channel, the latest first."""
	return (
		frappe.db.get_values(
			REQUEST_DOCTYPE,
			{"channel": channel.name, "guest_phone": phone, "request_state": ("!=", "")},
			ROW_FIELDS,
			as_dict=True,
			order_by="received_on desc",
			for_update=current,
		)
		or []
	)


def _own(channel, code, number) -> dict | None:
	"""A request by its code **and** its number, on the caller's own channel."""
	phone = phone_of(number)
	code = str(code or "").strip().upper()
	if not (phone and code):
		return None
	return frappe.db.get_value(
		REQUEST_DOCTYPE,
		{"channel": channel.name, "channel_reservation_id": code, "guest_phone": phone, "request_state": ("!=", "")},
		ROW_FIELDS,
		as_dict=True,
	)


def _find(filters: dict, order_by: str) -> list[dict]:
	return frappe.get_all(REQUEST_DOCTYPE, filters=filters, fields=ROW_FIELDS, order_by=order_by, limit_page_length=0)


def _held(property_name: str) -> list[dict]:
	"""Confirmed requests whose guest is not in the house yet: their rooms are held."""
	return frappe.db.sql(
		"""
		select request.name, request.held_until
		from `tabChannel Reservation` request
		join `tabReservation` reservation on reservation.name = request.reservation
		where request.property = %s
		  and request.request_state = %s
		  and reservation.reservation_status in (%s, %s)
		""",
		(property_name, CONFIRMED, *HOLDS_A_ROOM),
		as_dict=True,
	)


def _late(property_name: str) -> list[str]:
	"""Those whose guest has not come by the hour the room was held until."""
	return [row.name for row in _held(property_name) if get_datetime(row.held_until) <= now_datetime()]


def _unclaimed(property_name: str, phone: str | None = None) -> list[dict]:
	"""The confirmed rooms of the last ninety days whose guest never came, the latest first.

	Released by the desk, or marked as no-show. Worked out from the requests and their
	reservations at each reading, so there is no count to keep in step with them.
	"""
	return frappe.db.sql(
		f"""
		select request.name, request.guest_phone, request.guest_name
		from `tabChannel Reservation` request
		join `tabReservation` reservation on reservation.name = request.reservation
		where request.property = %(property)s
		  and request.arrival_date > %(since)s
		  and request.forgiven = 0
		  and coalesce(request.guest_phone, '') != ''
		  and (
			request.request_state = %(released)s
			or (request.request_state = %(confirmed)s and reservation.reservation_status = %(no_show)s)
		  )
		  {"and request.guest_phone = %(phone)s" if phone else ""}
		order by request.received_on desc
		""",
		{
			"property": property_name,
			"phone": phone,
			"since": now_datetime().date() - dt.timedelta(days=UNCLAIMED_DAYS),
			"released": RELEASED,
			"confirmed": CONFIRMED,
			"no_show": reservation_service.NO_SHOW,
		},
		as_dict=True,
	)


def _numbers_that_must_call(property_name: str) -> list[dict]:
	"""Each number once, with why: the reception's own mark, or the rooms it left empty."""
	marked = frappe.get_all(
		REQUEST_DOCTYPE,
		filters={"property": property_name, "call_only": 1},
		fields=["name", "guest_name", "guest_phone"],
		order_by="modified desc",
		limit_page_length=0,
	)
	unclaimed = _unclaimed(property_name)
	times = Counter(row.guest_phone for row in unclaimed)
	numbers = {}
	for row in [*marked, *(row for row in unclaimed if times[row.guest_phone] >= UNCLAIMED_ROOMS)]:
		numbers.setdefault(
			row.guest_phone,
			{
				"name": row.name,
				"guest_name": row.guest_name,
				"number": row.guest_phone,
				"unclaimed": times[row.guest_phone],
			},
		)
	return list(numbers.values())


def _insert(channel, phone: str, *, code: str | None = None, idempotency_key: str | None = None, **values) -> dict:
	"""Write one row. The caller has no session, so the right to write is its key's (see `booking_callers`)."""
	own_code = _new_code()
	return frappe.get_doc(
		{
			"doctype": REQUEST_DOCTYPE,
			"property": channel.property,
			"channel": channel.name,
			"channel_reservation_id": code or own_code,
			"idempotency_key": idempotency_key or f"message:{channel.name}:{own_code}",
			"processing_status": "Received",
			"guest_phone": phone,
			"received_on": now_datetime(),
			**values,
		}
	).insert(ignore_permissions=True)


def _new_code() -> str:
	while True:
		code = "".join(secrets.choice(CODE_LETTERS) for _place in range(CODE_LENGTH))
		if not frappe.db.exists(REQUEST_DOCTYPE, {"channel_reservation_id": code}):
			return code


def _settle(row, state: str, **values):
	"""Move a request to its next state. The caller of this holds the row's lock."""
	if frappe.session.user != "Guest":
		values["answered_by"] = frappe.session.user
	frappe.db.set_value(
		REQUEST_DOCTYPE,
		row.name,
		{
			"request_state": state,
			"processing_status": "Processed" if row.reservation or state == CONFIRMED else "Ignored",
			"processed_on": now_datetime(),
			**values,
		},
	)


# ---------------------------------------------------------------------------
# States and facts
# ---------------------------------------------------------------------------


def _state(row) -> str:
	"""The state of a request now, whatever the scheduler has or has not written."""
	if row.request_state == WAITING:
		return "expired" if get_datetime(row.answer_due_by) <= now_datetime() else "waiting"
	if row.request_state == CONFIRMED:
		reservation_status = frappe.db.get_value(RESERVATION_DOCTYPE, row.reservation, "reservation_status")
		return AFTER_CONFIRMATION.get(reservation_status, "cancelled")
	return row.request_state.lower()


def _open(rows: list[dict]) -> dict | None:
	"""The request a number has under way: waiting, or confirmed for a stay not yet over."""
	for row in rows:
		state = _state(row)
		if state == "waiting" or (state == "confirmed" and _stay_ends(row) > get_local_now(row.property)):
			return row
	return None


def _unread_answer(rows: list[dict]) -> dict | None:
	"""A recent answer the guest was never shown, so that he learns it when he writes again."""
	latest = rows[0] if rows else None
	if not latest or latest.received_on < get_datetime(add_to_date(now_datetime(), hours=-ANSWER_KEPT_HOURS)):
		return None
	state = _state(latest)
	return latest if state in ANSWERS and latest.shown_state != state else None


def _facts(channel, row, language: str | None = None) -> dict:
	"""A request in the values of a call, the room named in the language asked for or in the guest's."""
	kind = booking_offer.kind_of_room(channel, row.room_type_code)
	named = booking_offer.labels(kind, language or row.language) if kind else {}
	state = _state(row)
	start, end = _hours(row)
	nights = (getdate(row.departure_date) - getdate(row.arrival_date)).days
	total = flt(row.confirmed_total) or flt(row.total_amount)
	return {
		"code": row.channel_reservation_id,
		"state": state,
		"reason": row.decline_reason or None,
		**booking_offer.stay_facts(row.property, row.stay_kind, row.arrival_date, start, end, nights),
		"room": row.room_type_code,
		"room_label": named.get("label") or row.room_type_code,
		"name": row.guest_name,
		"total": total,
		"shown_total": flt(row.total_amount),
		"currency": row.currency,
		"told": int(row.shown_state == state),
		"price_changed": int(_differs(total, row.total_amount)),
		"answer_due_by": _told(row.answer_due_by, row.property) if state == "waiting" else None,
		"held_until": _told(row.held_until, row.property) if state == "confirmed" else None,
	}


def _board_row(row) -> dict:
	"""A request on the reception's page: the caller's facts, with who and since when.

	The minutes are counted here and not on the screen, whose own clock may be wrong.
	"""
	channel = frappe.get_cached_doc(CHANNEL_DOCTYPE, row.channel)
	kind = booking_offer.kind_of_room(channel, row.room_type_code)
	return {
		**_facts(channel, row),
		"name": row.name,
		"guest_name": row.guest_name,
		"number": row.guest_phone,
		"room_label": kind.label if kind else row.room_type_code,
		"received_at": _told(row.received_on, row.property),
		"reservation": row.reservation,
		"minutes_left": _minutes(now_datetime(), row.answer_due_by) if row.request_state == WAITING else None,
		"minutes_late": _minutes(row.held_until, now_datetime()) if row.request_state == CONFIRMED else None,
	}


def _minutes(earlier, later) -> int:
	return int((get_datetime(later) - get_datetime(earlier)).total_seconds() // 60)


def _hours(row) -> tuple[int | None, int | None]:
	if row.stay_kind != short_stay.HOURLY:
		return None, None
	return short_stay.span(row.arrival_time, row.departure_time)


def _stay_ends(row) -> dt.datetime:
	"""When the stay asked for is over, on the property's clock."""
	_start, end = _hours(row)
	if end is None:
		end = short_stay.house_hours(row.property)[1]
	return _at(getdate(row.departure_date), end)


# ---------------------------------------------------------------------------
# Limits and hours
# ---------------------------------------------------------------------------


def _is_call_only(property_name: str, phone: str) -> bool:
	"""Marked by the reception, or two rooms confirmed lately and left empty."""
	return bool(
		frappe.db.exists(REQUEST_DOCTYPE, {"property": property_name, "guest_phone": phone, "call_only": 1})
		or len(_unclaimed(property_name, phone)) >= UNCLAIMED_ROOMS
	)


def _over_the_day(channel, rows: list[dict]) -> bool:
	today = [row for row in rows if get_datetime(row.received_on) > _a_day_ago()]
	return len(today) >= cint(setting(channel, "requests_per_day"))


def _must_call(channel, phone: str, rows: list[dict]) -> bool:
	return _is_call_only(channel.property, phone) or _over_the_day(channel, rows)


def _a_day_ago() -> dt.datetime:
	return get_datetime(add_to_date(now_datetime(), days=-1))


def _gone(channel, day: dt.date, start: int | None, now: dt.datetime) -> str | None:
	"""Whether the day or the hour has passed since it was quoted."""
	if start is None:
		return "past" if day < day_in_progress(get_business_date(channel.property), now) else None
	oldest = now - dt.timedelta(minutes=booking_offer.QUOTE_HOLDS_MINUTES)
	return "past" if _at(day, start) < oldest else None


def _desk_answers(channel, now: dt.datetime) -> bool:
	opens, closes = _desk_hours(channel)
	present = now.hour * 60 + now.minute
	if opens == closes:
		return True
	if opens < closes:
		return opens <= present < closes
	return present >= opens or present < closes                 # a desk that answers past midnight


def _desk_hours(channel) -> tuple[int, int]:
	return short_stay.minutes(setting(channel, "desk_from")), short_stay.minutes(setting(channel, "desk_until"))


def _answer_due_by(channel, stay_kind: str, day: dt.date, start: int | None, now: dt.datetime) -> dt.datetime:
	"""The hour by which the reception answers.

	Counted from the next opening when the desk does not answer now, and never so late that a
	yes is of no use: past the time a room would be held, or past the night itself.
	"""
	by_the_hour = stay_kind == short_stay.HOURLY
	allowed = dt.timedelta(minutes=cint(setting(channel, "answer_minutes_hourly" if by_the_hour else "answer_minutes_night")))
	begins = now
	if not _desk_answers(channel, now):
		begins = _at(now.date(), _desk_hours(channel)[0])
		if begins < now:
			begins += dt.timedelta(days=1)
	if by_the_hour:
		useful_until = max(_at(day, start), now) + dt.timedelta(minutes=cint(setting(channel, "hold_minutes")))
	else:
		useful_until = _at(day, short_stay.DAY + SMALL_HOURS)
	return min(begins + allowed, useful_until)


def _held_until(channel, row, start: int | None) -> dt.datetime:
	"""The hour until which a confirmed room waits for its guest."""
	now = get_local_now(row.property)
	hold = dt.timedelta(minutes=cint(setting(channel, "hold_minutes")))
	day = getdate(row.arrival_date)
	if start is not None:
		return max(_at(day, start), now) + hold
	return max(_at(day, short_stay.minutes(setting(channel, "night_held_until"))), now + hold)


# ---------------------------------------------------------------------------
# The reservation
# ---------------------------------------------------------------------------


def _book(row, channel, kind):
	"""The reservation of a confirmed request, holding its room.

	Priced on the plan the guest was quoted. A stay by the hour needs no name, and a
	reservation needs a guest: one is made under the code of the request, and the desk writes
	the name when the guest is in front of it.
	"""
	code = row.channel_reservation_id
	guest = channel_service._resolve_guest(
		frappe._dict(guest_name=row.guest_name or f"{_('Guest')} {code}", guest_phone=row.guest_phone, guest_email=None)
	)
	assert_not_blacklisted(guest)
	stay = {
		"arrival_date": row.arrival_date,
		"departure_date": row.departure_date,
		"arrival_time": row.arrival_time,
		"departure_time": row.departure_time,
		"rate_plan": row.rate_code,
	}
	reservation = frappe.get_doc(
		{
			"doctype": RESERVATION_DOCTYPE,
			"property": row.property,
			"reservation_status": reservation_service.DRAFT,
			"reservation_type": "Direct Website",
			"booking_source": channel.channel_name,
			"channel": channel.channel_code,
			"external_reference": code,
			"guest": guest,
			"guest_mobile": row.guest_phone,
			"market_segment": channel.default_market_segment,
			**stay,
			"rooms": [{"room_type": kind.room_type, "rooms": 1, "adults": row.adults or 2, "children": row.children or 0, **stay}],
		}
	).insert()
	reservation_service.confirm(reservation.name, reason=_("Booking request {0}").format(code))
	return reservation


def _cancel_reservation(row) -> bool:
	"""Cancel the reservation of a confirmed request for its guest, when the guest alone may.

	Money changes that: a deposit to give back or a policy that charges is settled with a
	person. So does a guest already in the room, which `reservations.cancel` refuses.
	"""
	held = frappe.db.get_value(
		RESERVATION_DOCTYPE, row.reservation, ["deposit_received", "cancellation_policy"], as_dict=True, for_update=True
	)
	if flt(held.deposit_received) or held.cancellation_policy:
		return False
	try:
		with transaction():
			reservation_service.cancel(
				row.reservation, _("Cancelled by the guest, request {0}").format(row.channel_reservation_id), by_its_guest=True
			)
	except HospitalityPMSError:
		frappe.clear_last_message()
		return False
	return True


# ---------------------------------------------------------------------------
# Values
# ---------------------------------------------------------------------------


def _at(day: dt.date, minutes: int) -> dt.datetime:
	return dt.datetime.combine(day, dt.time.min) + dt.timedelta(minutes=minutes)


def _stored(local: dt.datetime, property_name: str) -> dt.datetime:
	"""An hour of the property's clock as the database keeps it, in the site's zone."""
	zoned = local.replace(tzinfo=get_time_zone(property_name))
	return zoned.astimezone(ZoneInfo(get_system_timezone())).replace(tzinfo=None)


def _told(stored, property_name: str) -> str | None:
	"""A stored datetime as it leaves: ISO, on the property's clock, with its offset."""
	if not stored:
		return None
	zoned = get_datetime(stored).replace(tzinfo=ZoneInfo(get_system_timezone()), microsecond=0)
	return zoned.astimezone(get_time_zone(property_name)).isoformat()


def sent_long_ago(sent_at, property_name: str) -> bool:
	"""Whether a message has been on its way for so long that its "now" is no longer now."""
	try:
		sent = dt.datetime.fromisoformat(str(sent_at or "").strip())
	except ValueError:
		return False
	if not sent.tzinfo:
		sent = sent.replace(tzinfo=get_time_zone(property_name))
	present = now_datetime().replace(tzinfo=ZoneInfo(get_system_timezone()))
	return present - sent > dt.timedelta(minutes=LATE_MESSAGE_MINUTES)


def _iso_date(value) -> dt.date | None:
	try:
		return dt.date.fromisoformat(str(value or "").strip())
	except ValueError:
		return None


def _hour(value) -> int | None:
	found = re.fullmatch(r"([01]\d|2[0-3]):([0-5]\d)(?::00)?", str(value or "").strip())
	return int(found.group(1)) * 60 + int(found.group(2)) if found else None


def _language(value) -> str | None:
	return LANGUAGES.get(str(value or "").strip().lower())


def _differs(one, other) -> bool:
	return abs(flt(one) - flt(other)) >= 0.01


def _invalid(field: str) -> dict:
	return {"error": "invalid", "field": field}


def _address(name: str | None) -> str | None:
	"""The hotel's address on one line, as it would be read to a driver."""
	if not name:
		return None
	parts = frappe.db.get_value("Address", name, ["address_line1", "address_line2", "city"])
	return ", ".join(part for part in parts or () if part) or None
