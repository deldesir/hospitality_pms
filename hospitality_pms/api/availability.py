"""Availability endpoints.

Read-only. Nothing here holds inventory - a hold is created by confirming a
reservation, which re-checks availability under a lock (HPMS-0.9.0).
"""

import frappe
from frappe.utils import getdate

from hospitality_pms.services import room_plan
from hospitality_pms.services.availability import (
	check_stay,
	decide,
	get_assignable_rooms,
	get_availability,
)
from hospitality_pms.services.base import require_permission
from hospitality_pms.services.exceptions import AvailabilityError
from hospitality_pms.services.property import get_business_date, get_local_now, resolve_property
from hospitality_pms.services.short_stay import (
	as_time,
	check_early_arrival,
	hours_before_check_in,
	hours_before_the_night,
	house_hours,
)

ROOM_DOCTYPE = "Hotel Room"


@frappe.whitelist(methods=["GET"])
def search(
	arrival: str,
	departure: str,
	property: str | None = None,
	room_type: str | None = None,
	rooms: int = 1,
	adults: int = 2,
	children: int = 0,
) -> dict:
	"""Availability search for the reservation and front desk screens.

	Returns every room type with its per-night figures, plus a `bookable` flag
	per type so the screen does not have to re-derive the rule that a stay
	needs one room for every night.

	`min_available` is how many such rooms there are at least. `no_single_room` says that each
	night has a free room and no room has them all. `room_changes` are the rooms given ahead that
	have to change before one is free for the whole stay, as `room_changes` returns them.
	"""
	require_permission(ROOM_DOCTYPE, "read")
	property_name = resolve_property(property)

	rooms = max(int(rooms or 1), 1)
	adults = max(int(adults or 1), 1)
	children = max(int(children or 0), 0)

	availability = get_availability(property_name, arrival, departure, room_type)

	occupancy = _room_type_occupancy(property_name)

	for type_name, bucket in availability["room_types"].items():
		limits = occupancy.get(type_name, {})
		fits = _fits_occupancy(limits, adults, children)

		bucket.update(limits)
		bucket["requested_rooms"] = rooms
		bucket["fits_occupancy"] = fits
		bucket["no_single_room"] = False
		bucket["room_changes"] = []

		stay = frappe._dict(rooms=rooms, arrival_date=getdate(arrival), departure_date=getdate(departure))
		plan = room_plan.find_rooms(property_name, type_name, [stay])
		if plan.fits:
			bucket["min_available"] = max(bucket["min_available"], rooms)
			bucket["room_changes"] = _told(plan.changes)
		elif plan.fits is False and bucket["min_available"] >= rooms:
			bucket["min_available"] = rooms - 1
			bucket["no_single_room"] = True
		bucket["bookable"] = bool(fits and bucket["min_available"] >= rooms)

	return availability


def _told(changes: list[dict]) -> list[dict]:
	"""The changes as a desk reads them. The guest is named to those who may read reservations."""
	told = room_plan.describe(changes)
	if not frappe.has_permission("Reservation", "read"):
		for change in told:
			change["guest_name"] = None
	return told


def _room_type_occupancy(property_name: str) -> dict[str, dict]:
	rows = frappe.get_all(
		"Room Type",
		filters={"property": property_name, "is_active": 1},
		fields=[
			"name",
			"room_type_name",
			"base_occupancy",
			"max_occupancy",
			"max_adults",
			"max_children",
			"max_extra_beds",
			"base_rate",
			"currency",
			"display_order",
		],
		limit_page_length=0,
	)

	return {row["name"]: row for row in rows}


def _fits_occupancy(limits: dict, adults: int, children: int) -> bool:
	"""Whether the party fits this room type.

	Extra beds are counted as capacity, since that is what they are for.
	"""
	if not limits:
		return False

	max_occupancy = int(limits.get("max_occupancy") or 0) + int(limits.get("max_extra_beds") or 0)

	if adults > int(limits.get("max_adults") or 0):
		return False

	if children > int(limits.get("max_children") or 0) + int(limits.get("max_extra_beds") or 0):
		return False

	return (adults + children) <= max_occupancy


@frappe.whitelist(methods=["GET"])
def check(
	room_type: str,
	arrival: str,
	departure: str,
	property: str | None = None,
	rooms: int = 1,
	allow_overbooking: int = 0,
) -> dict:
	"""Answer whether a specific request can be sold, with the reason if not."""
	require_permission(ROOM_DOCTYPE, "read")
	property_name = resolve_property(property)

	try:
		[result] = check_stay(
			property_name,
			room_type,
			arrival,
			departure,
			rooms,
			allow_overbooking=bool(int(allow_overbooking or 0)),
		)
	except AvailabilityError as exc:
		return {"available": False, "reason": frappe.utils.strip_html(str(exc))}

	return {"available": True, **result}


