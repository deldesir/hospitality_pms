"""A room asked for from outside: what the caller is told, and what the reception does.

What is defended here: a request holds nothing and creates nothing until the reception says
yes; it then takes its room under the lock every booking takes, so the last room is given
once; it expires at its hour with or without the scheduler; the guest can give it up before
the answer and after it; every refusal has its code; and the caller's key opens its calls on
one property, never a guest, a folio or another number's request.

The hotel
---------
One room of the kind ONE and two of the kind TWO. A night costs 100, a moment of two hours
40. The channel keeps the settings it is created with: ten minutes to answer a moment and
thirty a night, a room held thirty minutes, a night until 20:00, the desk from 07:00 to
22:00. The property's clock is five and a half hours ahead of UTC and the clock of each test
is set by hand, so every expected hour below is worked out on paper.
"""

from contextlib import contextmanager
from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, flt, get_datetime, get_system_timezone, getdate, nowdate
from frappe.utils.password import get_decrypted_password

from hospitality_pms.api import booking_requests as desk_api
from hospitality_pms.api import outside_bookings
from hospitality_pms.api import properties as properties_api
from hospitality_pms.services import booking_callers, booking_offer
from hospitality_pms.services import booking_requests as service
from hospitality_pms.services import channel as channel_service
from hospitality_pms.services import durability
from hospitality_pms.services import folio as folio_service
from hospitality_pms.services import night_audit as night_audit_service
from hospitality_pms.services import reservations as reservation_service
from hospitality_pms.services import stays as stay_service
from hospitality_pms.services.availability import get_availability
from hospitality_pms.services.exceptions import (
	AvailabilityError,
	ConfigurationError,
	InvalidStateTransitionError,
	PropertyAccessError,
)
from hospitality_pms.services.short_stay import check_short_availability
from hospitality_pms.tests.concurrency import Worker, assert_all_ran, run_workers
from hospitality_pms.tests.fixtures import Fixtures
from hospitality_pms.tests.night_audit_world import NightAuditWorld

ZONE = "Asia/Kolkata"
MARIE = "15550001111"
PAUL = "15550002222"
REQUEST = "Channel Reservation"


def make_channel(fixtures, property_name: str, code: str, **settings) -> str:
	doc = frappe.get_doc(
		{
			"doctype": "Booking Channel",
			"channel_code": code,
			"channel_name": f"Requests {code}",
			"property": property_name,
			"channel_type": "Website",
			"provider": "Other",
			"is_active": 1,
			"takes_requests": 1,
			**settings,
		}
	).insert(ignore_permissions=True)
	return fixtures.track("Booking Channel", doc.name)


@contextmanager
def clock(property_name: str, day, hours: str):
	"""Set the wall clock of the property, the way every service reads it."""
	zone = ZoneInfo(frappe.db.get_value("Property", property_name, "time_zone"))
	local = datetime.fromisoformat(f"{getdate(day)} {hours}").replace(tzinfo=zone)
	stored = local.astimezone(ZoneInfo(get_system_timezone())).replace(tzinfo=None)
	with (
		patch("hospitality_pms.services.property.now_datetime", return_value=stored),
		patch("hospitality_pms.services.booking_requests.now_datetime", return_value=stored),
		patch("hospitality_pms.services.stays.now_datetime", return_value=stored),
	):
		yield


class RequestsCase(IntegrationTestCase):
	"""One small hotel and the channel of its messaging line."""

	tag = "RQST"

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.day = getdate(nowdate())
		cls.fixtures = fx = Fixtures(cls.tag)
		cls.prop = fx.property("RQ", time_zone=ZONE, phone="+15550009999", require_id_at_check_in=0)
		cls.one = fx.room_type(cls.prop, "ONE")
		cls.two = fx.room_type(cls.prop, "TWO")
		fx.rooms(cls.prop, cls.one, count=1)
		fx.rooms(cls.prop, cls.two, count=2)
		for room_type, code in ((cls.one, "1"), (cls.two, "2")):
			fx.rate_plan(cls.prop, room_type, base_rate=100, code=f"N{code}")
			fx.rate_plan(cls.prop, room_type, base_rate=40, code=f"H{code}", stay_kind="Hourly", block_hours=2)
		cls.channel_name = make_channel(fx, cls.prop, f"LINE-{cls.tag}")
		frappe.db.commit()

	@classmethod
	def tearDownClass(cls):
		cls.fixtures.teardown()
		super().tearDownClass()

	def setUp(self):
		self.sent = 0
		self.fixtures.reset_property_records(self.prop, (REQUEST, "Reservation Log", "Reservation"))

	def tearDown(self):
		frappe.db.rollback()
		for guest in frappe.get_all("Guest", filters={"mobile_no": ("in", (f"+{MARIE}", f"+{PAUL}"))}, pluck="name"):
			self.fixtures.track("Guest", guest)

	# -- helpers ----------------------------------------------------------

	@property
	def channel(self):
		return frappe.get_cached_doc("Booking Channel", self.channel_name)

	def at(self, hours: str, day=None):
		return clock(self.prop, day or self.day, hours)

	def ask(self, number=MARIE, *, kind="night", room=None, day=None, **values):
		"""Send a request as a caller does, with the values of a quote."""
		self.sent += 1
		values = {
			"key": f"test-{self.sent}",
			"number": number,
			"kind": kind,
			"day": str(day or self.day),
			"room": room or self.one,
			"language": "fr",
			**({"start": "18:00", "total": 40} if kind == "moment" else {"nights": 1, "total": 100, "name": "Marie Test"}),
			**values,
		}
		return service.request(self.channel, **values)

	def told(self, day, hours: str) -> str:
		return f"{getdate(day)}T{hours}:00+05:30"

	def row(self, answer) -> str:
		return frappe.db.get_value(REQUEST, {"channel_reservation_id": answer["code"], "request_state": ("!=", "")}, "name")

	def status(self, answer, number=MARIE, **values):
		return service.status(self.channel, code=answer["code"], number=number, **values)

	def reservations(self) -> list:
		return frappe.get_all(
			"Reservation",
			filters={"property": self.prop},
			fields=["name", "reservation_status", "reservation_type", "external_reference", "guest_name", "total_amount"],
		)


