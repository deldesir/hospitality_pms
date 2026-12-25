"""One room for the whole of a stay.

What is defended here: a stay of several nights is sold only when one room can take it for all of
them; when a room given ahead to another stay has to change first, the sale goes through and the
desk is told which one; a short stay may follow a guest who leaves at noon, also in the count for
the nights around it; and the search agrees with a plain trial of every way to place the stays.

The hotels are worked out on paper. Check-in is at 14:00 and check-out at 12:00.
"""

import itertools
import random

import frappe
from frappe.tests import IntegrationTestCase, UnitTestCase
from frappe.utils import add_days, getdate

from hospitality_pms.api import availability as availability_api
from hospitality_pms.services import booking_offer, room_plan, short_stay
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
		# The block closes its own dates. The status it leaves on the room is for every date.
		frappe.db.set_value("Hotel Room", room, "inventory_status", "Available")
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
		self.assertEqual(availability_api.room_changes(**asked), {"fits": False, "changes": []})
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
		the third day, so only the first can take it, and the guest there cannot stay on."""
		room_type, rooms, night, _day = self.own_type("PLNF", 2)
		stay = self.in_house(self.confirmed(room_type, night, departure=self.day(1)), rooms[0])
		self.closed(rooms[1], self.day(2))
		self.confirmed(room_type, night, arrival=self.day(1), departure=self.day(3))

		self.assertEqual(self.found(room_type, self.day(1), self.day(2))["min_available"], 1)           # one free room that night
		self.turned_down(AvailabilityError, "if this guest stays until", stay_service.extend_stay, stay, self.day(2))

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

	def hotel(self, dice):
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
			if free and dice.random() < 0.8:
				piece.room, piece.movable = dice.choice(free), dice.random() < 0.7
			pieces.append(piece)
		return rooms, pieces

	def meet(self, a, b):
		gap = self.CLEANING if a.short and b.short else 0
		return max(a.start, b.start) < min(a.end, b.end) + gap

	def fewest_moves(self, rooms, pieces):
		"""The fewest rooms given ahead that change in any placing of the stays, or None without one."""
		fewest = None
		choices = [[piece.room] if piece.room and not piece.movable else rooms for piece in pieces]
		pairs = [(i, j) for i, j in itertools.combinations(range(len(pieces)), 2) if self.meet(pieces[i], pieces[j])]
		for placed in itertools.product(*choices):
			if any(placed[i] == placed[j] for i, j in pairs):
				continue
			moves = sum(1 for piece, room in zip(pieces, placed, strict=True) if piece.room and piece.room != room)
			fewest = moves if fewest is None else min(fewest, moves)
		return fewest

	def told(self, pieces):
		return [(piece.start, piece.end, piece.short, piece.room, piece.movable) for piece in pieces]
