"""One room for the whole of a stay.

What is defended here: a stay of several nights is sold only when one room can take it for all of
them; when a room given ahead to another stay has to change first, the sale goes through and the
desk is told which one; a short stay may follow a guest who leaves at noon, also in the count for
the nights around it; a room is given only where every stay already sold keeps one, unless no
other room would do; and the search agrees with a plain trial of every way to place the stays.

The hotels are worked out on paper. Check-in is at 14:00 and check-out at 12:00.
"""

import itertools
import random
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase, UnitTestCase
from frappe.utils import add_days, getdate

from hospitality_pms.api import availability as availability_api
from hospitality_pms.services import booking_offer, room_plan, short_stay
from hospitality_pms.services import maintenance as maintenance_service
from hospitality_pms.services import reservations as reservation_service
from hospitality_pms.services import stays as stay_service
from hospitality_pms.services.exceptions import AvailabilityError
from hospitality_pms.tests import test_short_stay
from hospitality_pms.tests.posting_world import PostingWorld


class TestRoomPlan(IntegrationTestCase):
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
		cls.world = PostingWorld("PLAN", "RP")
		cls.prop = cls.world.property
		cls.today = getdate(frappe.db.get_value("Property", cls.prop, "business_date"))
		frappe.db.commit()

	@classmethod
	def tearDownClass(cls):
		cls.world.teardown()
		frappe.db.commit()
		super().tearDownClass()

	# -- helpers -------------------------------------------------------------

	def day(self, days):
		return add_days(self.today, days)

	def given(self, reservation, room):
		reservation_service.assign_room(reservation, self.line_of(reservation)["name"], room, allow_unready=True)
		frappe.db.commit()

	def closed(self, room, day):
		block = frappe.get_doc(
			{
				"doctype": "Room Block",
				"property": self.prop,
				"room": room,
				"block_type": "Maintenance",
				"from_date": day,
				"to_date": day,
				"reason": "Paint",
			}
		).insert(ignore_permissions=True)
		block.submit()
		self.world.fixtures.track("Room Block", block.name)
		frappe.db.commit()

	def found(self, room_type, arrival, departure, rooms=1):
		"""What the availability screen gets for this type."""
		return availability_api.search(str(arrival), str(departure), self.prop, room_type, rooms=rooms, adults=1)["room_types"][room_type]

	# -- a short stay behind a guest who leaves --------------------------------

	def test_a_short_stay_follows_the_guest_who_leaves_at_noon(self):
		"""Two rooms. A guest has the first until noon tomorrow, and a short stay from 12:30 can follow there."""
		room_type, rooms, night, day = self.own_type("PLNA", 2)
		self.in_house(self.confirmed(room_type, night, departure=self.day(1)), rooms[0])
		self.confirmed(room_type, day, arrival=self.day(1), arrival_time="12:30:00", departure_time="14:00:00")

		self.assertTrue(self.found(room_type, self.today, self.day(2))["bookable"])
		self.confirmed(room_type, night, departure=self.day(2))                                  # the second room
		with self.assertRaises(AvailabilityError):
			self.confirmed(room_type, night, departure=self.day(1))                                 # and none for a third guest
		frappe.db.rollback()

	def test_a_short_stay_before_noon_needs_a_room_of_its_own(self):
		"""The same two rooms, and a short stay from 11:00, when the first guest is still in."""
		room_type, rooms, night, day = self.own_type("PLNB", 2)
		self.in_house(self.confirmed(room_type, night, departure=self.day(1)), rooms[0])
		self.confirmed(room_type, day, arrival=self.day(1), arrival_time="11:00:00", departure_time="13:00:00")

		self.assertFalse(self.found(room_type, self.today, self.day(2))["bookable"])
		with self.assertRaises(AvailabilityError):
			self.confirmed(room_type, night, departure=self.day(2))
		frappe.db.rollback()

	# -- several nights --------------------------------------------------------

	def test_two_nights_in_two_rooms_are_not_one_stay(self):
		"""Two rooms. The first has a guest tonight, and the second is closed tomorrow."""
		room_type, rooms, night, _day = self.own_type("PLNC", 2)
		self.in_house(self.confirmed(room_type, night, departure=self.day(1)), rooms[0])
		self.closed(rooms[1], self.day(1))

		both = self.found(room_type, self.today, self.day(2))
		self.assertEqual((both["bookable"], both["no_single_room"], both["min_available"]), (False, True, 0))
		asked = {"room_type": room_type, "arrival": str(self.today), "departure": str(self.day(2)), "property": self.prop}
		self.assertIn("change rooms", availability_api.check(**asked)["reason"])
		self.assertEqual(availability_api.room_changes(**asked), {"fits": False, "changes": [], "free_from": None})
		self.assertFalse(booking_offer.is_free(self.prop, room_type, short_stay.NIGHT, self.today, None, None, 2))
		with self.assertRaisesRegex(AvailabilityError, "change rooms"):
			self.confirmed(room_type, night, departure=self.day(2))
		frappe.db.rollback()

		for first in (0, 1):                                                                        # each night by itself
			one = self.found(room_type, self.day(first), self.day(first + 1))
			self.assertEqual((one["bookable"], one["no_single_room"]), (True, False))
			self.confirmed(room_type, night, arrival=self.day(first), departure=self.day(first + 1))

	def test_the_desk_is_told_which_room_given_ahead_has_to_change(self):
		"""Two rooms. One is given for the first night and the other for the second, to two guests to come."""
		room_type, rooms, night, _day = self.own_type("PLND", 2)
		first = self.confirmed(room_type, night, arrival=self.day(10), departure=self.day(11))
		second = self.confirmed(room_type, night, arrival=self.day(11), departure=self.day(12))
		self.given(first, rooms[0])
		self.given(second, rooms[1])

		both = self.found(room_type, self.day(10), self.day(12))
		self.assertEqual((both["bookable"], both["no_single_room"], len(both["room_changes"])), (True, False, 1))

		booked = self.confirmed(room_type, night, arrival=self.day(10), departure=self.day(12))
		logged = [
			frappe.parse_json(row).get("room_changes")
			for row in frappe.get_all("Reservation Log", filters={"reservation": booked}, pluck="details")
			if row
		]
		self.assertEqual([len(changes) for changes in logged if changes], [1])

		line = self.line_of(booked)["name"]
		dates = {"arrival": str(self.day(10)), "departure": str(self.day(12))}
		self.assertEqual(self.listed(room_type, exclude_line=line, **dates), set())
		told = availability_api.room_changes(room_type, property=self.prop, exclude_line=line, **dates)
		self.assertTrue(told["fits"])
		[change] = told["changes"]
		# either guest may take the other's room
		self.assertIn((change["reservation"], change["from_room"], change["to_room"]), [(first, *rooms), (second, *reversed(rooms))])
		self.assertEqual(change["guest_name"], frappe.db.get_value("Reservation", change["reservation"], "guest_name"))
		self.assertEqual(change["from_number"], frappe.db.get_value("Hotel Room", change["from_room"], "room_number"))

		self.given(change["reservation"], change["to_room"])
		self.assertEqual(self.listed(room_type, exclude_line=line, **dates), {change["from_room"]})
		self.given(booked, change["from_room"])

	def test_a_guest_in_the_house_keeps_the_room(self):
		"""Two rooms. The guest of the first stays until the third day, and the second is given for tomorrow.
		Nobody can leave, so two nights from today have no room."""
		room_type, rooms, night, _day = self.own_type("PLNE", 2)
		self.in_house(self.confirmed(room_type, night, departure=self.day(3)), rooms[0])
		self.given(self.confirmed(room_type, night, arrival=self.day(1), departure=self.day(2)), rooms[1])

		both = self.found(room_type, self.today, self.day(2))
		self.assertEqual((both["bookable"], both["room_changes"]), (False, []))
		self.assertTrue(self.found(room_type, self.today, self.day(1))["bookable"])

	def test_a_longer_stay_leaves_a_room_to_those_already_sold(self):
		"""Two rooms, the second closed on the third day. A stay without a room is sold for the second and
		the third day, so only the first can take it, and the guest there cannot stay on in it."""
		room_type, rooms, night, _day = self.own_type("PLNF", 2)
		stay = self.in_house(self.confirmed(room_type, night, departure=self.day(1)), rooms[0])
		self.closed(rooms[1], self.day(2))
		self.confirmed(room_type, night, arrival=self.day(1), departure=self.day(3))

		self.assertEqual(self.found(room_type, self.day(1), self.day(2))["min_available"], 1)           # one free room that night
		self.turned_down(AvailabilityError, "cannot be kept", stay_service.extend_stay, stay, self.day(2))

	def test_a_booking_moved_to_other_dates_needs_one_room_there(self):
		"""Two rooms. The first is closed on the eleventh day, and the second on the twelfth."""
		room_type, rooms, night, _day = self.own_type("PLNG", 2)
		self.closed(rooms[0], self.day(11))
		self.closed(rooms[1], self.day(12))
		booked = self.confirmed(room_type, night, arrival=self.day(20), departure=self.day(22))
		line = self.line_of(booked)["name"]

		move = reservation_service.change_line_interval
		self.turned_down(AvailabilityError, "change rooms", move, booked, line, arrival=self.day(11), departure=self.day(13))
		move(booked, line, arrival=self.day(12), departure=self.day(14))                            # the first room
		frappe.db.commit()

	# -- a stay asked about with its room --------------------------------------

	def test_a_guest_stays_on_while_another_room_is_free_for_the_next(self):
		"""Three rooms, a guest in the first, and a stay without a room sold from today."""
		room_type, rooms, night, _day = self.own_type("PLNH", 3)
		stay = self.in_house(self.confirmed(room_type, night, departure=self.day(1)), rooms[0])
		self.confirmed(room_type, night, departure=self.day(2))
		stay_service.extend_stay(stay, self.day(2))
		frappe.db.commit()

	def test_a_booking_keeps_the_room_it_names_while_another_is_free(self):
		"""Three rooms. A stay without a room is sold, and the next booking names the first room."""
		room_type, rooms, night, _day = self.own_type("PLNI", 3)
		self.confirmed(room_type, night, arrival=self.day(5), departure=self.day(7))
		draft = self.reserve(room_type, night, arrival=self.day(5), departure=self.day(6))
		self.named(draft, rooms[0])
		reservation_service.confirm(draft)
		frappe.db.commit()
		self.assertEqual(frappe.db.get_value("Reservation Room", {"parent": draft}, "assigned_room"), rooms[0])

	def test_a_booking_that_names_a_taken_room_is_told_so(self):
		"""Two rooms, a guest in the first. The booking names it, and the second is free."""
		room_type, rooms, night, _day = self.own_type("PLNJ", 2)
		self.in_house(self.confirmed(room_type, night, departure=self.day(2)), rooms[0])
		draft = self.reserve(room_type, night, departure=self.day(1))
		self.named(draft, rooms[0])
		self.turned_down(AvailabilityError, "Choose another room", reservation_service.confirm, draft)

	def named(self, draft, room):
		frappe.db.set_value("Reservation Room", self.line_of(draft)["name"], "assigned_room", room)
		frappe.db.commit()

	# -- changes a desk can make -----------------------------------------------

	def test_two_bookings_that_would_have_to_swap_rooms_are_no_plan(self):
		"""Two rooms. A guest has the second until day 11, then G1 the first from 11 to 14 and G2 the second
		from 13 to 16. From 10 to 12 only a swap of G1 and G2 would make room."""
		room_type, rooms, night, _day = self.own_type("PLNK", 2)
		self.given(self.confirmed(room_type, night, arrival=self.day(9), departure=self.day(11)), rooms[1])
		self.closed(rooms[0], self.day(9))                                                             # so the first guest stays there
		self.given(self.confirmed(room_type, night, arrival=self.day(11), departure=self.day(14)), rooms[0])
		self.given(self.confirmed(room_type, night, arrival=self.day(13), departure=self.day(16)), rooms[1])
		self.assertFalse(self.found(room_type, self.day(10), self.day(12))["bookable"])

	def test_a_chain_of_changes_is_followed_to_its_end(self):
		"""The same house, where a third booking has the first room from 15 to 18 and a third room is
		free from 13. Every change in the plan finds its next room free."""
		room_type, rooms, night, _day = self.own_type("PLNL", 3)
		self.closed(rooms[0], self.day(9))
		self.given(self.confirmed(room_type, night, arrival=self.day(9), departure=self.day(11)), rooms[1])
		self.given(self.confirmed(room_type, night, arrival=self.day(8), departure=self.day(13)), rooms[2])
		self.given(self.confirmed(room_type, night, arrival=self.day(11), departure=self.day(14)), rooms[0])
		self.given(self.confirmed(room_type, night, arrival=self.day(13), departure=self.day(16)), rooms[1])
		self.given(self.confirmed(room_type, night, arrival=self.day(15), departure=self.day(18)), rooms[2])
		booked = self.confirmed(room_type, night, arrival=self.day(10), departure=self.day(12))
		told = availability_api.room_changes(
			room_type, str(self.day(10)), str(self.day(12)), property=self.prop, exclude_line=self.line_of(booked)["name"]
		)
		self.assertTrue(told["fits"])
		self.assertEqual(len(told["changes"]), 3)
		for change in told["changes"]:
			self.given(change["reservation"], change["to_room"])
		self.given(booked, rooms[0])

	def test_a_guest_who_came_early_is_told_when_a_room_comes_free(self):
		"""Two rooms, both with guests who leave today, asked about at the desk before check-out time."""
		room_type, rooms, night, _day = self.own_type("PLNM", 2)
		for room in rooms:
			self.in_house(self.confirmed(room_type, night, departure=self.day(1)), room)
		asked = {"room_type": room_type, "arrival": str(self.day(1)), "departure": str(self.day(2)), "property": self.prop}
		with patch.object(availability_api, "hours_before_check_in", return_value=frappe._dict(start=10 * 60)):
			told = availability_api.room_changes(**asked, at_the_desk=1)
		self.assertEqual(told, {"fits": True, "changes": [], "free_from": "14:00"})

	# -- a room given leaves one for every stay already sold ---------------------

	def told(self, room, words="Give room"):
		return f"{words} {frappe.db.get_value('Hotel Room', room, 'room_number')} instead"

	def test_a_room_given_leaves_the_one_a_longer_stay_needs(self):
		"""Two rooms, the second closed tomorrow. Two nights are sold without a room, and only the first can
		take them. A guest of one night is given the second."""
		room_type, rooms, night, _day = self.own_type("PLNQ", 2)
		self.closed(rooms[1], self.day(1))
		both = self.confirmed(room_type, night, departure=self.day(2))
		one = self.confirmed(room_type, night, departure=self.day(1))

		self.turned_down(AvailabilityError, self.told(rooms[1]), self.given, one, rooms[0])
		self.turned_down(AvailabilityError, self.told(rooms[1]), self.in_house, one, rooms[0])
		for asked in ({}, {"check_in": 1}):
			self.assertEqual(self.listed(room_type, exclude_line=self.line_of(one)["name"], **asked), {rooms[1]})
		self.in_house(one, rooms[1])
		self.assertEqual(self.listed(room_type, exclude_line=self.line_of(both)["name"], departure=str(self.day(2))), {rooms[0]})
		self.in_house(both, rooms[0])

	def test_the_desk_goes_on_when_no_other_room_would_do(self):
		"""The same house, where the second room is closed today too after both were sold. Whoever comes first has the first."""
		room_type, rooms, night, _day = self.own_type("PLNR", 2)
		self.confirmed(room_type, night, departure=self.day(2))
		one = self.confirmed(room_type, night, departure=self.day(1))
		self.closed(rooms[1], self.today)
		self.assertEqual(self.listed(room_type, exclude_line=self.line_of(one)["name"], check_in=1), {rooms[0]})
		self.in_house(one, rooms[0])

	def test_a_room_that_is_not_ready_is_named_as_such(self):
		"""The first house again, and the second room has to be cleaned."""
		room_type, rooms, night, _day = self.own_type("PLNS", 2)
		self.closed(rooms[1], self.day(1))
		self.confirmed(room_type, night, departure=self.day(2))
		one = self.confirmed(room_type, night, departure=self.day(1))
		frappe.db.set_value("Hotel Room", rooms[1], "housekeeping_status", "Dirty")
		frappe.db.commit()
		self.turned_down(AvailabilityError, self.told(rooms[1]) + ", once it is ready", self.in_house, one, rooms[0])
		line = self.line_of(one)["name"]
		self.assertEqual(self.listed(room_type, exclude_line=line, check_in=1), {rooms[1]})
		# A list of ready rooms has it as well, or the desk would read that no room is free.
		[row] = availability_api.assignable_rooms(
			str(self.today), str(self.day(1)), room_type, self.prop, include_unready=0, exclude_line=line, check_in=1
		)
		self.assertEqual((row["name"], row["ready"]), (rooms[1], False))

	def test_a_healthy_room_is_named_before_one_under_repair(self):
		"""Three rooms, the second and the third closed on day 2, and the second under repair until today. Days 1
		and 2 are sold without a room, so only the first can take them. A guest of day 1 is given the first, and
		the third is named: nobody knows yet that the second will be repaired."""
		room_type, rooms, night, _day = self.own_type("PLNW", 3)
		self.closed(rooms[1], self.day(2))
		self.closed(rooms[2], self.day(2))
		ticket = maintenance_service.create_ticket(self.prop, title="Leak", description="Bathroom", room=rooms[1])
		self.world.fixtures.track("Maintenance Ticket", ticket)
		maintenance_service.take_out_of_service(ticket, "Out of Order", "Leak", until_date=self.today)
		self.world.fixtures.track("Room Block", frappe.db.get_value("Maintenance Ticket", ticket, "room_block"))
		self.confirmed(room_type, night, arrival=self.day(1), departure=self.day(3))
		one = self.confirmed(room_type, night, arrival=self.day(1), departure=self.day(2))

		self.turned_down(AvailabilityError, self.told(rooms[2]) + "[.]", self.given, one, rooms[0])
		rows = availability_api.assignable_rooms(
			str(self.day(1)), str(self.day(2)), room_type, self.prop, include_unready=1, exclude_line=self.line_of(one)["name"]
		)
		self.assertEqual({row["name"]: (row["ready"], row["under_repair"]) for row in rows}, {rooms[1]: (False, True), rooms[2]: (True, False)})
		self.closed(rooms[2], self.day(1))
		self.turned_down(AvailabilityError, self.told(rooms[1]) + "[.] Its repair should end", self.given, one, rooms[0])

	def test_a_smoking_room_or_one_without_access_is_no_other_room(self):
		"""The first house again. The second room is a smoking room, then the first is the one with access."""
		room_type, rooms, night, _day = self.own_type("PLNT", 2)
		self.closed(rooms[1], self.day(1))
		self.confirmed(room_type, night, departure=self.day(2))
		one = self.confirmed(room_type, night, departure=self.day(1))
		for room, flag in ((rooms[1], "is_smoking"), (rooms[0], "is_accessible")):
			frappe.db.set_value("Hotel Room", room, flag, 1)
			self.assertEqual(self.listed(room_type, exclude_line=self.line_of(one)["name"]), set(rooms))
			reservation_service.assign_room(one, self.line_of(one)["name"], rooms[0], allow_unready=True)
			frappe.db.rollback()

	def test_a_guest_who_moves_leaves_the_room_a_longer_stay_needs(self):
		"""Three rooms, the first and the third closed tomorrow. The guest of the first leaves tomorrow, and two
		nights are sold without a room: they need the second, so the guest who wants to move has the third."""
		room_type, rooms, night, _day = self.own_type("PLNU", 3)
		stay = self.in_house(self.confirmed(room_type, night, departure=self.day(1)), rooms[0])
		self.closed(rooms[0], self.day(1))
		self.closed(rooms[2], self.day(1))
		both = self.confirmed(room_type, night, departure=self.day(2))

		self.assertEqual(self.listed(room_type, stay=stay), {rooms[2]})
		self.turned_down(AvailabilityError, self.told(rooms[2]), stay_service.change_room, stay, rooms[1], "Noise")
		stay_service.change_room(stay, rooms[2], "Noise")
		frappe.db.commit()
		self.in_house(both, rooms[1])

	# -- the edges -------------------------------------------------------------

	def test_nights_follow_each_other_where_check_in_comes_before_check_out(self):
		"""Check-in at 10:00 and check-out at 12:00, in a house of one room."""
		room_type, _rooms, night, _day = self.own_type("PLNN", 1)
		self.confirmed(room_type, night, arrival=self.day(2), departure=self.day(3))
		with patch.object(room_plan, "house_hours", return_value=(600, 720)):
			self.confirmed(room_type, night, arrival=self.day(3), departure=self.day(4))
			with self.assertRaises(AvailabilityError):
				self.confirmed(room_type, night, arrival=self.day(3), departure=self.day(4))
		frappe.db.rollback()

	def test_a_departure_before_the_arrival_is_refused_as_such(self):
		room_type, _rooms, _night, _day = self.own_type("PLNO", 1)
		answer = availability_api.check(room_type, str(self.day(5)), str(self.day(3)), self.prop)
		self.assertFalse(answer["available"])
		self.assertIn("must be after arrival", answer["reason"])

	def test_a_line_moved_away_while_the_sale_waited_is_not_counted(self):
		"""One room. The locking read finds it free, and a plain read still shows a stay there."""
		room_type, _rooms, night, _day = self.own_type("PLNP", 1)
		self.confirmed(room_type, night, arrival=self.day(10), departure=self.day(12))
		wanted = [frappe._dict(arrival_date=self.day(10), departure_date=self.day(12), rooms=1)]
		read = room_plan._lines

		def moved_since(*args):
			return [] if args[-1] else read(*args)

		self.assertFalse(room_plan.find_rooms(self.prop, room_type, wanted, current=True).fits)
		with patch.object(room_plan, "_lines", moved_since):
			self.assertTrue(room_plan.find_rooms(self.prop, room_type, wanted, current=True).fits)