class TestANightAndAMoment(RequestsCase):
	def test_a_night_from_the_question_to_the_reservation(self):
		with self.at("17:00"):
			quote = booking_offer.quote(self.channel, kind="night", day="aswè a", nights="1", language="fr")
			self.assertEqual((quote["day"], quote["departure_day"]), (str(self.day), str(add_days(self.day, 1))))
			self.assertEqual((quote["nights"], quote["departure_hour"]), (1, "12:00"))
			self.assertEqual([(room["code"], room["total"], room["free"]) for room in quote["rooms"]], [(self.one, 100, 1), (self.two, 100, 1)])

			guests = frappe.db.count("Guest")
			answer = self.ask()
			self.assertEqual((answer["state"], answer["total"]), ("waiting", 100))
			self.assertEqual(answer["answer_due_by"], self.told(self.day, "17:30"))
			# nothing is held, and nobody exists yet
			self.assertEqual(self.reservations(), [])
			self.assertEqual(frappe.db.count("Guest"), guests)
			self.assertEqual(get_availability(self.prop, self.day, add_days(self.day, 1), self.one)["room_types"][self.one]["min_available"], 1)

		with self.at("17:20"):
			self.assertEqual(service.confirm(self.row(answer))["state"], "confirmed")
			told = self.status(answer)
			self.assertEqual((told["state"], told["price_changed"]), ("confirmed", 0))
			self.assertEqual(told["held_until"], self.told(self.day, "20:00"))
		(reservation,) = self.reservations()
		self.assertEqual((reservation.reservation_status, reservation.reservation_type), ("Confirmed", "Direct Website"))
		self.assertEqual((reservation.external_reference, reservation.guest_name), (answer["code"], "Marie Test"))
		self.assertEqual(flt(reservation.total_amount), 100)
		self.assertEqual(get_availability(self.prop, self.day, add_days(self.day, 1), self.one)["room_types"][self.one]["min_available"], 0)

	def test_a_moment_from_the_question_to_the_reservation(self):
		with self.at("17:00"):
			# six in the morning is gone, so "6è" is six in the evening
			quote = booking_offer.quote(self.channel, kind="moment", day="jodi a", hour="6è")
			self.assertEqual((quote["start"], quote["end"], quote["ends_next_day"]), ("18:00", "20:00", 0))
			answer = self.ask(kind="moment")                        # and no name
			self.assertEqual((answer["state"], answer["total"]), ("waiting", 40))
			self.assertEqual(answer["answer_due_by"], self.told(self.day, "17:10"))
		with self.at("17:05"):
			service.confirm(self.row(answer))
			self.assertEqual(self.status(answer)["held_until"], self.told(self.day, "18:30"))
		(reservation,) = self.reservations()
		self.assertIn(answer["code"], reservation.guest_name)
		line = frappe.get_doc("Reservation", reservation.name).rooms[0]
		self.assertEqual((str(line.arrival_time), str(line.departure_time), line.stay_kind), ("18:00:00", "20:00:00", "Hourly"))
		with self.assertRaises(AvailabilityError):
			check_short_availability(self.prop, self.one, self.day, 19 * 60, 21 * 60)

	def test_a_moment_confirmed_after_its_start_is_held_from_the_answer(self):
		with self.at("18:04"):
			answer = self.ask(kind="moment")
			self.assertEqual(answer["answer_due_by"], self.told(self.day, "18:14"))
		with self.at("18:10"):
			service.confirm(self.row(answer))
			self.assertEqual(self.status(answer)["held_until"], self.told(self.day, "18:40"))

	def test_a_night_needs_a_name_and_a_moment_does_not(self):
		with self.at("17:00"):
			self.assertEqual(self.ask(name=None), {"error": "invalid", "field": "name"})
			self.assertEqual(self.ask(name="non"), {"error": "invalid", "field": "name"})
			self.assertEqual(self.ask(kind="moment", name=None)["state"], "waiting")

	def test_declined(self):
		for number, kind in ((MARIE, "night"), (PAUL, "moment")):
			with self.subTest(kind), self.at("17:00"):
				answer = self.ask(number, kind=kind)
				self.assertEqual(service.decline(self.row(answer)), {"state": "declined"})
				told = self.status(answer, number)
				self.assertEqual((told["state"], told["reason"]), ("declined", None))
				self.assertEqual(service.confirm(self.row(answer))["error"], "already_answered")
		self.assertEqual(self.reservations(), [])

	def test_expired_at_its_minute_without_the_scheduler(self):
		# one after the other, so that the first is over when the second is counted
		for number, kind, asked, last, due in (
			(PAUL, "moment", "17:00", "17:09:59", "17:10"),
			(MARIE, "night", "17:10", "17:39:59", "17:40"),
		):
			with self.subTest(kind):
				with self.at(asked):
					answer = self.ask(number, kind=kind)
				with self.at(last):
					self.assertEqual(self.status(answer, number)["state"], "waiting")
				with self.at(due):
					self.assertEqual(self.status(answer, number)["state"], "expired")
					self.assertEqual(service.confirm(self.row(answer)), {"error": "expired", "state": "expired"})
					self.assertEqual(service.decline(self.row(answer))["error"], "expired")
					self.assertEqual(service.get_pending(self.prop)["count"], 0)
		self.assertEqual(self.reservations(), [])
		self.assertEqual(frappe.db.count(REQUEST, {"property": self.prop, "request_state": "Waiting"}), 2)
		with self.at("18:00"):
			self.assertEqual(service.expire_due(self.prop), 2)
		self.assertEqual(frappe.db.count(REQUEST, {"property": self.prop, "request_state": "Expired"}), 2)

	def test_cancelled_before_the_answer(self):
		for number, kind in ((MARIE, "night"), (PAUL, "moment")):
			with self.subTest(kind), self.at("17:00"):
				answer = self.ask(number, kind=kind)
				self.assertEqual(service.cancel(self.channel, code=answer["code"], number=number)["state"], "cancelled")
				self.assertEqual(self.status(answer, number)["state"], "cancelled")
				self.assertEqual(service.confirm(self.row(answer))["error"], "already_answered")
				# asked twice, it is still cancelled
				self.assertEqual(service.cancel(self.channel, code=answer["code"], number=number)["state"], "cancelled")

	def test_cancelled_after_the_answer_by_a_guest_without_a_session(self):
		for number, kind in ((MARIE, "night"), (PAUL, "moment")):
			with self.subTest(kind), self.at("17:00"):
				answer = self.ask(number, kind=kind, room=self.one)
				reservation = service.confirm(self.row(answer))["reservation"]
				self.addCleanup(frappe.set_user, "Administrator")
				frappe.set_user("Guest")
				self.assertEqual(service.cancel(self.channel, code=answer["code"], number=number)["state"], "cancelled")
				frappe.set_user("Administrator")
				self.assertEqual(frappe.db.get_value("Reservation", reservation, "reservation_status"), "Cancelled")
				self.assertEqual(self.status(answer, number)["state"], "cancelled")
				# the room is on sale again, or the next kind of stay could not have been confirmed
				self.assertTrue(booking_offer.is_free(self.prop, self.one, "Night", self.day, None, None, 1))

	def test_a_booking_with_a_deposit_is_cancelled_by_a_person(self):
		with self.at("17:00"):
			answer = self.ask()
			reservation = service.confirm(self.row(answer))["reservation"]
			frappe.db.set_value("Reservation", reservation, "deposit_received", 20)
			self.assertEqual(service.cancel(self.channel, code=answer["code"], number=MARIE), {"error": "too_late"})
			self.assertEqual(self.status(answer)["state"], "confirmed")


