"""Day use and hourly stays: rooms sold for part of a day, next to the nights.

What is defended here: a same-day booking exists only on a day-use or hourly plan and is
priced by the day or by blocks; it holds a room for its hours, so it is refused when the
overnight guests fill the type through those hours and allowed when the hours fit around
them; hourly stays share one room when their hours do not overlap; the charge is posted at
check-in and never by the night audit; room assignment obeys the same hours; a walk-in can
be a day use; a day use is settled at checkout like a night. The line carries its kind from
its plan, a short plan never sells nights, and a short stay cannot be extended into a night. An hourly
stay may end after midnight: it holds the room until then, and is charged once. Short stays
that can follow one another count as one room against the nights, with the property's cleaning
time between them, and a booking of several rooms is refused when only some of them are free.

The hours of a stay are on the calendar and its money on the business date. The two part between
midnight and the night audit, and again when the audit closes the day before midnight, so the
last class sells a room on each side of it. Its clock is set by hand and its hours are worked
out on paper.
"""

from datetime import datetime
from zoneinfo import ZoneInfo

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, flt, get_system_timezone, getdate

from hospitality_pms.api import availability as availability_api
from hospitality_pms.api import reservations as reservations_api
from hospitality_pms.api import stays as stays_api
from hospitality_pms.hospitality_night_audit.report.occupancy_and_revenue import occupancy_and_revenue
from hospitality_pms.services import checkout as checkout_service
from hospitality_pms.services import folio as folio_service
from hospitality_pms.services import front_office as front_office_service
from hospitality_pms.services import hardware as hardware_service
from hospitality_pms.services import night_audit as night_audit_service
from hospitality_pms.services import reservations as reservation_service
from hospitality_pms.services import rooms as room_service
from hospitality_pms.services import short_stay
from hospitality_pms.services import stays as stay_service
from hospitality_pms.services import walk_in as walk_in_service
from hospitality_pms.services.availability import get_assignable_rooms, get_availability
from hospitality_pms.services.exceptions import AvailabilityError, HospitalityPMSError, InvalidStateTransitionError
from hospitality_pms.services.rates import get_rate_breakdown
from hospitality_pms.tests.night_audit_world import NightAuditWorld
from hospitality_pms.tests.posting_world import PostingWorld
from hospitality_pms.tests.test_booking_requests import clock


