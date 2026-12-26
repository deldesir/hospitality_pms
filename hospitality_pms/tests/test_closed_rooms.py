"""Rooms closed for some dates, and rooms closed by hand.

What is defended here: a Room Block closes its room on its own days and on no other, wherever a
room is sold, given, listed, moved into or kept for longer; the room shows it on those days of the
hotel's date; a room somebody closed by hand stays closed until somebody opens it; and a room under
repair is sold from the day after the repair should end, and entered only once it is verified.

The hotels are worked out on paper. A block from day 5 to day 7 holds the nights that begin on
days 5, 6 and 7, so a guest may leave on day 5 and another arrive on day 8.
"""

import time
from unittest.mock import patch

import frappe
from frappe.model.document import Document
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, getdate

from hospitality_pms.api import maintenance as maintenance_api
from hospitality_pms.api import rooms as rooms_api
from hospitality_pms.patches.v16_7 import close_rooms_by_the_dates_of_their_blocks as upgrade
from hospitality_pms.services import availability as availability_service
from hospitality_pms.services import front_office as front_office_service
from hospitality_pms.services import maintenance as maintenance_service
from hospitality_pms.services import night_audit as night_audit_service
from hospitality_pms.services import reservations as reservation_service
from hospitality_pms.services import rooms as room_service
from hospitality_pms.services import stays as stay_service
from hospitality_pms.services.availability import get_availability
from hospitality_pms.services.exceptions import AvailabilityError, HospitalityPMSError
from hospitality_pms.tests import test_short_stay
from hospitality_pms.tests.concurrency import Worker, assert_all_ran, run_workers
from hospitality_pms.tests.posting_world import PostingWorld


def _give_worker(barrier, reservation: str, line: str, room: str) -> dict:
	"""A desk gives the room. Its view of the hotel is from before the room was closed."""
	frappe.db.sql("select name from `tabRoom Block` where room = %s", room)
	barrier.signal("desk_has_read")
	barrier.wait("block_is_written")
	try:
		reservation_service.assign_room(reservation, line, room, allow_unready=True)
	except AvailabilityError as error:
		frappe.db.rollback()
		return {"given": False, "why": str(error)}
	frappe.db.commit()
	return {"given": True}


def _close_worker(barrier, property_name: str, room_name: str, day: str) -> dict:
	"""A manager closes the room, and commits once the desk waits for it."""
	barrier.wait("desk_has_read")
	block = close(property_name, room_name, day, day)
	barrier.signal("block_is_written")
	time.sleep(1)
	frappe.db.commit()
	return {"block": block}


def _close_slowly_worker(barrier, property_name: str, room_name: str, day: str) -> dict:
	"""A manager writes the block, and submits it while the desk is giving the room."""
	barrier.wait("desk_has_read")
	block = _written(property_name, room_name, day, day)
	barrier.signal("block_is_written")
	time.sleep(1)
	block.submit()
	frappe.db.commit()
	return {"block": block.name}


def _from_the_desk_worker(barrier, block: str, action: str) -> dict:
	"""A manager submits or cancels a block that is already saved. Its row is locked before anything else is asked."""
	barrier.wait("desk_has_read")
	latest = Document.check_if_latest

	def slowly(doc):
		latest(doc)
		barrier.signal("block_is_written")
		time.sleep(1)

	with patch.object(Document, "check_if_latest", slowly):
		getattr(frappe.get_doc("Room Block", block), action)()
	frappe.db.commit()
	return {"block": block}


def close(property_name, room, first, last, **values):
	block = _written(property_name, room, first, last, **values)
	block.submit()
	return block.name


def _written(property_name, room, first, last, **values):
	return frappe.get_doc(
		{
			"doctype": "Room Block",
			"property": property_name,
			"room": room,
			"block_type": "Maintenance",
			"from_date": first,
			"to_date": last,
			"reason": "Paint",
			**values,
		}
	).insert(ignore_permissions=True)