class TestTheLastRoom(RequestsCase):
	tag = "RQLR"

	def test_two_requests_for_it_give_one_yes_and_one_refusal(self):
		with self.at("17:00"):
			first, second = self.ask(MARIE), self.ask(PAUL)
			self.assertEqual((first["state"], second["state"]), ("waiting", "waiting"))
			self.assertEqual(service.confirm(self.row(second))["state"], "confirmed")
			self.assertEqual(service.confirm(self.row(first)), {"error": "none_free", "state": "declined"})
			told = self.status(first)
			self.assertEqual((told["state"], told["reason"]), ("declined", "none_free"))
			self.assertEqual(len(self.reservations()), 1)

	def test_two_receptionists_at_the_same_instant(self):
		"""Two processes, two transactions: the second reads the room the first has just taken."""
		with self.at("17:00"):
			rows = [self.row(self.ask(MARIE)), self.row(self.ask(PAUL))]
		# the workers read the real clock, so the answers are due tomorrow by it
		for name in rows:
			frappe.db.set_value(REQUEST, name, "answer_due_by", add_days(get_datetime(nowdate()), 2))
		frappe.db.commit()
		results = run_workers(
			[
				Worker("hospitality_pms.tests.test_booking_requests._confirm_worker", {"name": name, "me": me, "other": 1 - me})
				for me, name in enumerate(rows)
			]
		)
		assert_all_ran(results)
		states = sorted(result["result"]["state"] for result in results)
		self.assertEqual(states, ["confirmed", "declined"])
		self.assertEqual([row.reservation_status for row in self.reservations()], ["Confirmed"])
		self.assertEqual(
			sorted(frappe.get_all(REQUEST, filters={"name": ("in", rows)}, pluck="request_state")), ["Confirmed", "Declined"]
		)


def _confirm_worker(barrier, name: str, me: int, other: int) -> dict:
	frappe.db.get_value(REQUEST, name, "name")          # opens this transaction's view
	barrier.signal(f"ready-{me}")
	barrier.wait(f"ready-{other}")
	answer = service.confirm(name)
	frappe.db.commit()
	return answer