class TestRoomSearch(UnitTestCase):
	"""The search against a plain trial of every room for every stay, on small hotels made at random."""

	CLEANING = 30

	def test_the_search_agrees_with_every_way_to_place_the_stays(self):
		dice = random.Random(2027)
		answers = {True: 0, False: 0}
		moved = 0
		for _hotel in range(3000):
			rooms, pieces = self.hotel(dice)
			fewest = self.fewest_moves(rooms, pieces)
			changes = room_plan._Search(rooms, self.CLEANING, pieces).run()
			self.assertEqual(changes is None, fewest is None, self.told(pieces))
			answers[changes is not None] += 1
			if changes is not None:
				self.assertEqual(len(changes), fewest, self.told(pieces))
				moved += bool(changes)
		self.assertGreater(min(answers.values()), 50)                                              # both answers were met
		self.assertGreater(moved, 10)

	def test_the_quick_plan_of_a_large_house_is_one_a_desk_can_carry_out(self):
		dice = random.Random(2028)
		found = missed = 0
		for _hotel in range(3000):
			rooms, pieces = self.hotel(dice)
			given = {piece.line.name: piece.room for piece in pieces if piece.room}
			search = room_plan._Search(rooms, self.CLEANING, pieces)
			changes = search.one_pass(dict(search.taken))
			fewest = self.fewest_moves(rooms, pieces)
			if changes is None:
				missed += fewest is not None
				continue
			found += 1
			self.assertIsNotNone(fewest, self.told(pieces))
			self.assertGreaterEqual(len(changes), fewest)
			by_name = {piece.line.name: piece for piece in pieces}
			for change in changes:
				piece = by_name[change["room_line"]]
				self.assertTrue(piece.movable)
				self.assertFalse(
					[
						other
						for name, other in by_name.items()
						if given.get(name) == change["to_room"] and other is not piece and self.meet(piece, other)
					],
					self.told(pieces),
				)
				given[change["room_line"]] = change["to_room"]
			for piece in pieces:                                                                       # the plan left with fixed rooms
				piece.room, piece.movable = given.get(piece.line.name), False
			self.assertEqual(self.fewest_moves(rooms, pieces), 0)
		self.assertGreater(found, 1000)
		self.assertLess(missed, found // 10)

	def test_a_room_is_left_exactly_when_another_would_do_and_this_one_would_not(self):
		"""One stay more, asked about in each room that is free for it, against every way to place them all."""
		dice = random.Random(2030)
		left = none_would_do = 0
		for _hotel in range(8000):
			rooms, pieces = self.hotel(dice, given=0.4)
			asked = pieces.pop()
			asked.room, asked.movable = None, False
			free = [
				frappe._dict(name=room, ready=True, room_number=room, is_smoking=0, is_accessible=0)
				for room in rooms
				if not any(self.meet(asked, other) for other in pieces if other.room == room)
			]
			does = {}
			for row in free:
				asked.room = row.name
				does[row.name] = self.fewest_moves(rooms, [*pieces, asked]) is not None
			asked.room = None
			expected = {name for name, fits in does.items() if not fits} if any(does.values()) else set()

			def search(all_pieces, budget=room_plan.BUDGET, rooms=rooms):
				return room_plan._Search(rooms, self.CLEANING, all_pieces, budget=budget)

			with patch.object(room_plan, "_question", return_value=frappe._dict(held=pieces, asked=[asked], search=search)):
				answer = room_plan.rooms_to_leave("P", "T", frappe._dict(), free)
			self.assertEqual(set(answer), expected, self.told([*pieces, asked]))
			self.assertTrue(all(does[other.name] for other in answer.values()))
			left += bool(expected)
			none_would_do += bool(free) and not any(does.values())
		self.assertGreater(left, 30)
		self.assertGreater(none_would_do, 30)

	def test_a_search_that_is_cut_short_is_not_an_error(self):
		"""With next to no steps allowed nothing is proven, and the desk goes on. It is never an error."""
		dice = random.Random(2031)
		for hotel in range(1000):
			rooms, pieces = self.hotel(dice, given=0.95)
			asked = pieces.pop()
			asked.room, asked.movable = None, False
			free = [frappe._dict(name=room, ready=True, room_number=room, is_smoking=0, is_accessible=0) for room in rooms]

			def search(all_pieces, budget=0, rooms=rooms):
				return room_plan._Search(rooms, self.CLEANING, all_pieces, budget=budget)

			with (
				patch.object(room_plan, "BUDGET", 1 + hotel % 5),
				patch.object(room_plan, "_question", return_value=frappe._dict(held=pieces, asked=[asked], search=search)),
			):
				self.assertIsInstance(room_plan.rooms_to_leave("P", "T", frappe._dict(), free), dict)

	def hotel(self, dice, given=0.8):
		"""Two or three rooms and a few stays. `given` is the part of them that have a room already."""
		rooms = ["A", "B", "C"][: dice.choice([2, 3])]
		pieces = []
		for number in range(dice.randrange(2, 7)):
			first = dice.randrange(1, 5)
			line = frappe._dict(name=f"L{number}", parent=f"R{number}")
			if dice.random() < 0.6:
				nights = dice.choice([1, 1, 2, 3])
				start, end = first * 1440 + 840, (first + nights) * 1440 + 720
				piece = room_plan.Piece(line, start, end, first, first + nights - 1)
			else:
				start = first * 1440 + dice.randrange(480, 1200, 30)
				piece = room_plan.Piece(line, start, start + dice.choice([60, 120, 240]), first, first, short=True)
			free = [room for room in rooms if not any(self.meet(piece, other) for other in pieces if other.room == room)]
			if free and dice.random() < given:
				piece.room, piece.movable = dice.choice(free), dice.random() < 0.7
			pieces.append(piece)
		return rooms, pieces

	def meet(self, a, b):
		gap = self.CLEANING if a.short and b.short else 0
		return max(a.start, b.start) < min(a.end, b.end) + gap

	def fewest_moves(self, rooms, pieces):
		"""The fewest rooms given ahead that change in any placing a desk can reach, or None without one."""
		fewest = None
		choices = [[piece.room] if piece.room and not piece.movable else rooms for piece in pieces]
		pairs = [(i, j) for i, j in itertools.combinations(range(len(pieces)), 2) if self.meet(pieces[i], pieces[j])]
		for placed in itertools.product(*choices):
			if any(placed[i] == placed[j] for i, j in pairs):
				continue
			moves = [n for n, piece in enumerate(pieces) if piece.room and piece.room != placed[n]]
			if (fewest is None or len(moves) < fewest) and self.one_by_one(pieces, placed, moves):
				fewest = len(moves)
		return fewest

	def one_by_one(self, pieces, placed, moves):
		"""Whether some order of the moves always finds the next room free."""
		for order in itertools.permutations(moves):
			rooms = [piece.room for piece in pieces]
			for n in order:
				if any(rooms[m] == placed[n] and self.meet(pieces[n], pieces[m]) for m in range(len(pieces)) if m != n):
					break
				rooms[n] = placed[n]
			else:
				return True
		return False

	def told(self, pieces):
		return [(piece.start, piece.end, piece.short, piece.room, piece.movable) for piece in pieces]
