"""What a booking channel may sell to somebody outside: kinds of room, prices, free or not.

The answers of this module leave the hotel. They are codes and values, and never the count
of rooms, a guest or a sentence written for the reception. Free rooms, prices and hours come
from the services the front desk uses (`availability`, `short_stay`, `rates`), so a guest is
never quoted something the desk would refuse.

Two kinds of stay are offered: a night on a night plan, and a moment, one block of hours on
an hourly plan. A day use is left to the desk.

An hourly stay is dated on the **calendar** day its first hour falls on, on the property's
clock. After midnight and before the night audit that is one day ahead of the business
date, and it is the day on which the room is taken: `check_short_availability` then counts
it against the guests who really are in the house at that hour.
"""

import datetime as dt

import frappe
from frappe.utils import cint, flt, getdate

from hospitality_pms.services import short_stay
from hospitality_pms.services.availability import check_stay
from hospitality_pms.services.exceptions import AvailabilityError, HospitalityPMSError
from hospitality_pms.services.property import get_business_date, get_local_now, get_property
from hospitality_pms.services.rates import get_applicable_rate_plans, get_rate_breakdown
from hospitality_pms.utils.spoken_time import day_in_progress, read_nights, read_when

NIGHT = "night"
MOMENT = "moment"

#: The kind a caller names, and the kind of stay and of rate plan it is.
STAY_KINDS = {NIGHT: short_stay.NIGHT, MOMENT: short_stay.HOURLY}

#: Used where the channel leaves a setting empty; the form is filled with the same values.
DEFAULTS = {
	"desk_from": "07:00:00",
	"desk_until": "22:00:00",
	"answer_minutes_hourly": 10,
	"answer_minutes_night": 30,
	"hold_minutes": 30,
	"night_held_until": "20:00:00",
	"requests_per_day": 5,
	"days_ahead": 30,
	"nights_limit": 7,
	"keep_days": 30,
	"calls_per_minute": 120,
}

#: How far to look for the next hour with a free room, in steps of an hour.
LOOK_AHEAD_HOURS = 6

#: How long after an hour was quoted a request for it is still taken as that hour.
QUOTE_HOLDS_MINUTES = 30

SHORT_LABEL_LENGTH = 10

#: "Room", the word a kind of room usually begins with and a button has no place for.
ROOM_WORDS = ("chanm", "chambre")


def setting(channel, fieldname: str):
	value = channel.get(fieldname)
	return DEFAULTS[fieldname] if value in (None, "", 0) else value


# ---------------------------------------------------------------------------
# Kinds of room
# ---------------------------------------------------------------------------


def kinds_of_room(channel) -> list[dict]:
	"""The kinds of room this channel sells, in the hotel's order.

	The channel's room mappings when it has any, so a hotel can keep a kind for the desk or
	name it for its guests; else every active room type under its own code.
	"""
	types = frappe.get_all(
		"Room Type",
		filters={"property": channel.property, "is_active": 1},
		fields=["name", "room_type_name"],
		order_by="display_order asc, room_type_name asc",
	)
	mapped = {row.room_type: row for row in channel.room_mappings if row.is_active}
	kinds = []
	for room_type in types:
		row = mapped.get(room_type.name)
		if mapped and not row:
			continue
		row = row or frappe._dict()
		kinds.append(
			frappe._dict(
				code=row.channel_room_code or room_type.name,
				room_type=room_type.name,
				rate_plan=row.rate_plan,
				label=room_type.room_type_name,
				label_ht=row.label_ht,
				label_fr=row.label_fr,
				short_label=row.short_label,
			)
		)
	return kinds


def kind_of_room(channel, code: str | None) -> dict | None:
	return next((kind for kind in kinds_of_room(channel) if kind.code == code), None)


def labels(kind, language: str | None) -> dict:
	"""The name a guest reads in his language, and a short one for a button.

	The short name written by the hotel serves both languages. Without one it comes from the
	name itself: "Chambre climatisée" gives "Climatisée".
	"""
	label = kind.get(f"label_{language}") or kind.label
	short = kind.short_label
	if not short:
		first, _space, rest = label.partition(" ")
		rest = rest.strip()
		short = rest[:1].upper() + rest[1:] if rest and first.lower() in ROOM_WORDS else label
	return {"code": kind.code, "label": label, "short_label": short[:SHORT_LABEL_LENGTH].strip()}