class TestShortStays(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.world = PostingWorld("SHRT", "SS")
		fx = cls.world.fixtures
		prop = cls.world.property
		cls.prop = prop
		cls.today = getdate(frappe.db.get_value("Property", prop, "business_date"))
		# two room types: a pair of rooms, and a single room where every clash shows
		cls.pair = fx.room_type(prop, "PAIR", base_rate=100)
		cls.pair_rooms = fx.rooms(prop, cls.pair, count=2)
		cls.single = fx.room_type(prop, "ONE", base_rate=100)
		cls.single_rooms = fx.rooms(prop, cls.single, count=1)
		cls.night_pair = fx.rate_plan(prop, cls.pair, base_rate=100, code="NP")
		cls.night_single = fx.rate_plan(prop, cls.single, base_rate=100, code="NS")
		cls.day_pair = fx.rate_plan(prop, cls.pair, base_rate=60, code="DP", stay_kind="Day Use", day_use_from="09:00:00", day_use_until="18:00:00")
		cls.day_single = fx.rate_plan(prop, cls.single, base_rate=60, code="DS", stay_kind="Day Use", day_use_from="09:00:00", day_use_until="18:00:00")
		cls.hourly_single = fx.rate_plan(prop, cls.single, base_rate=25, code="HS", stay_kind="Hourly", block_hours=3)
		# a room of its own for the stay that is checked in and then refused an extension
		cls.lone = fx.room_type(prop, "LONE", base_rate=100)
		cls.lone_rooms = fx.rooms(prop, cls.lone, count=1)
		cls.day_lone = fx.rate_plan(prop, cls.lone, base_rate=60, code="DL", stay_kind="Day Use", day_use_from="09:00:00", day_use_until="18:00:00")
		# the checkout invoice needs an item behind the new charge types
		profile = frappe.get_doc("Posting Profile", cls.world.profile)
		for charge_type in ("Day Use", "Hourly"):
			if not any(row.charge_type == charge_type for row in profile.charge_items):
				profile.append("charge_items", {"charge_type": charge_type, "item": cls.world.room_item, "is_active": 1})
		profile.save(ignore_permissions=True)
		frappe.db.commit()

	@classmethod
	def tearDownClass(cls):
		cls.world.teardown()
		frappe.db.commit()
		super().tearDownClass()

	# -- helpers -------------------------------------------------------------

	def reserve(self, room_type, rate_plan, *, arrival=None, departure=None, arrival_time=None, departure_time=None, blocks=1, rooms=1, guest=None):
		arrival = arrival or self.today
		departure = departure or arrival
		doc = frappe.get_doc(
			{
				"doctype": "Reservation",
				"property": self.prop,
				"reservation_status": "Draft",
				"reservation_type": "Individual",
				"guest": guest or self.world.fixtures.guest("Short"),
				"arrival_date": arrival,
				"departure_date": departure,
				"arrival_time": arrival_time,
				"departure_time": departure_time,
				"rate_plan": rate_plan,
				"rooms": [
					{
						"room_type": room_type,
						"rooms": rooms,
						"adults": 1,
						"arrival_date": arrival,
						"departure_date": departure,
						"arrival_time": arrival_time,
						"departure_time": departure_time,
						"blocks": blocks,
						"rate_plan": rate_plan,
					}
				],
			}
		).insert(ignore_permissions=True)
		self.world.fixtures.track_fresh("Reservation", doc.name, {"Reservation Log": "reservation"})
		return doc.name

	def confirmed(self, *args, **kwargs):
		name = self.reserve(*args, **kwargs)
		reservation_service.confirm(name)
		frappe.db.commit()
		return name

	def line_of(self, reservation):
		return frappe.get_all("Reservation Room", filters={"parent": reservation}, fields=["name", "arrival_time", "departure_time", "nights", "total_amount", "room_rate", "stay_kind"])[0]

	def available_night(self, room_type, date):
		figures = get_availability(self.prop, date, add_days(date, 1), room_type)["room_types"][room_type]["by_night"][str(date)]
		return figures["available"]

	# -- pricing ---------------------------------------------------------------

	def test_day_use_is_priced_once_for_the_day(self):
		q = get_rate_breakdown(self.prop, self.pair, self.today, self.today, rate_plan=self.day_pair)
		self.assertEqual(q["nights"], 0)
		self.assertEqual(q["stay_kind"], "Day Use")
		self.assertEqual((q["arrival_time"], q["departure_time"]), ("09:00:00", "18:00:00"))
		self.assertAlmostEqual(q["total_amount"], 60.0)

	def test_hourly_is_priced_per_block(self):
		q = get_rate_breakdown(self.prop, self.single, self.today, self.today, rate_plan=self.hourly_single, arrival_time="10:00:00", blocks=2)
		self.assertEqual(q["stay_kind"], "Hourly")
		self.assertEqual((q["arrival_time"], q["departure_time"]), ("10:00:00", "16:00:00"))
		self.assertAlmostEqual(q["total_amount"], 50.0)

	def test_a_same_day_booking_needs_a_short_plan(self):
		with self.assertRaises(HospitalityPMSError):
			self.reserve(self.pair, self.night_pair)
		frappe.db.rollback()

	def test_a_short_plan_cannot_sell_nights(self):
		day = add_days(self.today, 60)
		with self.assertRaises(HospitalityPMSError):
			get_rate_breakdown(self.prop, self.pair, day, add_days(day, 1), rate_plan=self.day_pair)
		with self.assertRaises(HospitalityPMSError):
			self.reserve(self.pair, self.day_pair, arrival=day, departure=add_days(day, 1))
		frappe.db.rollback()
		with self.assertRaises(HospitalityPMSError):
			self.reserve(self.single, self.hourly_single, arrival=day, departure=add_days(day, 2), arrival_time="09:00:00")
		frappe.db.rollback()

	def test_the_line_carries_its_kind(self):
		day = add_days(self.today, 61)
		night = self.reserve(self.pair, self.night_pair, arrival=day, departure=add_days(day, 1))
		self.assertEqual(self.line_of(night)["stay_kind"], "Night")
		day_use = self.reserve(self.pair, self.day_pair, arrival=day)
		self.assertEqual(self.line_of(day_use)["stay_kind"], "Day Use")
		hourly = self.reserve(self.single, self.hourly_single, arrival=day, arrival_time="09:00:00")
		self.assertEqual(self.line_of(hourly)["stay_kind"], "Hourly")
		frappe.db.rollback()

	def test_an_hourly_booking_needs_an_arrival_time(self):
		with self.assertRaises(HospitalityPMSError):
			self.reserve(self.single, self.hourly_single)
		frappe.db.rollback()

	# -- inventory -------------------------------------------------------------

	def test_day_use_holds_a_room_only_when_its_hours_reach_check_in(self):
		day = add_days(self.today, 10)
		before = self.available_night(self.pair, day)
		self.confirmed(self.pair, self.day_pair, arrival=day)                      # 09:00-18:00, past 14:00 check-in
		self.assertEqual(self.available_night(self.pair, day), before - 1)
		self.confirmed(self.pair, self.day_pair, arrival=day, arrival_time="08:00:00", departure_time="11:00:00")
		self.assertEqual(self.available_night(self.pair, day), before - 1)        # the morning one holds nothing overnight

	def test_hourly_stays_share_a_room_when_their_hours_do_not_overlap(self):
		day = add_days(self.today, 20)
		self.confirmed(self.single, self.hourly_single, arrival=day, arrival_time="09:00:00")   # 09-12
		self.confirmed(self.single, self.hourly_single, arrival=day, arrival_time="12:00:00")   # 12-15
		with self.assertRaises(AvailabilityError):
			self.confirmed(self.single, self.hourly_single, arrival=day, arrival_time="11:00:00")   # 11-14 overlaps both
		frappe.db.rollback()

	def test_overnight_arrivals_fill_the_type_for_the_afternoon(self):
		day = add_days(self.today, 30)
		self.confirmed(self.single, self.night_single, arrival=day, departure=add_days(day, 1))
		with self.assertRaises(AvailabilityError):
			self.confirmed(self.single, self.day_single, arrival=day)                           # 09-18 runs into the arrival
		frappe.db.rollback()
		self.confirmed(self.single, self.day_single, arrival=day, arrival_time="08:00:00", departure_time="11:00:00")   # done before check-in

	def test_a_departing_guest_holds_the_room_until_check_out(self):
		day = add_days(self.today, 40)
		self.confirmed(self.single, self.night_single, arrival=add_days(day, -1), departure=day)
		with self.assertRaises(AvailabilityError):
			self.confirmed(self.single, self.day_single, arrival=day, arrival_time="10:00:00", departure_time="18:00:00")
		frappe.db.rollback()
		self.confirmed(self.single, self.day_single, arrival=day, arrival_time="12:00:00", departure_time="18:00:00")

	def test_a_night_holds_the_room_until_check_out(self):
		day = add_days(self.today, 80)                                  # one room, check-in at 14:00, check-out at 12:00
		night, two_nights = ({"arrival": day, "departure": add_days(day, count)} for count in (1, 2))
		for hours, sellable in (
			(("09:00:00", "11:00:00"), ()),                             # the guest of the night is still in
			(("12:00:00", "14:00:00"), (night,)),                       # and has left, unless staying on
			(("14:00:00", "18:00:00"), (night,)),
		):
			short = self.confirmed(self.single, self.day_single, arrival=add_days(day, 1), arrival_time=hours[0], departure_time=hours[1])
			self.assertEqual(self.available_night(self.single, day), len(sellable), hours)
			for dates in (night, two_nights):
				if dates in sellable:
					reservation_service.cancel(self.confirmed(self.single, self.night_single, **dates), reason="Test")
					frappe.db.commit()
				else:
					self.refused(self.single, self.night_single, **dates)
			reservation_service.cancel(short, reason="Test")
			frappe.db.commit()

	def test_the_room_of_a_booked_morning_is_not_given_for_the_night_before(self):
		day, room = add_days(self.today, 90), self.single_rooms[0]
		night = self.reserve(self.single, self.night_single, arrival=day, departure=add_days(day, 1))
		short = self.confirmed(self.single, self.day_single, arrival=add_days(day, 1), arrival_time="09:00:00", departure_time="11:00:00")
		reservation_service.assign_room(short, self.line_of(short)["name"], room)
		frappe.db.commit()
		with self.assertRaises(HospitalityPMSError):
			reservation_service.assign_room(night, self.line_of(night)["name"], room)
		frappe.db.rollback()

	def test_room_assignment_obeys_the_hours(self):
		day = add_days(self.today, 50)
		room = self.single_rooms[0]
		first = self.confirmed(self.single, self.hourly_single, arrival=day, arrival_time="09:00:00")    # 09-12
		reservation_service.assign_room(first, self.line_of(first)["name"], room)
		second = self.confirmed(self.single, self.hourly_single, arrival=day, arrival_time="12:00:00")   # 12-15
		reservation_service.assign_room(second, self.line_of(second)["name"], room)                      # fits after the first
		frappe.db.commit()
		night = self.reserve(self.single, self.night_single, arrival=day, departure=add_days(day, 1))
		with self.assertRaises(HospitalityPMSError):
			reservation_service.assign_room(night, self.line_of(night)["name"], room)                   # 12-15 runs past 14:00
		frappe.db.rollback()

	# -- hours past midnight -----------------------------------------------------

	def late(self, day, **kwargs):
		"""A confirmed three-hour stay on the single room, from 23:00 to 02:00 the next day."""
		return self.confirmed(self.single, self.hourly_single, arrival=day, arrival_time="23:00:00", **kwargs)

	def refused(self, room_type, rate_plan, **kwargs):
		with self.assertRaises(AvailabilityError):
			self.confirmed(room_type, rate_plan, **kwargs)
		frappe.db.rollback()

	def test_blocks_that_run_past_midnight_are_priced_and_dated_on_the_arrival(self):
		q = get_rate_breakdown(self.prop, self.single, self.today, self.today, rate_plan=self.hourly_single, arrival_time="23:00:00")
		self.assertEqual((q["arrival_time"], q["departure_time"], q["ends_next_day"]), ("23:00:00", "02:00:00", 1))
		self.assertAlmostEqual(q["total_amount"], 25.0)
		self.assertEqual([line["rate_date"] for line in q["lines"]], [str(self.today)])
		q = get_rate_breakdown(self.prop, self.single, self.today, self.today, rate_plan=self.hourly_single, arrival_time="21:00:00")
		self.assertEqual((q["departure_time"], q["ends_next_day"]), ("00:00:00", 0))

	def test_an_hourly_stay_is_shorter_than_a_day(self):
		with self.assertRaises(HospitalityPMSError):
			get_rate_breakdown(self.prop, self.single, self.today, self.today, rate_plan=self.hourly_single, arrival_time="10:00:00", blocks=8)

	def test_a_departure_before_the_arrival_must_be_the_end_of_the_blocks(self):
		with self.assertRaises(HospitalityPMSError):
			get_rate_breakdown(
				self.prop, self.single, self.today, self.today, rate_plan=self.hourly_single, arrival_time="14:00:00", departure_time="12:00:00"
			)

	def test_the_line_keeps_its_dates_and_survives_a_second_save(self):
		name = self.late(add_days(self.today, 70))
		doc = frappe.get_doc("Reservation", name)
		doc.save(ignore_permissions=True)
		line = self.line_of(name)
		self.assertEqual((str(line["arrival_time"]), str(line["departure_time"])), ("23:00:00", "2:00:00"))
		self.assertEqual((line["nights"], line["stay_kind"]), (0, "Hourly"))
		self.assertEqual(getdate(doc.departure_date), add_days(self.today, 70))

	def test_a_room_that_ends_at_midnight_keeps_its_own_hours(self):
		"""Two rooms on one booking, 09:00 to 12:00 and 21:00 to 00:00, saved again after a reload."""
		day = add_days(self.today, 75)
		name = self.reserve(self.single, self.hourly_single, arrival=day, arrival_time="09:00:00")
		doc = frappe.get_doc("Reservation", name)
		second = frappe.copy_doc(doc.rooms[0]).as_dict()
		doc.append("rooms", {**second, "name": None, "idx": None, "arrival_time": "21:00:00", "departure_time": None})
		doc.save(ignore_permissions=True)
		frappe.get_doc("Reservation", name).save(ignore_permissions=True)
		lines = frappe.get_all("Reservation Room", filters={"parent": name}, fields=["arrival_time", "departure_time"], order_by="idx")
		self.assertEqual([(str(line.arrival_time), str(line.departure_time)) for line in lines], [("9:00:00", "12:00:00"), ("21:00:00", "0:00:00")])
		frappe.db.rollback()

	def test_the_room_is_held_until_the_hours_end_the_next_day(self):
		day = add_days(self.today, 80)
		self.late(day)
		after = add_days(day, 1)
		self.refused(self.single, self.hourly_single, arrival=after, arrival_time="00:00:00")   # 00-03, still in until 02
		self.confirmed(self.single, self.hourly_single, arrival=after, arrival_time="02:00:00")   # starts as it ends

	def test_an_early_stay_of_the_next_day_refuses_the_late_one(self):
		day = add_days(self.today, 90)
		self.confirmed(self.single, self.hourly_single, arrival=add_days(day, 1), arrival_time="01:00:00")   # 01-04
		self.refused(self.single, self.hourly_single, arrival=day, arrival_time="23:00:00")
		self.confirmed(self.single, self.hourly_single, arrival=day, arrival_time="22:00:00")   # 22-01

	def test_a_late_stay_holds_its_own_night_and_not_the_next(self):
		day = add_days(self.today, 100)
		before = self.available_night(self.single, day), self.available_night(self.single, add_days(day, 1))
		self.late(day)
		self.assertEqual((self.available_night(self.single, day), self.available_night(self.single, add_days(day, 1))), (before[0] - 1, before[1]))
		self.refused(self.single, self.night_single, arrival=day, departure=add_days(day, 1))
		self.confirmed(self.single, self.night_single, arrival=add_days(day, 1), departure=add_days(day, 2))

	def test_a_night_guest_refuses_the_late_stay(self):
		day = add_days(self.today, 110)
		self.confirmed(self.single, self.night_single, arrival=day, departure=add_days(day, 1))
		self.refused(self.single, self.hourly_single, arrival=day, arrival_time="23:00:00")
		self.late(add_days(day, 1))                                                             # the evening they left

	def test_hours_that_reach_the_next_check_in_count_the_next_arrivals(self):
		day = add_days(self.today, 120)
		self.confirmed(self.single, self.night_single, arrival=add_days(day, 1), departure=add_days(day, 2))
		self.refused(self.single, self.hourly_single, arrival=day, arrival_time="20:00:00", blocks=7)   # 20:00 to 17:00
		self.confirmed(self.single, self.hourly_single, arrival=day, arrival_time="20:00:00", blocks=6)   # done at 14:00, check-in

	def test_a_room_closed_the_next_day_refuses_the_late_stay(self):
		day = add_days(self.today, 130)
		block = frappe.get_doc(
			{
				"doctype": "Room Block",
				"property": self.prop,
				"room": self.single_rooms[0],
				"block_type": "Maintenance",
				"from_date": add_days(day, 1),
				"to_date": add_days(day, 1),
				"reason": "Paint",
			}
		).insert(ignore_permissions=True)
		block.submit()
		self.world.fixtures.track("Room Block", block.name)
		self.refused(self.single, self.hourly_single, arrival=day, arrival_time="23:00:00")
		self.confirmed(self.single, self.hourly_single, arrival=day, arrival_time="21:00:00")   # out by midnight

	def test_room_assignment_obeys_the_hours_after_midnight(self):
		day = add_days(self.today, 140)
		room = self.single_rooms[0]
		late = self.late(day)
		reservation_service.assign_room(late, self.line_of(late)["name"], room)
		frappe.db.commit()
		early = self.reserve(self.single, self.hourly_single, arrival=add_days(day, 1), arrival_time="01:00:00")
		with self.assertRaises(HospitalityPMSError):
			reservation_service.assign_room(early, self.line_of(early)["name"], room)
		frappe.db.rollback()
		morning = self.confirmed(self.single, self.hourly_single, arrival=add_days(day, 1), arrival_time="09:00:00")
		reservation_service.assign_room(morning, self.line_of(morning)["name"], room)

	# -- short stays that follow one another ---------------------------------------
	# The type has two rooms, check-in is at 14:00 and check-out at 12:00.

	def pair_for(self, day, start, end, room=None):
		"""A confirmed stay between two hours in one of the two rooms, given its room or not."""
		name = self.confirmed(self.pair, self.day_pair, arrival=day, arrival_time=f"{start}:00", departure_time=f"{end}:00")
		if room is not None:
			reservation_service.assign_room(name, self.line_of(name)["name"], self.pair_rooms[room], allow_unready=True)
			frappe.db.commit()
		return name

	def cleaning(self, minutes):
		"""The property's cleaning time, for the rest of this test."""
		def write(value):
			frappe.db.set_value("Property", self.prop, "cleaning_minutes", value)
			frappe.clear_document_cache("Property", self.prop)
			frappe.db.commit()

		write(minutes)
		self.addCleanup(write, 0)

	def test_two_stays_of_an_evening_leave_a_room_for_the_night(self):
		day = add_days(self.today, 150)
		self.pair_for(day, "15:00", "17:00")
		self.pair_for(day, "18:00", "20:00")
		self.assertEqual(self.available_night(self.pair, day), 1)
		self.confirmed(self.pair, self.night_pair, arrival=day, departure=add_days(day, 1))
		self.assertEqual(self.available_night(self.pair, day), 0)
		self.refused(self.pair, self.night_pair, arrival=day, departure=add_days(day, 1))
		self.refused(self.pair, self.day_pair, arrival=day, arrival_time="16:00:00", departure_time="19:00:00")   # the guest of the night has the other room
		self.pair_for(day, "20:00", "22:00")                                                     # a third one after the two

	def test_an_evening_and_the_next_morning_share_a_room(self):
		day = add_days(self.today, 152)
		self.pair_for(day, "18:00", "20:00")
		self.pair_for(add_days(day, 1), "08:00", "10:00")
		self.assertEqual(self.available_night(self.pair, day), 1)
		self.pair_for(day, "19:00", "21:00")                                                     # overlaps the first
		self.assertEqual(self.available_night(self.pair, day), 0)

	def test_stays_that_have_their_rooms_keep_them_in_the_count(self):
		"""The figures of a night count each room given. A sale goes through when one of them can change."""
		apart, together = add_days(self.today, 154), add_days(self.today, 156)
		self.pair_for(apart, "15:00", "17:00", room=0)
		self.pair_for(apart, "18:00", "20:00", room=1)
		self.assertEqual(self.available_night(self.pair, apart), 0)
		night = {"arrival": str(apart), "departure": str(add_days(apart, 1))}
		found = availability_api.search(**night, property=self.prop, room_type=self.pair, adults=1)["room_types"][self.pair]
		self.assertEqual((found["bookable"], len(found["room_changes"])), (True, 1))
		self.confirmed(self.pair, self.night_pair, **night)
		self.refused(self.pair, self.night_pair, **night)
		self.pair_for(together, "15:00", "17:00", room=1)
		self.pair_for(together, "18:00", "20:00", room=1)
		self.pair_for(together, "20:00", "22:00")
		self.assertEqual(self.available_night(self.pair, together), 1)

	def test_the_room_list_follows_the_hours(self):
		"""The second room is booked for the evening, and the afternoon is still for sale in it."""
		day = add_days(self.today, 174)
		first, second = self.pair_rooms
		evening = self.pair_for(day, "20:00", "22:00", room=1)

		def listed(**asked):
			rows = availability_api.assignable_rooms(
				**{"arrival": str(day), "departure": str(day), "room_type": self.pair, "property": self.prop, "include_unready": 1, **asked}
			)
			return [row["name"] for row in rows]

		self.assertEqual(listed(departure=str(add_days(day, 1))), [first])                       # the night
		self.assertEqual(listed(arrival_time="14:00", departure_time="16:00"), [second, first])   # the shared one first
		self.assertEqual(listed(arrival_time="19:00", departure_time="21:00"), [first])
		self.assertEqual(listed(), [first])                                                      # no hours: all day
		self.assertEqual(listed(exclude_line=self.line_of(evening)["name"]), [first, second])    # its own room is among them
		afternoon = self.pair_for(day, "14:00", "16:00")
		line = self.line_of(afternoon)["name"]
		self.assertEqual(listed(exclude_line=line), [second, first])                             # with the hours of the line
		night = self.confirmed(self.pair, self.night_pair, arrival=add_days(day, -1), departure=add_days(day, 1), arrival_time="23:00:00")
		self.assertEqual(listed(exclude_line=self.line_of(night)["name"]), [first])               # a night line has no hours

	def test_the_hours_of_a_walk_in_are_counted_before_its_rooms_are_listed(self):
		"""One room and a night booked in it, with no room given yet. The room looks free until the count is asked."""
		day = add_days(self.today, 176)
		self.confirmed(self.single, self.night_single, arrival=day, departure=add_days(day, 1))

		def listed(start, end, **asked):
			rows = availability_api.assignable_rooms(
				str(day), str(day), self.single, self.prop, include_unready=1, arrival_time=start, departure_time=end, **asked
			)
			return [row["name"] for row in rows]

		self.assertEqual(listed("14:00", "16:00"), self.single_rooms)
		with self.assertRaisesRegex(AvailabilityError, "between 14:00 and 16:00"):
			listed("14:00", "16:00", walk_in=1)
		self.assertEqual(listed("12:00", "14:00", walk_in=1), self.single_rooms)                 # over before the night begins

	def test_a_stay_across_two_others_needs_one_more_room(self):
		day = add_days(self.today, 158)
		self.pair_for(day, "15:00", "17:00")
		self.pair_for(day, "18:00", "20:00")
		self.pair_for(day, "16:30", "18:30")
		self.refused(self.pair, self.day_pair, arrival=day, arrival_time="16:45:00", departure_time="17:30:00")
		self.assertEqual(self.available_night(self.pair, day), 0)

	def test_the_cleaning_time_is_kept_between_two_stays(self):
		self.cleaning(30)
		day = add_days(self.today, 160)
		first = self.confirmed(self.single, self.day_single, arrival=day, arrival_time="15:00:00", departure_time="17:00:00")
		reservation_service.assign_room(first, self.line_of(first)["name"], self.single_rooms[0])
		frappe.db.commit()
		for start, end in (("17:15:00", "19:00:00"), ("13:00:00", "14:45:00")):
			self.refused(self.single, self.day_single, arrival=day, arrival_time=start, departure_time=end)
			self.assertEqual(get_assignable_rooms(self.prop, self.single, day, day, arrival_time=start, departure_time=end), [])
		self.confirmed(self.single, self.day_single, arrival=day, arrival_time="17:30:00", departure_time="19:00:00")
		self.confirmed(self.single, self.day_single, arrival=day, arrival_time="13:00:00", departure_time="14:30:00")

	def test_the_cleaning_time_counts_against_the_night_and_over_midnight(self):
		self.cleaning(30)
		day = add_days(self.today, 162)
		self.pair_for(day, "15:00", "17:00")
		self.pair_for(day, "17:15", "19:00")
		self.assertEqual(self.available_night(self.pair, day), 0)
		evening = add_days(self.today, 164)
		self.confirmed(self.single, self.hourly_single, arrival=evening, arrival_time="20:45:00")          # done at 23:45
		self.refused(self.single, self.hourly_single, arrival=add_days(evening, 1), arrival_time="00:10:00")
		self.confirmed(self.single, self.hourly_single, arrival=add_days(evening, 1), arrival_time="00:15:00")

	def test_the_cleaning_time_is_kept_where_two_nights_of_a_guest_meet(self):
		self.cleaning(30)
		day = add_days(self.today, 170)
		self.pair_for(day, "12:00", "14:00")
		self.pair_for(day, "14:15", "16:00")                                                     # too soon for the same room
		self.refused(self.pair, self.night_pair, arrival=add_days(day, -1), departure=add_days(day, 1))
		self.confirmed(self.pair, self.night_pair, arrival=add_days(day, -1), departure=day)
		self.confirmed(self.pair, self.night_pair, arrival=day, departure=add_days(day, 1))

	def test_every_room_of_a_booking_keeps_its_hours(self):
		day = add_days(self.today, 172)
		plan = self.world.fixtures.rate_plan(self.prop, self.pair, base_rate=25, code="HP", stay_kind="Hourly", block_hours=2)
		name = self.confirmed(self.pair, plan, arrival=day, arrival_time="15:00:00", rooms=2)
		lines = frappe.get_all("Reservation Room", filters={"parent": name}, fields=["rooms", "arrival_time", "departure_time", "stay_kind", "total_amount"])
		self.assertEqual(
			[(line.rooms, str(line.arrival_time), str(line.departure_time), line.stay_kind, line.total_amount) for line in lines],
			[(1, "15:00:00", "17:00:00", "Hourly", 25.0)] * 2,
		)
		self.assertEqual(self.available_night(self.pair, day), 0)

	def test_a_booking_of_two_rooms_needs_both(self):
		day = add_days(self.today, 166)
		self.pair_for(day, "15:00", "17:00")
		self.refused(self.pair, self.day_pair, arrival=day, arrival_time="16:00:00", departure_time="18:00:00", rooms=2)
		self.confirmed(self.pair, self.day_pair, arrival=day, arrival_time="17:00:00", departure_time="19:00:00", rooms=2)
		self.assertEqual(self.available_night(self.pair, day), 0)

	def test_a_night_and_an_afternoon_on_one_booking_need_two_rooms(self):
		day = add_days(self.today, 168)
		name = self.reserve(self.single, self.night_single, arrival=day, departure=add_days(day, 1))
		doc = frappe.get_doc("Reservation", name)
		doc.append(
			"rooms",
			{
				"room_type": self.single, "rooms": 1, "adults": 1, "rate_plan": self.day_single,
				"arrival_date": day, "departure_date": day, "arrival_time": "16:00:00", "departure_time": "18:00:00",
			},
		)
		doc.save(ignore_permissions=True)
		with self.assertRaises(AvailabilityError):
			reservation_service.confirm(name)
		frappe.db.rollback()

	def test_the_rooms_that_stays_need(self):
		"""Worked out on paper, hour by hour."""
		def stay(start, end, room=None, rooms=1):
			return frappe._dict(start=start * 60, end=end * 60, assigned_room=room, rooms=rooms)

		for need, cleaning, stays in (
			(0, 0, ()),
			(1, 0, (stay(15, 17), stay(17, 19), stay(19, 21))),
			(2, 15, (stay(15, 17), stay(17, 19), stay(19, 21))),              # the third follows the first
			(2, 0, (stay(15, 18), stay(17, 20), stay(18, 21))),
			(3, 0, (stay(15, 18), stay(16, 19), stay(17, 20))),
			(2, 0, (stay(15, 17, "A"), stay(18, 20, "B"))),
			(2, 0, (stay(15, 17, "A"), stay(18, 20, "B"), stay(17, 18), stay(20, 22))),
			(3, 0, (stay(15, 17, "A"), stay(18, 20, "B"), stay(16, 19))),
			(2, 0, (stay(20, 22, "A"), stay(18, 20), stay(19, 21))),          # the first in the room before it is taken
			(3, 0, (stay(15, 17, rooms=2), stay(16, 18), stay(17, 19, rooms=2))),
			(1, 0, (stay(-2, 1), stay(1, 3))),                               # one began the evening before
			(3, 0, (stay(15, 17, "A"), stay(15, 17, "A"), stay(16, 18, "A"))),  # one room cannot hold them at once
		):
			self.assertEqual(short_stay.rooms_for(stays, cleaning), need, (cleaning, stays))

	# -- a stay made longer, or moved ------------------------------------------------
	# Check-out is at 12:00 and check-in at 14:00: a short stay fits between two guests.

	def own_type(self, code, count):
		"""A room type for one test: its rooms, its night plan and its day plan."""
		fx = self.world.fixtures
		room_type = fx.room_type(self.prop, code, base_rate=100)
		rooms = fx.rooms(self.prop, room_type, count=count)
		night = fx.rate_plan(self.prop, room_type, base_rate=100, code=f"N{code}"[:6])
		day = fx.rate_plan(self.prop, room_type, base_rate=60, code=f"D{code}"[:6], stay_kind="Day Use", day_use_from="09:00:00", day_use_until="18:00:00")
		frappe.db.commit()
		return room_type, rooms, night, day

	def in_house(self, reservation, room):
		stay = stay_service.check_in(reservation, self.line_of(reservation)["name"], room, skip_id_check=True)["stay"]
		frappe.db.commit()
		return stay

	def cancelled(self, reservation):
		reservation_service.cancel(reservation, reason="Test")
		frappe.db.commit()

	def turned_down(self, error, words, action, *args, **kwargs):
		with self.assertRaisesRegex(error, words):
			action(*args, **kwargs)
		frappe.db.rollback()

	def test_a_longer_stay_counts_the_hours_sold_after_check_out(self):
		"""Two rooms. The guest of the first stays one night more, over two short stays at noon."""
		room_type, rooms, night, day = self.own_type("LNGR", 2)
		tomorrow, after = add_days(self.today, 1), add_days(self.today, 2)
		stay = self.in_house(self.confirmed(room_type, night, departure=tomorrow), rooms[0])
		noon = {"arrival": tomorrow, "arrival_time": "12:00:00", "departure_time": "14:00:00"}
		first, second = self.confirmed(room_type, day, **noon), self.confirmed(room_type, day, **noon)

		self.turned_down(AvailabilityError, "between 12:00 and 14:00", stay_service.extend_stay, stay, after)       # three guests, two rooms
		self.cancelled(second)
		line = self.line_of(first)["name"]
		reservation_service.assign_room(first, line, rooms[0], allow_unready=True)
		frappe.db.commit()
		self.turned_down(HospitalityPMSError, "during these hours", stay_service.extend_stay, stay, after)          # the same room
		reservation_service.assign_room(first, line, rooms[1], allow_unready=True)
		frappe.db.commit()
		stay_service.extend_stay(stay, after)
		self.assertEqual(getdate(frappe.db.get_value("Stay", stay, "departure_date")), after)

	def test_a_moved_booking_counts_the_hours_sold_where_its_nights_meet(self):
		"""Two rooms. Two nights from the day, with two short stays at noon at each end."""
		room_type, _rooms, night, day = self.own_type("MOVD", 2)
		first_day, last_day = add_days(self.today, 200), add_days(self.today, 202)
		booking = self.confirmed(room_type, night, arrival=first_day, departure=last_day)
		line = self.line_of(booking)["name"]
		noon = {
			end: [self.confirmed(room_type, day, arrival=end, arrival_time="12:00:00", departure_time="14:00:00") for _twice in range(2)]
			for end in (first_day, last_day)
		}
		move = reservation_service.change_line_interval
		later = {"arrival": add_days(first_day, 1), "departure": add_days(last_day, 1)}
		earlier = {"arrival": add_days(first_day, -1), "departure": add_days(last_day, -1)}

		self.turned_down(AvailabilityError, "between 12:00 and 14:00", move, booking, line, **later)
		self.turned_down(AvailabilityError, "between 12:00 and 14:00", move, booking, line, **earlier)
		self.cancelled(noon[last_day][0])
		move(booking, line, **later)
		frappe.db.rollback()
		self.cancelled(noon[first_day][0])
		move(booking, line, **earlier)
		frappe.db.commit()
		self.assertEqual(getdate(frappe.db.get_value("Reservation Room", line, "arrival_date")), earlier["arrival"])

	def test_a_short_stay_moves_to_another_type_with_a_room_for_its_hours(self):
		"""The other type has one room, booked today from 10:00 to 12:00 and given to nobody yet."""
		room_type, rooms, _night, day = self.own_type("FROM", 1)
		other, other_rooms, _night, other_day = self.own_type("INTO", 1)
		stay = self.in_house(self.confirmed(room_type, day, arrival_time="09:00:00", departure_time="13:00:00"), rooms[0])
		booked = self.confirmed(other, other_day, arrival_time="10:00:00", departure_time="12:00:00")

		self.turned_down(AvailabilityError, "between 09:00 and 13:00", stay_service.change_room, stay, other_rooms[0], "The shower leaks")
		self.cancelled(booked)
		stay_service.change_room(stay, other_rooms[0], "The shower leaks")
		frappe.db.commit()
		self.assertEqual(frappe.db.get_value("Stay", stay, "room"), other_rooms[0])

	def test_a_room_change_counts_the_other_rooms_of_the_booking(self):
		"""One booking of two types, one room each. Nobody has the second room yet, and it is still sold."""
		room_type, rooms, night, _day = self.own_type("BKDA", 1)
		other, other_rooms, other_night, _day = self.own_type("BKDB", 1)
		tomorrow = add_days(self.today, 1)
		booking = frappe.get_doc("Reservation", self.reserve(room_type, night, departure=tomorrow))
		booking.append(
			"rooms",
			{"room_type": other, "rooms": 1, "adults": 1, "arrival_date": self.today, "departure_date": tomorrow, "rate_plan": other_night},
		)
		booking.save(ignore_permissions=True)
		reservation_service.confirm(booking.name)
		line = next(row.name for row in frappe.get_doc("Reservation", booking.name).rooms if row.room_type == room_type)
		stay = stay_service.check_in(booking.name, line, rooms[0], skip_id_check=True)["stay"]
		frappe.db.commit()

		self.turned_down(AvailabilityError, "are available on", stay_service.change_room, stay, other_rooms[0], "The shower leaks")

	def business_date(self, day):
		"""The property's business date, for the rest of this test."""
		def write(value):
			frappe.db.set_value("Property", self.prop, "business_date", value)
			frappe.clear_document_cache("Property", self.prop)
			frappe.db.commit()

		write(day)
		self.addCleanup(write, self.today)

	def test_a_room_change_in_the_morning_counts_the_short_stays_until_check_in_time(self):
		"""The other type has one room, sold from 11:00 to 13:00 and given to nobody yet."""
		room_type, rooms, night, _day = self.own_type("MRNA", 1)
		other, other_rooms, _night, other_day = self.own_type("MRNB", 1)
		stay = self.in_house(self.confirmed(room_type, night, departure=add_days(self.today, 2)), rooms[0])
		booked = self.confirmed(other, other_day, arrival_time="11:00:00", departure_time="13:00:00")
		change = (stay_service.change_room, stay, other_rooms[0], "The shower leaks")

		with clock(self.prop, self.today, "10:00"):
			self.turned_down(AvailabilityError, "between 10:00 and 14:00", *change)
			self.world.fixtures.set_setting("enable_overbooking", 1)
			frappe.db.set_value("Property", self.prop, "overbooking_limit", 1)
			frappe.clear_document_cache("Property", self.prop)
			self.addCleanup(frappe.clear_document_cache, "Property", self.prop)
			self.assertEqual(stay_service.change_room(*change[1:], allow_overbooking=True)["to_room"], other_rooms[0])
			frappe.db.rollback()
			frappe.clear_document_cache("Property", self.prop)
		with clock(self.prop, self.today, "13:00"):                              # those hours are over
			self.assertEqual(stay_service.change_room(*change[1:])["to_room"], other_rooms[0])
			frappe.db.rollback()
		self.cancelled(booked)
		with clock(self.prop, self.today, "10:00"):
			stay_service.change_room(*change[1:])
			frappe.db.commit()
		self.assertEqual(frappe.db.get_value("Stay", stay, "room"), other_rooms[0])

	def test_a_room_change_on_the_last_morning_counts_until_check_out_time(self):
		"""The guest leaves today at noon. A stay from noon follows them, one from 11:00 needs the room."""
		room_type, rooms, night, _day = self.own_type("LSTA", 1)
		other, other_rooms, _night, other_day = self.own_type("LSTB", 1)
		tomorrow = add_days(self.today, 1)
		stay = self.in_house(self.confirmed(room_type, night, departure=tomorrow), rooms[0])
		self.business_date(tomorrow)
		self.cleaning(30)
		booked = self.confirmed(other, other_day, arrival=tomorrow, arrival_time="11:00:00", departure_time="13:00:00")

		with clock(self.prop, tomorrow, "09:00"):
			change = (stay_service.change_room, stay, other_rooms[0], "The shower leaks")
			self.turned_down(AvailabilityError, "between 09:00 and 12:00", *change)
			self.world.fixtures.set_setting("enable_overbooking", 1)
			self.turned_down(AvailabilityError, "between 09:00 and 12:00", *change, allow_overbooking=True)      # the property's limit is 0
			self.cancelled(booked)
			self.confirmed(other, other_day, arrival=tomorrow, arrival_time="12:00:00", departure_time="14:00:00")
			stay_service.change_room(stay, other_rooms[0], "The shower leaks")
			frappe.db.commit()
		self.assertEqual(frappe.db.get_value("Stay", stay, "room"), other_rooms[0])

	def test_an_early_guest_does_not_take_the_room_of_a_short_stay(self):
		"""Three rooms of one type. The second is given to a short stay from 11:00 to 13:00."""
		room_type, rooms, night, day = self.own_type("ERLY", 3)
		stay = self.in_house(self.confirmed(room_type, night, departure=add_days(self.today, 1)), rooms[0])
		booked = self.confirmed(room_type, day, arrival_time="11:00:00", departure_time="13:00:00")
		reservation_service.assign_room(booked, self.line_of(booked)["name"], rooms[1], allow_unready=True)
		frappe.db.commit()

		with clock(self.prop, self.today, "09:00"):
			self.turned_down(HospitalityPMSError, "during these hours", stay_service.change_room, stay, rooms[1], "The shower leaks")
			self.assertEqual(stay_service.change_room(stay, rooms[2], "The shower leaks")["to_room"], rooms[2])
			frappe.db.rollback()

		with clock(self.prop, add_days(self.today, -1), "23:50"):                # the audit has opened today already
			night_stay = self.confirmed(room_type, day, arrival_time="00:30:00", departure_time="02:30:00")
			reservation_service.assign_room(night_stay, self.line_of(night_stay)["name"], rooms[2], allow_unready=True)
			frappe.db.commit()
			self.turned_down(HospitalityPMSError, "during these hours", stay_service.change_room, stay, rooms[2], "The shower leaks")

	def test_a_guest_who_came_early_counts_against_the_short_stays(self):
		"""Two rooms. One guest came early into the first, and a short stay is sold from 11:00 to 13:00."""
		room_type, rooms, night, _day = self.own_type("CMEA", 1)
		other, other_rooms, other_night, other_day = self.own_type("CMEB", 2)
		tomorrow = add_days(self.today, 1)
		stay = self.in_house(self.confirmed(room_type, night, departure=tomorrow), rooms[0])
		self.in_house(self.confirmed(other, other_night, departure=tomorrow), other_rooms[0])
		noon = {"arrival_time": "11:00:00", "departure_time": "13:00:00"}
		self.confirmed(other, other_day, **noon)

		self.refused(other, other_day, **noon)
		with clock(self.prop, self.today, "10:00"):
			self.turned_down(AvailabilityError, "between 10:00 and 14:00", stay_service.change_room, stay, other_rooms[1], "The shower leaks")

	def test_a_short_stay_follows_the_guest_who_leaves(self):
		"""Two rooms. The guest of the first leaves at noon, so a stay from noon leaves the second free."""
		room_type, rooms, night, _day = self.own_type("FLWA", 1)
		other, other_rooms, other_night, other_day = self.own_type("FLWB", 2)
		tomorrow = add_days(self.today, 1)
		stay = self.in_house(self.confirmed(room_type, night, departure=add_days(self.today, 2)), rooms[0])
		self.in_house(self.confirmed(other, other_night, departure=tomorrow), other_rooms[0])
		self.business_date(tomorrow)
		early = self.confirmed(other, other_day, arrival=tomorrow, arrival_time="11:00:00", departure_time="13:00:00")

		with clock(self.prop, tomorrow, "10:00"):
			self.turned_down(AvailabilityError, "between 10:00 and 14:00", stay_service.change_room, stay, other_rooms[1], "The shower leaks")
			self.cancelled(early)
			self.confirmed(other, other_day, arrival=tomorrow, arrival_time="12:00:00", departure_time="14:00:00")
			self.assertEqual(stay_service.change_room(stay, other_rooms[1], "The shower leaks")["to_room"], other_rooms[1])
			frappe.db.rollback()

	def test_a_room_already_left_is_free_while_the_booking_goes_on(self):
		"""One booking of two rooms. The guest of the second has left, the other stays until noon."""
		room_type, rooms, night, _day = self.own_type("LEFT", 2)
		tomorrow = add_days(self.today, 1)
		booking = self.confirmed(room_type, night, departure=tomorrow, rooms=2)
		lines = frappe.get_all("Reservation Room", filters={"parent": booking}, pluck="name", order_by="idx asc")
		stays = [stay_service.check_in(booking, line, room, skip_id_check=True)["stay"] for line, room in zip(lines, rooms, strict=True)]
		frappe.db.set_value("Stay", stays[1], "stay_status", "Checked Out")
		frappe.db.commit()

		held = short_stay.clashing_rooms(self.prop, tomorrow, tomorrow, arrival_time="09:00:00", departure_time="11:00:00")
		self.assertEqual(held & set(rooms), {rooms[0]})

	# -- a guest who comes before check-in time -----------------------------------------
	# Check-in is at 14:00. A guest let in at nine is in the room through the morning's short stays.

	def listed(self, room_type, **asked):
		rows = availability_api.assignable_rooms(
			**{"arrival": str(self.today), "departure": str(add_days(self.today, 1)), "room_type": room_type, "property": self.prop, "include_unready": 1, **asked}
		)
		return {row["name"] for row in rows}

	def test_an_early_check_in_leaves_the_room_a_short_stay_holds(self):
		"""Two rooms. The first is given to a stay from 11:00 to 13:00."""
		room_type, rooms, night, day = self.own_type("EARA", 2)
		booked = self.confirmed(room_type, day, arrival_time="11:00:00", departure_time="13:00:00")
		reservation_service.assign_room(booked, self.line_of(booked)["name"], rooms[0], allow_unready=True)
		guest = self.confirmed(room_type, night, departure=add_days(self.today, 1))
		line = self.line_of(guest)["name"]

		with clock(self.prop, self.today, "09:00"):
			self.assertEqual(self.listed(room_type, exclude_line=line, check_in=1), {rooms[1]})
			self.assertEqual(self.listed(room_type, walk_in=1), {rooms[1]})
			self.assertEqual(self.listed(room_type, exclude_line=line), set(rooms))      # given ahead, for 14:00
			self.turned_down(HospitalityPMSError, "during these hours", stay_service.check_in, guest, line, rooms[0], skip_id_check=True)
			self.assertEqual(stay_service.check_in(guest, line, rooms[1], skip_id_check=True)["room"], rooms[1])
			frappe.db.rollback()
		with clock(self.prop, self.today, "13:00"):                                 # those hours are over
			self.assertEqual(self.listed(room_type, exclude_line=line, check_in=1), set(rooms))
			self.assertEqual(stay_service.check_in(guest, line, rooms[0], skip_id_check=True)["room"], rooms[0])
			frappe.db.rollback()

	def test_the_last_room_is_kept_for_the_short_stay_that_has_none(self):
		"""One room, sold from 11:00 to 13:00 and then for the night. Nobody has been given it yet."""
		room_type, rooms, night, day = self.own_type("EARB", 1)
		booked = self.confirmed(room_type, day, arrival_time="11:00:00", departure_time="13:00:00")
		guest = self.confirmed(room_type, night, departure=add_days(self.today, 1))
		come = (stay_service.check_in, guest, self.line_of(guest)["name"], rooms[0])

		with clock(self.prop, self.today, "09:00"):
			self.turned_down(AvailabilityError, "kept until 14:00", *come, skip_id_check=True)
			given = {"skip_id_check": True, "allow_overbooking": True, "overbooking_reason": "The owner's guest"}
			self.world.fixtures.set_setting("enable_overbooking", 1)
			self.turned_down(AvailabilityError, "kept until 14:00", *come, **given)             # the property's limit is 0
			frappe.db.set_value("Property", self.prop, "overbooking_limit", 1)
			frappe.clear_document_cache("Property", self.prop)
			self.addCleanup(frappe.clear_document_cache, "Property", self.prop)
			with self.assertRaisesRegex(HospitalityPMSError, "reason is required"):
				stay_service.check_in(*come[1:], **{**given, "overbooking_reason": " "})
			stay = stay_service.check_in(*come[1:], **given)["stay"]
			log = frappe.get_all("Reservation Log", filters={"reservation": guest, "reason": "The owner's guest"}, pluck="details")
			self.assertEqual(len(log), 1)
			details = frappe.parse_json(log[0])
			self.assertEqual((details["action"], details["stay"], details["overbooking_rooms"]), ("Early check-in", stay, 1))
			frappe.db.rollback()
			frappe.clear_document_cache("Property", self.prop)

		self.cancelled(booked)
		with clock(self.prop, self.today, "09:00"):
			self.assertEqual(stay_service.check_in(*come[1:], skip_id_check=True)["room"], rooms[0])
			frappe.db.rollback()

	def test_a_walk_in_for_the_night_counts_the_morning(self):
		"""One room, sold from 11:00 to 13:00. A guest at the desk at nine cannot have it before two."""
		room_type, rooms, night, day = self.own_type("EARC", 1)
		self.confirmed(room_type, day, arrival_time="11:00:00", departure_time="13:00:00")
		guest = self.world.fixtures.guest("EarlyWalk")
		frappe.db.commit()
		tomorrow = add_days(self.today, 1)
		walk_in = {"property_name": self.prop, "guest": guest, "departure_date": tomorrow, "room_type": room_type, "room": rooms[0], "rate_plan": night, "allow_unready_room": False}

		with clock(self.prop, self.today, "09:00"):
			self.turned_down(AvailabilityError, "kept until 14:00", self.listed, room_type, walk_in=1)
			self.turned_down(AvailabilityError, "kept until 14:00", walk_in_service.create_walk_in, **walk_in)
			self.assertFalse(frappe.db.exists("Reservation", {"guest": guest}))
		with clock(self.prop, self.today, "13:30"):
			self.assertEqual(self.listed(room_type, walk_in=1), {rooms[0]})
			self.assertEqual(walk_in_service.create_walk_in(**walk_in)["room"], rooms[0])
			frappe.db.rollback()

	def test_a_house_without_short_stays_lets_an_early_guest_in(self):
		"""Two rooms, one still taken by the guest who leaves at noon. No hours are sold, so none are counted."""
		room_type, rooms, night, _day = self.own_type("EARD", 2)
		tomorrow = add_days(self.today, 1)
		self.in_house(self.confirmed(room_type, night, departure=tomorrow), rooms[0])
		self.business_date(tomorrow)
		self.confirmed(room_type, night, arrival=tomorrow, departure=add_days(tomorrow, 1))
		guest = self.confirmed(room_type, night, arrival=tomorrow, departure=add_days(tomorrow, 1))

		with clock(self.prop, tomorrow, "09:00"):
			self.assertEqual(stay_service.check_in(guest, self.line_of(guest)["name"], rooms[1], skip_id_check=True)["room"], rooms[1])
			frappe.db.rollback()

	def test_the_last_morning_lists_the_rooms_free_until_check_out(self):
		"""Three rooms. A guest leaves the first today, the second is kept for tonight, the third is sold from ten."""
		room_type, rooms, night, day = self.own_type("EARE", 3)
		tomorrow = add_days(self.today, 1)
		stay = self.in_house(self.confirmed(room_type, night, departure=tomorrow), rooms[0])
		self.business_date(tomorrow)
		tonight = self.confirmed(room_type, night, arrival=tomorrow, departure=add_days(tomorrow, 1))
		reservation_service.assign_room(tonight, self.line_of(tonight)["name"], rooms[1], allow_unready=True)
		booked = self.confirmed(room_type, day, arrival=tomorrow, arrival_time="10:00:00", departure_time="13:00:00")
		reservation_service.assign_room(booked, self.line_of(booked)["name"], rooms[2], allow_unready=True)
		frappe.db.commit()

		with clock(self.prop, tomorrow, "09:00"):
			self.assertEqual(self.listed(room_type, arrival=str(tomorrow), departure=str(tomorrow), stay=stay), {rooms[1]})
			self.assertEqual(stay_service.change_room(stay, rooms[1], "The shower leaks", allow_unready=True)["to_room"], rooms[1])
			frappe.db.rollback()

	# -- the stay ----------------------------------------------------------------

	def test_check_in_charges_the_day_and_the_audit_leaves_it_alone(self):
		res = self.confirmed(self.pair, self.day_pair)
		line = self.line_of(res)
		result = stay_service.check_in(res, line["name"], self.pair_rooms[0], skip_id_check=True)
		frappe.db.commit()
		stay = frappe.get_doc("Stay", result["stay"])
		self.assertEqual((stay.stay_kind, stay.nights, stay.stay_status), ("Day Use", 0, "In House"))
		charges = frappe.get_all("Folio Charge", filters={"parent": stay.folio, "charge_type": "Day Use"}, fields=["amount", "idempotency_key"])
		self.assertEqual(len(charges), 1)
		self.assertAlmostEqual(flt(charges[0]["amount"]), 60.0)
		self.assertEqual(charges[0]["idempotency_key"], f"short-stay:{stay.name}")
		owed = [s["name"] for s in stay_service.get_stays_for_room_charge(self.prop, self.today)]
		self.assertNotIn(stay.name, owed)
		self.checkout_settles(stay)

	def test_a_short_stay_cannot_be_extended_into_a_night(self):
		res = self.confirmed(self.lone, self.day_lone, arrival_time="09:00:00", departure_time="12:00:00")
		result = stay_service.check_in(res, self.line_of(res)["name"], self.lone_rooms[0], skip_id_check=True)
		frappe.db.commit()
		stay = frappe.get_doc("Stay", result["stay"])
		with self.assertRaises(InvalidStateTransitionError):
			stay_service.extend_stay(stay.name, add_days(self.today, 1))
		frappe.db.rollback()
		line = self.line_of(res)
		self.assertEqual((line["nights"], line["stay_kind"]), (0, "Day Use"))
		self.assertEqual(getdate(frappe.db.get_value("Stay", stay.name, "departure_date")), self.today)
		self.assertEqual(frappe.db.count("Folio Charge", {"parent": stay.folio}), 1)
		self.assertNotIn(stay.name, [s["name"] for s in stay_service.get_stays_for_room_charge(self.prop, self.today)])
		self.checkout_settles(stay)

	def checkout_settles(self, stay):
		folio_service.post_payment(stay.folio, 60, "Cash", idempotency_key=f"test:pay:{stay.name}")
		frappe.db.commit()
		checkout_service.check_out(stay.name)
		frappe.db.commit()
		self.assertEqual(frappe.db.get_value("Stay", stay.name, "stay_status"), "Checked Out")
		self.assertIn(frappe.db.get_value("Guest Folio", stay.folio, "folio_status"), ("Settled", "Closed"))
		self.assertAlmostEqual(flt(frappe.db.get_value("Guest Folio", stay.folio, "balance")), 0.0)

	def test_a_walk_in_can_be_a_day_use(self):
		guest = self.world.fixtures.guest("DayWalk")
		with clock(self.prop, self.today, "10:05"):
			result = walk_in_service.create_walk_in(
				property_name=self.prop,
				guest=guest,
				departure_date=self.today,
				room_type=self.pair,
				room=self.pair_rooms[1],
				rate_plan=self.day_pair,
				arrival_time="10:00:00",
				departure_time="16:00:00",
			)
		frappe.db.commit()
		stay = frappe.get_doc("Stay", result["stay"])
		self.assertEqual((stay.stay_kind, getdate(stay.arrival_date)), ("Day Use", self.today))
		self.assertEqual((str(stay.arrival_time)[:5], str(stay.departure_time)[:5]), ("10:00", "16:00"))
		self.assertEqual(frappe.db.count("Folio Charge", {"parent": stay.folio, "charge_type": "Day Use"}), 1)


class LateHours:
	"""A small hotel of its own that sells blocks of two hours."""

	codes = ()

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.world = NightAuditWorld(*cls.codes, rooms=5)
		cls.world.fixtures.rate_plan(cls.world.property, cls.world.room_type, base_rate=40, code="LH", stay_kind="Hourly", block_hours=2)
		cls.hourly = frappe.get_all("Rate Plan", filters={"property": cls.world.property, "stay_kind": "Hourly"}, pluck="name")[0]
		profile = frappe.get_doc("Posting Profile", cls.world.profile)
		if not any(row.charge_type == "Hourly" for row in profile.charge_items):
			profile.append("charge_items", {"charge_type": "Hourly", "item": cls.world.room_item, "is_active": 1})
			profile.save(ignore_permissions=True)
		frappe.db.commit()

	@classmethod
	def tearDownClass(cls):
		cls.world.teardown()
		frappe.db.commit()
		super().tearDownClass()

	def at(self, day, hours):
		return clock(self.world.property, day, hours)

	def walk_in(self, room, arrival_time, **kwargs):
		result = walk_in_service.create_walk_in(
			**{
				"property_name": self.world.property,
				"guest": self.world.fixtures.guest(f"Late{room[-3:]}"),
				"departure_date": self.world.business_date,
				"room_type": self.world.room_type,
				"room": room,
				"rate_plan": self.hourly,
				"arrival_time": arrival_time,
				**kwargs,
			}
		)
		frappe.db.commit()
		return frappe.get_doc("Stay", result["stay"])

	def late_departures(self, audit):
		return frappe.get_all(
			"Night Audit Exception", filters={"parent": audit, "exception_type": "Unsettled Departure"}, pluck="reference_name"
		)

	def charges(self, stay):
		rows = frappe.get_all("Folio Charge", filters={"parent": stay.folio}, fields=["charge_type", "amount", "business_date"])
		return [(row.charge_type, flt(row.amount), getdate(row.business_date)) for row in rows]

	def check_out(self, stay):
		folio_service.post_payment(stay.folio, 40, "Cash", idempotency_key=f"test:pay:{stay.name}")
		frappe.db.commit()
		checkout_service.check_out(stay.name)
		frappe.db.commit()
		self.assertEqual(frappe.db.get_value("Stay", stay.name, "stay_status"), "Checked Out")
		self.assertAlmostEqual(flt(frappe.db.get_value("Guest Folio", stay.folio, "balance")), 0.0)


class TestAStayPastMidnightAndTheNightAudit(LateHours, IntegrationTestCase):
	"""One stay from 23:00 to 01:00, with the business date closed while the guest is in the room."""

	codes = ("LATE", "LT")

	def test_the_day_closes_around_it(self):
		sold_on = self.world.business_date
		after = add_days(sold_on, 1)
		with self.at(sold_on, "09:00"):
			forgotten = self.walk_in(self.world.rooms[1], "09:00:00")      # its hours end at 11:00
		with self.at(sold_on, "23:00"):
			late = self.walk_in(self.world.rooms[0], "23:00:00")
		self.assertEqual((str(late.arrival_time)[:5], str(late.departure_time)[:4]), ("23:00", "1:00"))

		with self.at(after, "00:30"):
			first = night_audit_service.run_full_audit(self.world.property)["audit"]
		self.assertEqual(self.late_departures(first), [forgotten.name])
		self.charged_once(late, sold_on)

		self.world.set_business_date(after)
		self.charged_once(late, sold_on)
		self.assertNotIn(late.name, [s["name"] for s in stay_service.get_stays_for_room_charge(self.world.property, after)])
		second = night_audit_service.start(self.world.property)
		with self.at(after, "01:30"):
			night_audit_service.review(second)
		self.assertIn(late.name, self.late_departures(second))             # by now it is late

		self.check_out(late)
		self.charged_once(late, sold_on)

	def charged_once(self, stay, sold_on):
		description = frappe.db.get_value("Folio Charge", {"parent": stay.folio}, "description")
		self.assertIn("23:00 to 01:00", description)
		self.assertEqual(self.charges(stay), [("Hourly", 40.0, sold_on)])


class TestWhenTheHoursEnd(LateHours, IntegrationTestCase):
	codes = ("ENDS", "EN")

	def ends(self, stay):
		return stays_api.get_stay(stay.name)["stay"]["ends_at"]

	def test_the_boards_say_when_the_hours_end(self):
		"""The hour is the property's own, the next day when the hours pass midnight."""
		sold_on = self.world.business_date
		after = add_days(sold_on, 1)
		with self.at(sold_on, "23:04"):
			late = self.walk_in(self.world.rooms[2], "23:00:00")
		night = self.world.check_in_guest(3)

		rows = {row["stay"]: row for row in front_office_service.get_in_house_board(self.world.property)["rows"]}
		self.assertTrue(rows[late.name]["ends_at"].startswith(f"{after}T01:00:00"))
		self.assertIsNotNone(datetime.fromisoformat(rows[late.name]["ends_at"]).utcoffset())
		self.assertIsNone(rows[night["stay"]]["ends_at"])
		self.assertEqual(self.ends(late), rows[late.name]["ends_at"])
		self.assertIsNone(stays_api.get_stay(night["stay"])["stay"]["ends_at"])

	def test_a_stay_kept_with_the_business_date_still_ends_when_it_did(self):
		"""Stays sold while the business date was their date are read through their check-in."""
		sold_on = self.world.business_date
		after = add_days(sold_on, 1)
		with self.at(after, "00:31"):
			behind = self.walk_in(self.world.rooms[4], "00:30:00")
		frappe.db.set_value("Stay", behind.name, {"arrival_date": sold_on, "departure_date": sold_on})
		self.assertTrue(self.ends(behind).startswith(f"{after}T02:30:00"))

		with self.at(sold_on, "23:52"):
			ahead = self.walk_in(self.world.rooms[1], "23:50:00")
		frappe.db.set_value("Stay", ahead.name, {"arrival_date": after, "departure_date": after})
		self.assertTrue(self.ends(ahead).startswith(f"{after}T01:50:00"))


class TestEachSideOfTheNightAudit(LateHours, IntegrationTestCase):
	"""Two hours at 40, sold when the calendar and the business date are not on the same day.

	The hotel has five rooms, takes its night guests from 14:00 and sees them off at 12:00.
	"""

	codes = ("SIDE", "SD")

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.evening = cls.world.business_date

	def setUp(self):
		# An evening of its own for each test, further back each time, so no count below meets
		# the stay of another test. Backwards, for the accounts to have a fiscal year open.
		type(self).evening = getdate(add_days(self.evening, -3))
		self.morning = getdate(add_days(self.evening, 1))
		self.world.set_business_date(self.evening)

	def tearDown(self):
		# Whoever is still in a room leaves it, and the room is made up: a sale refuses a room
		# that is occupied or dirty, whatever the date of the stay.
		frappe.db.rollback()
		in_house = {"property": self.world.property, "stay_status": ("in", ("In House", "Due Out"))}
		for stay in frappe.get_all("Stay", filters=in_house, fields=["name", "folio"]):
			due = flt(frappe.db.get_value("Guest Folio", stay.folio, "balance"))
			if due:                                                      # a night is charged by the audit only
				folio_service.post_payment(stay.folio, due, "Cash", idempotency_key=f"test:left:{stay.name}")
			checkout_service.check_out(stay.name)
		for room in self.world.rooms:
			room_service.set_status(room, room_service.HOUSEKEEPING, "Clean", reason="Cleaned")
		frappe.db.commit()

	def free(self, day, start, end):
		"""Rooms of the type free between two hours of a day, in minutes."""
		return short_stay.check_short_availability(self.world.property, self.world.room_type, day, start, end)["min_available"]

	def free_night(self, day):
		figures = get_availability(self.world.property, day, add_days(day, 1), self.world.room_type)
		return figures["room_types"][self.world.room_type]["by_night"][str(day)]["available"]

	def close_the_day(self, day, hours):
		with self.at(day, hours):
			audit = night_audit_service.run_full_audit(self.world.property)["audit"]
			night_audit_service.close(audit)
		frappe.db.commit()
		return audit

	def listed(self, audit, day, hours):
		with self.at(day, hours):
			night_audit_service.review(audit)
		return self.late_departures(audit)

	def sold_at_half_past_midnight(self, room=0):
		with self.at(self.morning, "00:30"):
			return self.walk_in(self.world.rooms[room], "00:30:00")

	# -- before the audit --------------------------------------------------------

	def test_after_midnight_the_hours_count_on_the_new_day(self):
		self.assertEqual(self.free(self.morning, 60, 180), 5)
		stay = self.sold_at_half_past_midnight()

		self.assertEqual((getdate(stay.arrival_date), getdate(stay.departure_date)), (self.morning, self.morning))
		self.assertEqual((str(stay.arrival_time)[:4], str(stay.departure_time)[:4]), ("0:30", "2:30"))
		line = frappe.db.get_value("Reservation Room", {"parent": stay.reservation}, ["arrival_date", "departure_date"])
		self.assertEqual([getdate(day) for day in line], [self.morning, self.morning])

		self.assertEqual(self.free(self.morning, 60, 180), 4)           # 01:00 to 03:00 meets 00:30 to 02:30
		self.assertEqual(self.free(self.morning, 150, 270), 5)          # 02:30 to 04:30 does not
		self.assertEqual(self.free(self.evening, 60, 180), 5)           # nor the small hours of the day before
		self.assertEqual(self.free_night(self.morning), 5)              # and it is over long before 14:00
		self.assertEqual(self.free_night(self.evening), 4)              # a night sold now would begin in that room
		with self.assertRaises(AvailabilityError):
			short_stay.check_short_availability(self.world.property, self.world.room_type, self.morning, 60, 180, 5)
		with self.at(self.morning, "02:20"):
			self.check_out(stay)
		self.assertEqual(self.free_night(self.evening), 5)

	def test_after_midnight_the_room_is_offered_from_the_end_of_the_hours(self):
		stay = self.sold_at_half_past_midnight()

		def offered(arrival_time, departure_time, **asked):
			rooms = get_assignable_rooms(
				self.world.property,
				self.world.room_type,
				self.morning,
				self.morning,
				allow_unready_housekeeping=True,
				arrival_time=arrival_time,
				departure_time=departure_time,
				**asked,
			)
			return {room["name"] for room in rooms}

		self.assertNotIn(stay.room, offered("01:00:00", "03:00:00"))
		self.assertIn(stay.room, offered("02:30:00", "04:30:00"))
		self.assertNotIn(stay.room, offered("02:30:00", "04:30:00", taken_now=True))      # the guest has not left yet

	def test_a_guest_who_changes_room_is_offered_the_rooms_of_the_same_hours(self):
		"""In the first room from 00:30 to 02:30. The second is booked for 01:00, the third for 03:00."""
		stay = self.sold_at_half_past_midnight()
		for room, start in ((1, "01:00:00"), (2, "03:00:00")):
			booking = frappe.get_doc(
				{
					"doctype": "Reservation", "property": self.world.property, "reservation_status": "Draft", "reservation_type": "Individual",
					"guest": self.world.fixtures.guest(f"Next{room}"), "arrival_date": self.morning, "departure_date": self.morning,
					"rooms": [
						{
							"room_type": self.world.room_type, "rooms": 1, "adults": 1, "rate_plan": self.hourly,
							"arrival_date": self.morning, "departure_date": self.morning, "arrival_time": start,
						}
					],
				}
			).insert(ignore_permissions=True)
			self.world.fixtures.track_fresh("Reservation", booking.name, {"Reservation Log": "reservation"})
			reservation_service.confirm(booking.name)
			reservation_service.assign_room(booking.name, booking.rooms[0].name, self.world.rooms[room])
			self.addCleanup(self.cancelled, booking.name)
		frappe.db.commit()

		with self.at(self.morning, "00:45"):                                # the screen asks from the business date
			rows = availability_api.assignable_rooms(
				str(self.evening), str(self.morning), self.world.room_type, self.world.property, include_unready=1, stay=stay.name
			)
		self.assertEqual([row["name"] for row in rows], [self.world.rooms[room] for room in (2, 3, 4)])

	def cancelled(self, reservation):
		reservation_service.cancel(reservation, reason="Test")
		frappe.db.commit()

	def test_after_midnight_the_money_is_on_the_day_still_open(self):
		stay = self.sold_at_half_past_midnight()
		self.assertEqual(self.charges(stay), [("Hourly", 40.0, self.evening)])

		_columns, rows = occupancy_and_revenue.execute(
			{"property": self.world.property, "from_date": self.evening, "to_date": self.morning}
		)
		revenue = {row["business_date"]: row["total_revenue"] for row in rows}
		self.assertEqual((revenue[str(self.evening)], revenue[str(self.morning)]), (40.0, 0.0))

	def test_the_price_shown_is_the_new_days(self):
		with self.at(self.morning, "00:30"):
			quote = reservations_api.quote(
				self.world.room_type,
				str(self.evening),
				str(self.evening),
				property=self.world.property,
				rate_plan=self.hourly,
				arrival_time="00:30",
				walk_in=1,
			)
		self.assertEqual([line["rate_date"] for line in quote["lines"]], [str(self.morning)])
		self.assertEqual((flt(quote["total_amount"]), quote["departure_time"][:5]), (40.0, "02:30"))

	def test_the_audit_calls_it_late_once_its_hours_have_ended(self):
		stay = self.sold_at_half_past_midnight()
		rows = {row["stay"]: row for row in front_office_service.get_in_house_board(self.world.property)["rows"]}
		self.assertTrue(rows[stay.name]["ends_at"].startswith(f"{self.morning}T02:30:00"))

		audit = night_audit_service.start(self.world.property)
		self.assertNotIn(stay.name, self.listed(audit, self.morning, "01:00"))
		self.assertNotIn(stay.name, self.listed(audit, self.morning, "02:29"))
		self.assertIn(stay.name, self.listed(audit, self.morning, "02:31"))
		description = frappe.db.get_value("Night Audit Exception", {"parent": audit, "reference_name": stay.name}, "description")
		self.assertIn(f"{self.morning} 02:30", description)

	def test_the_day_closes_while_the_guest_is_in_the_room(self):
		stay = self.sold_at_half_past_midnight()
		audit = self.close_the_day(self.morning, "01:00")
		self.assertEqual(self.late_departures(audit), [])
		self.assertEqual(self.world.business_date, self.morning)
		self.assertEqual(frappe.db.get_value("Stay", stay.name, "stay_status"), "Due Out")
		self.assertEqual(self.free(self.morning, 60, 180), 4)

		with self.at(self.morning, "02:20"):
			self.check_out(stay)
		self.assertEqual(self.charges(stay), [("Hourly", 40.0, self.evening)])
		self.assertEqual(self.free(self.morning, 60, 180), 5)

		second = self.close_the_day(self.morning, "23:30")
		self.assertEqual(self.late_departures(second), [])
		self.assertEqual(self.charges(stay), [("Hourly", 40.0, self.evening)])

	def test_a_guest_who_left_before_the_audit_leaves_nothing_to_it(self):
		stay = self.sold_at_half_past_midnight()
		with self.at(self.morning, "02:20"):
			self.check_out(stay)
		audit = self.close_the_day(self.morning, "03:00")
		self.assertEqual(self.late_departures(audit), [])
		self.assertEqual(self.world.business_date, self.morning)
		self.assertEqual(self.charges(stay), [("Hourly", 40.0, self.evening)])

	def test_the_same_room_is_sold_again_when_the_guest_has_left(self):
		first = self.sold_at_half_past_midnight()
		with self.at(self.morning, "02:40"):
			with self.assertRaises(AvailabilityError):
				self.walk_in(first.room, "02:40:00")                    # the guest is over the hour, and still in
			frappe.db.rollback()
			self.check_out(first)
			room_service.set_status(first.room, room_service.HOUSEKEEPING, "Clean", reason="Cleaned")
			second = self.walk_in(first.room, "02:40:00")
		self.assertEqual((getdate(second.arrival_date), str(second.departure_time)[:4]), (self.morning, "4:40"))
		self.assertEqual(self.charges(second), [("Hourly", 40.0, self.evening)])
		self.assertEqual(self.free(self.morning, 180, 240), 4)          # 03:00 to 04:00

	# -- after an audit done early -----------------------------------------------

	def test_before_midnight_the_hours_count_on_the_evening_they_are_sold(self):
		self.close_the_day(self.evening, "23:40")
		self.assertEqual(self.world.business_date, self.morning)
		with self.at(self.evening, "23:50"):
			stay = self.walk_in(self.world.rooms[0], "23:50:00")

		self.assertEqual((getdate(stay.arrival_date), getdate(stay.departure_date)), (self.evening, self.evening))
		self.assertEqual((str(stay.arrival_time)[:5], str(stay.departure_time)[:4]), ("23:50", "1:50"))
		self.assertEqual(self.charges(stay), [("Hourly", 40.0, self.morning)])
		self.assertEqual((self.free_night(self.evening), self.free_night(self.morning)), (4, 5))
		self.assertEqual(self.free(self.morning, 0, 60), 4)             # its last hours are the new day's
		self.assertEqual(self.free(self.morning, 110, 230), 5)          # 01:50 to 03:50
		self.assertEqual(self.free(self.morning, 1430, 1550), 5)        # 23:50 the next evening

		audit = night_audit_service.start(self.world.property)
		self.assertNotIn(stay.name, self.listed(audit, self.morning, "01:49"))
		self.assertIn(stay.name, self.listed(audit, self.morning, "01:51"))

	def test_the_card_opens_the_door_until_the_hours_end(self):
		self.world.set_business_date(self.morning)
		with self.at(self.evening, "23:50"):
			stay = self.walk_in(self.world.rooms[0], "23:50:00")
		zone = ZoneInfo(frappe.db.get_value("Property", self.world.property, "time_zone"))
		ends = datetime.fromisoformat(f"{self.morning} 01:50").replace(tzinfo=zone)
		self.assertEqual(
			hardware_service._default_valid_until(stay),
			ends.astimezone(ZoneInfo(get_system_timezone())).replace(tzinfo=None),
		)

	# -- around midnight, and what does not change -------------------------------

	def test_a_form_filled_on_the_other_side_of_midnight(self):
		with self.at(self.morning, "00:01"):
			before = self.walk_in(self.world.rooms[0], "23:58:00")
		self.assertEqual(getdate(before.arrival_date), self.evening)
		with self.at(self.evening, "23:55"):
			after = self.walk_in(self.world.rooms[1], "00:00:00")
		self.assertEqual(getdate(after.arrival_date), self.morning)
		for stay in (before, after):
			self.assertEqual(self.charges(stay), [("Hourly", 40.0, self.evening)])

	def test_the_hours_of_tomorrow_morning_are_a_booking(self):
		with self.at(self.evening, "20:00"), self.assertRaises(InvalidStateTransitionError):
			self.walk_in(self.world.rooms[0], "07:00:00")
		frappe.db.rollback()

	def test_a_night_sold_after_midnight_is_still_the_night_of_the_open_day(self):
		with self.at(self.morning, "00:30"):
			stay = self.walk_in(self.world.rooms[0], None, rate_plan=self.world.rate_plan, departure_date=self.morning)
			self.assertEqual((getdate(stay.arrival_date), getdate(stay.departure_date), stay.nights), (self.evening, self.morning, 1))
			with self.assertRaises(HospitalityPMSError):
				self.walk_in(self.world.rooms[1], "00:30:00", departure_date=self.morning)      # hours do not sell nights
		frappe.db.rollback()
