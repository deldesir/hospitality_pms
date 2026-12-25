"""The guest's conversation against the real calls, the cache and the lock.

What is said on every screen is tested in `test_booking_talk`, on a hotel made of paper. Here
the same conversation meets the database: the request it makes, the reception's answer, the
state kept between two calls, and two messages that arrive together.

The hotel and the clock are those of `test_booking_requests`: a night costs 100, a moment of
two hours 40, and the hours below are the property's.
"""

from unittest.mock import patch

import frappe
from frappe.utils import add_days

from hospitality_pms.api import outside_bookings
from hospitality_pms.services import booking_requests as service
from hospitality_pms.services import booking_talk
from hospitality_pms.tests.concurrency import Worker, assert_all_ran, run_workers
from hospitality_pms.tests.test_booking_requests import MARIE, PAUL, REQUEST, RequestsCase


class TalkCase(RequestsCase):
	def setUp(self):
		super().setUp()
		for number in (MARIE, PAUL):
			frappe.cache.delete(booking_talk.memory(self.channel, f"+{number}"))
		self.turns = 0
		self.batch = frappe.generate_hash(length=8)                    # a call is remembered for an hour

	def call(self, event, text="", *, call=None, number=MARIE, **values):
		"""One call, and the end of its request: the state is kept once the transaction is."""
		self.turns += 1
		reply = booking_talk.talk(
			self.channel, call=call or f"{self.batch}-{self.turns}", event=event, number=number, text=text, **values
		)
		frappe.db.commit()
		return reply

	def guest(self, *messages, **values):
		for text in messages:
			reply = self.call("message", text, **values)
		return reply

	def requests(self) -> list:
		return frappe.get_all(
			REQUEST,
			filters={"property": self.prop, "request_state": ("!=", "")},
			fields=["name", "channel_reservation_id as code", "request_state", "shown_state", "stay_kind", "arrival_time", "total_amount", "guest_name", "guest_phone", "language", "reservation"],
		)  # fmt: skip


class TestTheConversation(TalkCase):
	tag = "TKCO"

	def test_a_moment_from_the_first_word_to_the_answer(self):
		with self.at("17:00"):
			first = self.guest("Bonjou")
			self.assertEqual((first["choices"], first["then"]), (["Pou nuit la", "Pou yon moman", "Lòt bagay"], "wait"))
			rooms = self.guest("Pou yon moman", "6è diswa")
			self.assertIn("Jodi a, soti 6è pou rive 8è diswa (2 èdtan)", rooms["text"])
			self.assertEqual((len(rooms["choices"]), rooms["choices"][2]), (3, "Chanje lè a"))
			self.guest(rooms["choices"][0], "San non")
			self.assertEqual(self.requests(), [])                          # nothing has left the conversation yet
			sent = self.guest("Wi, voye l")
			(row,) = self.requests()
			self.assertEqual(sent["text"].splitlines()[-1], f"Kòd ou: {row.code}")
			self.assertIn("anvan 5è10 nan apremidi", sent["text"])
			self.assertEqual((sent["choices"], sent["then"]), (["Anile demann nan"], "soon"))
			self.assertEqual((row.stay_kind, str(row.arrival_time), row.total_amount), ("Hourly", "18:00:00", 40))
			self.assertEqual((row.guest_name, row.guest_phone, row.language), (None, f"+{MARIE}", "ht"))

		with self.at("17:05"):
			self.assertEqual(self.call("tick"), {"text": "", "choices": [], "then": "soon"})
			service.confirm(row.name)
			frappe.db.commit()
			self.assertEqual(self.call("tick"), {"text": "Nou gen nouvèl pou ou.", "choices": ["Wè nouvèl la"], "then": "wait"})
			self.assertFalse(self.requests()[0].shown_state)
			answer = self.guest("Wè nouvèl la")["text"]
			self.assertTrue(answer.startswith(f"Rezèvasyon ou a konfime. Kòd ou: {row.code}\n"))
			self.assertIn("jiska 6è30 diswa", answer)
			self.assertEqual(self.requests()[0].shown_state, "confirmed")

	def test_a_night_in_french_cancelled_by_a_guest_without_a_session(self):
		self.addCleanup(frappe.set_user, "Administrator")
		with self.at("17:00"):
			frappe.set_user("Guest")
			rooms = self.guest("Bonjour", "Pour la nuit", "ce soir")
			self.assertIn("Ce soir, 1 nuit. Départ demain avant midi.", rooms["text"])
			self.guest(rooms["choices"][0], "Jean", "oui")
			(row,) = self.requests()
			self.assertEqual((row.guest_name, row.total_amount), ("Jean", 100))
			frappe.set_user("Administrator")
			service.confirm(row.name)
			frappe.db.commit()
			frappe.set_user("Guest")
			self.assertEqual(self.guest("annuler")["text"], f"Voulez-vous annuler la demande {row.code} ?")
			self.assertEqual(self.guest("oui")["then"], "end")
		(row,) = self.requests()
		self.assertEqual(row.request_state, "Cancelled")
		self.assertEqual(frappe.db.get_value("Reservation", row.reservation, "reservation_status"), "Cancelled")

	def test_no_answer_in_time(self):
		with self.at("17:00"):
			rooms = self.guest("Bonjou", "Pou nuit la", "Aswè a")
			self.guest(rooms["choices"][0], "Jan", "Wi, voye l")           # due at half past five
		with self.at("17:30"):
			self.assertEqual(self.call("tick")["choices"], ["Wè nouvèl la"])
			self.assertTrue(self.guest("Wè nouvèl la")["text"].startswith("Eskize nou, Jan."))

	def test_at_half_past_midnight(self):
		with self.at("00:30", add_days(self.day, 1)):
			self.assertIn(
				"Aswè a apre minwi, soti minwi edmi pou rive 2è30 nan maten", self.guest("Bonjou", "Pou yon moman", "Kounye a")["text"]
			)

	def test_a_message_for_the_reception(self):
		with self.at("17:00"):
			self.guest("Bonjou", "moun", "Eske gen pakin?")
			(message,) = service.get_board(self.prop)["messages"]
			self.assertEqual((message["message"], message["number"]), ("Eske gen pakin?", f"+{MARIE}"))

	def test_a_message_held_up_on_the_way(self):
		with self.at("17:00"):
			self.guest("Bonjou", "Pou yon moman")
			late = self.guest("Kounye a", sent_at=self.told(self.day, "16:49"))
			self.assertTrue(late["text"].startswith("Eskize nou pou reta a."))
			self.assertNotIn("reta", self.guest("Pou nuit la", sent_at=self.told(self.day, "16:51"))["text"])