class TestRefusalsHaveACode(RequestsCase):
	tag = "RQRC"

	def set_price(self, amount):
		plan = f"{self.prop}-H1"
		row = frappe.db.get_value("Rate Plan Room Type", {"parent": plan}, "name")
		frappe.db.set_value("Rate Plan Room Type", row, "base_rate", amount)

	def test_a_price_changed_before_the_request(self):
		with self.at("17:00"):
			self.assertEqual(
				self.ask(kind="moment", total=35),
				{"error": "price_changed", "total": 40, "currency": frappe.db.get_value("Property", self.prop, "currency")},
			)
			self.assertEqual(frappe.db.count(REQUEST, {"property": self.prop}), 0)

	def test_a_price_changed_before_the_answer_is_never_silent(self):
		with self.at("17:00"):
			answer = self.ask(kind="moment")
			self.set_price(50)
			refused = service.confirm(self.row(answer))
			self.assertEqual((refused["error"], refused["total"], refused["shown_total"]), ("price_changed", 50, 40))
			self.assertEqual((self.status(answer)["state"], self.reservations()), ("waiting", []))
			self.assertEqual(service.confirm(self.row(answer), accepted_total=50)["state"], "confirmed")
			told = self.status(answer)
			self.assertEqual((told["total"], told["shown_total"], told["price_changed"]), (50, 40, 1))

	def test_the_same_request_twice_is_one(self):
		with self.at("17:00"):
			first = self.ask(key="lost-answer")
			again = self.ask(key="lost-answer")
			self.assertEqual(again["code"], first["code"])
			self.assertEqual(frappe.db.count(REQUEST, {"property": self.prop}), 1)
			# the key of one number is of no use to another
			self.assertEqual(self.ask(PAUL, key="lost-answer"), {"error": "invalid", "field": "key"})

	def test_one_open_request_per_number(self):
		with self.at("17:00"):
			first = self.ask()
			second = self.ask(kind="moment", room=self.two)
			self.assertEqual((second["error"], second["request"]["code"]), ("open_request_exists", first["code"]))
			service.confirm(self.row(first))
			self.assertEqual(self.ask(kind="moment", room=self.two)["error"], "open_request_exists")
			self.assertEqual(self.ask(PAUL, room=self.two)["state"], "waiting")

	def test_a_daily_limit(self):
		with self.at("17:00"):
			for _time in range(5):
				answer = self.ask()
				service.cancel(self.channel, code=answer["code"], number=MARIE)
			self.assertEqual(self.ask(), {"error": "call_only"})
			self.assertEqual(service.hello(self.channel, number=MARIE)["number"]["standing"], "call_only")
			self.assertEqual(self.ask(PAUL)["state"], "waiting")
		with self.at("17:01", add_days(self.day, 1)):
			self.assertEqual(self.ask(day=add_days(self.day, 1))["state"], "waiting")

	def test_a_number_that_must_call(self):
		with self.at("17:00"):
			answer = self.ask()
			service.decline(self.row(answer))
			service.set_call_only(self.row(answer), True)
			self.assertEqual(self.ask(), {"error": "call_only"})
			self.assertEqual(service.message(self.channel, number=MARIE, text="Bonjour"), {"error": "call_only"})
			self.assertEqual([row["number"] for row in service.get_board(self.prop)["call_only"]], [f"+{MARIE}"])
			service.set_call_only(self.row(answer), False)
			self.assertEqual(self.ask()["state"], "waiting")

	def test_days_and_hours_out_of_reach(self):
		with self.at("17:00"):
			# hotels answer for thirty days and seven nights unless the channel says otherwise
			self.assertEqual(self.ask(day=add_days(self.day, 31)), {"error": "too_far"})
			self.assertEqual(self.ask(day=add_days(self.day, 30))["state"], "waiting")
			self.assertEqual(self.ask(PAUL, nights=8, total=800), {"error": "too_long"})
			self.assertEqual(self.ask(PAUL, day=add_days(self.day, -1)), {"error": "past"})
			self.assertEqual(self.ask(PAUL, kind="moment", start="16:29"), {"error": "past"})
			# a quote read half an hour ago is still good
			self.assertEqual(self.ask(PAUL, kind="moment", start="16:30", room=self.two)["state"], "waiting")

	def test_no_room_free(self):
		with self.at("17:00"):
			service.confirm(self.row(self.ask(kind="moment", start="18:00")))
			self.assertEqual(self.ask(PAUL, kind="moment", start="19:00"), {"error": "none_free"})
			quote = booking_offer.quote(self.channel, kind="moment", day="jodi a", hour="19h")
			self.assertEqual([(room["code"], room["free"]) for room in quote["rooms"]], [(self.one, 0), (self.two, 1)])

	def test_a_kind_of_stay_the_hotel_does_not_sell(self):
		plans = [f"{self.prop}-H1", f"{self.prop}-H2"]
		frappe.db.set_value("Rate Plan", {"name": ("in", plans)}, "is_active", 0)
		with self.at("17:00"):
			self.assertEqual(booking_offer.quote(self.channel, kind="moment", day="now"), {"error": "closed"})
			self.assertEqual(self.ask(kind="moment"), {"error": "closed"})

	def test_what_a_quote_still_needs(self):
		with self.at("17:00"):
			tomorrow = str(add_days(self.day, 1))
			ask = lambda **values: booking_offer.quote(self.channel, kind="moment", **values)  # noqa: E731
			self.assertEqual(ask(), {"need": "day"})
			self.assertEqual(ask(day="demen"), {"need": "hour", "day": tomorrow})
			self.assertEqual(
				ask(day="demen 8è"),
				{"need": "morning_or_evening", "day": tomorrow, "readings": {"morning": "08:00", "evening": "20:00"}},
			)
			self.assertEqual(ask(day="demen", hour="8è", part="evening")["start"], "20:00")
			self.assertEqual(ask(day="chanm"), {"error": "unclear", "part": "day"})


class TestTheHoursOfTheDesk(RequestsCase):
	tag = "RQDH"

	def test_a_request_sent_in_the_night_is_due_in_the_morning(self):
		with self.at("03:00"):
			night = self.ask()
			self.assertEqual(night["answer_due_by"], self.told(self.day, "07:30"))
			self.assertEqual(service.hello(self.channel, number=MARIE)["desk"], {"answering": 0, "from": "07:00", "until": "22:00"})
		with self.at("22:00"):
			evening = self.ask(PAUL, day=add_days(self.day, 2), room=self.two)
			self.assertEqual(evening["answer_due_by"], self.told(add_days(self.day, 1), "07:30"))

	def test_a_yes_that_would_come_too_late_is_not_waited_for(self):
		with self.at("22:15"):
			moment = self.ask(kind="moment", start="22:15")
			self.assertEqual(moment["answer_due_by"], self.told(self.day, "22:45"))