# ---------------------------------------------------------------------------
# Prices
# ---------------------------------------------------------------------------


def rate_plan_for(channel, kind, stay_kind: str, on_date) -> str | None:
	"""The plan that prices this kind of room: the one mapped to it, the channel's, a standard one."""
	plans = [
		plan
		for plan in get_applicable_rate_plans(channel.property, kind.room_type, on_date)
		if short_stay.plan_kind(plan["name"]) == stay_kind
	]
	names = [plan["name"] for plan in plans]
	for wanted in (kind.rate_plan, channel.default_rate_plan):
		if wanted in names:
			return wanted
	standard = [plan["name"] for plan in plans if plan["rate_type"] == "Standard"]
	return next(iter(standard or names), None)


def price(channel, kind, stay_kind: str, day, start: int | None, nights: int, rate_plan: str | None = None) -> dict | None:
	"""The total for one room, its plan and its hours; None when it is not sold then.

	Not sold is a kind of room without a plan for this kind of stay, or a night on which the
	hotel has stopped selling. Why is the hotel's business.
	"""
	rate_plan = rate_plan or rate_plan_for(channel, kind, stay_kind, day)
	if not rate_plan:
		return None
	by_the_hour = stay_kind == short_stay.HOURLY
	try:
		breakdown = get_rate_breakdown(
			channel.property,
			kind.room_type,
			day,
			day if by_the_hour else day + dt.timedelta(days=nights),
			rate_plan=rate_plan,
			arrival_time=short_stay.as_time(start) if by_the_hour else None,
		)
	except HospitalityPMSError:
		frappe.clear_last_message()
		return None
	end = None
	if by_the_hour:
		end = short_stay.span(breakdown["arrival_time"], breakdown["departure_time"])[1]
	return frappe._dict(
		rate_plan=rate_plan, total=flt(breakdown["total_amount"], 2), currency=breakdown["currency"], start=start, end=end
	)


def is_free(property_name: str, room_type: str, stay_kind: str, day, start, end, nights: int) -> bool:
	"""Whether one room can be sold, without saying how many are left."""
	try:
		if stay_kind == short_stay.HOURLY:
			hours = {"arrival_time": short_stay.as_time(start), "departure_time": short_stay.as_time(end)}
			check_stay(property_name, room_type, day, day, **hours)
		else:
			check_stay(property_name, room_type, day, day + dt.timedelta(days=nights))
	except AvailabilityError:
		frappe.clear_last_message()
		return False
	return True


def moment_hours(channel) -> int | None:
	"""The length of a moment, for a caller that has to name it before any day is chosen."""
	today = get_business_date(channel.property)
	for kind in kinds_of_room(channel):
		plan = rate_plan_for(channel, kind, short_stay.HOURLY, today)
		if plan:
			return cint(frappe.db.get_value("Rate Plan", plan, "block_hours")) or None
	return None


def price_list(channel, language: str | None) -> list[dict]:
	"""What one night and one moment cost today in each kind of room."""
	now = get_local_now(channel.property)
	today = day_in_progress(get_business_date(channel.property), now)
	rows = []
	for kind in kinds_of_room(channel):
		night = price(channel, kind, short_stay.NIGHT, today, None, 1)
		moment = price(channel, kind, short_stay.HOURLY, today, 12 * 60, 0)
		if night or moment:
			rows.append(
				{**labels(kind, language), "night": night.total if night else None, "moment": moment.total if moment else None}
			)
	return rows


# ---------------------------------------------------------------------------
# A quote
# ---------------------------------------------------------------------------


