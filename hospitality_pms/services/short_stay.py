"""Day use and hourly stays: a room sold for part of one day.

A hotel near a bus station or an airport sells rooms by the day (a shower and a nap between
flights, a pool afternoon, a meeting) and by the hour (two, three or six hours), next to its
overnight trade. The PMS counted rooms by the night and refused a departure on the arrival
date, so neither existed.

The model here keeps the night engine untouched and adds a second currency of inventory:

* A **short stay** is a reservation line sold on a *Day Use* plan (one price for the day's
  hours) or an *Hourly* plan (a price per block of `block_hours`, `blocks` of them). The
  line carries that kind in `stay_kind`, copied from the plan when the line is validated,
  and `line_kind` is the one place that says plan and dates agree: a short plan sells one
  date, with an arrival and a departure time on it; a night plan sells a departure after the
  arrival. The line consumes **no night**: the night audit never charges it, and a stay on
  it cannot be extended into a night (the night is a reservation of its own).
* Its charge is posted to the folio **at check-in** (charge types *Day Use* and *Hourly*,
  mapped by the Posting Profile like any other), and it is settled at checkout like a night.
* **Inventory** is the room type's sellable rooms on that date, less the rooms overnight
  guests hold through the hours asked for, less the rooms the other short stays of those hours
  need. Short stays follow one another in a room where their hours allow, so `rooms_for` counts
  rooms, not stays, and keeps the property's cleaning time between two of them.
  An overnight guest arriving that day holds a room from the property's check-in time; one
  departing that day holds it until check-out time. Symmetrically, a short stay holds a
  room against the night of its date when its hours run past check-in time, and against the
  night before when they begin before check-out time.
* **Hours are placed on the calendar, money on the business date.** The date of a short line is
  the day its first hour falls on, whether the night audit has reached that day or not, so the
  counts above always read real hours. A booking says its date; a walk-in takes it from the
  property's clock when it is sold (`day_of`). The charge goes to the business date open at
  check-in, like any other. No field tells the two apart, since the folio line has the money's
  date already.
* An hourly stay may **end after midnight**. It keeps the arrival date on both ends, and its
  departure time is then a clock time at or before the arrival's; `span` is the one place that
  reads the pair as minutes, past 24:00 for the next day. Its last hours hold the room on the
  next date too, so both dates are counted.
* **Assignment** applies the same rules to specific rooms, so a desk is never offered a room
  the engine would refuse.

Everything a short stay does not change (deposits, policies, folios, housekeeping on
checkout, guest records, posting) is left to the services that own it.
"""

import datetime as dt
from zoneinfo import ZoneInfo

import frappe
from frappe import _
from frappe.utils import cint, flt, get_datetime, get_system_timezone, getdate

from hospitality_pms.services.availability import (
	HOLDING_RESERVATION_STATES,
	RESERVATION_ROOM_DOCTYPE,
	_blocked_by_night,
	_blocks,
	_is_sellable,
	_physical_rooms,
	short_lines_on,
	stay_nights,
)
from hospitality_pms.services.exceptions import AvailabilityError, HospitalityPMSError, throw
from hospitality_pms.services.property import get_property

NIGHT = "Night"
DAY_USE = "Day Use"
HOURLY = "Hourly"
SHORT_KINDS = (DAY_USE, HOURLY)
RATE_PLAN_DOCTYPE = "Rate Plan"
DAY = 24 * 60
DEFAULT_CHECK_IN = 14 * 60
DEFAULT_CHECK_OUT = 12 * 60

#: A guest with one of these is in the room; with one of the others, gone from it.
IN_THE_ROOM = ("In House", "Due Out")
OUT_OF_THE_ROOM = ("Checked Out", "Closed")

#: How long before midnight a room whose hours open the next day may already be taken.
TAKEN_EARLY = dt.timedelta(hours=1)