class TestTheReception(RequestsCase):
	tag = "RQRP"

	def test_a_guest_who_does_not_come(self):
		with self.at("17:00"):
			answer = self.ask(kind="moment")
			name = self.row(answer)
			service.confirm(name)
		with self.at("18:29"):
			self.assertEqual(service.get_board(self.prop)["late"], [])
			self.assertEqual(service.release(name)["error"], "still_held")
		with self.at("18:42"):
			(late,) = service.get_board(self.prop)["late"]
			self.assertEqual((late["code"], late["minutes_late"]), (answer["code"], 12))
			self.assertEqual(service.get_pending(self.prop)["late"], 1)
			# late, and still the guest's until somebody gives the room back
			self.assertEqual(self.status(answer)["state"], "confirmed")
			self.assertEqual(service.release(name), {"state": "released"})
			self.assertEqual(service.get_board(self.prop)["late"], [])
			self.assertEqual(self.status(answer)["state"], "released")
		self.assertEqual([row.reservation_status for row in self.reservations()], ["Cancelled"])
		with self.at("19:00"):
			# the guest writes again and learns it, once
			self.assertEqual(service.hello(self.channel, number=MARIE)["number"]["open"]["state"], "released")
			self.status(answer, shown="released")
			self.assertIsNone(service.hello(self.channel, number=MARIE)["number"]["open"])

	def test_the_board_and_the_signal(self):
		with self.at("17:00"):
			night, moment = self.ask(MARIE), self.ask(PAUL, kind="moment")
			board = service.get_board(self.prop)
			# the one due first comes first: 17:10 before 17:30
			self.assertEqual([row["code"] for row in board["waiting"]], [moment["code"], night["code"]])
			self.assertEqual([row["minutes_left"] for row in board["waiting"]], [10, 30])
			self.assertEqual(board["waiting"][1]["number"], f"+{MARIE}")
			pending = service.get_pending(self.prop)
			self.assertEqual((pending["count"], pending["waiting"]), (2, 2))
			self.assertIn(pending["newest"]["code"], (night["code"], moment["code"]))

	def test_a_message_waits_until_it_is_dealt_with(self):
		with self.at("17:00"):
			answer = self.ask()
			send = lambda text: service.message(self.channel, number=MARIE, text=text, code=answer["code"])  # noqa: E731
			self.assertEqual(send("Èske gen pakin?"), {"received": 1})
			self.assertEqual(send("Èske gen pakin?"), {"received": 1})
			(row,) = service.get_board(self.prop)["messages"]
			self.assertEqual((row["message"], row["code"], row["guest_name"]), ("Èske gen pakin?", answer["code"], "Marie Test"))
			service.close_message(row["name"])
			self.assertEqual(service.get_board(self.prop)["messages"], [])
			for text in ("a", "b", "c", "d"):
				send(text)
			self.assertEqual(send("e"), {"error": "too_many"})

	def test_a_receptionist_answers_for_her_own_hotel(self):
		other = self.fixtures.property("RX")
		clerk = self.fixtures.user("rq-clerk", ["Front Office Agent"], properties=[self.prop])
		stranger = self.fixtures.user("rq-stranger", ["Front Office Agent"], properties=[other])
		housekeeper = self.fixtures.user("rq-hk", ["Room Attendant"], properties=[self.prop])
		self.addCleanup(frappe.set_user, "Administrator")
		with self.at("17:00"):
			name = self.row(self.ask())
			frappe.set_user(stranger)
			with self.assertRaises(PropertyAccessError):
				desk_api.confirm(name)
			frappe.set_user(housekeeper)
			with self.assertRaises(frappe.ValidationError):
				desk_api.board(self.prop)
			frappe.set_user(clerk)
			self.assertEqual(len(desk_api.board(self.prop)["waiting"]), 1)
			self.assertEqual(desk_api.confirm(name)["state"], "confirmed")
			frappe.set_user("Administrator")
			self.assertEqual(frappe.db.get_value(REQUEST, name, "answered_by"), clerk)


class TestTheNameOnAButton(IntegrationTestCase):
	def short(self, language, **names):
		return booking_offer.labels(frappe._dict(code="AC", **names), language)["short_label"]

	def test_it_is_made_from_the_name_in_each_language(self):
		names = {"label": "Deluxe AC", "label_ht": "Chanm klimatize", "label_fr": "Chambre climatisée"}
		self.assertEqual(self.short("ht", **names), "Klimatize")
		self.assertEqual(self.short("fr", **names), "Climatisée")
		self.assertEqual(self.short(None, **names), "Deluxe AC")
		self.assertEqual(booking_offer.labels(frappe._dict(code="AC", **names), "fr")["label"], "Chambre climatisée")

	def test_the_one_the_hotel_wrote_serves_both_languages(self):
		names = {"label": "Deluxe AC", "label_ht": "Chanm klimatize", "label_fr": "Chambre climatisée", "short_label": "Klim"}
		self.assertEqual((self.short("ht", **names), self.short("fr", **names)), ("Klim", "Klim"))

	def test_only_the_word_room_is_taken_away_and_ten_characters_are_left(self):
		for name, short in (
			("Chanm ak de kabann", "Ak de kaba"),
			("Chambre", "Chambre"),
			("Suite royale", "Suite roya"),
			("Chambrette simple", "Chambrette"),
			("CHAMBRE double", "Double"),
		):
			with self.subTest(name):
				self.assertEqual(self.short("fr", label=name), short)