class TestTheCall(TalkCase):
	tag = "TKCA"

	def to_the_last_tap(self, number=MARIE):
		"""As far as the button that sends, for tomorrow night, whatever the hour of the day."""
		rooms = self.guest("Bonjou", "Pou nuit la", "Demen", number=number)
		self.assertIn("N ap voye l bay resepsyon an?", self.guest(rooms["choices"][0], "Jan", number=number)["text"])

	def test_sent_twice_it_is_one_request_and_one_answer(self):
		with self.at("17:00"):
			self.to_the_last_tap()
			first = self.guest("Wi, voye l", call=f"{self.batch}-last")
			self.assertEqual(self.guest("Wi, voye l", call=f"{self.batch}-last"), first)
		self.assertEqual(len(self.requests()), 1)

	def test_an_answer_lost_before_it_was_kept(self):
		"""The request is committed and the state is not: the same call finds the same request."""
		with self.at("17:00"):
			self.to_the_last_tap()
			memory = booking_talk.memory(self.channel, f"+{MARIE}")
			before = frappe.cache.get(memory)
			first = self.guest("Wi, voye l", call=f"{self.batch}-last")
			frappe.cache.set(memory, before)
			self.assertEqual(self.guest("Wi, voye l", call=f"{self.batch}-last"), first)
		self.assertEqual(len(self.requests()), 1)

	def test_a_turn_that_fails_keeps_nothing_and_lets_the_next_one_in(self):
		with self.at("17:00"):
			self.guest("Bonjou")
			with patch.object(booking_talk.conversation, "turn", side_effect=RuntimeError), self.assertRaises(RuntimeError):
				self.guest("Pou nuit la")
			frappe.db.rollback()
			self.assertEqual(self.guest("Pou nuit la")["text"], "Pou ki jou?")

	def test_a_call_that_fails_gives_the_telephone(self):
		def fault(*_args, **_values):
			raise RuntimeError("Only 0 room(s) of type ONE")

		with self.at("17:00"):
			self.guest("Bonjou", "Pou nuit la")
			with patch.dict(booking_talk.CALLS, {"quote": fault}):
				self.assertEqual(
					self.guest("Aswè a"),
					{"text": "Nou pa ka tcheke chanm yo kounye a. Tanpri rele resepsyon an nan +15550009999.", "choices": [], "then": "wait"},
				)
			self.assertIn("Aswè a, 1 nuit.", self.guest("Aswè a")["text"])

	def test_two_numbers_do_not_meet(self):
		with self.at("17:00"):
			self.guest("Bonjou", "Pou nuit la")
			self.assertIn("byenvini", self.guest("Bonjou", number=PAUL)["text"])
			self.assertIn("Aswè a, 1 nuit.", self.guest("Aswè a")["text"])

	def test_the_door(self):
		with (
			self.at("17:00"),
			patch.object(outside_bookings.booking_callers, "authenticate", return_value=self.channel),
			patch.object(outside_bookings.frappe, "get_request_header", return_value=None),
		):
			said = {"call": f"{self.batch}-door", "event": "message", "number": f"+{MARIE}", "text": "Bonjour", "attachments": 0, "sent_at": ""}
			self.assertTrue(outside_bookings.talk(**said)["text"].startswith("Bonsoir. Wave 1 RQ vous souhaite la bienvenue.\n"))
			for field, wrong in (("call", ""), ("event", "typing"), ("number", "x")):
				self.assertEqual(outside_bookings.talk(**{**said, field: wrong}), {"error": "invalid", "field": field})
		frappe.db.rollback()

	def test_two_messages_together_move_the_conversation_once(self):
		"""On the real clock, in two processes: the button that sends, tapped twice in a second."""
		self.to_the_last_tap()
		results = run_workers(
			[
				Worker(
					"hospitality_pms.tests.test_booking_talk_service._tap_worker",
					{"channel": self.channel_name, "call": f"{self.batch}-tap-{me}", "me": me, "other": 1 - me},
				)
				for me in (0, 1)
			]
		)
		assert_all_ran(results)
		frappe.db.rollback()                                         # to see what the two have written
		(row,) = self.requests()
		silent, sent = sorted(result["result"]["text"] for result in results)
		self.assertEqual(silent, "")
		self.assertIn(f"Kòd ou: {row.code}", sent)


def _tap_worker(barrier, channel: str, call: str, me: int, other: int) -> dict:
	channel = frappe.get_cached_doc("Booking Channel", channel)      # opens this transaction's view
	barrier.signal(f"ready-{me}")
	barrier.wait(f"ready-{other}")
	reply = booking_talk.talk(channel, call=call, event="message", number=MARIE, text="Wi, voye l")
	frappe.db.commit()
	return reply