def quote(channel, *, kind=None, day=None, hour=None, part=None, nights=None, language=None) -> dict:
	"""Which kinds of room are free for a day and hours, with their totals.

	`day` and `hour` are a value tapped by the guest or the guest's own words.
	"""
	stay_kind = STAY_KINDS.get(kind)
	if not stay_kind:
		return {"error": "invalid", "field": "kind"}
	by_the_hour = stay_kind == short_stay.HOURLY
	now = get_local_now(channel.property)
	hotel_day = day_in_progress(get_business_date(channel.property), now)
	when = read_when(day, hour, now=now, hotel_day=hotel_day, with_hour=by_the_hour, part=part)
	if "need" in when or "error" in when:
		return _spell(when)
	count = 0
	if not by_the_hour:
		count = 1 if nights in (None, "") else read_nights(nights)
		if not count:
			return {"error": "unclear", "part": "nights"}
	refusal = out_of_reach(channel, when["day"], count, now)
	if refusal:
		return {"error": refusal}

	rooms, sold = _rooms(channel, stay_kind, when["day"], when["start"], count, language)
	if not sold:
		return {"error": "closed"}
	answer = {**stay_facts(channel.property, stay_kind, when["day"], when["start"], sold[0].end, count), "currency": sold[0].currency}
	if not any(room["free"] for room in rooms):
		return {"error": "none_free", **answer, "next_free": _next_free(channel, when) if by_the_hour else None}
	return {**answer, "rooms": rooms}


def out_of_reach(channel, day, nights: int, now) -> str | None:
	"""The code of a stay too far ahead or too long for this channel."""
	if day > now.date() + dt.timedelta(days=cint(setting(channel, "days_ahead"))):
		return "too_far"
	return "too_long" if nights > cint(setting(channel, "nights_limit")) else None


def stay_facts(property_name: str, stay_kind: str, day, start: int | None, end: int | None, nights: int) -> dict:
	"""When a stay begins and ends, in values a caller can put into words."""
	day = getdate(day)
	if stay_kind == short_stay.HOURLY:
		return {
			"kind": MOMENT,
			"day": str(day),
			"start": short_stay.clock(short_stay.as_time(start)),
			"end": short_stay.clock(short_stay.as_time(end)),
			"ends_next_day": int(end > short_stay.DAY),
			"nights": 0,
			"departure_day": str(day + dt.timedelta(days=int(end > short_stay.DAY))),
			"departure_hour": short_stay.clock(short_stay.as_time(end)),
		}
	return {
		"kind": NIGHT,
		"day": str(day),
		"start": None,
		"end": None,
		"ends_next_day": 0,
		"nights": nights,
		"departure_day": str(day + dt.timedelta(days=nights)),
		"departure_hour": short_stay.clock(short_stay.as_time(short_stay.house_hours(property_name)[1])),
	}


def _rooms(channel, stay_kind, day, start, nights, language) -> tuple[list[dict], list[dict]]:
	"""Each kind of room on sale then, and the prices behind them."""
	rooms, sold = [], []
	for kind in kinds_of_room(channel):
		offer = price(channel, kind, stay_kind, day, start, nights)
		if not offer:
			continue
		sold.append(offer)
		free = is_free(channel.property, kind.room_type, stay_kind, day, start, offer.end, nights)
		rooms.append({**labels(kind, language), "total": offer.total, "free": int(free)})
	return rooms, sold


def _next_free(channel, when: dict) -> dict | None:
	"""The next hour, on the clock, at which some kind of room is free."""
	first = (when["start"] // 60 + 1) * 60
	for start in range(first, first + LOOK_AHEAD_HOURS * 60, 60):
		day = when["day"] + dt.timedelta(days=start // short_stay.DAY)
		start %= short_stay.DAY
		for kind in kinds_of_room(channel):
			offer = price(channel, kind, short_stay.HOURLY, day, start, 0)
			if offer and is_free(channel.property, kind.room_type, short_stay.HOURLY, day, start, offer.end, 0):
				return {"day": str(day), "start": short_stay.clock(short_stay.as_time(start))}
	return None


def _spell(when: dict) -> dict:
	"""The reader's answer in the values of a call: dates and hours as text."""
	answer = dict(when)
	if "day" in answer:
		answer["day"] = str(answer["day"])
	if "readings" in answer:
		answer["readings"] = {part: short_stay.clock(short_stay.as_time(start)) for part, start in answer["readings"].items()}
	return answer