class TestTheKey(RequestsCase):
	tag = "RQKY"

	def key(self, channel=None) -> str:
		channel = channel or self.channel_name
		return f"{channel}:{get_decrypted_password('Booking Channel', channel, 'request_key')}"

	def test_a_key_is_made_and_a_channel_that_asks_is_never_pushed_to(self):
		self.assertEqual(len(self.key().split(":")[1]), 40)
		self.assertEqual((self.channel.push_availability, self.channel.push_rates, self.channel.pull_reservations), (0, 0, 0))
		with self.assertRaises(ConfigurationError):
			make_channel(self.fixtures, self.prop, "RQKY-OTA", channel_type="OTA Direct")
		with self.assertRaises(ConfigurationError):
			make_channel(self.fixtures, self.prop, "RQKY-WEAK", request_key="secret")

	def test_a_line_for_requests_needs_a_telephone(self):
		silent = self.fixtures.property("RT", time_zone=ZONE, phone=None)
		with self.assertRaises(ConfigurationError):
			make_channel(self.fixtures, silent, f"RT-{self.tag}")
		# a channel that takes none is not concerned
		self.assertTrue(make_channel(self.fixtures, silent, f"RTPUSH-{self.tag}", takes_requests=0))
		frappe.db.set_value("Property", silent, "phone", "+15550009998")
		self.assertTrue(make_channel(self.fixtures, silent, f"RT-{self.tag}"))
		# and the number is kept as long as the line is open
		hotel = frappe.get_doc("Property", silent)
		hotel.phone = None
		with self.assertRaises(ConfigurationError):
			hotel.save(ignore_permissions=True)
		frappe.db.set_value("Booking Channel", f"RT-{self.tag}", "is_active", 0)
		hotel.reload()
		hotel.phone = None
		hotel.save(ignore_permissions=True)

	def shown(self, *properties) -> tuple:
		flags = {row["name"]: row["shows_booking_requests"] for row in properties_api.get_property_context()["properties"]}
		return tuple(flags[name] for name in properties)

	def test_the_screens_stay_while_something_is_open_on_a_closed_line(self):
		with self.at("17:00"):
			waiting, late = self.ask(MARIE), self.ask(PAUL, kind="moment", room=self.two)
			frappe.db.set_value("Booking Channel", self.channel_name, "is_active", 0)
			self.assertEqual(self.shown(self.prop), (1,))                      # two requests wait
			service.confirm(self.row(late))
			service.decline(self.row(waiting))
			self.assertEqual(self.shown(self.prop), (1,))                      # a room is held
		with self.at("18:30"):
			service.release(self.row(late))
			self.assertEqual(self.shown(self.prop), (0,))
			service.message(self.channel, number=MARIE, text="Bonjou")
			self.assertEqual(self.shown(self.prop), (1,))                      # a message is unread
			service.close_message(service.get_board(self.prop)["messages"][0]["name"])
			self.assertEqual(self.shown(self.prop), (0,))

	def test_the_screens_know_which_hotel_a_caller_can_reach(self):
		without = self.fixtures.property("RW")
		self.fixtures.booking_channel(without, self.fixtures.room_type(without, "RW"), None)      # a travel site

		def shown():
			return self.shown(self.prop, without)

		self.assertEqual(shown(), (1, 0))
		frappe.db.set_value("Booking Channel", self.channel_name, "is_active", 0)
		self.assertEqual(shown(), (0, 0))
		frappe.db.set_value("Booking Channel", self.channel_name, {"is_active": 1, "request_key": ""})
		self.assertEqual(shown(), (0, 0))

	def test_only_the_right_key_opens(self):
		# an address of its own at each run, or the wrong keys of the last runs would still count
		address = f"wrong-{frappe.generate_hash(length=8)}"
		right = self.key()
		self.assertEqual(booking_callers.authenticate(right, address).name, self.channel_name)
		for wrong in (None, "", right[:-1], right + "0", f"{self.channel_name}:", right.split(":")[1], f"other:{right.split(':')[1]}"):
			with self.subTest(wrong), self.assertRaises(frappe.AuthenticationError):
				booking_callers.authenticate(wrong, address)
		frappe.db.set_value("Booking Channel", self.channel_name, "is_active", 0)
		with self.assertRaises(frappe.AuthenticationError):
			booking_callers.authenticate(right, address)

	def test_guessing_and_flooding_are_stopped(self):
		address = f"guess-{frappe.generate_hash(length=8)}"
		for _time in range(booking_callers.WRONG_KEYS):
			with self.assertRaises(frappe.AuthenticationError):
				booking_callers.authenticate("no:key", address)
		with self.assertRaises(frappe.TooManyRequestsError):
			booking_callers.authenticate(self.key(), address)

		slow = make_channel(self.fixtures, self.prop, f"SLOW-{frappe.generate_hash(length=6)}", calls_per_minute=2)
		booking_callers.authenticate(self.key(slow))
		booking_callers.authenticate(self.key(slow))
		with self.assertRaises(frappe.TooManyRequestsError):
			booking_callers.authenticate(self.key(slow))

	def test_a_visitor_can_call_these_seven_functions_and_the_payment_callback(self):
		open_to_all = {
			f"{method.__module__.rpartition('.')[2]}.{method.__name__}"
			for method in frappe.guest_methods
			if method.__module__.startswith("hospitality_pms.")
		}
		self.assertLessEqual({f"outside_bookings.{name}" for name in ("hello", "quote", "request", "status", "cancel", "message", "talk")}, open_to_all)
		self.assertLessEqual(
			open_to_all,
			{f"outside_bookings.{name}" for name in ("hello", "quote", "request", "status", "cancel", "message", "talk")} | {"payments.webhook"},
		)

	def test_what_a_caller_needs_to_put_an_answer_into_words(self):
		with self.at("17:00"):
			self.assertEqual(service.hello(self.channel, number=MARIE)["offer"]["days_ahead"], 30)
			answer = self.ask()
			service.confirm(self.row(answer))
			# told once the guest has read it, and no sooner
			self.assertEqual(self.status(answer)["told"], 0)
			self.status(answer, shown="confirmed")
			self.assertEqual(service.hello(self.channel, number=MARIE)["number"]["open"]["told"], 1)

	def test_another_number_and_another_hotel_are_out_of_reach(self):
		elsewhere = self.fixtures.property("RZ", time_zone=ZONE)
		other_line = frappe.get_cached_doc("Booking Channel", make_channel(self.fixtures, elsewhere, f"OTHER-{self.tag}"))
		with self.at("17:00"):
			answer = self.ask()
			not_found = {"error": "not_found"}
			self.assertEqual(self.status(answer, PAUL), not_found)
			self.assertEqual(service.cancel(self.channel, code=answer["code"], number=PAUL), not_found)
			self.assertEqual(service.status(other_line, code=answer["code"], number=MARIE), not_found)
			self.assertEqual(service.cancel(other_line, code=answer["code"], number=MARIE), not_found)
			self.assertIsNone(service.hello(self.channel, number=PAUL)["number"]["open"])
			self.assertIsNone(service.hello(other_line, number=MARIE)["number"]["open"])
			self.assertEqual(service.hello(self.channel, number=MARIE)["number"]["open"]["code"], answer["code"])
			# a room of this hotel cannot be asked for through the other one
			self.assertEqual(
				service.request(other_line, key="x", number=PAUL, kind="night", day=str(self.day), room=self.one, name="Paul", total=100),
				{"error": "invalid", "field": "room"},
			)

	def test_a_fault_is_a_code_and_says_nothing(self):
		with (
			patch.object(outside_bookings.booking_callers, "authenticate", return_value=self.channel),
			patch.object(outside_bookings.frappe, "get_request_header", return_value=None),
			patch.object(service, "get_local_now", side_effect=RuntimeError("Only 0 room(s) of type ONE")),
		):
			self.assertEqual(outside_bookings.hello(number=MARIE), {"error": "fault"})
		self.assertEqual(frappe.local.response.pop("http_status_code"), 500)