class TestClosedRooms(IntegrationTestCase):
	reserve = test_short_stay.TestShortStays.reserve
	confirmed = test_short_stay.TestShortStays.confirmed
	line_of = test_short_stay.TestShortStays.line_of
	own_type = test_short_stay.TestShortStays.own_type
	in_house = test_short_stay.TestShortStays.in_house
	listed = test_short_stay.TestShortStays.listed
	turned_down = test_short_stay.TestShortStays.turned_down

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.world = PostingWorld("CLOS", "CR")
		cls.prop = cls.world.property
		cls.today = getdate(frappe.db.get_value("Property", cls.prop, "business_date"))
		frappe.db.commit()

	@classmethod
	def tearDownClass(cls):
		cls.world.teardown()
		frappe.db.commit()
		super().tearDownClass()

	def tearDown(self):
		frappe.db.rollback()
		if getdate(frappe.db.get_value("Property", self.prop, "business_date")) != self.today:
			self.hotel_day(0)

	# -- helpers -------------------------------------------------------------

	def day(self, days):
		return add_days(self.today, days)

	def closed(self, room, first, last, **values):
		name = close(self.prop, room, self.day(first), self.day(last), **values)
		self.world.fixtures.track("Room Block", name)
		frappe.db.commit()
		return name

	def hotel_day(self, days):
		"""Move the hotel's date, by the one function the night audit has for it."""
		night_audit_service._set_business_date(self.prop, self.day(days))
		frappe.db.commit()

	def free(self, room_type, day):
		night = str(self.day(day))
		return get_availability(self.prop, night, self.day(day + 1), room_type)["room_types"][room_type]["by_night"][night]["available"]

	def give(self, reservation, room):
		reservation_service.assign_room(reservation, self.line_of(reservation)["name"], room, allow_unready=True)
		frappe.db.commit()

	def state(self, room):
		return frappe.db.get_value("Hotel Room", room, ["inventory_status", "room_block"])

	def board(self, room):
		"""What the rooms board says of the room: whether it can be given now, and why not."""
		for room_type in rooms_api.get_room_rack(self.prop)["room_types"]:
			for row in room_type["rooms"]:
				if row["name"] == room:
					return row["assignable"], row["blocking_reason"]

	def under_repair(self, room, until):
		"""A ticket that keeps the room out of service until the day `until`."""
		ticket = maintenance_service.create_ticket(self.prop, title="Leak", description="Bathroom", room=room)
		self.world.fixtures.track("Maintenance Ticket", ticket)
		maintenance_service.take_out_of_service(ticket, "Out of Service", "Leak", until_date=self.day(until))
		self.world.fixtures.track("Room Block", frappe.db.get_value("Maintenance Ticket", ticket, "room_block"))
		frappe.db.commit()
		return ticket

	def repaired(self, ticket):
		maintenance_service.start_work(ticket)
		maintenance_service.complete_work(ticket)
		maintenance_service.verify_and_release(ticket, passed=True)
		frappe.db.commit()

	# -- the days of a block -------------------------------------------------

	def test_a_room_is_sold_and_given_on_every_day_but_those_of_its_block(self):
		"""One room, closed from day 5 to day 7."""
		room_type, [room], night, _day = self.own_type("CLSA", 1)
		self.closed(room, 5, 7)
		self.assertEqual([self.free(room_type, day) for day in (0, 4, 5, 6, 7, 8)], [1, 1, 0, 0, 0, 1])
		self.assertEqual(self.state(room), ("Available", None))
		self.assertEqual(self.board(room), (True, None))

		self.in_house(self.confirmed(room_type, night, departure=self.day(1)), room)               # tonight
		for first, last in ((4, 5), (8, 10)):                                                       # up to the block, and after it
			booked = self.confirmed(room_type, night, arrival=self.day(first), departure=self.day(last))
			dates = {"arrival": str(self.day(first)), "departure": str(self.day(last))}
			self.assertEqual(self.listed(room_type, exclude_line=self.line_of(booked)["name"], **dates), {room})
			self.give(booked, room)
		for first, last in ((5, 6), (7, 8)):
			self.turned_down(
				AvailabilityError, "available on", self.confirmed, room_type, night, arrival=self.day(first), departure=self.day(last)
			)

	def test_a_closed_room_is_given_on_none_of_its_days(self):
		"""Two rooms, the first closed on day 5. A stay from day 4 to day 6 has the second only."""
		room_type, rooms, night, _day = self.own_type("CLSB", 2)
		self.closed(rooms[0], 5, 5)
		booked = self.confirmed(room_type, night, arrival=self.day(4), departure=self.day(6))
		line = self.line_of(booked)["name"]
		self.assertEqual(
			self.listed(room_type, exclude_line=line, arrival=str(self.day(4)), departure=str(self.day(6))), {rooms[1]}
		)
		self.turned_down(AvailabilityError, "is closed from", self.give, booked, rooms[0])

		self.give(booked, rooms[1])
		move = reservation_service.change_line_interval                                            # and the first, free on day 6
		move(booked, line, arrival=self.day(6), departure=self.day(8))
		self.give(booked, rooms[0])
		self.turned_down(
			AvailabilityError, "is closed from", move, booked, line, arrival=self.day(5), departure=self.day(7)
		)

	def test_a_guest_does_not_enter_a_room_that_closes_during_the_stay(self):
		"""Two rooms, the first closed tomorrow. Two nights from today are for the second."""
		room_type, rooms, night, _day = self.own_type("CLSC", 2)
		self.closed(rooms[0], 1, 1)
		self.assertEqual(self.board(rooms[0]), (True, None))
		booked = self.confirmed(room_type, night, departure=self.day(2))
		self.turned_down(AvailabilityError, "is closed from", self.in_house, booked, rooms[0])
		self.in_house(booked, rooms[1])

	def test_a_guest_does_not_stay_on_or_move_into_a_closed_day(self):
		"""Three rooms, the first closed on day 1 and the second on day 2. Guests are in the first and the third."""
		room_type, rooms, night, _day = self.own_type("CLSD", 3)
		self.closed(rooms[0], 1, 1)
		self.closed(rooms[1], 2, 2)
		stay = self.in_house(self.confirmed(room_type, night, departure=self.day(1)), rooms[0])
		self.turned_down(AvailabilityError, "closed", stay_service.extend_stay, stay, self.day(2))

		other = self.in_house(self.confirmed(room_type, night, departure=self.day(3)), rooms[2])
		self.assertNotIn(rooms[1], self.listed(room_type, stay=other))
		self.turned_down(AvailabilityError, "is closed from", stay_service.change_room, other, rooms[1], "Noise")
		stay_service.change_room(stay, rooms[1], "Noise")                                          # only until tomorrow
		frappe.db.commit()

	def test_a_block_that_is_over_keeps_nobody_out(self):
		"""Two rooms, the second closed today. Tomorrow the guest who came today moves into it."""
		room_type, rooms, night, _day = self.own_type("CLSE", 2)
		self.closed(rooms[1], 0, 0)
		stay = self.in_house(self.confirmed(room_type, night, departure=self.day(3)), rooms[0])
		self.turned_down(AvailabilityError, "is closed from", stay_service.change_room, stay, rooms[1], "Noise")
		self.hotel_day(1)
		self.assertEqual(self.listed(room_type, stay=stay, arrival=str(self.day(1))), {rooms[1]})
		stay_service.change_room(stay, rooms[1], "Noise")
		frappe.db.commit()

	def test_the_hours_of_the_first_closed_day_are_not_offered(self):
		"""One room, closed on day 5. A stay late on day 4 may not run into it."""
		room_type, [room], _night, day_plan = self.own_type("CLSF", 1)
		self.closed(room, 5, 5)

		def listed(day, start, end):
			on = str(self.day(day))
			return self.listed(room_type, arrival=on, departure=on, arrival_time=start, departure_time=end)

		self.assertEqual(listed(5, "10:00:00", "12:00:00"), set())
		self.assertEqual(listed(4, "22:00:00", "01:00:00"), set())
		self.assertEqual(listed(4, "21:00:00", "23:00:00"), {room})
		evening = self.confirmed(room_type, day_plan, arrival=self.day(4), arrival_time="16:00:00", departure_time="18:00:00")
		self.give(evening, room)

	# -- the board -------------------------------------------------------------

	def test_the_board_follows_the_hotels_date(self):
		"""One room, closed from day 2 to day 3."""
		_type, [room], _night, _day = self.own_type("CLSG", 1)
		block = self.closed(room, 2, 3)
		seen = []
		for day in (1, 2, 3, 4):
			self.hotel_day(day)
			seen.append((self.state(room), self.board(room)[0]))
		opened, shut = ("Available", None), ("Blocked", block)
		self.assertEqual(seen, [(opened, True), (shut, False), (shut, False), (opened, True)])
		self.hotel_day(3)                                                                             # a day opened again
		self.assertEqual(self.state(room), shut)

		reasons = frappe.get_all("Room Status Log", filters={"room": room, "dimension": "Inventory"}, pluck="reason")
		self.assertEqual({reason.split(block)[0] + reason.split(block)[1] for reason in reasons}, {"Closed by room block ", "Room block  is over"})

	def test_one_block_after_another_keeps_the_room_closed(self):
		"""One room, closed on day 0 for paint and on day 1 for the floor."""
		_type, [room], _night, _day = self.own_type("CLSH", 1)
		first, second = self.closed(room, 0, 0), self.closed(room, 1, 1)
		self.assertEqual(self.state(room), ("Blocked", first))
		self.hotel_day(1)
		self.assertEqual(self.state(room), ("Blocked", second))
		frappe.get_doc("Room Block", second).cancel()
		self.assertEqual(self.state(room), ("Available", None))

	def test_the_calendar_and_the_count_agree_on_a_block(self):
		room_type, [room], _night, _day = self.own_type("CLSI", 1)
		self.closed(room, 2, 3)
		bars = front_office_service._block_bars(self.prop, [room], self.today, self.day(9))
		self.assertEqual([(bar["from_date"], bar["to_date"]) for bar in bars], [(str(self.day(2)), str(self.day(3)))])
		self.assertEqual([self.free(room_type, day) for day in range(5)], [1, 1, 0, 0, 1])

	# -- closed and opened by hand ---------------------------------------------

	def test_a_room_closed_by_hand_waits_for_somebody_to_open_it(self):
		"""One room, closed by hand, over a block that begins and ends."""
		room_type, [room], night, _day = self.own_type("CLSJ", 1)
		booked = self.confirmed(room_type, night, arrival=self.day(6), departure=self.day(7))
		rooms_api.set_room_status(room, "Inventory", "Blocked", reason="Owner")
		frappe.db.commit()
		self.closed(room, 1, 2)
		for day in (0, 1, 3):
			self.hotel_day(day)
			self.assertEqual(self.state(room), ("Blocked", None))
			self.assertEqual([self.free(room_type, day) for day in (3, 5, 40)], [0, 0, 0])
		self.turned_down(AvailabilityError, "is not available for sale", self.give, booked, room)

		rooms_api.set_room_status(room, "Inventory", "Available")
		self.assertEqual(self.state(room), ("Available", None))
		self.assertEqual([self.free(room_type, day) for day in (3, 5, 40)], [1, 1, 1])
		self.give(booked, room)

	def test_a_room_closed_by_hand_during_its_block_stays_closed_after_it(self):
		_type, [room], _night, _day = self.own_type("CLSK", 1)
		block = self.closed(room, 0, 0)
		self.assertEqual(self.state(room), ("Blocked", block))
		rooms_api.set_room_status(room, "Inventory", "Blocked", reason="Owner")
		self.hotel_day(1)
		self.assertEqual(self.state(room), ("Blocked", None))
		last = frappe.get_all("Room Status Log", filters={"room": room}, fields=["reason"], order_by="creation desc", limit=1)
		self.assertEqual(last[0].reason, "Owner")

	def test_a_room_opened_by_hand_is_sold_the_same_day(self):
		"""One room, closed until day 3. Somebody opens it today."""
		room_type, [room], night, _day = self.own_type("CLSL", 1)
		block = self.closed(room, 0, 3)
		rooms_api.set_room_status(room, "Inventory", "Available")
		self.assertEqual(frappe.db.get_value("Room Block", block, "status"), "Released")
		self.assertEqual(self.state(room), ("Available", None))
		self.in_house(self.confirmed(room_type, night, departure=self.day(2)), room)

	def test_an_amended_or_copied_block_closes_its_room(self):
		"""One room. A block is cancelled and amended to other days, and one released is copied."""
		room_type, [room], _night, _day = self.own_type("CLSU", 1)
		first = frappe.get_doc("Room Block", self.closed(room, 1, 1))
		first.cancel()
		second = frappe.copy_doc(first)
		second.update({"docstatus": 0, "amended_from": first.name, "status": "Cancelled", "from_date": self.day(2), "to_date": self.day(2)})
		third = frappe.copy_doc(first)
		third.update({"docstatus": 0, "status": "Released", "released_on": self.today, "from_date": self.day(4), "to_date": self.day(4)})
		for block in (second, third):
			block.insert(ignore_permissions=True)
			self.world.fixtures.track("Room Block", block.name)
			block.submit()
		self.assertEqual([self.free(room_type, day) for day in range(6)], [1, 1, 0, 1, 0, 1])
		self.assertIsNone(frappe.db.get_value("Room Block", third.name, "released_on"))
		frappe.db.commit()

	# -- under repair ------------------------------------------------------------

	def test_a_room_with_two_repairs_opens_after_both(self):
		"""One room, out of service for a leak until day 3. Its television is repaired on day 1, and the leak is late."""
		room_type, [room], night, _day = self.own_type("CLSV", 1)
		leak = self.under_repair(room, 3)
		booked = self.confirmed(room_type, night, arrival=self.day(4), departure=self.day(5))
		self.hotel_day(1)
		television = maintenance_service.create_ticket(self.prop, title="Television", description="No picture", room=room)
		self.world.fixtures.track("Maintenance Ticket", television)
		self.repaired(television)
		self.assertEqual(frappe.db.get_value("Hotel Room", room, "maintenance_status"), "Out of Service")
		self.hotel_day(4)
		self.assertEqual(self.free(room_type, 4), 0)
		self.turned_down(AvailabilityError, "Out of Service", self.in_house, booked, room)
		self.repaired(leak)
		self.in_house(booked, room)

	def test_a_room_somebody_works_in_stays_closed_when_another_repair_ends(self):
		"""One room. A leak is being repaired, with no date, and the television is repaired and verified meanwhile."""
		room_type, [room], _night, _day = self.own_type("CLSZ", 1)
		for block in (False, True):
			leak, television = (
				maintenance_service.create_ticket(self.prop, title=title, description="Bathroom", room=room) for title in ("Leak", "Television")
			)
			for ticket in (leak, television):
				self.world.fixtures.track("Maintenance Ticket", ticket)
			if block:                                                                                   # the television has the date
				maintenance_service.take_out_of_service(television, "Out of Order", "Smoke", until_date=self.day(3))
				self.world.fixtures.track("Room Block", frappe.db.get_value("Maintenance Ticket", television, "room_block"))
			maintenance_service.start_work(leak)
			self.repaired(television)
			self.assertEqual(frappe.db.get_value("Hotel Room", room, "maintenance_status"), "Under Maintenance")
			self.assertEqual([self.free(room_type, day) for day in (0, 9)], [0, 0])
			maintenance_service.complete_work(leak)
			maintenance_service.verify_and_release(leak, passed=True)
			frappe.db.commit()
			self.assertEqual(frappe.db.get_value("Hotel Room", room, "maintenance_status"), "Operational")
			self.assertEqual([self.free(room_type, day) for day in (0, 9)], [1, 1])

	def test_the_block_of_a_repair_amended_in_desk_is_still_its_block(self):
		"""Two rooms. The block of a repair is cancelled and amended to day 5, and copied to the other room for day 0."""
		room_type, rooms, _night, _day = self.own_type("CLTA", 2)
		ticket = self.under_repair(rooms[0], 1)
		first = frappe.get_doc("Room Block", frappe.db.get_value("Maintenance Ticket", ticket, "room_block"))
		first.cancel()
		amended, copied = frappe.copy_doc(first), frappe.copy_doc(first)
		amended.update({"docstatus": 0, "amended_from": first.name, "to_date": self.day(5)})
		copied.update({"docstatus": 0, "room": rooms[1], "to_date": self.today})
		for block in (amended, copied):
			block.insert(ignore_permissions=True)
			self.world.fixtures.track("Room Block", block.name)
			block.submit()
		frappe.db.commit()

		self.assertEqual(maintenance_api.get_ticket(ticket)["closed_until"], str(self.day(5)))
		self.assertEqual(maintenance_service.take_out_of_service(ticket, "Out of Service", "Leak")["room_block"], amended.name)
		maintenance_api.move_end(ticket, str(self.day(6)))
		self.assertEqual([self.free(room_type, day) for day in (0, 6, 7)], [0, 1, 2])
		rooms_api.set_room_status(rooms[1], "Inventory", "Available")                                 # no repair of its own
		self.assertEqual(self.free(room_type, 0), 1)
		self.repaired(ticket)
		self.assertEqual(self.state(rooms[0]), ("Available", None))
		self.assertEqual(self.free(room_type, 0), 2)

	def test_an_arrival_waits_for_a_room_under_repair(self):
		"""The room of an arrival is clean, and its repair is late. The boards do not call it ready."""
		room_type, [room], night, _day = self.own_type("CLTB", 1)
		ticket = self.under_repair(room, 0)
		booked = self.confirmed(room_type, night, arrival=self.day(1), departure=self.day(2))
		self.give(booked, room)
		self.hotel_day(1)

		def ready():
			[row] = [row for row in front_office_service.get_arrivals_board(self.prop)["rows"] if row["reservation"] == booked]
			return row["room_ready"]

		self.assertFalse(ready())
		self.repaired(ticket)
		self.assertTrue(ready())

	def test_a_room_is_put_back_in_service_by_its_ticket_only(self):
		_type, [room], _night, _day = self.own_type("CLSW", 1)
		ticket = self.under_repair(room, 3)
		for status in ("Operational", "Required"):
			self.turned_down(HospitalityPMSError, f"Verify maintenance ticket {ticket}", rooms_api.set_room_status, room, "Maintenance", status)
		rooms_api.set_room_status(room, "Maintenance", "Under Maintenance")
		self.repaired(ticket)
		rooms_api.set_room_status(room, "Maintenance", "Required")                                    # no ticket, no question
		rooms_api.set_room_status(room, "Maintenance", "Operational")

	def test_a_room_out_of_service_is_sold_from_the_day_after(self):
		"""One room, out of service until day 3."""
		room_type, [room], night, _day = self.own_type("CLSM", 1)
		ticket = self.under_repair(room, 3)
		self.assertEqual([self.free(room_type, day) for day in (0, 3, 4, 9)], [0, 0, 1, 1])
		self.assertEqual(self.board(room), (False, "Out of Service"))
		booked = self.confirmed(room_type, night, arrival=self.day(4), departure=self.day(6))
		self.give(booked, room)
		self.turned_down(HospitalityPMSError, "Verify maintenance ticket", rooms_api.set_room_status, room, "Inventory", "Available")

		self.hotel_day(4)                                                                             # and the repair is late
		self.assertEqual([self.free(room_type, day) for day in (4, 6)], [0, 1])
		self.turned_down(AvailabilityError, "Out of Service", self.in_house, booked, room)
		self.repaired(ticket)
		self.assertEqual(self.state(room), ("Available", None))
		self.in_house(booked, room)

	def test_a_late_repair_closes_the_room_until_today_and_no_longer(self):
		"""One room that should have been back yesterday."""
		room_type, [room], night, _day = self.own_type("CLSN", 1)
		ticket = self.under_repair(room, 0)
		self.hotel_day(1)
		self.assertEqual([self.free(room_type, day) for day in (1, 2)], [0, 1])
		self.turned_down(AvailabilityError, "available on", self.confirmed, room_type, night, arrival=self.day(1), departure=self.day(2))
		bars = front_office_service._block_bars(self.prop, [room], self.day(1), self.day(9))
		self.assertEqual([bar["to_date"] for bar in bars], [str(self.day(1))])
		with patch.object(availability_service, "latest_day", return_value=getdate(self.day(3))):     # the calendar is ahead
			self.assertEqual([self.free(room_type, day) for day in (1, 2, 3, 4)], [0, 0, 0, 1])
		self.repaired(ticket)
		self.assertEqual(self.free(room_type, 1), 1)

	def test_a_repair_nobody_has_dated_closes_the_room_on_every_date(self):
		room_type, [room], _night, _day = self.own_type("CLSO", 1)
		ticket = maintenance_service.create_ticket(self.prop, title="Leak", description="Bathroom", room=room)
		self.world.fixtures.track("Maintenance Ticket", ticket)
		maintenance_service.start_work(ticket)
		self.assertEqual([self.free(room_type, day) for day in (0, 40)], [0, 0])

	def test_the_last_day_of_a_repair_can_be_moved(self):
		"""One room, out of service until day 3, then until day 6, then until day 1."""
		room_type, [room], night, _day = self.own_type("CLSP", 1)
		ticket = self.under_repair(room, 3)
		self.assertEqual(maintenance_api.get_ticket(ticket)["closed_until"], str(self.day(3)))
		self.assertEqual(maintenance_api.move_end(ticket, str(self.day(6)))["closed_until"], str(self.day(6)))
		self.assertEqual([self.free(room_type, day) for day in (4, 6, 7)], [0, 0, 1])
		maintenance_api.move_end(ticket, str(self.day(1)))
		self.assertEqual([self.free(room_type, day) for day in (1, 2)], [0, 1])
		frappe.db.commit()
		self.turned_down(HospitalityPMSError, "before today", maintenance_api.move_end, ticket, str(self.day(-1)))
		self.closed(room, 4, 5)
		self.turned_down(AvailabilityError, "already has active block", maintenance_api.move_end, ticket, str(self.day(4)))
		self.repaired(ticket)
		self.assertIsNone(maintenance_api.get_ticket(ticket)["closed_until"])
		self.turned_down(HospitalityPMSError, "does not keep a room", maintenance_api.move_end, ticket, str(self.day(9)))
		self.in_house(self.confirmed(room_type, night, departure=self.day(4)), room)

	# -- two people at once --------------------------------------------------------

	def at_once(self, booked, room, closing, given=False, **values):
		results = run_workers(
			[
				Worker(f"{__name__}._give_worker", {"reservation": booked, "line": self.line_of(booked)["name"], "room": room}),
				Worker(f"{__name__}.{closing}", values),
			]
		)
		assert_all_ran(results)
		frappe.db.rollback()
		blocks = frappe.get_all("Room Block", filters={"room": room}, pluck="name")
		for block in blocks:
			self.world.fixtures.track("Room Block", block)
		self.assertEqual(len(blocks), 1)
		self.assertEqual(frappe.db.get_value("Reservation Room", {"parent": booked}, "assigned_room"), room if given else None)

	def test_a_room_closed_while_the_desk_waits_is_not_given(self):
		"""The desk has read the hotel before the room was closed, and waits for the lock of the room."""
		room_type, [room, _other], night, _day = self.own_type("CLSQ", 2)
		booked = self.confirmed(room_type, night, arrival=self.day(5), departure=self.day(6))
		self.at_once(booked, room, "_close_worker", property_name=self.prop, room_name=room, day=str(self.day(5)))

	def test_a_manager_and_a_desk_do_not_stop_each_other(self):
		"""The manager closes the room from today while the desk gives it. Both take the room first, so one
		waits for the other and the database never has to end one of them."""
		room_type, [room, _other], night, _day = self.own_type("CLST", 2)
		booked = self.confirmed(room_type, night, departure=self.day(1))
		self.at_once(booked, room, "_close_slowly_worker", property_name=self.prop, room_name=room, day=str(self.today))

	def test_a_block_saved_before_and_a_desk_do_not_stop_each_other(self):
		"""The manager submits a saved block while the desk gives the room, then cancels it while the desk tries again."""
		room_type, [room, _other], night, _day = self.own_type("CLSX", 2)
		booked = self.confirmed(room_type, night, departure=self.day(1))
		block = _written(self.prop, room, self.today, self.today).name
		frappe.db.commit()
		self.at_once(booked, room, "_from_the_desk_worker", block=block, action="submit")
		self.assertEqual(self.state(room), ("Blocked", block))
		self.at_once(booked, room, "_from_the_desk_worker", given=True, block=block, action="cancel")
		self.assertEqual(self.state(room), ("Available", None))

	# -- hotels from before --------------------------------------------------------

	def test_the_upgrade_tells_the_two_ways_apart(self):
		"""Five rooms marked `Blocked` on every date, as they were before: by a block of days 5 to 7, by one of
		today, by one released since, by hand, and by hand after a block."""
		room_type, rooms, _night, _day = self.own_type("CLSR", 5)
		ahead, now, gone = self.closed(rooms[0], 5, 7), self.closed(rooms[1], 0, 1), self.closed(rooms[2], 0, 1)
		frappe.db.set_value("Room Block", gone, "status", "Released")
		later = self.closed(rooms[4], 5, 7)
		for room, reference in ((rooms[0], ahead), (rooms[1], now), (rooms[2], gone), (rooms[3], None), (rooms[4], later), (rooms[4], None)):
			frappe.db.set_value("Hotel Room", room, {"inventory_status": "Blocked", "room_block": None})
			room_service._log_transition(
				room, "Inventory", "Available", "Blocked", "Before", "Room Block" if reference else None, reference
			)

		for _time in range(2):                                                                        # a second run changes nothing
			upgrade.execute()
			self.assertEqual(
				[self.state(room) for room in rooms],
				[("Available", None), ("Blocked", now), ("Available", None), ("Blocked", None), ("Blocked", None)],
			)
		self.assertEqual([self.free(room_type, day) for day in (0, 3, 6)], [2, 3, 2])

	def test_the_upgrade_keeps_a_late_repair_closed_for_a_week(self):
		"""Three rooms out of service since a date that has passed, `Blocked` on every date as before. The second was
		called operational by hand under its ticket, and the third was opened by hand and is still out of service.
		All stay closed for seven more days, and are out of service."""
		room_type, rooms, _night, _day = self.own_type("CLSY", 3)
		blocks = []
		for room in rooms:
			block = frappe.db.get_value("Maintenance Ticket", self.under_repair(room, 0), "room_block")
			frappe.db.set_value("Room Block", block, {"from_date": self.day(-9), "to_date": self.day(-2)})
			frappe.db.set_value("Hotel Room", room, {"inventory_status": "Blocked", "room_block": None})
			blocks.append(block)
		frappe.db.set_value("Hotel Room", rooms[1], "maintenance_status", "Operational")
		frappe.db.set_value("Hotel Room", rooms[2], "inventory_status", "Available")
		with patch.object(upgrade, "latest_day", return_value=getdate(self.today)):
			for _time in range(2):
				upgrade.execute()
				self.assertEqual([self.free(room_type, day) for day in (0, 7, 8)], [0, 0, 3])
				self.assertEqual([self.state(room) for room in rooms], [("Blocked", block) for block in blocks])
				self.assertEqual(
					{frappe.db.get_value("Hotel Room", room, "maintenance_status") for room in rooms}, {"Out of Service"}
				)
		frappe.db.commit()

	def test_the_schedule_corrects_a_board_left_behind(self):
		"""The hotel's date moved without the night audit, as in a restored copy."""
		_type, [room], _night, _day = self.own_type("CLSS", 1)
		block = self.closed(room, 2, 2)
		frappe.db.set_value("Property", self.prop, "business_date", self.day(2))
		self.assertEqual(self.state(room), ("Available", None))
		self.assertIn("hospitality_pms.tasks.follow_room_blocks", frappe.get_hooks("scheduler_events")["cron"]["*/15 * * * *"])
		self.assertIn(room, room_service.follow_blocks(self.prop))
		self.assertEqual(self.state(room), ("Blocked", block))
		self.assertEqual(room_service.follow_blocks(self.prop), [])