def minutes(value) -> int | None:
	"""A Time value (timedelta from the database, a string from a form, a time) as minutes."""
	if value in (None, ""):
		return None
	if isinstance(value, dt.timedelta):
		return int(value.total_seconds() // 60)
	if isinstance(value, dt.time):
		return value.hour * 60 + value.minute
	if isinstance(value, dt.datetime):
		return value.hour * 60 + value.minute
	parts = str(value).split(":")
	return int(parts[0]) * 60 + int(parts[1]) if len(parts) >= 2 else None


def as_time(total_minutes: int) -> str:
	"""A clock time; minutes past midnight are the next day's."""
	total_minutes %= DAY
	return f"{total_minutes // 60:02d}:{total_minutes % 60:02d}:00"


def clock(value) -> str:
	"""A Time value as HH:MM, blank when there is none."""
	return "" if minutes(value) is None else as_time(minutes(value))[:5]


def span(arrival_time, departure_time) -> tuple[int, int]:
	"""The hours of a short line in minutes of its arrival date.

	A departure at or before the arrival is on the next day, so its minutes are past 24:00.
	Hours left blank read as the whole day.
	"""
	start = minutes(arrival_time) or 0
	end = minutes(departure_time)
	if end is None:
		return start, DAY
	return start, end if end > start else end + DAY


def day_of(start: int, moment: dt.datetime) -> dt.date:
	"""The calendar date that puts `start`, in minutes of a day, nearest to `moment`.

	For an hour that comes without its date. At 00:01 an arrival written as 23:58 is
	yesterday's, and at 23:55 one written as 00:00 is tomorrow's.
	"""
	return (moment - dt.timedelta(minutes=start) + dt.timedelta(hours=12)).date()


def is_due(line, now: dt.datetime) -> bool:
	"""Whether the room of a short line may be taken at `now`, on the property's clock.

	From the first minute of its date, whatever the business date: a room sold from 00:30 to
	02:30 is taken at 00:30, and the audit may close the day before at three. Just before
	midnight too, for the guest at the desk at 23:55 whose room is sold from 00:00.
	"""
	if line.get("stay_kind") not in SHORT_KINDS:
		return False
	day = getdate(line.get("arrival_date"))
	start, _end = span(line.get("arrival_time"), line.get("departure_time"))
	return day <= now.date() or _at(day, start) - now <= TAKEN_EARLY


def hours_end(stay, time_zone: str | None) -> dt.datetime | None:
	"""When the hours of a day-use or hourly stay are over, on the property's clock; None for nights.

	The date of the stay is the calendar's. Stays sold before that was the rule have the
	business date, a day away between midnight and the night audit. So when the check-in was
	on another date than the stay's, the day is the one that puts the arrival nearest to it.
	"""
	if stay.get("stay_kind") not in SHORT_KINDS or minutes(stay.get("departure_time")) is None:
		return None
	start, end = span(stay.get("arrival_time"), stay.get("departure_time"))
	day = getdate(stay.get("arrival_date"))
	if stay.get("checked_in_on"):
		came = get_datetime(stay.get("checked_in_on")).replace(tzinfo=ZoneInfo(get_system_timezone()))
		came = came.astimezone(ZoneInfo(time_zone or get_system_timezone())).replace(tzinfo=None)
		if came.date() != day:
			day = day_of(start, came)
	return _at(day, end)


def ends_at(stay, time_zone: str | None) -> str | None:
	"""`hours_end` as an instant: ISO with its offset, so a screen shows its date and time as
	they are written and compares it with the present without knowing the property's zone."""
	ends = hours_end(stay, time_zone)
	return ends and ends.replace(tzinfo=ZoneInfo(time_zone or get_system_timezone())).isoformat()


def _at(day: dt.date, total_minutes: int) -> dt.datetime:
	return dt.datetime.combine(day, dt.time.min) + dt.timedelta(minutes=total_minutes)


def plan_kind(rate_plan: str | None) -> str:
	if not rate_plan or not frappe.db.has_column(RATE_PLAN_DOCTYPE, "stay_kind"):
		return NIGHT
	return frappe.db.get_value(RATE_PLAN_DOCTYPE, rate_plan, "stay_kind") or NIGHT


def is_short_plan(rate_plan: str | None) -> bool:
	return plan_kind(rate_plan) in SHORT_KINDS


def line_kind(rate_plan: str | None, arrival, departure) -> str:
	"""The kind of stay a line on `rate_plan` between these dates sells, or an error.

	The plan's kind and the dates must agree both ways: a day-use or hourly plan sells one
	date and never a night, a night plan sells a departure after the arrival. Every price
	and every reservation save passes through here, so nothing downstream has to infer the
	kind from the dates again.
	"""
	kind = plan_kind(rate_plan)
	same_day = is_same_day(arrival, departure)
	if kind in SHORT_KINDS and not same_day:
		throw(
			_("Rate plan {0} sells {1}: a stay on it starts and ends on one date. Nights are sold on a night plan.").format(
				rate_plan, _(kind)
			),
			exc=HospitalityPMSError,
		)
	if kind == NIGHT and same_day:
		throw(
			_("Rate plan {0} sells nights: a stay on it needs a departure date after its arrival.").format(rate_plan),
			exc=HospitalityPMSError,
		)
	return kind


def is_same_day(arrival, departure) -> bool:
	return getdate(arrival) == getdate(departure)


def house_hours(property_name: str) -> tuple[int, int]:
	"""Check-in and check-out time of the property, in minutes."""
	prop = get_property(property_name)
	return (minutes(prop.check_in_time) or DEFAULT_CHECK_IN, minutes(prop.check_out_time) or DEFAULT_CHECK_OUT)


def window_for(rate_plan: str, *, arrival_time=None, departure_time=None, blocks: int = 1) -> tuple[int, int]:
	"""The hours a short stay on this plan holds a room, in minutes of the day.

	Day use: the plan's hours, narrowed by what the booking says. Hourly: from the arrival
	time, `blocks` blocks of the plan's block hours, unless a departure time is given; the
	end is past 24:00 when the blocks run into the next day.
	"""
	plan = frappe.db.get_value(
		RATE_PLAN_DOCTYPE, rate_plan, ["stay_kind", "block_hours", "day_use_from", "day_use_until"], as_dict=True
	)
	if not plan or (plan.stay_kind or NIGHT) not in SHORT_KINDS:
		throw(
			_("Rate plan {0} sells nights: a stay on it needs a departure date after its arrival.").format(rate_plan),
			exc=HospitalityPMSError,
		)
	if plan.stay_kind == DAY_USE:
		start = minutes(plan.day_use_from) if minutes(arrival_time) is None else minutes(arrival_time)
		end = minutes(plan.day_use_until) if minutes(departure_time) is None else minutes(departure_time)
		if start is None or end is None:
			throw(
				_("Day-use plan {0} has no hours: set Day Use From and Until on the plan, or give the booking its times.").format(rate_plan),
				exc=HospitalityPMSError,
			)
	else:
		start = minutes(arrival_time)
		if start is None:
			throw(_("An hourly stay needs an arrival time."), exc=HospitalityPMSError)
		hours = cint(plan.block_hours)
		if hours <= 0:
			throw(_("Hourly plan {0} has no block length (Block Hours).").format(rate_plan), exc=HospitalityPMSError)
		sold = start + hours * 60 * max(cint(blocks), 1)
		if sold - start >= DAY:
			throw(_("An hourly stay is shorter than a day: sell nights instead."), exc=HospitalityPMSError)
		end = sold if minutes(departure_time) is None else minutes(departure_time)
		if end <= start and end + DAY == sold:      # the next day, when it is the end of the blocks sold
			end = sold
	if end <= start:
		throw(_("The departure time must be after the arrival time on the same day."), exc=HospitalityPMSError)
	return start, end


def apply_window(line, rate_plan: str | None) -> None:
	"""Write the resolved hours onto a reservation line (a form may have left them blank)."""
	start, end = window_for(
		rate_plan, arrival_time=line.get("arrival_time"), departure_time=line.get("departure_time"), blocks=line.get("blocks") or 1
	)
	line.arrival_time = as_time(start)
	line.departure_time = as_time(end)
	line.blocks = max(cint(line.get("blocks")), 1)


def cleaning_minutes(property_name: str) -> int:
	"""What the property keeps free between two short stays in one room."""
	return max(cint(get_property(property_name).get("cleaning_minutes")), 0)


def overlaps(a_start: int, a_end: int, b_start: int, b_end: int) -> bool:
	return a_start < b_end and b_start < a_end


def on_day(lines, day) -> list:
	"""The day-use and hourly lines whose hours touch `day`.

	Each comes with `start` and `end`, its hours in minutes of `day`. A stay that began the day
	before and ends after midnight is there too, with a `start` below zero.
	"""
	day = getdate(day)
	found = []
	for line in lines:
		arrival = getdate(line.get("arrival_date"))
		if arrival != getdate(line.get("departure_date")):
			continue                                              # a night
		shift = (day - arrival).days * DAY
		start, end = (edge - shift for edge in span(line.get("arrival_time"), line.get("departure_time")))
		if end > 0 and start < DAY:
			kept = {key: line.get(key) for key in ("name", "room_type", "rooms", "assigned_room")}
			found.append(frappe._dict(kept, start=start, end=end))
	return found


def rooms_for(stays, cleaning: int = 0) -> int:
	"""The rooms these short stays need when they follow one another where their hours allow.

	A stay that has its room keeps it. The others are placed in the order they begin, each in
	a room that is free for its hours with `cleaning` minutes on both sides, or in one more.
	So the answer is a plan for these stays, never less than the rooms they need, and one more
	at times when the stays already placed leave only awkward gaps. The stays outside the hours
	asked for are not seen: a room given ahead may have to be changed for another before the
	guest comes, as with nights that follow one another.
	"""
	placed: dict = {}
	unplaced = []
	for stay in stays:
		hours, count = (stay.start, stay.end), max(cint(stay.rooms), 1)
		taken = placed.setdefault(stay.assigned_room, []) if stay.assigned_room else None
		if taken is not None and not any(overlaps(*hours, *other) for other in taken):
			taken.append(hours)
			count -= 1                                            # two at once in one room need another
		unplaced += [hours] * count

	rooms = list(placed.values())
	for start, end in sorted(unplaced):
		for taken in rooms:
			if not any(overlaps(start - cleaning, end + cleaning, *other) for other in taken):
				taken.append((start, end))
				break
		else:
			rooms.append([(start, end)])
	return len(rooms)


def charge_type_for(kind: str) -> str:
	return DAY_USE if kind == DAY_USE else HOURLY


def check_short_availability(
	property_name: str,
	room_type: str,
	date,
	start: int,
	end: int,
	rooms: int = 1,
	*,
	exclude_reservation: str | None = None,
	exclude_line: str | None = None,
	current: bool = False,
	beside=(),
	overbooking: int = 0,
	cleaned_after: bool = True,
	refusal: str | None = None,
) -> dict:
	"""Raise unless `rooms` of `room_type` are free on `date` between the two times.

	`end` past 24:00 is on the next date, which is then counted as well. `beside` holds the
	other lines of the booking being checked, which hold nothing yet and need their rooms too.
	`overbooking` is the number of rooms a caller with that authority may sell beyond the count.
	`cleaned_after` is False for the hours of a guest with nights, where `end` is the house's
	own check-in or check-out time: the next stay may begin then, as it does after any night.
	`refusal` is the sentence for a caller whose guest asked for no hours.

	Same contract as `availability.check_availability`: a caller about to commit inventory
	holds the room-type lock and passes `current=True`.
	"""
	date = getdate(date)
	rooms = max(int(rooms or 1), 1)
	check_in, check_out = house_hours(property_name)
	physical = [room for room in _physical_rooms(property_name, room_type) if _is_sellable(room)]
	next_date = date + dt.timedelta(days=1)
	dates = [date, next_date] if end > DAY else [date]
	blocks = _blocks(property_name, date, dates[-1] + dt.timedelta(days=1), room_type)
	rooms_blocked, quantity_blocked = _blocked_by_night(blocks, dates, {room["name"]: room for room in physical})
	closed = set().union(*(rooms_blocked.get(day, set()) for day in dates))
	sellable = len([room for room in physical if room["name"] not in closed])
	sellable -= max(quantity_blocked.get(day, {}).get(room_type, 0) for day in dates)

	cleaning = cleaning_minutes(property_name)
	taken, leaving = 0, []
	for row in _overnight_lines_touching(property_name, date, room_type, exclude_reservation, exclude_line, current):
		arrival, departure = getdate(row.arrival_date), getdate(row.departure_date)
		count = max(int(row.rooms or 1), 1)
		if arrival <= date < departure:                      # holds the night: in the room all day
			if arrival == date and end <= check_in and not row.inside:      # ...except an arrival still to come
				continue
			taken += count
		elif departure == date and start < check_out:        # leaving today, still in until check-out
			if row.assigned_room and count == 1:              # ...and a short stay may follow in that room
				leaving.append(frappe._dict(start=-DAY, end=check_out - cleaning, rooms=1, assigned_room=row.assigned_room))
			else:
				taken += count
	if end - DAY > check_in:                                     # still in when the next day's guests arrive
		for row in _overnight_lines_touching(property_name, next_date, room_type, exclude_reservation, exclude_line, current):
			if getdate(row.arrival_date) == next_date:
				taken += max(int(row.rooms or 1), 1)
	rivals = _short_rivals(
		property_name, date, start, end, room_type, beside, cleaned_after,
		exclude_reservation=exclude_reservation, exclude_line=exclude_line, current=current,
	)
	taken += rooms_for([*leaving, *rivals], cleaning)
	available = sellable - taken
	if available + overbooking < rooms:
		throw(
			refusal
			or _("Only {0} room(s) of type {1} are free on {2} between {3} and {4}; {5} requested.").format(
				max(available, 0), room_type, date, as_time(start)[:5], as_time(end)[:5], rooms
			),
			exc=AvailabilityError,
		)
	return {"room_type": room_type, "rooms": rooms, "min_available": available, "overbooking_limit": overbooking}


def check_turnover_hours(property_name: str, room_type: str, day, rooms: int = 1, *, exclude_line=None, overbooking: int = 0):
	"""Raise unless a guest who was to leave on `day` can keep the room until check-in time.

	The hours between check-out and check-in belong to no night, and short stays are sold in
	them. A stay made longer, or moved so that this day falls inside it, needs them too. The
	caller holds the room-type lock.
	"""
	check_in, check_out = house_hours(property_name)
	if check_out < check_in:
		check_short_availability(
			property_name, room_type, day, check_out, check_in, rooms, exclude_line=exclude_line, current=True, overbooking=overbooking
		)


def hours_before_the_night(property_name: str, arrival, departure, now: dt.datetime, business_date):
	"""The hours of today, from `now`, that a guest with nights spends outside any of them.

	Until check-in time on a day the guest stays, until check-out time on the day they leave.
	Today is the calendar's, or the business date once the audit has opened it before midnight.
	Returns `day`, `start` and `end` in minutes of it, or None when none are left.
	"""
	day, start = now.date(), minutes(now)
	if day < getdate(business_date):
		day, start = getdate(business_date), 0
	arrival, departure = getdate(arrival), getdate(departure)
	if arrival == departure or not arrival <= day <= departure:
		return None
	check_in, check_out = house_hours(property_name)
	end = check_out if day == departure else check_in
	return frappe._dict(day=day, start=start, end=end) if start < end else None


def hours_before_check_in(property_name: str, arrival, departure, now: dt.datetime, business_date):
	"""The hours of `hours_before_the_night` for a guest who takes the room on the arrival date.

	None once check-in time has come. A guest who comes on a later date than the booking's finds
	the room held for them all day, by the nights already sold.
	"""
	hours = hours_before_the_night(property_name, arrival, departure, now, business_date)
	return hours if hours and hours.day == getdate(arrival) else None


def is_room_sold(property_name: str, room: str, hours, *, exclude_line: str | None = None) -> bool:
	"""Whether a short stay has this room within `hours`. The caller holds the room's lock, and
	only the lines that name the room are read."""
	return bool(_short_rivals(
		property_name, hours.day, hours.start, hours.end, assigned_room=room, exclude_line=exclude_line, current=True
	))


def rooms_sold_within(property_name: str, hours, *, exclude_line: str | None = None) -> set[str]:
	"""The rooms short stays have within `hours`, for a list. `is_room_sold` decides."""
	rivals = _short_rivals(property_name, hours.day, hours.start, hours.end, exclude_line=exclude_line)
	return {row.assigned_room for row in rivals if row.assigned_room}


def check_early_arrival(
	property_name: str, room_type: str, hours, *, exclude_line: str | None = None, overbooking: int = 0, current: bool = False
) -> dict | None:
	"""Raise when a guest who takes a room before check-in time leaves none to a short stay.

	Only the short stays that still have no room can lose theirs this way: the others hold a room
	by its name, which `is_room_sold` answers for. Without one of them nothing is counted, so a
	house that sells nights alone never refuses a guest who comes early. The caller about to give
	the room holds the room-type lock and passes `current=True`.
	"""
	rivals = _short_rivals(
		property_name, hours.day, hours.start, hours.end, room_type, exclude_line=exclude_line, current=current
	)
	if all(row.assigned_room for row in rivals):
		return None
	return check_short_availability(
		property_name,
		room_type,
		hours.day,
		hours.start,
		hours.end,
		exclude_line=exclude_line,
		current=current,
		overbooking=overbooking,
		refusal=_(
			"The rooms of type {0} still free are kept until {1} for short stays already sold. "
			"Give a room of another type, or check the guest in from {1}."
		).format(room_type, as_time(hours.end)[:5]),
	)


def _short_rivals(property_name, date, start: int, end: int, room_type=None, beside=(), cleaned_after=True, **kwargs) -> list:
	"""Holding short lines that cannot share a room with these hours of `date`.

	Their hours overlap, or leave less than the cleaning time between the two stays. The days
	before and after are read when the hours, cleaning included, reach them. `start` and `end`
	of each row are in minutes of `date`.
	"""
	cleaning = cleaning_minutes(property_name)
	start, end = start - cleaning, end + (cleaning if cleaned_after else 0)
	rivals = {}
	for days in range(start // DAY, (end - 1) // DAY + 1):
		day = getdate(date) + dt.timedelta(days=days)
		rows = short_lines_on(property_name, day, room_type, **kwargs)
		rows += [row for row in on_day(beside, day) if not room_type or row.room_type == room_type]
		for row in rows:
			row.start, row.end = row.start + days * DAY, row.end + days * DAY
			if overlaps(start, end, row.start, row.end):
				rivals.setdefault(row.name, row)
	return list(rivals.values())


def _overnight_lines_touching(property_name, date, room_type, exclude_reservation, exclude_line, current) -> list:
	"""Holding overnight lines that hold the night of `date` or depart on it.

	`inside` tells whether the guest is in the room, which on the arrival date may be before
	check-in time. A line that departs on `date` is left out once its guest has gone: the
	booking keeps its state until the last of its rooms is empty.
	"""
	filters = {
		"property": property_name,
		"reservation_status": ("in", HOLDING_RESERVATION_STATES),
		"arrival_date": ("<=", date),
		"departure_date": (">=", date),
	}
	if room_type:
		filters["room_type"] = room_type
	if exclude_reservation:
		filters["parent"] = ("!=", exclude_reservation)
	if exclude_line:
		filters["name"] = ("!=", exclude_line)
	fields = ["name", "arrival_date", "departure_date", "rooms", "assigned_room"]
	if current:
		rows = frappe.db.get_values(RESERVATION_ROOM_DOCTYPE, filters, fields, as_dict=True, order_by=None, for_update=True) or []
	else:
		rows = frappe.get_all(RESERVATION_ROOM_DOCTYPE, filters=filters, fields=fields, limit_page_length=0)
	rows = [row for row in rows if getdate(row.arrival_date) != getdate(row.departure_date)]
	edges = [row.name for row in rows if getdate(date) in (getdate(row.arrival_date), getdate(row.departure_date))]
	states: dict = {}
	if edges:
		for stay in frappe.get_all(
			"Stay",
			filters={"property": property_name, "reservation_room_line": ("in", edges)},
			fields=["reservation_room_line", "stay_status"],
			limit_page_length=0,
		):
			states.setdefault(stay.reservation_room_line, set()).add(stay.stay_status)
	kept = []
	for row in rows:
		found = states.get(row.name, set())
		row.inside = not found.isdisjoint(IN_THE_ROOM)
		if getdate(row.departure_date) != getdate(date) or row.inside or found.isdisjoint(OUT_OF_THE_ROOM):
			kept.append(row)
	return kept


def clashing_rooms(
	property_name: str,
	arrival,
	departure,
	*,
	arrival_time=None,
	departure_time=None,
	exclude_line: str | None = None,
	current: bool = False,
) -> set[str]:
	"""Assigned rooms a line with these dates (and hours, when same-day) cannot have.

	The question `availability._promised_rooms` and `reservations._assert_room_free` both
	ask; answered here once so the picker and the authority agree:

	* a short stay on D clashes with a room held overnight through D (unless the holder
	  arrives on D, is not in the room yet, and the short stay ends before check-in time), with
	  a room whose guest departs on D, has not left, and the short stay starts before check-out
	  time, and with another short stay whose hours overlap, those after midnight included;
	* an overnight stay clashes with a short stay on any of its nights' dates, except one on
	  its arrival date that ends before check-in time, and with one on its departure date that
	  begins before check-out time.
	"""
	arrival, departure = getdate(arrival), getdate(departure)
	check_in, check_out = house_hours(property_name)
	rivals: set[str] = set()
	if arrival == departure:
		start, end = span(arrival_time, departure_time)
		for row in _overnight_lines_touching(property_name, arrival, None, None, exclude_line, current):
			if not row.assigned_room:
				continue
			a, d = getdate(row.arrival_date), getdate(row.departure_date)
			if a <= arrival < d and not (a == arrival and end <= check_in and not row.inside):
				rivals.add(row.assigned_room)
			elif d == arrival and start < check_out:
				rivals.add(row.assigned_room)
		if end - DAY > check_in:
			next_date = arrival + dt.timedelta(days=1)
			for row in _overnight_lines_touching(property_name, next_date, None, None, exclude_line, current):
				if row.assigned_room and getdate(row.arrival_date) == next_date:
					rivals.add(row.assigned_room)
		for row in _short_rivals(property_name, arrival, start, end, exclude_line=exclude_line, current=current):
			if row.assigned_room:
				rivals.add(row.assigned_room)
		return rivals
	for night in stay_nights(arrival, departure):
		for row in short_lines_on(property_name, night, None, exclude_line=exclude_line, current=current):
			if not row.assigned_room:
				continue
			if getdate(night) == arrival and row.end <= check_in:
				continue
			rivals.add(row.assigned_room)
	for row in short_lines_on(property_name, departure, None, exclude_line=exclude_line, current=current):
		if row.assigned_room and row.start < check_out:
			rivals.add(row.assigned_room)
	return rivals


def short_breakdown(
	property_name: str,
	room_type: str,
	date,
	rate_plan: str,
	*,
	arrival_time=None,
	departure_time=None,
	blocks: int = 1,
	adults: int = 2,
	children: int = 0,
	extra_beds: int = 0,
	rooms: int = 1,
) -> dict:
	"""The price of a short stay, in the shape `rates.get_rate_breakdown` returns.

	One rate line dated the stay's day. Day use: the room type's rate on the plan, once.
	Hourly: that rate per block, `blocks` times. Occupancy supplements apply once, as on a
	night. Complimentary and house-use plans price at zero as they do for nights.
	"""
	from hospitality_pms.services.rates import ZERO_RATE_TYPES, _first_positive, _plan_room_type_row, _room_type_fallback

	plan = frappe.db.get_value(
		RATE_PLAN_DOCTYPE, rate_plan, ["rate_type", "currency", "includes_taxes", "stay_kind", "block_hours"], as_dict=True
	)
	start, end = window_for(rate_plan, arrival_time=arrival_time, departure_time=departure_time, blocks=blocks)
	plan_row = _plan_room_type_row(rate_plan, room_type) or {}
	fallback = _room_type_fallback(room_type)
	currency = plan.get("currency") or get_property(property_name).currency
	units = max(cint(blocks), 1) if plan.stay_kind == HOURLY else 1
	is_zero_rated = plan.get("rate_type") in ZERO_RATE_TYPES
	if is_zero_rated:
		rate = 0.0
		extra_adult_total = extra_child_total = extra_bed_total = 0.0
	else:
		unit_rate = _first_positive(plan_row.get("base_rate"), fallback.get("base_rate"))
		if unit_rate is None:
			throw(_("No rate is configured for room type {0} on plan {1}.").format(room_type, rate_plan), exc=HospitalityPMSError)
		base_occupancy = int(fallback.get("base_occupancy") or 2)
		chargeable_adults = max(int(adults or 0) - base_occupancy, 0)
		extra_adult = flt(_first_positive(plan_row.get("extra_adult_charge"), fallback.get("extra_adult_charge")) or 0)
		extra_child = flt(_first_positive(plan_row.get("extra_child_charge"), fallback.get("extra_child_charge")) or 0)
		extra_bed = flt(plan_row.get("extra_bed_charge") or fallback.get("extra_bed_charge") or 0)
		rate = flt(unit_rate) * units
		extra_adult_total = chargeable_adults * extra_adult
		extra_child_total = int(children or 0) * extra_child
		extra_bed_total = int(extra_beds or 0) * extra_bed
	net = flt(rate) + extra_adult_total + extra_child_total + extra_bed_total
	line = {
		"rate_date": str(getdate(date)),
		"room_type": room_type,
		"rate_plan": rate_plan,
		"rate": flt(rate),
		"extra_adult_charge": extra_adult_total,
		"extra_child_charge": extra_child_total,
		"extra_bed_charge": extra_bed_total,
		"discount_amount": 0.0,
		"net_rate": net,
		"is_complimentary": 1 if is_zero_rated else 0,
	}
	rooms = max(int(rooms or 1), 1)
	return {
		"rate_plan": rate_plan,
		"rate_type": plan.get("rate_type"),
		"currency": currency,
		"includes_taxes": bool(plan.get("includes_taxes")),
		"room_type": room_type,
		"nights": 0,
		"rooms": rooms,
		"lines": [line],
		"total_per_room": flt(net, 2),
		"total_amount": flt(net * rooms, 2),
		"average_nightly_rate": flt(net, 2),
		"stay_kind": plan.stay_kind,
		"arrival_time": as_time(start),
		"departure_time": as_time(end),
		"ends_next_day": 1 if end > DAY else 0,
		"blocks": units,
	}