class TestRoomsLeftEmpty(RequestsCase):
	"""Two confirmed rooms nobody came for, and the number is asked to call."""

	tag = "RQRE"

	def leave_a_room(self, asked: str, start: str, released: str, day=None):
		with self.at(asked, day):
			answer = self.ask(kind="moment", start=start, day=day)
			service.confirm(self.row(answer))
		with self.at(released, day):
			service.release(self.row(answer))
		return self.row(answer)

	def test_the_second_one_sends_the_number_to_the_telephone(self):
		self.leave_a_room("17:00", "18:00", "18:30")
		with self.at("18:31"):
			self.assertEqual(service.hello(self.channel, number=MARIE)["number"]["standing"], "served")
		self.leave_a_room("18:31", "19:00", "19:30")
		with self.at("19:31"):
			self.assertEqual(self.ask(), {"error": "call_only"})
			self.assertEqual(service.hello(self.channel, number=MARIE)["number"]["standing"], "call_only")
			self.assertEqual(self.ask(PAUL)["state"], "waiting")
			(listed,) = service.get_board(self.prop)["call_only"]
			self.assertEqual((listed["number"], listed["unclaimed"]), (f"+{MARIE}", 2))

			# the reception forgives, and those two no longer count
			service.set_call_only(listed["name"], False)
			self.assertEqual(service.get_board(self.prop)["call_only"], [])
			self.assertEqual(self.ask(room=self.two)["state"], "waiting")

	def test_a_no_show_counts_and_ninety_days_later_nothing_does(self):
		self.leave_a_room("17:00", "18:00", "18:30")
		with self.at("18:31"):
			reservation = service.confirm(self.row(self.ask()))["reservation"]
			frappe.db.set_value("Reservation", reservation, "reservation_status", "No Show")
			self.assertEqual(service.hello(self.channel, number=MARIE)["number"]["standing"], "call_only")
		with self.at("12:00", add_days(self.day, 89)):
			self.assertEqual(service.hello(self.channel, number=MARIE)["number"]["standing"], "call_only")
		with self.at("12:00", add_days(self.day, 90)):
			self.assertEqual(service.hello(self.channel, number=MARIE)["number"]["standing"], "served")


class TestWhatIsForgotten(RequestsCase):
	"""Thirty days, unless the channel says otherwise."""

	tag = "RQFG"

	def forget(self, days: int) -> dict:
		with self.at("17:01", add_days(self.day, days)):
			return service.forget_old(self.channel_name)

	def number_of(self, name: str):
		return frappe.db.get_value(REQUEST, name, "guest_phone")

	def test_what_came_to_nothing_is_deleted(self):
		with self.at("17:00"):
			declined, waiting = self.row(self.ask(MARIE)), self.row(self.ask(PAUL))
			service.decline(declined)
			for text in ("answered", "unread"):
				service.message(self.channel, number=MARIE, text=text)
			messages = {row["message"]: row["name"] for row in service.get_board(self.prop)["messages"]}
			service.close_message(messages["answered"])

		self.assertEqual(self.forget(29), {"deleted": 0, "cleared": 0})
		self.assertEqual(self.forget(30), {"deleted": 2, "cleared": 0})
		left = set(frappe.get_all(REQUEST, filters={"property": self.prop}, pluck="name"))
		# nobody had answered PAUL: his request has only just been written down as expired
		self.assertEqual(left, {waiting, messages["unread"]})
		self.assertEqual(self.forget(60), {"deleted": 1, "cleared": 0})
		self.assertFalse(frappe.db.exists("Deleted Document", {"deleted_doctype": REQUEST, "deleted_name": declined}))

	def test_the_delay_is_the_channels(self):
		frappe.db.set_value("Booking Channel", self.channel_name, "keep_days", 3)
		frappe.clear_document_cache("Booking Channel", self.channel_name)
		self.addCleanup(frappe.clear_document_cache, "Booking Channel", self.channel_name)
		with self.at("17:00"):
			service.decline(self.row(self.ask()))
		self.assertEqual((self.forget(2)["deleted"], self.forget(3)["deleted"]), (0, 1))

	def test_a_reservation_keeps_its_request_without_the_number(self):
		with self.at("17:00"):
			name = self.row(self.ask())
			reservation = service.confirm(name)["reservation"]
		# still held, whatever its age: the desk needs the number
		self.assertEqual(self.forget(40)["cleared"], 0)
		frappe.db.set_value("Reservation", reservation, "reservation_status", "Checked Out")
		# he left on the day after, so his thirty days end one day later
		self.assertEqual(self.forget(31)["cleared"], 0)
		self.assertEqual(self.forget(32)["cleared"], 1)
		self.assertFalse(self.number_of(name))
		self.assertEqual(frappe.db.get_value(REQUEST, name, ["request_state", "reservation"]), ("Confirmed", reservation))

	def test_a_room_left_empty_keeps_its_number_while_it_counts(self):
		with self.at("17:00"):
			name = self.row(self.ask())
			service.confirm(name)
		with self.at("20:00"):
			service.release(name)
		self.assertEqual(self.forget(91)["cleared"], 0)
		self.assertTrue(self.number_of(name))
		self.assertEqual(self.forget(92)["cleared"], 1)

	def test_a_number_that_must_call_is_kept_until_it_is_served_again(self):
		with self.at("17:00"):
			name = self.row(self.ask())
			service.decline(name)
			service.set_call_only(name, True)
		self.assertEqual(self.forget(200)["deleted"], 0)
		service.set_call_only(name, False)
		self.assertEqual(self.forget(200)["deleted"], 1)


class TestATravelSiteBooking(RequestsCase):
	tag = "RQTS"

	def test_it_is_still_confirmed_on_arrival(self):
		channel = self.fixtures.booking_channel(self.prop, self.one, f"{self.prop}-N1")
		result = channel_service.import_reservation(
			self.prop,
			channel,
			{
				"channel_reservation_id": "SITE-1",
				"guest_name": "Paul Test",
				"guest_phone": f"+{PAUL}",
				"arrival_date": str(self.day),
				"departure_date": str(add_days(self.day, 1)),
				"room_type_code": "WV3-STD",
				"total_amount": 100,
			},
		)
		self.assertEqual(result["processing_status"], "Processed")
		(reservation,) = self.reservations()
		self.assertEqual((reservation.reservation_status, reservation.reservation_type), ("Confirmed", "OTA"))
		self.assertFalse(frappe.db.get_value(REQUEST, result["name"], "request_state"))
		self.assertEqual(service.get_pending(self.prop)["count"], 0)

	def test_one_that_cannot_be_imported_waits_for_a_person(self):
		channel = self.fixtures.booking_channel(self.prop, self.one, f"{self.prop}-N1")
		self.addCleanup(self.clear_operations)
		message = {
			"channel_reservation_id": "SITE-2",
			"guest_name": "Paul Test",
			"arrival_date": str(self.day),
			"departure_date": str(add_days(self.day, 1)),
			"room_type_code": "NO-SUCH-ROOM",
		}
		with self.assertRaisesRegex(ConfigurationError, "NO-SUCH-ROOM"):      # the caller sees what stopped it
			channel_service.import_reservation(self.prop, channel, message)
		frappe.db.rollback()                                                 # as a failed request does

		(waiting,) = durability.operations_needing_attention(self.prop)
		self.assertEqual((waiting["operation"], waiting["queue_status"]), ("import_reservation", "Needs Reconciliation"))
		self.assertIn("NO-SUCH-ROOM", waiting["last_error"])
		record = durability.get_operation(f"import_reservation:{channel}:SITE-2:New")
		self.assertEqual(durability.get_operation_payload(record)["guest_name"], "Paul Test")

	def clear_operations(self):
		frappe.db.rollback()
		frappe.db.delete("PMS Integration Failure Queue", {"property": self.prop})
		frappe.db.commit()