@frappe.whitelist(methods=["GET"])
def room_changes(
	room_type: str,
	arrival: str,
	departure: str,
	property: str | None = None,
	exclude_line: str | None = None,
	arrival_time: str | None = None,
	departure_time: str | None = None,
	at_the_desk: int = 0,
) -> dict:
	"""The rooms given ahead that have to change before this stay has one room for all its length.

	For a list of rooms that came back empty. `exclude_line` is the reservation line asked about,
	and `at_the_desk` says the guest takes the room now. Returns `fits`, false when no change of
	rooms helps and null when nothing can be said, and `changes` in the order to make them.
	`free_from` is check-in time when a guest who came early has a room by then, and none yet.
	"""
	require_permission(ROOM_DOCTYPE, "read")
	require_permission("Reservation", "read")
	property_name = resolve_property(property)

	line = frappe._dict(arrival_date=getdate(arrival), departure_date=getdate(departure))
	line.update(arrival_time=arrival_time, departure_time=departure_time)
	if exclude_line and not arrival_time and line.arrival_date == line.departure_date:
		line.update(
			frappe.db.get_value(
				"Reservation Room", {"name": exclude_line, "property": property_name}, ["arrival_time", "departure_time"], as_dict=True
			)
			or {}
		)
	since = None
	if int(at_the_desk or 0) and line.arrival_date < line.departure_date:
		hours = hours_before_check_in(
			property_name, arrival, departure, get_local_now(property_name), get_business_date(property_name)
		)
		since = hours.start if hours else None
	plan = room_plan.find_rooms(property_name, room_type, [line], exclude_line=exclude_line or None, since=since)
	free_from = None
	if since is not None and not plan.fits:
		later = room_plan.find_rooms(property_name, room_type, [line], exclude_line=exclude_line or None)
		if later.fits:
			plan, free_from = later, as_time(house_hours(property_name)[0])[:5]
	return {"fits": plan.fits, "changes": _told(plan.changes), "free_from": free_from}


@frappe.whitelist(methods=["GET"])
def assignable_rooms(
	arrival: str,
	departure: str,
	room_type: str | None = None,
	property: str | None = None,
	include_unready: int = 0,
	exclude_line: str | None = None,
	arrival_time: str | None = None,
	departure_time: str | None = None,
	stay: str | None = None,
	check_in: int = 0,
	walk_in: int = 0,
) -> list[dict]:
	"""Specific rooms that can be assigned for the whole stay.

	`exclude_line` is the reservation room line being assigned, so a line
	re-picking a room is not shown a list that omits the room it already has.
	`stay` is the guest changing room. A stay for part of a day is asked about
	with its hours: the times given here, or those of the line or the stay.

	`check_in`, `walk_in` and `stay` are for a guest at the desk, who needs an
	empty room. A walk-in holds nothing yet, so its hours are counted first: a
	booking that has no room yet still needs one of these. For nights these are
	the hours from now to check-in time.
	"""
	require_permission(ROOM_DOCTYPE, "read")
	property_name = resolve_property(property)

	if stay:
		moving = frappe.db.get_value(
			"Stay",
			{"name": stay, "property": property_name},
			["arrival_date", "departure_date", "arrival_time", "departure_time", "reservation_room_line"],
			as_dict=True,
		)
		if moving:
			exclude_line = moving.reservation_room_line
			if moving.arrival_date == moving.departure_date:
				# Its hours are on the calendar's day, which is not the business date after midnight.
				arrival = departure = moving.arrival_date
				arrival_time, departure_time = moving.arrival_time, moving.departure_time
			elif getdate(arrival) == getdate(departure):
				# The last morning of a guest with nights, who needs the room until check-out time.
				now, business_date = get_local_now(property_name), get_business_date(property_name)
				hours = hours_before_the_night(property_name, moving.arrival_date, moving.departure_date, now, business_date)
				if hours:
					arrival_time, departure_time = as_time(hours.start), as_time(hours.end)

	walk_in = bool(int(walk_in or 0))
	if walk_in and room_type:
		if getdate(arrival) == getdate(departure):
			check_stay(property_name, room_type, arrival, departure, arrival_time=arrival_time, departure_time=departure_time)
		else:
			now, business_date = get_local_now(property_name), get_business_date(property_name)
			hours = hours_before_check_in(property_name, arrival, departure, now, business_date)
			if hours:
				early = frappe._dict(arrival_date=getdate(arrival), departure_date=getdate(departure))
				decide(
					property_name,
					room_type,
					[early],
					lambda: [check for check in [check_early_arrival(property_name, room_type, hours)] if check],
					since=hours.start,
					may_refuse=False,
				)

	return get_assignable_rooms(
		property_name,
		room_type,
		arrival,
		departure,
		allow_unready_housekeeping=bool(int(include_unready or 0)),
		exclude_line=exclude_line,
		exclude_stay=stay or None,
		arrival_time=arrival_time or None,
		departure_time=departure_time or None,
		taken_now=bool(stay or walk_in or int(check_in or 0)),
	)