class TestHalfPastMidnight(IntegrationTestCase):
	"""A moment asked for at 00:30 while the hotel is still on the day before."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.world = world = NightAuditWorld("RQNA", "RN", rooms=2)
		world.fixtures.rate_plan(world.property, world.room_type, base_rate=40, code="RH", stay_kind="Hourly", block_hours=2)
		profile = frappe.get_doc("Posting Profile", world.profile)
		if not any(row.charge_type == "Hourly" for row in profile.charge_items):
			profile.append("charge_items", {"charge_type": "Hourly", "item": world.room_item, "is_active": 1})
			profile.save(ignore_permissions=True)
		cls.channel_name = make_channel(world.fixtures, world.property, "LINE-RQNA")
		cls.evening = world.business_date
		cls.morning = getdate(add_days(cls.evening, 1))
		frappe.db.commit()

	@classmethod
	def tearDownClass(cls):
		cls.world.teardown()
		super().tearDownClass()

	def setUp(self):
		self.world.set_business_date(self.evening)
		self.channel = frappe.get_cached_doc("Booking Channel", self.channel_name)

	def ask(self, number, quote):
		return service.request(
			self.channel,
			key=f"midnight-{number}",
			number=number,
			kind="moment",
			day=quote["day"],
			start=quote["start"],
			room=quote["rooms"][0]["code"],
			total=quote["rooms"][0]["total"],
		)

	def test_now_before_the_audit(self):
		with clock(self.world.property, self.morning, "00:30"):
			quote = booking_offer.quote(self.channel, kind="moment", day="kounye a")
			self.assertEqual((quote["day"], quote["start"], quote["end"]), (str(self.morning), "00:30", "02:30"))
			# "tonight" for a night is still the evening that has not ended
			night = booking_offer.quote(self.channel, kind="night", day="jodi a", nights=1)
			self.assertEqual((night["day"], night["departure_day"]), (str(self.evening), str(self.morning)))
			answer = self.ask(MARIE, quote)
			self.assertEqual(answer["state"], "waiting")
		with clock(self.world.property, self.morning, "00:35"):
			name = frappe.db.get_value(REQUEST, {"channel_reservation_id": answer["code"]}, "name")
			reservation = service.confirm(name)["reservation"]
			# held against the hours it takes on the new day: two rooms, one of them sold
			check_short_availability(self.world.property, self.world.room_type, self.morning, 60, 180, 1)
			with self.assertRaises(AvailabilityError):
				check_short_availability(self.world.property, self.world.room_type, self.morning, 60, 180, 2)

			# the guest arrives, and the day before is not closed yet
			line = frappe.get_all("Reservation Room", filters={"parent": reservation}, pluck="name")[0]
			result = stay_service.check_in(reservation, line, self.world.rooms[0], skip_id_check=True)
			stay = frappe.get_doc("Stay", result["stay"])
			self.assertEqual(getdate(stay.arrival_date), self.morning)
			(charge,) = frappe.get_all("Folio Charge", filters={"parent": stay.folio}, fields=["amount", "business_date"])
			self.assertEqual((flt(charge.amount), getdate(charge.business_date)), (40.0, self.evening))
			self.assertEqual(service.status(self.channel, code=answer["code"], number=MARIE)["state"], "arrived")
			self.assertEqual(service.cancel(self.channel, code=answer["code"], number=MARIE), {"error": "too_late"})
		frappe.db.commit()

		# the audit of the evening calls it late once 02:30 has passed, not before
		audit = night_audit_service.start(self.world.property)
		for hours, is_late in (("01:30", False), ("03:00", True)):
			with clock(self.world.property, self.morning, hours):
				night_audit_service.review(audit)
			late = frappe.get_all("Night Audit Exception", filters={"parent": audit, "exception_type": "Unsettled Departure"}, pluck="reference_name")
			self.assertEqual(stay.name in late, is_late, hours)
		folio_service.post_payment(stay.folio, 40, "Cash", idempotency_key=f"test:pay:{stay.name}")
		frappe.db.commit()

	def test_now_after_an_audit_done_early(self):
		"""At 23:30 the day is closed already; the room is taken this evening all the same."""
		self.world.set_business_date(self.morning)
		with clock(self.world.property, self.evening, "23:30"):
			quote = booking_offer.quote(self.channel, kind="moment", day="maintenant")
			self.assertEqual((quote["day"], quote["start"], quote["end"]), (str(self.evening), "23:30", "01:30"))
			self.assertEqual((quote["ends_next_day"], quote["departure_day"]), (1, str(self.morning)))

	def test_a_night_still_waits_for_its_day(self):
		"""Only a stay by the hour may begin before the audit has reached its date."""
		guest = self.world.fixtures.guest("Early")
		reservation = self.world.fixtures.reservation(
			self.world.property, self.world.room_type, guest, rate_plan=self.world.rate_plan, arrival=self.morning
		)
		with clock(self.world.property, self.morning, "00:35"):
			reservation_service.confirm(reservation)
			line = frappe.get_all("Reservation Room", filters={"parent": reservation}, pluck="name")[0]
			with self.assertRaises(InvalidStateTransitionError):
				stay_service.check_in(reservation, line, self.world.rooms[1], skip_id_check=True)
		frappe.db.rollback()
