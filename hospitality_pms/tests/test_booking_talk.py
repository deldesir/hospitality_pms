"""The whole conversation of a guest who asks for a room, read as he reads it.

Nothing here needs a site: `python3 -m unittest hospitality_pms.tests.test_booking_talk` runs
it from the repository. The hotel is made of paper (`PaperHotel`): it gives the answers of the
six calls in their real shape, and reads days and hours with the app's own reader. The same
conversation against the real calls is in `test_booking_talk_service`.

Every expected sentence is written out by hand, never read from the words files. Every reply
of every test is measured on the way: at most three buttons, twenty characters each, no two
alike, and neither a price nor a room on the first line.

It is Friday 25 December 2026, half past seven in the evening, unless a test says otherwise.
A plain room costs 1 000 gourdes for a moment of two hours and 2 500 for a night; one with air
conditioning 2 000 and 4 000. The reception answers from 7:30 to 22:00, within fifteen minutes.
"""

import datetime as dt
import random
import string
import unittest
from zoneinfo import ZoneInfo

from hospitality_pms.conversation import creole, french, spoken, talk
from hospitality_pms.utils.spoken_time import day_in_progress, plain, read_nights, read_when

ZONE = ZoneInfo("America/Port-au-Prince")
FRIDAY = dt.date(2026, 12, 25)
TEL = "+15550009999"
LANGUAGES = ("ht", "fr")
HELLO = {"ht": "Bonjou", "fr": "Bonjour"}


def clock(minutes: int) -> str:
	return f"{minutes // 60 % 24:02d}:{minutes % 60:02d}"


class PaperHotel:
	"""The six calls, without a database. A test changes its fields to make something happen."""

	def __init__(self):
		self.now = dt.datetime(2026, 12, 25, 19, 30, tzinfo=ZONE)
		self.business_date = FRIDAY
		self.kinds = [
			{"code": "S", "ht": "Chanm senp", "fr": "Chambre simple", "short_ht": "Senp", "short_fr": "Simple", "moment": 1000, "night": 2500},
			{"code": "K", "ht": "Chanm klimatize", "fr": "Chambre climatisée", "short_ht": "Klimatize", "short_fr": "Climatisée", "moment": 2000, "night": 4000},
		]
		self.taken = set()
		self.next_free = None
		self.standing = "served"
		self.requests = []
		self.messages = []
		self.calls = []
		self.broken = set()
		self.address = "12, rue des Palmiers"
		self.desk = (7 * 60 + 30, 22 * 60)
		self.minutes_to_answer = 15

	def ask(self, name, /, **values):
		self.calls.append(name)
		if name in self.broken:
			raise talk.NoAnswer(TEL)
		return getattr(self, name)(**values)

	# -- the calls --------------------------------------------------------

	def hello(self, language=None):
		last = self.requests[-1] if self.requests else None
		is_open = last and (self.state(last) in ("waiting", "confirmed") or not last["told"])
		language = language or (last and last["language"])
		present = self.now.hour * 60 + self.now.minute
		return {
			"hotel": {"name": "Hôtel Palmiers", "address": self.address, "map_link": None, "telephone": TEL},
			"desk": {"answering": int(self.desk[0] <= present < self.desk[1]), "from": clock(self.desk[0]), "until": clock(self.desk[1])},
			"offer": {
				"moment_hours": 2,
				"departure_hour": "12:00",
				"currency": "HTG",
				"days_ahead": 30,
				"prices": [{**self.named(kind, language), "night": kind["night"], "moment": kind["moment"]} for kind in self.kinds],
			},
			"number": {
				"standing": self.standing,
				"language": last["language"] if last else None,
				"open": self.facts(last, language) if is_open else None,
			},
			"late": 0,
		}

	def quote(self, kind=None, day=None, hour=None, part=None, nights=None, language=None):
		now = self.now.replace(tzinfo=None)
		moment = kind == "moment"
		when = read_when(day, hour, now=now, hotel_day=day_in_progress(self.business_date, now), with_hour=moment, part=part)
		if "need" in when or "error" in when:
			spelled = {**when, **({"day": str(when["day"])} if "day" in when else {})}
			if "readings" in when:
				spelled["readings"] = {name: clock(minutes) for name, minutes in when["readings"].items()}
			return spelled
		count = 0 if moment else read_nights(nights or "1")
		if count is None:
			return {"error": "unclear", "part": "nights"}
		if when["day"] > now.date() + dt.timedelta(days=30):
			return {"error": "too_far"}
		if count > 7:
			return {"error": "too_long"}
		stay = self.stay(kind, when["day"], when["start"], count)
		rooms = [
			{**self.named(kind_of_room, language), "total": kind_of_room[kind] * (count or 1), "free": int(kind_of_room["code"] not in self.taken)}
			for kind_of_room in self.kinds
		]
		if not any(room["free"] for room in rooms):
			return {"error": "none_free", **stay, "next_free": self.next_free if moment else None}
		return {**stay, "rooms": rooms}

	def request(self, key, kind, day, start, nights, room, name, language, total):
		for row in self.requests:
			if row["key"] == key:
				return self.facts(row, language)
		if self.requests and self.state(self.requests[-1]) in ("waiting", "confirmed"):
			return {"error": "open_request_exists", "request": self.facts(self.requests[-1], language)}
		if room in self.taken:
			return {"error": "none_free"}
		price = next(kind_of_room for kind_of_room in self.kinds if kind_of_room["code"] == room)[kind] * (nights or 1)
		if price != total:
			return {"error": "price_changed", "total": price, "currency": "HTG"}
		opens = self.now.replace(hour=self.desk[0] // 60, minute=self.desk[0] % 60)
		begins = self.now
		if not self.desk[0] <= self.now.hour * 60 + self.now.minute < self.desk[1]:
			begins = opens if opens > self.now else opens + dt.timedelta(days=1)
		due = begins + dt.timedelta(minutes=self.minutes_to_answer)
		if start:
			hour, minute = map(int, start.split(":"))
			due = min(due, dt.datetime.combine(dt.date.fromisoformat(day), dt.time(hour, minute), ZONE) + dt.timedelta(minutes=30))
		self.requests.append(
			{
				"key": key, "code": ("K7M4X", "P3RT9", "W6HJC")[len(self.requests)], "state": "waiting", "reason": None, "kind": kind,
				"day": day, "start": start, "nights": nights, "room": room, "name": name, "language": language, "total": total,
				"asked": total, "due": due, "held_until": None, "told": 0,
			}
		)  # fmt: skip
		return self.facts(self.requests[-1], language)

	def status(self, code, language, shown=None):
		row = next(row for row in self.requests if row["code"] == code)
		facts = self.facts(row, language)
		if shown == facts["state"]:
			row["told"] = 1
		return facts

	def cancel(self, code):
		row = next(row for row in self.requests if row["code"] == code)
		if self.state(row) not in ("waiting", "confirmed"):
			return {"error": "too_late"}
		row.update(state="cancelled", told=1)
		return {"state": "cancelled", "code": code}

	def message(self, text, language, code):
		if len(self.messages) == 5:
			return {"error": "too_many"}
		self.messages.append((text, code))
		return {"received": 1}

	# -- the reception ----------------------------------------------------

	def answer(self, state, **values):
		self.requests[-1].update(state=state, told=0, **values)

	def confirm(self, held_until, **values):
		self.answer("confirmed", held_until=dt.datetime.fromisoformat(held_until).replace(tzinfo=ZONE), **values)

	# -- values -----------------------------------------------------------

	def state(self, row):
		return "expired" if row["state"] == "waiting" and row["due"] <= self.now else row["state"]

	def named(self, kind, language):
		language = language or "ht"
		return {"code": kind["code"], "label": kind[language], "short_label": kind[f"short_{language}"]}

	def stay(self, kind, day, start, nights):
		leaves = day + dt.timedelta(days=nights)
		hours = {"start": None, "end": None, "departure_hour": "12:00"}
		if kind == "moment":
			hours = {"start": clock(start), "end": clock(start + 120), "departure_hour": clock(start + 120)}
			leaves = day + dt.timedelta(days=(start + 120) // 1440)
		return {"kind": kind, "day": str(day), **hours, "nights": nights, "departure_day": str(leaves), "currency": "HTG"}

	def facts(self, row, language):
		start = row["start"] and int(row["start"][:2]) * 60 + int(row["start"][3:])
		kind = next(kind for kind in self.kinds if kind["code"] == row["room"])
		state = self.state(row)
		return {
			**self.stay(row["kind"], dt.date.fromisoformat(row["day"]), start, row["nights"]),
			"code": row["code"], "state": state, "reason": row["reason"], "room": row["room"],
			"room_label": kind[language or row["language"]], "name": row["name"], "total": row["total"], "shown_total": row["asked"],
			"price_changed": int(row["total"] != row["asked"]), "told": row["told"],
			"answer_due_by": row["due"].isoformat() if state == "waiting" else None,
			"held_until": row["held_until"].isoformat() if state == "confirmed" else None,
		}  # fmt: skip


class Conversation(unittest.TestCase):
	maxDiff = None

	def setUp(self):
		self.hotel = PaperHotel()
		self.kept = None
		self.number_of_calls = 0

	def call(self, event, text="", *, call=None, late=False):
		self.number_of_calls += 1
		reply, self.kept = talk.turn(
			self.kept,
			{"call": call or f"call-{self.number_of_calls}", "event": event, "text": text, "late": late},
			self.hotel.ask,
			self.hotel.now,
		)
		self.measure(reply)
		return reply

	def measure(self, reply):
		self.assertEqual(set(reply), {"text", "choices", "then"})
		self.assertIn(reply["then"], ("wait", "soon", "later", "end"))
		self.assertLessEqual(len(reply["choices"]), 3, reply)
		self.assertEqual(len(set(reply["choices"])), len(reply["choices"]), reply)
		for label in reply["choices"]:
			self.assertTrue(0 < len(label) <= 20, label)
		self.assertLessEqual(len(reply["text"]), 1024)
		self.assertNotIn("{", reply["text"])
		self.assertNotIn("None", reply["text"])
		# The first line shows on a telephone lying on a table.
		first = reply["text"].partition("\n")[0]
		self.assertNotRegex(first, r"\d (goud|gourdes)\b")
		for kind in self.hotel.kinds:
			self.assertNotIn(kind["ht"], first)
			self.assertNotIn(kind["fr"], first)

	def guest(self, *messages, **values):
		"""Send these one after the other; the reply to the last."""
		for text in messages:
			reply = self.call("message", text, **values)
		return reply

	def tick(self, minutes=1):
		self.hotel.now += dt.timedelta(minutes=minutes)
		return self.call("tick")

	def reads(self, reply, text, choices=(), then="wait"):
		self.assertEqual(reply["text"], "\n".join(line.strip() for line in text.strip().splitlines()))
		self.assertEqual(reply["choices"], list(choices))
		self.assertEqual(reply["then"], then)

	def new(self, language="ht"):
		"""Another guest, at a hotel with nothing on its books."""
		self.setUp()
		self.language = language

	# -- as far as a request, in either language ----------------------------

	def ask_a_moment(self, language="ht", *, name=None):
		words = {
			"ht": ("Bonjou", "Pou yon moman", "8è diswa", "Senp, 1 000 G", name or "San non", "Wi, voye l"),
			"fr": ("Bonjour", "Pour un moment", "20 h", "Simple, 1 000 G", name or "Sans nom", "Oui, envoyer"),
		}
		return self.guest(*words[language])

	def ask_a_night(self, language="ht"):
		words = {
			"ht": ("Bonjou", "Pou nuit la", "Aswè a", "Klimatize, 4 000 G", "Jan", "Wi, voye l"),
			"fr": ("Bonjour", "Pour la nuit", "Ce soir", "Climatisée, 4 000 G", "Jean", "Oui, envoyer"),
		}
		return self.guest(*words[language])

	SEE = {"ht": "Wè nouvèl la", "fr": "Voir le message"}

	def answered(self, language, *, name=None, night=False, state="confirmed", **values):
		"""A request, the reception's answer, and what the guest reads when he asks for it."""
		self.new(language)
		self.ask_a_night(language) if night else self.ask_a_moment(language, name=name)
		if state == "confirmed":
			self.hotel.confirm("2026-12-25T20:30", **values)
		elif state == "expired":
			self.hotel.now += dt.timedelta(minutes=14)
		else:
			self.hotel.answer(state, **values)
		self.assertEqual(self.tick()["choices"], [self.SEE[language]])
		return self.guest(self.SEE[language])


class TestTheScreensInCreole(Conversation):
	FIRST = ("Pou nuit la", "Pou yon moman", "Lòt bagay")

	def test_1_the_welcome(self):
		self.reads(
			self.guest("Bonjou"),
			"""Bonswa, byenvini nan Hôtel Palmiers.
			Ou bezwen yon chanm pou nuit la oswa pou yon moman?
			Liy sa a otomatik. Se resepsyon an k ap konfime demann ou a.
			Français : écrivez FR.""",
			self.FIRST,
		)

	def test_2_to_5_the_other_needs(self):
		self.reads(self.guest("Bonjou", "Lòt bagay"), "Ki sa nou ka fè pou ou?", ("Pri yo", "Adrès la", "Pale ak yon moun"))
		self.reads(
			self.guest("Pri yo"),
			"""Pri chanm yo
			Chanm senp: 1 000 goud pou yon moman (2 èdtan), 2 500 goud pou nuit la
			Chanm klimatize: 2 000 goud pou yon moman, 4 000 goud pou nuit la
			Se sou plas ou peye, lè w rive.""",
			("Pou nuit la", "Pou yon moman", "Adrès la"),
		)
		self.reads(
			self.guest("Adrès la"),
			"""Adrès lotèl la
			12, rue des Palmiers
			Telefòn resepsyon an: +15550009999""",
			("Pou nuit la", "Pou yon moman", "Pale ak yon moun"),
		)
		self.reads(
			self.guest("Pale ak yon moun"),
			"""Pou pale ak resepsyon an, rele +15550009999.
			Ou ka ekri mesaj ou a isit la tou, n ap pase l bay resepsyon an.""",
		)
		self.reads(
			self.guest("Èske gen pakin?"),
			"Mèsi, mesaj ou a rive nan resepsyon an. Si sa prese, pito w rele +15550009999.",
		)
		self.assertEqual(self.hotel.messages, [("Èske gen pakin?", None)])

	def test_6_to_8_when_for_a_moment(self):
		self.reads(
			self.guest("Bonjou", "Pou yon moman"),
			"""Ki lè w ap vini?
			Ou ka ekri lè a tou, pa egzanp *8è diswa*.""",
			("Kounye a", "Pita jodi a", "Yon lòt jou"),
		)
		self.reads(self.guest("Pita jodi a"), "A ki lè? Ekri lè a, pa egzanp *8è* oswa *8è30*.")
		self.reads(
			self.guest("retounen", "Yon lòt jou"), "Ki jou? Ekri jou a, pa egzanp *samdi* oswa *26*.", ("Demen", "Apre demen")
		)
		self.reads(self.guest("Demen"), "A ki lè? Ekri lè a, pa egzanp *8è* oswa *8è30*.")
		self.reads(self.guest("8è"), "8è nan maten oswa 8è diswa?", ("8è nan maten", "8è diswa"))
		self.assertIn("Demen, soti 8è pou rive 10è diswa (2 èdtan)", self.guest("8è diswa")["text"])

	def test_9_and_10_a_night(self):
		self.reads(self.guest("Bonjou", "Pou nuit la"), "Pou ki jou?", ("Aswè a", "Demen", "Yon lòt jou"))
		self.reads(
			self.guest("Aswè a"),
			"""Men sa nou genyen pou ou.
			Aswè a, 1 nuit. W ap remèt chanm nan demen anvan midi.
			Chanm senp: 2 500 goud
			Chanm klimatize: 4 000 goud
			Ki chanm ou vle?""",
			("Senp, 2 500 G", "Klimatize, 4 000 G", "Plis nuit"),
		)
		self.reads(self.guest("Plis nuit"), "Konbyen nuit?", ("2 nuit", "3 nuit"))
		self.assertIn("Aswè a, 3 nuit. W ap remèt chanm nan lendi 28 desanm anvan midi.\nChanm senp: 7 500 goud", self.guest("3 nuit")["text"])

	def test_10_a_moment(self):
		self.reads(
			self.guest("Bonjou", "Pou yon moman", "8è diswa"),
			"""Men sa nou genyen pou ou.
			Jodi a, soti 8è pou rive 10è diswa (2 èdtan)
			Chanm senp: 1 000 goud
			Chanm klimatize: 2 000 goud
			Ki chanm ou vle?""",
			("Senp, 1 000 G", "Klimatize, 2 000 G", "Chanje lè a"),
		)

	def test_10_nothing_free(self):
		self.hotel.taken = {"S", "K"}
		self.hotel.next_free = {"day": "2026-12-25", "start": "21:30"}
		self.reads(
			self.guest("Bonjou", "Pou yon moman", "8è diswa"),
			"""Nou regrèt sa, pa gen chanm lib pou lè sa a.
			N ap gen yon chanm lib a 9è30 diswa.""",
			("Yon lòt lè", "Pou nuit la", "Pale ak yon moun"),
		)
		self.reads(
			self.guest("Pou nuit la", "Aswè a"),
			"Nou regrèt sa, pa gen chanm lib pou jou sa a.",
			("Yon lòt jou", "Pou yon moman", "Pale ak yon moun"),
		)

	def test_11_the_name(self):
		self.reads(
			self.guest("Bonjou", "Pou nuit la", "Aswè a", "Senp, 2 500 G"),
			"Sou ki non n ap mete demann nan? Yon prenon sifi.",
		)
		self.new()
		self.reads(
			self.guest("Bonjou", "Pou yon moman", "8è diswa", "Senp, 1 000 G"),
			"""Sou ki non n ap mete demann nan? Yon prenon sifi.
			Si w pito pa bay non, peze *San non*. Kòd la ap sifi.""",
			("San non",),
		)

	def test_12_the_request_before_it_leaves(self):
		self.reads(
			self.guest("Bonjou", "Pou yon moman", "8è diswa", "Senp, 1 000 G", "Jan"),
			"""Men demann ou a
			Chanm senp, jodi a, soti 8è pou rive 10è diswa
			Pri: 1 000 goud, sou plas
			Non: Jan
			N ap voye l bay resepsyon an?""",
			("Wi, voye l", "Chanje", "Anile"),
		)
		self.reads(self.guest("Chanje"), "Ki sa w vle chanje?", ("Jou oswa lè a", "Chanm nan", "Non an"))

	def test_13_the_request_has_left(self):
		self.reads(
			self.ask_a_moment(name="Jan"),
			"""Mèsi, Jan. Nou voye demann ou a bay resepsyon an.
			Sa poko yon rezèvasyon. Resepsyon an ap reponn ou isit la anvan 7è45 diswa.
			Kòd ou: K7M4X""",
			("Anile demann nan",),
			"soon",
		)

	def test_13_when_nobody_answers_at_night(self):
		self.hotel.now = self.hotel.now.replace(hour=23)
		self.hotel.minutes_to_answer = 5
		self.reads(
			self.guest("Bonjou", "Pou nuit la", "Demen", "Senp, 2 500 G", "Jan", "Wi, voye l"),
			"""Mèsi, Jan. Nou voye demann ou a bay resepsyon an.
			Sa poko yon rezèvasyon.
			Resepsyon an pa reponn sou liy sa a lannuit. L ap reponn ou isit la demen maten anvan 7è35.
			Si se pou kounye a, pito w pase dirèkteman oswa rele +15550009999.
			Kòd ou: K7M4X""",
			("Anile demann nan",),
			"soon",
		)

	def test_14_and_15_confirmed(self):
		self.ask_a_moment(name="Jan")
		self.hotel.confirm("2026-12-25T20:30")
		self.reads(self.tick(), "Nou gen nouvèl pou ou.", ("Wè nouvèl la",))
		self.reads(
			self.guest("Wè nouvèl la"),
			"""Rezèvasyon ou a konfime, Jan. Kòd ou: K7M4X
			Chanm senp, jodi a, soti 8è pou rive 10è diswa
			Pri: 1 000 goud, sou plas
			N ap kenbe chanm nan pou ou jiska 8è30 diswa. Apre lè sa a, nou ka bay yon lòt moun li.
			Lè w rive, bay non ou oswa kòd la nan resepsyon an.""",
			("Adrès la", "Anile"),
		)

	def test_15_a_night_and_a_moment_without_a_name(self):
		night = self.answered("ht", night=True)["text"].splitlines()
		self.assertEqual(night[1:3], ["Chanm klimatize, aswè a, 1 nuit. W ap remèt chanm nan demen anvan midi.", "Pri: 4 000 goud, sou plas"])
		nameless = self.answered("ht")["text"].splitlines()
		self.assertEqual((nameless[0], nameless[-1]), ("Rezèvasyon ou a konfime. Kòd ou: K7M4X", "Lè w rive, bay kòd la nan resepsyon an."))

	def test_15_at_another_price(self):
		self.reads(
			self.answered("ht", name="Jan", total=1250),
			"""Rezèvasyon ou a konfime, Jan. Kòd ou: K7M4X
			Chanm senp, jodi a, soti 8è pou rive 10è diswa
			Gen yon ti chanjman.
			Pri a se 1 250 goud kounye a, li pa 1 000 goud ankò.
			Si sa pa bon pou ou, peze *Anile*.
			N ap kenbe chanm nan pou ou jiska 8è30 diswa. Apre lè sa a, nou ka bay yon lòt moun li.
			Lè w rive, bay non ou oswa kòd la nan resepsyon an.""",
			("Adrès la", "Anile"),
		)

	def test_16_refused(self):
		self.reads(
			self.answered("ht", name="Jan", state="declined"),
			"Nou regrèt sa, Jan. Lotèl la pa ka pran demann ou a (K7M4X).",
			("Yon lòt lè", "Pale ak yon moun"),
		)
		self.reads(
			self.answered("ht", name="Jan", state="declined", reason="none_free"),
			"""Nou regrèt sa, Jan. Lotèl la pa ka pran demann ou a (K7M4X).
			Pa gen chanm lib ankò pou lè sa a.""",
			("Yon lòt lè", "Pale ak yon moun"),
		)
		self.reads(
			self.answered("ht", night=True, state="declined", reason="none_free"),
			"""Nou regrèt sa, Jan. Lotèl la pa ka pran demann ou a (K7M4X).
			Pa gen chanm lib ankò pou jou sa a.""",
			("Yon lòt jou", "Pale ak yon moun"),
		)

	def test_17_no_answer(self):
		self.reads(
			self.answered("ht", name="Jan", state="expired"),
			"""Eskize nou, Jan. Resepsyon an poko reponn, kidonk demann ou a (K7M4X) pa konfime.
			Ou ka rele +15550009999, oswa pase dirèkteman, n a ba w sa ki lib.""",
			("Eseye ankò", "Kite sa"),
		)
		self.reads(self.guest("Kite sa"), "Dakò. Ekri nou lè w vle.", then="end")

	def test_a_room_given_back_because_nobody_came(self):
		self.reads(
			self.answered("ht", name="Jan", state="released"),
			"Lè a pase, Jan, nou pa kenbe chanm nan ankò. Demann ou a (K7M4X) fèmen.",
			("Eseye ankò", "Kite sa"),
		)

	def test_18_cancelling(self):
		self.ask_a_moment()
		self.reads(self.guest("Anile demann nan"), "Ou vle anile demann ou a (K7M4X)?", ("Wi, anile l", "Non, kenbe l"), "soon")
		self.reads(self.guest("Wi, anile l"), "Sa fèt, demann ou a (K7M4X) anile. Mèsi dèske w fè nou konnen.", then="end")
		self.answered("ht")
		self.hotel.answer("arrived")
		self.reads(
			self.guest("Anile", "Wi, anile l"),
			"Nou pa ka anile l sou liy sa a. Tanpri rele resepsyon an nan +15550009999.",
			then="end",
		)
		self.new()
		self.reads(
			self.guest("Bonjou", "Pou nuit la", "anile"),
			"Dakò, nou kanpe la. Anyen pa ale nan resepsyon an. Ekri nou lè w vle.",
			then="end",
		)

	def test_19_the_guest_writes_again(self):
		self.ask_a_moment(name="Jan")
		self.kept = None
		self.reads(
			self.guest("Bonjou"),
			"Bonswa ankò. Demann ou a (K7M4X) toujou nan men resepsyon an. L ap reponn ou anvan 7è45 diswa.",
			("Anile l", "Pale ak yon moun"),
			"soon",
		)
		self.answered("ht", name="Jan")
		self.kept = None
		self.reads(
			self.guest("Bonjou"),
			"""Bonswa ankò, Jan. Rezèvasyon ou a (K7M4X) konfime.
			Chanm senp, jodi a, soti 8è pou rive 10è diswa. N ap kenbe l pou ou jiska 8è30 diswa.""",
			("Adrès la", "Anile l", "Pale ak yon moun"),
		)
		self.new()
		self.hotel.standing = "call_only"
		self.reads(self.guest("Bonjou"), "Bonswa. Pou yon chanm, tanpri rele resepsyon an nan +15550009999.", then="end")

	def test_20_the_wrong_turns(self):
		self.guest("Bonjou", "Pou nuit la")
		days = ("Aswè a", "Demen", "Yon lòt jou")
		self.reads(self.guest(""), "Sou liy sa a, nou ka li mesaj ekri sèlman. Ekri repons ou a, oswa rele +15550009999.", days)
		self.reads(self.guest("???"), "Eskize nou, nou pa byen konprann.\nPou ki jou?", days)
		self.reads(
			self.guest("blabla"),
			"Nou poko konprann. Peze youn nan bouton yo, oswa ekri *moun* pou pale ak resepsyon an.\nPou ki jou?",
			days,
		)
		self.reads(
			self.guest("blabla"),
			"""Pou pale ak resepsyon an, rele +15550009999.
			Ou ka ekri mesaj ou a isit la tou, n ap pase l bay resepsyon an.""",
		)
		self.new()
		self.guest("Bonjou", "Pou yon moman", "Pita jodi a", "blabla")
		self.reads(
			self.guest("blabla"),
			"""Nou poko konprann. Ekri *moun* pou pale ak resepsyon an.
			A ki lè? Ekri lè a, pa egzanp *8è* oswa *8è30*.""",
		)
		self.reads(
			self.guest("6è diswa"),
			"""Lè sa a pase deja. Ban nou yon lòt lè.
			A ki lè? Ekri lè a, pa egzanp *8è* oswa *8è30*.""",
		)
		self.new()
		self.reads(
			self.guest("Bonjou", "Pou nuit la", "Yon lòt jou", "26 mas"),
			"""Nou pran demann pou 30 jou k ap vini yo sèlman. Pou pi lwen, rele +15550009999.
			Ki jou? Ekri jou a, pa egzanp *samdi* oswa *26*.""",
			("Demen", "Apre demen"),
		)
		self.reads(
			self.guest("retounen", "Aswè a", "Senp, 2 500 G", "non"),
			"""Tanpri ekri yon non.
			Sou ki non n ap mete demann nan? Yon prenon sifi.""",
		)
		self.new()
		self.reads(self.guest("Bonjou", late=True), "Eskize nou pou reta a. Ki sa nou ka fè pou ou?", self.FIRST)

	def test_20_the_hotel_does_not_answer(self):
		self.guest("Bonjou", "Pou nuit la")
		self.hotel.broken = {"quote"}
		cannot = "Nou pa ka tcheke chanm yo kounye a. Tanpri rele resepsyon an nan +15550009999."
		self.reads(self.guest("Aswè a"), cannot)
		self.hotel.broken = set()
		self.assertIn("Aswè a, 1 nuit.", self.guest("Aswè a")["text"])         # nothing he said was lost
		self.new()
		self.hotel.broken = {"hello"}
		self.reads(self.guest("Bonjou"), cannot, then="end")


class TestTheScreensInFrench(Conversation):
	FIRST = ("Pour la nuit", "Pour un moment", "Autre chose")

	def test_1_the_welcome(self):
		self.reads(
			self.guest("Bonjour"),
			"""Bonsoir. Hôtel Palmiers vous souhaite la bienvenue.
			Il vous faut une chambre pour la nuit ou pour un moment ?
			Cette ligne est automatique. C'est la réception qui confirme votre demande.
			Kreyòl : ekri KR.""",
			self.FIRST,
		)

	def test_2_to_5_the_other_needs(self):
		self.reads(
			self.guest("Bonjour", "Autre chose"),
			"Que pouvons-nous faire pour vous ?",
			("Les prix", "L'adresse", "Parler à quelqu'un"),
		)
		self.reads(
			self.guest("Les prix"),
			"""Prix des chambres
			Chambre simple : 1 000 gourdes le moment (2 heures), 2 500 gourdes la nuit
			Chambre climatisée : 2 000 gourdes le moment, 4 000 gourdes la nuit
			Vous payez sur place, à l'arrivée.""",
			("Pour la nuit", "Pour un moment", "L'adresse"),
		)
		self.reads(
			self.guest("L’adresse"),                                  # the apostrophe of a telephone
			"""Adresse de l'hôtel
			12, rue des Palmiers
			Téléphone de la réception : +15550009999""",
			("Pour la nuit", "Pour un moment", "Parler à quelqu'un"),
		)
		self.reads(
			self.guest("Parler à quelqu'un"),
			"""Pour parler à la réception, appelez le +15550009999.
			Vous pouvez aussi écrire votre message ici, nous le transmettons à la réception.""",
		)
		self.reads(
			self.guest("Y a-t-il un parking ?"),
			"Merci, votre message est arrivé à la réception. Si c'est urgent, appelez plutôt le +15550009999.",
		)

	def test_6_to_8_when_for_a_moment(self):
		self.reads(
			self.guest("Bonjour", "Pour un moment"),
			"""Quand venez-vous ?
			Vous pouvez aussi écrire l'heure, par exemple *20 h*.""",
			("Maintenant", "Tout à l'heure", "Un autre jour"),
		)
		self.reads(self.guest("Tout à l'heure"), "À quelle heure ? Écrivez l'heure, par exemple *20 h* ou *20 h 30*.")
		self.reads(
			self.guest("retour", "Un autre jour"),
			"Quel jour ? Écrivez le jour, par exemple *samedi* ou *le 26*.",
			("Demain", "Après-demain"),
		)
		self.reads(self.guest("Après-demain", "8 h"), "8 h du matin ou 8 h du soir ?", ("8 h du matin", "8 h du soir"))
		self.assertIn("Après-demain, de 8 h à 10 h (2 heures)", self.guest("8 h du matin")["text"])
		self.reads(
			self.guest("retour", "3h30"),
			"3 h 30 du matin ou 3 h 30 de l'après-midi ?",
			("3 h 30 du matin", "3 h 30, après-midi"),
		)
		self.assertIn("Après-demain, de 15 h 30 à 17 h 30 (2 heures)", self.guest("3 h 30, après-midi")["text"])

	def test_9_and_10_a_night(self):
		self.reads(self.guest("Bonjour", "Pour la nuit"), "Pour quel jour ?", ("Ce soir", "Demain", "Un autre jour"))
		self.reads(
			self.guest("Ce soir"),
			"""Voici ce que nous avons pour vous.
			Ce soir, 1 nuit. Départ demain avant midi.
			Chambre simple : 2 500 gourdes
			Chambre climatisée : 4 000 gourdes
			Quelle chambre voulez-vous ?""",
			("Simple, 2 500 G", "Climatisée, 4 000 G", "Plus de nuits"),
		)
		self.reads(self.guest("Plus de nuits"), "Combien de nuits ?", ("2 nuits", "3 nuits"))
		self.assertIn("Ce soir, 2 nuits. Départ après-demain avant midi.\nChambre simple : 5 000 gourdes", self.guest("deux nuits")["text"])

	def test_10_a_moment(self):
		self.reads(
			self.guest("Bonjour", "Pour un moment", "20 h"),
			"""Voici ce que nous avons pour vous.
			Aujourd'hui, de 20 h à 22 h (2 heures)
			Chambre simple : 1 000 gourdes
			Chambre climatisée : 2 000 gourdes
			Quelle chambre voulez-vous ?""",
			("Simple, 1 000 G", "Climatisée, 2 000 G", "Changer l'heure"),
		)

	def test_10_nothing_free(self):
		self.hotel.taken = {"S", "K"}
		self.hotel.next_free = {"day": "2026-12-25", "start": "21:30"}
		self.reads(
			self.guest("Bonjour", "Pour un moment", "20 h"),
			"""Nous sommes désolés, aucune chambre n'est libre à cette heure.
			La première chambre libre est à 21 h 30.""",
			("Une autre heure", "Pour la nuit", "Parler à quelqu'un"),
		)
		self.reads(
			self.guest("Pour la nuit", "Ce soir"),
			"Nous sommes désolés, aucune chambre n'est libre ce jour-là.",
			("Un autre jour", "Pour un moment", "Parler à quelqu'un"),
		)

	def test_11_the_name(self):
		self.reads(
			self.guest("Bonjour", "Pour la nuit", "Ce soir", "Simple, 2 500 G"),
			"À quel nom mettons-nous la demande ? Un prénom suffit.",
		)
		self.new()
		self.reads(
			self.guest("Bonjour", "Pour un moment", "20 h", "Simple, 1 000 G"),
			"""À quel nom mettons-nous la demande ? Un prénom suffit.
			Si vous préférez ne pas donner de nom, appuyez sur *Sans nom*. Le code suffira.""",
			("Sans nom",),
		)

	def test_12_the_request_before_it_leaves(self):
		self.reads(
			self.guest("Bonjour", "Pour un moment", "20 h", "Simple, 1 000 G", "Jean"),
			"""Voici votre demande
			Chambre simple, aujourd'hui de 20 h à 22 h
			Prix : 1 000 gourdes, sur place
			Nom : Jean
			Nous l'envoyons à la réception ?""",
			("Oui, envoyer", "Modifier", "Annuler"),
		)
		self.reads(self.guest("Modifier"), "Que voulez-vous modifier ?", ("Le jour ou l'heure", "La chambre", "Le nom"))

	def test_13_the_request_has_left(self):
		self.reads(
			self.ask_a_moment("fr", name="Jean"),
			"""Merci, Jean. Votre demande est partie.
			Ce n'est pas encore une réservation. La réception vous répond ici avant 19 h 45.
			Votre code : K7M4X""",
			("Annuler la demande",),
			"soon",
		)

	def test_13_when_nobody_answers_at_night(self):
		self.hotel.now = self.hotel.now.replace(hour=23)
		self.hotel.minutes_to_answer = 5
		self.reads(
			self.guest("Bonjour", "Pour la nuit", "Demain", "Simple, 2 500 G", "Jean", "Oui, envoyer"),
			"""Merci, Jean. Votre demande est partie.
			Ce n'est pas encore une réservation.
			La réception ne répond pas sur cette ligne la nuit. Elle vous répondra ici demain matin avant 7 h 35.
			Si c'est pour maintenant, passez plutôt directement ou appelez le +15550009999.
			Votre code : K7M4X""",
			("Annuler la demande",),
			"soon",
		)

	def test_14_and_15_confirmed(self):
		self.ask_a_moment("fr", name="Jean")
		self.hotel.confirm("2026-12-25T20:30")
		self.reads(self.tick(), "Nous avons du nouveau pour vous.", ("Voir le message",))
		self.reads(
			self.guest("Voir le message"),
			"""C'est confirmé, Jean. Votre code : K7M4X
			Chambre simple, aujourd'hui de 20 h à 22 h
			Prix : 1 000 gourdes, sur place
			Nous gardons la chambre pour vous jusqu'à 20 h 30. Passé cette heure, elle peut être donnée à quelqu'un d'autre.
			À l'arrivée, donnez votre nom ou le code à la réception.""",
			("L'adresse", "Annuler"),
		)

	def test_15_a_night_and_a_moment_without_a_name(self):
		night = self.answered("fr", night=True)["text"].splitlines()
		self.assertEqual(night[1:3], ["Chambre climatisée, ce soir, 1 nuit. Départ demain avant midi.", "Prix : 4 000 gourdes, sur place"])
		nameless = self.answered("fr")["text"].splitlines()
		self.assertEqual((nameless[0], nameless[-1]), ("C'est confirmé. Votre code : K7M4X", "À l'arrivée, donnez le code à la réception."))

	def test_15_at_another_price(self):
		self.reads(
			self.answered("fr", name="Jean", total=1250),
			"""C'est confirmé, Jean. Votre code : K7M4X
			Chambre simple, aujourd'hui de 20 h à 22 h
			Il y a un petit changement.
			Le prix est maintenant de 1 250 gourdes, et non plus 1 000 gourdes.
			Si cela ne vous convient pas, appuyez sur *Annuler*.
			Nous gardons la chambre pour vous jusqu'à 20 h 30. Passé cette heure, elle peut être donnée à quelqu'un d'autre.
			À l'arrivée, donnez votre nom ou le code à la réception.""",
			("L'adresse", "Annuler"),
		)

	def test_16_refused(self):
		self.reads(
			self.answered("fr", name="Jean", state="declined"),
			"Nous sommes désolés, Jean. L'hôtel ne peut pas prendre la demande K7M4X.",
			("Une autre heure", "Parler à quelqu'un"),
		)
		self.reads(
			self.answered("fr", name="Jean", state="declined", reason="none_free"),
			"""Nous sommes désolés, Jean. L'hôtel ne peut pas prendre la demande K7M4X.
			Il n'y a plus de chambre libre à cette heure.""",
			("Une autre heure", "Parler à quelqu'un"),
		)
		self.reads(
			self.answered("fr", night=True, state="declined", reason="none_free"),
			"""Nous sommes désolés, Jean. L'hôtel ne peut pas prendre la demande K7M4X.
			Il n'y a plus de chambre libre ce jour-là.""",
			("Un autre jour", "Parler à quelqu'un"),
		)

	def test_17_no_answer(self):
		self.reads(
			self.answered("fr", name="Jean", state="expired"),
			"""Excusez-nous, Jean. La réception n'a pas encore répondu, la demande K7M4X n'est donc pas confirmée.
			Vous pouvez appeler le +15550009999 ou passer directement, nous vous donnerons ce qui est libre.""",
			("Réessayer", "Non, merci"),
		)
		self.reads(self.guest("Non, merci"), "D'accord. Écrivez-nous quand vous voulez.", then="end")

	def test_a_room_given_back_because_nobody_came(self):
		self.reads(
			self.answered("fr", name="Jean", state="released"),
			"L'heure est passée, Jean, nous ne gardons plus la chambre. La demande K7M4X est fermée.",
			("Réessayer", "Non, merci"),
		)

	def test_18_cancelling(self):
		self.ask_a_moment("fr")
		self.reads(
			self.guest("Annuler la demande"), "Voulez-vous annuler la demande K7M4X ?", ("Oui, annuler", "Non, la garder"), "soon"
		)
		self.reads(
			self.guest("Oui, annuler"), "C'est fait, la demande K7M4X est annulée. Merci de nous avoir prévenus.", then="end"
		)
		self.answered("fr")
		self.hotel.answer("arrived")
		self.reads(
			self.guest("Annuler", "Oui, annuler"),
			"Nous ne pouvons pas l'annuler sur cette ligne. Merci d'appeler la réception au +15550009999.",
			then="end",
		)
		self.new()
		self.reads(
			self.guest("Bonjour", "Pour la nuit", "annuler"),
			"D'accord, nous en restons là. Rien n'est parti à la réception. Écrivez-nous quand vous voulez.",
			then="end",
		)

	def test_19_the_guest_writes_again(self):
		self.ask_a_moment("fr", name="Jean")
		self.kept = None
		self.reads(
			self.guest("Bonjour"),
			"Rebonsoir. La demande K7M4X est toujours entre les mains de la réception. Elle vous répond avant 19 h 45.",
			("L'annuler", "Parler à quelqu'un"),
			"soon",
		)
		self.answered("fr", name="Jean")
		self.kept = None
		self.reads(
			self.guest("Bonjour"),
			"""Rebonsoir, Jean. La réservation K7M4X est confirmée.
			Chambre simple, aujourd'hui de 20 h à 22 h. Nous la gardons pour vous jusqu'à 20 h 30.""",
			("L'adresse", "L'annuler", "Parler à quelqu'un"),
		)
		self.new()
		self.hotel.standing = "call_only"
		self.reads(self.guest("Bonjour"), "Bonsoir. Pour une chambre, merci d'appeler la réception au +15550009999.", then="end")

	def test_20_the_wrong_turns(self):
		self.guest("Bonjour", "Pour la nuit")
		days = ("Ce soir", "Demain", "Un autre jour")
		self.reads(self.guest(""), "Cette ligne ne lit que le texte. Écrivez votre réponse, ou appelez le +15550009999.", days)
		self.reads(self.guest("blabla"), "Excusez-nous, nous n'avons pas bien compris.\nPour quel jour ?", days)
		self.reads(
			self.guest("blabla"),
			"""Nous n'avons toujours pas compris. Appuyez sur un des boutons, ou écrivez *réception* pour parler à quelqu'un.
			Pour quel jour ?""",
			days,
		)
		self.assertIn("Pour parler à la réception", self.guest("blabla")["text"])
		self.new()
		self.guest("Bonjour", "Pour un moment", "Tout à l'heure", "blabla")
		self.reads(
			self.guest("blabla"),
			"""Nous n'avons toujours pas compris. Écrivez *réception* pour parler à quelqu'un.
			À quelle heure ? Écrivez l'heure, par exemple *20 h* ou *20 h 30*.""",
		)
		self.reads(
			self.guest("18 h"),
			"""Cette heure est déjà passée. Donnez-nous une autre heure.
			À quelle heure ? Écrivez l'heure, par exemple *20 h* ou *20 h 30*.""",
		)
		self.new()
		self.reads(
			self.guest("Bonjour", "Pour la nuit", "Un autre jour", "26 mars"),
			"""Nous prenons les demandes pour les 30 prochains jours seulement. Au-delà, appelez le +15550009999.
			Quel jour ? Écrivez le jour, par exemple *samedi* ou *le 26*.""",
			("Demain", "Après-demain"),
		)
		self.reads(
			self.guest("retour", "Ce soir", "Simple, 2 500 G", "7"),
			"""Merci d'écrire un nom.
			À quel nom mettons-nous la demande ? Un prénom suffit.""",
		)
		self.new()
		self.reads(self.guest("Bonjour", late=True), "Excusez-nous pour le retard. Que pouvons-nous faire pour vous ?", self.FIRST)

	def test_20_the_hotel_does_not_answer(self):
		self.guest("Bonjour", "Pour la nuit")
		self.hotel.broken = {"quote"}
		self.reads(
			self.guest("Ce soir"),
			"Nous ne pouvons pas vérifier les chambres pour l'instant. Merci d'appeler la réception au +15550009999.",
		)


class TestTheStraightPaths(Conversation):
	def test_a_moment_now_without_a_name_takes_five_taps(self):
		"""After the first message: a moment, now, the room, no name, send."""
		for language, first, taps in (
			("ht", "Bonjou", ("Pou yon moman", "Kounye a", "Senp, 1 000 G", "San non", "Wi, voye l")),
			("fr", "Bonjour", ("Pour un moment", "Maintenant", "Simple, 1 000 G", "Sans nom", "Oui, envoyer")),
		):
			with self.subTest(language):
				self.new(language)
				reply = self.guest(first)
				for tap in taps:
					self.assertIn(tap, reply["choices"])
					reply = self.guest(tap)
				(sent,) = self.hotel.requests
				self.assertEqual((sent["kind"], sent["day"], sent["start"]), ("moment", "2026-12-25", "19:30"))
				self.assertEqual((sent["room"], sent["name"], sent["total"], sent["language"]), ("S", None, 1000, language))

	def test_a_night_for_tonight_takes_four_taps_and_a_first_name(self):
		for language, first, answers in (
			("ht", "Bonjou", ("Pou nuit la", "Aswè a", "Klimatize, 4 000 G", None, "Wi, voye l")),
			("fr", "Bonjour", ("Pour la nuit", "Ce soir", "Climatisée, 4 000 G", None, "Oui, envoyer")),
		):
			with self.subTest(language):
				self.new(language)
				reply = self.guest(first)
				for answer in answers:
					if answer:
						self.assertIn(answer, reply["choices"])
					reply = self.guest(answer or "mwen rele Jan")
				(sent,) = self.hotel.requests
				self.assertEqual((sent["kind"], sent["day"], sent["nights"], sent["name"]), ("night", "2026-12-25", 1, "Jan"))

	def test_the_places_of_the_buttons_can_be_typed(self):
		"""For somebody who wants nothing readable in his own messages. The hour has to be written."""
		self.guest("Bonjou", "2", "8è diswa", "1", "1", "1")
		self.assertEqual(self.hotel.requests[0]["room"], "S")

	def test_everything_can_be_typed(self):
		self.guest("bonjou", "yon moman", "demen 3è apremidi", "klimatize", "se pou Mari Jozèf", "wi")
		(sent,) = self.hotel.requests
		self.assertEqual((sent["day"], sent["start"], sent["room"], sent["name"]), ("2026-12-26", "15:00", "K", "Mari Jozèf"))

	def test_nothing_reaches_the_hotel_before_the_last_tap(self):
		self.guest("Bonjou", "Pou yon moman", "8è diswa", "Senp, 1 000 G", "San non")
		self.assertEqual(set(self.hotel.calls), {"hello", "quote"})
		self.assertEqual(self.hotel.requests, [])


class TestTheWayRound(Conversation):
	"""Back, change, another language, another subject, a person: at any step, losing nothing."""

	def test_back(self):
		self.guest("Bonjou", "Pou yon moman", "Pita jodi a", "8è diswa", "Senp, 1 000 G", "Jan")
		for beginning in ("Sou ki non", "Men sa nou genyen", "A ki lè?", "Ki lè w ap vini?", "Bonswa, byenvini", "Bonswa, byenvini"):
			self.assertTrue(self.guest("retounen")["text"].startswith(beginning), beginning)

	def test_back_from_a_detour(self):
		self.guest("Bonjou", "Pou yon moman", "8è diswa", "pri")
		self.assertIn("Jodi a, soti 8è pou rive 10è diswa", self.guest("retounen")["text"])

	def test_changing_a_line_of_the_request_keeps_the_others(self):
		self.guest("Bonjou", "Pou yon moman", "8è diswa", "Senp, 1 000 G", "Jan")
		self.assertIn("Chanm klimatize, jodi a, soti 8è pou rive 10è diswa", self.guest("Chanje", "Chanm nan", "Klimatize, 2 000 G")["text"])
		reply = self.guest("Chanje", "Jou oswa lè a", "9è diswa", "Klimatize, 2 000 G")
		self.assertIn("Chanm klimatize, jodi a, soti 9è pou rive 11è diswa\nPri: 2 000 goud, sou plas\nNon: Jan", reply["text"])
		self.assertIn("Non: Pòl", self.guest("Chanje", "Non an", "Pòl")["text"])

	def test_another_hour_stays_on_the_day_already_given(self):
		self.guest("Bonjou", "Pou yon moman", "samdi 8è diswa", "Chanje lè a")
		self.assertIn("Demen, soti 9è pou rive 11è diswa", self.guest("9è diswa")["text"])

	def test_another_hour_after_now(self):
		self.guest("Bonjou", "Pou yon moman", "Kounye a")
		self.assertIn("Jodi a, soti 10è diswa pou rive minwi", self.guest("10è")["text"])

	def test_the_other_language_in_the_middle(self):
		self.guest("Bonjou", "Pou yon moman", "8è diswa", "Senp, 1 000 G", "Jan")
		self.reads(
			self.guest("FR"),
			"""Voici votre demande
			Chambre simple, aujourd'hui de 20 h à 22 h
			Prix : 1 000 gourdes, sur place
			Nom : Jan
			Nous l'envoyons à la réception ?""",
			("Oui, envoyer", "Modifier", "Annuler"),
		)
		self.assertTrue(self.guest("retour")["text"].startswith("À quel nom"))
		self.assertTrue(self.guest("kreyòl")["text"].startswith("Sou ki non"))
		self.guest("Pòl", "Wi, voye l")
		self.assertIn("La demande K7M4X est toujours", self.guest("français", "bonjour")["text"])

	def test_the_other_language_once_the_request_has_left(self):
		self.ask_a_moment(name="Jan")
		self.assertTrue(self.guest("FR")["text"].startswith("Merci, Jan. Votre demande est partie."))
		self.hotel.confirm("2026-12-25T20:30")
		self.assertTrue(self.guest("KR")["text"].startswith("Rezèvasyon ou a konfime, Jan."))
		self.assertTrue(self.guest("FR")["text"].startswith("C'est confirmé, Jan."))

	def test_a_price_asked_in_the_middle(self):
		self.guest("Bonjou", "Pou nuit la")
		self.assertTrue(self.guest("konbyen")["text"].startswith("Pri chanm yo"))
		self.assertEqual(self.guest("Pou nuit la")["text"], "Pou ki jou?")

	def test_a_message_carries_the_code_and_the_answer_still_comes(self):
		self.ask_a_moment()
		self.assertEqual(self.guest("moun")["then"], "soon")
		self.assertEqual(self.guest("Mwen gen yon machin")["then"], "soon")
		self.assertEqual(self.guest("Li gwo")["then"], "soon")
		self.assertEqual(self.hotel.messages, [("Mwen gen yon machin", "K7M4X"), ("Li gwo", "K7M4X")])
		self.assertEqual(self.tick()["text"], "")
		self.hotel.confirm("2026-12-25T20:30")
		self.assertEqual(self.tick()["text"], "Nou gen nouvèl pou ou.")

	def test_a_person_or_a_cancel_as_the_very_first_word(self):
		self.assertTrue(self.guest("resepsyon")["text"].startswith("Pou pale ak resepsyon an"))
		self.new()
		self.ask_a_moment()
		self.kept = None
		self.assertEqual(self.guest("anile")["text"], "Ou vle anile demann ou a (K7M4X)?")
		self.new()
		self.assertTrue(self.guest("anile")["text"].startswith("Bonswa, byenvini"))      # there is nothing to cancel

	def test_a_sixth_message_is_told_to_call(self):
		self.guest("Bonjou", "moun", "a", "b", "c", "d", "e")
		self.reads(self.guest("f"), "Pou pale ak resepsyon an, rele +15550009999.", then="end")

	def test_every_word_on_every_screen(self):
		"""From every screen a tap can reach: a person, the end, back, the other language, a voice note."""
		person = {"ht": "Pou pale ak resepsyon an", "fr": "Pour parler à la réception"}
		for language in LANGUAGES:
			self.new(language)
			seen, ahead = {}, [((HELLO[language],), None)]
			while ahead:
				path, _screen = ahead.pop(0)
				self.setUp()
				for text in path:
					reply = self.guest(text)
				screen = self.kept["state"] and self.kept["state"]["screen"]
				if not screen or (screen, len(reply["choices"])) in seen or len(path) > 9:
					continue
				seen[screen, len(reply["choices"])] = path
				ahead += [((*path, label), None) for label in reply["choices"]]
				if screen in ("hour", "name"):
					ahead.append(((*path, "demen 10 h" if screen == "hour" else "Jan"), None))
				kept = self.kept
				for word, begins in (("moun", person[language]), ("anile", None), ("retounen", None), ("FR", None), ("KR", None), ("", None)):
					with self.subTest(language=language, screen=screen, word=word):
						self.kept = kept
						answer = self.guest(word)
						self.assertTrue(answer["text"])
						if begins:
							self.assertTrue(answer["text"].startswith(begins))
			self.assertLessEqual(
				{"welcome", "other", "prices", "address", "person", "when", "hour", "part", "day", "night", "rooms", "nights", "name", "summary", "change", "sent", "cancelling", "waiting"},
				{screen for screen, _choices in seen},
			)


class TestWaiting(Conversation):
	def test_a_minute_at_a_time_and_then_five(self):
		self.hotel.minutes_to_answer = 60
		self.ask_a_night()                                           # at 19:30, answered by 20:30
		silent = {"text": "", "choices": []}
		for _minute in range(19):
			self.assertEqual(self.tick(), {**silent, "then": "soon"})
		self.assertEqual(self.tick(), {**silent, "then": "later"})      # 19:50
		for _time in range(7):
			self.assertEqual(self.tick(5), {**silent, "then": "later"})   # until 20:25
		self.assertEqual(self.tick(5)["text"], "Nou gen nouvèl pou ou.")
		self.assertTrue(self.guest("Wè nouvèl la")["text"].startswith("Eskize nou, Jan."))

	def test_a_whole_night_stays_within_the_turns_of_a_conversation(self):
		self.hotel.now = self.hotel.now.replace(hour=22)
		self.hotel.desk = (21 * 60 + 59, 22 * 60)                      # nobody answers for a day
		self.guest("Bonjou", "Pou nuit la", "apre demen", "Senp, 2 500 G", "Jan", "Wi, voye l")
		ticks, then = 0, "soon"
		while then != "end":
			reply = self.tick(1 if then == "soon" else 5)
			self.assertEqual(reply["text"], "")
			ticks, then = ticks + 1, reply["then"]
		self.assertEqual(ticks, 208)                                  # 20 minutes, then 188 times five: sixteen hours

	def test_a_message_comes_through_while_waiting(self):
		self.ask_a_moment()
		for words in ("mèsi", "???"):
			self.assertIn("Demann ou a (K7M4X) toujou nan men resepsyon an.", self.guest(words)["text"])
		self.assertEqual(self.tick()["then"], "soon")
		self.hotel.confirm("2026-12-25T20:30")                        # answered, and he writes before the next reading
		self.assertTrue(self.guest("???")["text"].startswith("Rezèvasyon ou a konfime."))

	def test_the_notice_says_nothing_and_is_the_same_for_every_answer(self):
		notices = set()
		for state in ("confirmed", "declined", "expired"):
			self.new()
			self.ask_a_moment(name="Jan")
			if state == "expired":
				self.hotel.now += dt.timedelta(minutes=20)
			elif state == "confirmed":
				self.hotel.confirm("2026-12-25T20:30")
			else:
				self.hotel.answer(state)
			notices.add(str(self.tick()))
		self.assertEqual(len(notices), 1)

	def test_the_answer_is_marked_as_told_only_when_it_is_read(self):
		self.ask_a_moment()
		self.hotel.confirm("2026-12-25T20:30")
		self.tick()
		self.assertEqual(self.hotel.requests[0]["told"], 0)
		self.guest("wi?")                                            # any words will do: the chat is open
		self.assertEqual(self.hotel.requests[0]["told"], 1)

	def test_an_answer_never_opened_is_the_first_thing_said_next_time(self):
		self.ask_a_moment(name="Jan")
		self.hotel.answer("declined")
		self.tick()
		self.hotel.now += dt.timedelta(hours=5)
		self.assertTrue(self.guest("Bonjou")["text"].startswith("Nou regrèt sa, Jan."))
		self.kept = None
		self.assertTrue(self.guest("Bonjou")["text"].startswith("Bonswa, byenvini"))

	def test_an_answer_opened_hours_later(self):
		self.ask_a_moment(name="Jan")
		self.hotel.confirm("2026-12-25T20:30")
		self.tick()
		self.hotel.now += dt.timedelta(minutes=50)
		self.assertTrue(self.guest("Wè nouvèl la")["text"].startswith("Rezèvasyon ou a konfime, Jan. Kòd ou: K7M4X"))

	def test_after_the_answer_the_line_never_writes_first(self):
		self.assertEqual(self.answered("ht")["then"], "wait")
		self.assertEqual(self.tick(), {"text": "", "choices": [], "then": "wait"})

	def test_a_guest_already_at_the_hotel_is_told_nothing(self):
		self.ask_a_moment()
		self.hotel.answer("arrived")
		self.assertEqual(self.tick(), {"text": "", "choices": [], "then": "end"})

	def test_a_state_lost_while_waiting_is_found_again(self):
		self.ask_a_moment()
		self.kept = None
		for _time in range(2):
			self.assertEqual(self.tick(), {"text": "", "choices": [], "then": "soon"})
		self.kept = None
		self.hotel.confirm("2026-12-25T20:30")
		self.assertEqual(self.tick()["choices"], ["Wè nouvèl la"])
		self.new()
		self.assertEqual(self.tick(), {"text": "", "choices": [], "then": "end"})

	def test_a_fault_while_waiting_is_silent_and_ends_after_the_hour_due(self):
		self.ask_a_moment()                                          # due at 19:45
		self.hotel.broken = {"status", "hello"}
		self.assertEqual(self.tick(), {"text": "", "choices": [], "then": "soon"})
		self.assertEqual(self.tick(18), {"text": "", "choices": [], "then": "soon"})
		self.assertEqual(self.tick(2), {"text": "", "choices": [], "then": "end"})

	def test_a_request_for_now_when_nobody_answers_is_not_promised_an_answer(self):
		"""It ends at half past eleven, long before the reception opens."""
		self.hotel.now = self.hotel.now.replace(hour=23)
		for language, first, words in (
			("ht", "Bonjou", ("Pou yon moman", "Kounye a", "Senp, 1 000 G", "San non", "Wi, voye l")),
			("fr", "Bonjour", ("Pour un moment", "Maintenant", "Simple, 1 000 G", "Sans nom", "Oui, envoyer")),
		):
			with self.subTest(language):
				self.kept, self.hotel.requests = None, []
				lines = self.guest(first, *words)["text"].splitlines()
				self.assertEqual(
					lines[2],
					{"ht": "Resepsyon an pa reponn sou liy sa a lannuit.", "fr": "La réception ne répond pas sur cette ligne la nuit."}[language],
				)
				self.assertIn(TEL, lines[3])


	def test_a_guest_who_asks_again_while_nobody_answers(self):
		"""What he was told when the request left, and no hour at which nobody will be there."""
		for hour, kind, creole_says, french_says in (
			(23, "now", "Resepsyon an pa reponn sou liy sa a lannuit.", "La réception ne répond pas sur cette ligne la nuit."),
			(6, "now", "Resepsyon an pa reponn sou liy sa a kounye a.", "La réception ne répond pas sur cette ligne pour l'instant."),
			(
				23,
				"tomorrow",
				"Resepsyon an pa reponn sou liy sa a lannuit. L ap reponn ou isit la demen maten anvan 7è45.",
				"La réception ne répond pas sur cette ligne la nuit. Elle vous répondra ici demain matin avant 7 h 45.",
			),
		):
			for language, words in (
				("ht", {"now": ("Pou yon moman", "Kounye a", "Senp, 1 000 G"), "tomorrow": ("Pou nuit la", "Demen", "Senp, 2 500 G")}),
				("fr", {"now": ("Pour un moment", "Maintenant", "Simple, 1 000 G"), "tomorrow": ("Pour la nuit", "Demain", "Simple, 2 500 G")}),
			):
				with self.subTest(hour=hour, kind=kind, language=language):
					self.new()
					self.hotel.now = self.hotel.now.replace(hour=hour, minute=0)
					self.guest(HELLO[language], *words[kind], "Jan", "wi" if language == "ht" else "oui")
					self.assertEqual(
						self.guest("???")["text"],
						{
							"ht": f"Demann ou a (K7M4X) toujou nan men resepsyon an. {creole_says}",
							"fr": f"La demande K7M4X est toujours entre les mains de la réception. {french_says}",
						}[language],
					)

	def test_the_desk_that_closes_while_a_request_waits(self):
		"""Sent at five to ten, due at ten past: at ten o'clock that hour is no longer promised."""
		self.hotel.now = self.hotel.now.replace(hour=21, minute=55)
		self.guest("Bonjou", "Pou nuit la", "Demen", "Senp, 2 500 G", "Jan", "Wi, voye l")
		self.assertTrue(self.guest("???")["text"].endswith("L ap reponn ou anvan 10è10 diswa."))
		self.hotel.now += dt.timedelta(minutes=5)
		self.assertTrue(self.guest("???")["text"].endswith("Resepsyon an pa reponn sou liy sa a lannuit."))


class TestBetweenTwoScreens(Conversation):
	"""The hotel does not stand still while a guest makes up his mind."""

	def test_the_price_moves_before_the_request_is_sent(self):
		self.guest("Bonjou", "Pou yon moman", "8è diswa", "Senp, 1 000 G", "Jan")
		self.hotel.kinds[0]["moment"] = 1250
		self.reads(
			self.guest("Wi, voye l"),
			"""Gen yon ti chanjman.
			Pri a se 1 250 goud kounye a, li pa 1 000 goud ankò.
			Men sa nou genyen pou ou.
			Jodi a, soti 8è pou rive 10è diswa (2 èdtan)
			Chanm senp: 1 250 goud
			Chanm klimatize: 2 000 goud
			Ki chanm ou vle?""",
			("Senp, 1 250 G", "Klimatize, 2 000 G", "Chanje lè a"),
		)
		self.assertEqual(self.hotel.requests, [])
		self.assertIn("Pri: 1 250 goud, sou plas\nNon: Jan", self.guest("Senp, 1 250 G")["text"])
		self.guest("Wi, voye l")
		self.assertEqual(self.hotel.requests[0]["total"], 1250)

	def test_the_last_room_goes(self):
		self.guest("Bonjour", "Pour un moment", "Maintenant", "Simple, 1 000 G", "Jean")
		self.hotel.taken = {"S"}
		self.hotel.now += dt.timedelta(minutes=3)
		self.reads(
			self.guest("Oui, envoyer"),
			"""Nous sommes désolés, cette chambre n'est plus libre.
			Voici ce que nous avons pour vous.
			Aujourd'hui, de 19 h 33 à 21 h 33 (2 heures)
			Chambre climatisée : 2 000 gourdes
			Quelle chambre voulez-vous ?""",
			("Climatisée, 2 000 G", "Changer l'heure"),
		)
		self.guest("Climatisée, 2 000 G")
		self.hotel.taken = {"S", "K"}
		self.assertTrue(self.guest("Oui, envoyer")["text"].startswith("Nous sommes désolés, aucune chambre n'est libre à cette heure."))
		self.assertEqual(self.hotel.requests, [])

	def test_a_second_request_shows_the_first(self):
		self.ask_a_moment(name="Jan")
		self.reads(
			self.guest("moman"),
			"Demann ou a (K7M4X) toujou nan men resepsyon an. L ap reponn ou anvan 7è45 diswa.",
			("Anile l", "Pale ak yon moun"),
			"soon",
		)
		# made meanwhile on another channel of the same number
		self.new()
		self.guest("Bonjou", "Pou yon moman", "8è diswa", "Senp, 1 000 G", "Jan")
		self.hotel.request("elsewhere", "moment", "2026-12-25", "20:00", 0, "S", "Jan", "ht", 1000)
		self.assertIn("Demann ou a (K7M4X) toujou", self.guest("Wi, voye l")["text"])
		self.assertEqual(len(self.hotel.requests), 1)

	def test_a_new_request_after_a_refusal_keeps_the_name(self):
		self.answered("ht", name="Jan", state="declined")
		self.assertIn("Non: Jan", self.guest("Yon lòt lè", "9è diswa", "Senp, 1 000 G")["text"])
		self.assertIn("Kòd ou: P3RT9", self.guest("Wi, voye l")["text"])

	def test_a_cancel_that_crosses_the_answer(self):
		self.ask_a_moment(name="Jan")
		self.guest("anile")
		self.hotel.now += dt.timedelta(minutes=15)                    # expired at this very minute
		self.assertTrue(self.guest("wi")["text"].startswith("Eskize nou, Jan."))

	def test_a_request_kept_after_all(self):
		self.ask_a_moment()
		self.assertIn("Demann ou a (K7M4X) toujou nan men resepsyon an.", self.guest("anile", "non")["text"])
		self.answered("fr")
		self.assertIn("La réservation K7M4X est confirmée.", self.guest("Annuler", "Non, la garder")["text"])

	def test_no_thank_you(self):
		"""Written without its comma, or in Creole, where the button is there to be tapped."""
		self.answered("fr", state="expired")
		self.assertEqual(self.guest("non merci")["text"], "D'accord. Écrivez-nous quand vous voulez.")
		self.answered("ht", state="released")
		self.assertEqual(self.guest("Non, mèsi")["text"], "Dakò. Ekri nou lè w vle.")
		self.ask_a_moment()
		self.guest("anile", "non mèsi")
		self.assertEqual(self.hotel.requests[-1]["state"], "waiting")

	def test_more_nights_than_the_hotel_takes_leads_to_a_person(self):
		self.assertTrue(self.guest("Bonjou", "Pou nuit la", "Aswè a", "Plis nuit", "10")["text"].startswith("Pou pale ak"))


class TestTheSameCallTwice(Conversation):
	def test_it_is_answered_the_same_and_moves_nothing(self):
		self.guest("Bonjou", "Pou yon moman", "8è diswa", "Senp, 1 000 G", "San non")
		first = self.guest("Wi, voye l", call="the-one")
		kept, calls = self.kept, list(self.hotel.calls)
		self.assertEqual(self.guest("Wi, voye l", call="the-one"), first)
		self.assertEqual((self.kept, self.hotel.calls), (kept, calls))
		self.assertEqual(len(self.hotel.requests), 1)

	def test_also_when_it_ended_the_conversation(self):
		self.guest("Bonjou")
		self.assertEqual(self.guest("anile", call="last"), self.guest("anile", call="last"))

	def test_a_lost_state_does_not_make_a_second_request(self):
		self.guest("Bonjou", "Pou yon moman", "8è diswa", "Senp, 1 000 G", "San non")
		before = self.kept
		self.guest("Wi, voye l", call="the-one")
		self.kept = before                                           # the request is made, the state was not saved
		self.assertIn("Kòd ou: K7M4X", self.guest("Wi, voye l", call="the-one")["text"])
		self.assertEqual(len(self.hotel.requests), 1)

	def test_a_button_tapped_again_later_is_answered(self):
		self.ask_a_moment()
		self.guest("Anile demann nan", "Non, kenbe l")
		self.hotel.now += dt.timedelta(seconds=16)
		self.assertIn("Demann ou a (K7M4X) toujou", self.guest("Non, kenbe l")["text"])

	def test_a_button_tapped_twice_is_not_an_answer_to_the_next_question(self):
		self.guest("Bonjou", "Pou yon moman", "8è diswa", "Senp, 1 000 G")
		self.reads(self.guest("Senp, 1 000 G"), "")                   # and not somebody of that name
		self.assertTrue(self.guest("Chanje lè a")["text"].startswith("Tanpri ekri yon non."))      # an older button
		self.assertIn("Sou ki non", self.guest("Klimatize, 2 000 G")["text"])
		self.assertIn("Chanm klimatize, jodi a, soti 8è pou rive 10è diswa", self.guest("Jan")["text"])
		self.guest("Wi, voye l")
		self.reads(self.guest("Wi, voye l"), "", then="soon")
		self.assertEqual(len(self.hotel.requests), 1)


class TestTheClock(Conversation):
	def at(self, hours):
		hour, minute = map(int, hours.split(":"))
		self.hotel.now = self.hotel.now.replace(hour=hour, minute=minute)

	def test_good_morning_until_noon_and_good_evening_from_then_on(self):
		for hours, in_creole, in_french in (
			("00:00", "Bonswa", "Bonsoir"),
			("04:59", "Bonswa", "Bonsoir"),
			("05:00", "Bonjou", "Bonjour"),
			("11:59", "Bonjou", "Bonjour"),
			("12:00", "Bonswa", "Bonsoir"),
			("23:59", "Bonswa", "Bonsoir"),
		):
			for heard, welcome, call_us in (
				("Bonjou", f"{in_creole}, byenvini nan Hôtel Palmiers.", f"{in_creole}. Pou yon chanm,"),
				("Bonjour", f"{in_french}. Hôtel Palmiers vous souhaite la bienvenue.", f"{in_french}. Pour une chambre,"),
			):
				with self.subTest(hours=hours, heard=heard):
					self.new()
					self.at(hours)
					self.assertEqual(self.guest(heard)["text"].splitlines()[0], welcome)
					self.new()
					self.at(hours)
					self.hotel.standing = "call_only"
					self.assertTrue(self.guest(heard)["text"].startswith(call_us))

	def test_welcome_back_in_the_morning_and_in_the_evening(self):
		for language, in_the_morning, in_the_evening in (
			("ht", "Bonjou ankò, Jan. Rezèvasyon ou a (K7M4X) konfime.", "Bonswa ankò, Jan. Rezèvasyon ou a (K7M4X) konfime."),
			("fr", "Rebonjour, Jan. La réservation K7M4X est confirmée.", "Rebonsoir, Jan. La réservation K7M4X est confirmée."),
		):
			for hours, said in (("11:59", in_the_morning), ("12:00", in_the_evening)):
				with self.subTest(language=language, hours=hours):
					self.answered(language, name="Jan")
					self.kept = None
					self.at(hours)
					self.assertEqual(self.guest(HELLO[language])["text"].splitlines()[0], said)

	def test_every_greeting_is_understood_at_every_hour(self):
		for hour in range(24):
			for heard, question in (
				("bonjou", "Ou bezwen yon chanm pou nuit la oswa pou yon moman?"),
				("Bonswa!", "Ou bezwen yon chanm pou nuit la oswa pou yon moman?"),
				("bonjour", "Il vous faut une chambre pour la nuit ou pour un moment ?"),
				("Bonsoir", "Il vous faut une chambre pour la nuit ou pour un moment ?"),
			):
				with self.subTest(hour=hour, heard=heard):
					self.new()
					self.at(f"{hour}:10")
					self.assertEqual(self.guest(heard)["text"].splitlines()[1], question)
					self.guest("1")                                        # in the middle, it begins again
					self.assertEqual(self.guest(heard)["text"].splitlines()[1], question)

	def test_half_an_hour_later_the_question_is_forgotten(self):
		self.guest("Bonjou", "Pou nuit la")
		self.hotel.now += dt.timedelta(minutes=30)
		self.assertIn("Aswè a, 1 nuit.", self.guest("Aswè a")["text"])
		self.hotel.now += dt.timedelta(minutes=31)
		self.assertTrue(self.guest("Senp, 2 500 G")["text"].startswith("Bonswa, byenvini"))

	def test_a_message_held_up_on_the_way_does_not_answer_an_old_question(self):
		self.guest("Bonjou", "Pou yon moman")
		self.assertTrue(self.guest("Kounye a", late=True)["text"].startswith("Eskize nou pou reta a."))
		self.assertEqual(self.guest("Pou nuit la")["text"], "Pou ki jou?")

	def after_midnight(self, language, business_date):
		self.new(language)
		self.hotel.now = dt.datetime(2026, 12, 26, 0, 30, tzinfo=ZONE)
		self.hotel.business_date = business_date

	def test_now_at_half_past_midnight(self):
		"""Whether or not the hotel has closed its Friday, it is still the same night."""
		for business_date in (FRIDAY, FRIDAY + dt.timedelta(days=1)):
			with self.subTest(business_date):
				self.after_midnight("ht", business_date)
				reply = self.guest("Bonjou", "Pou yon moman", "Kounye a")
				self.assertIn("Aswè a apre minwi, soti minwi edmi pou rive 2è30 nan maten (2 èdtan)", reply["text"])
				self.assertEqual(self.kept["state"]["offer"]["day"], "2026-12-26")
				self.after_midnight("fr", business_date)
				self.assertIn("Cette nuit, de 0 h 30 à 2 h 30 (2 heures)", self.guest("Bonjour", "Pour un moment", "Maintenant")["text"])

	def test_a_night_at_half_past_midnight(self):
		"""Until Friday is closed the hotel still sells it. Every other day is named by its date."""
		self.after_midnight("ht", FRIDAY)
		self.assertIn("Aswè a, 1 nuit. W ap remèt chanm nan samdi 26 desanm anvan midi.", self.guest("Bonjou", "Pou nuit la", "Aswè a")["text"])
		self.after_midnight("fr", FRIDAY + dt.timedelta(days=1))
		self.assertIn(
			"Samedi 26 décembre, 1 nuit. Départ dimanche 27 décembre avant midi.",
			self.guest("Bonjour", "Pour la nuit", "Ce soir")["text"],
		)

	def test_an_evening_that_goes_past_midnight(self):
		self.assertIn("Jodi a, soti 11è diswa pou rive 1è nan maten", self.guest("Bonjou", "Pou yon moman", "11è diswa")["text"])
		self.assertIn("Aswè a apre minwi, soti 2è pou rive 4è nan maten", self.guest("Chanje lè a", "2è")["text"])


class TestWhatIsSaid(unittest.TestCase):
	"""Days, hours and prices in both languages."""

	NOW = dt.datetime(2026, 12, 25, 19, 30, tzinfo=ZONE)

	def test_hours(self):
		for value, in_creole, in_french in (
			("00:00", "minwi", "minuit"),
			("00:05", "minwi 05", "0 h 05"),
			("01:00", "1è nan maten", "1 h"),
			("09:05", "9è05 nan maten", "9 h 05"),
			("12:00", "midi", "midi"),
			("12:15", "midi eka", "12 h 15"),
			("14:30", "2è30 nan apremidi", "14 h 30"),
			("17:59", "5è59 nan apremidi", "17 h 59"),
			("18:00", "6è diswa", "18 h"),
			("2026-12-25T20:30:00-05:00", "8è30 diswa", "20 h 30"),
		):
			with self.subTest(value):
				self.assertEqual((creole.clock(value), french.clock(value)), (in_creole, in_french))

	def test_days(self):
		for value, in_creole, in_french in (
			("2026-12-25", "jodi a", "aujourd'hui"),
			("2026-12-26", "demen", "demain"),
			("2026-12-27", "apre demen", "après-demain"),
			("2026-12-28", "lendi 28 desanm", "lundi 28 décembre"),
			("2027-01-01", "vandredi premye janvye", "vendredi 1er janvier"),
		):
			with self.subTest(value):
				self.assertEqual((creole.day(value, self.NOW), french.day(value, self.NOW)), (in_creole, in_french))

	def test_the_hour_an_answer_is_due(self):
		for value, in_creole, in_french in (
			("2026-12-25T19:45:00-05:00", "anvan 7è45 diswa", "avant 19 h 45"),
			("2026-12-26T07:30:00-05:00", "demen maten anvan 7è30", "demain matin avant 7 h 30"),
			("2026-12-26T00:15:00-05:00", "aswè a apre minwi anvan minwi eka", "cette nuit avant 0 h 15"),
			("2026-12-26T16:00:00-05:00", "demen anvan 4è nan apremidi", "demain avant 16 h"),
		):
			with self.subTest(value):
				self.assertEqual((creole.by(value, self.NOW), french.by(value, self.NOW)), (in_creole, in_french))

	def test_prices(self):
		for amount, currency, in_creole, in_french in (
			(1000, "HTG", "1 000 goud", "1 000 gourdes"),
			(40.0, "USD", "40 USD", "40 USD"),
			(1250.5, "HTG", "1 250,50 goud", "1 250,50 gourdes"),
			(1250000, "HTG", "1 250 000 goud", "1 250 000 gourdes"),
		):
			with self.subTest(amount):
				self.assertEqual((creole.money(amount, currency), french.money(amount, currency)), (in_creole, in_french))

	def test_the_two_files_say_the_same_things(self):
		def places(sentence):
			return {field for _text, field, _format, _conversion in string.Formatter().parse(sentence) if field}

		self.assertEqual(creole.LABEL.keys(), french.LABEL.keys())
		self.assertEqual({key: places(said) for key, said in creole.SAY.items()}, {key: places(said) for key, said in french.SAY.items()})
		for words in (creole, french):
			self.assertEqual([label for label in words.LABEL.values() if len(label) > 20], [])


class TestAnythingAtAll(Conversation):
	"""Whatever a guest writes and whatever the hotel does meanwhile, there is an answer he can use."""

	WORDS = (
		"", "???", "1", "2", "3", "26", "8è", "8è diswa", "20h30", "demen", "demen 3è", "samdi", "kounye a", "aswè a", "maten", "2 nuit",
		"senp", "Jan", "wi", "non", "anile", "moun", "pri", "adrès", "nuit", "moman", "retounen", "FR", "KR", "Bonjou", "bonjour",
		"bonswa", "bonsoir", "non merci", "stop", "blabla",
	)  # fmt: skip

	def happens(self, chance):
		"""Something at the hotel."""
		hotel = self.hotel
		hotel.now += dt.timedelta(minutes=chance.choice((0, 0, 0, 1, 7, 40)))
		if hotel.now.hour >= 5:
			hotel.business_date = hotel.now.date()
		hotel.taken = set(chance.sample(("S", "K"), chance.choice((0, 0, 0, 1, 2))))
		hotel.kinds[0]["moment"] = chance.choice((1000, 1000, 1000, 1250))
		if hotel.requests and hotel.state(hotel.requests[-1]) == "waiting" and chance.random() < 0.3:
			if chance.random() < 0.5:
				hotel.confirm(str(hotel.now.replace(tzinfo=None) + dt.timedelta(minutes=30)))
			else:
				hotel.answer("declined", reason=chance.choice((None, "none_free")))

	def test_five_hundred_conversations(self):
		reached = set()
		for seed in range(500):
			chance = random.Random(seed)
			self.setUp()
			self.hotel.now += dt.timedelta(minutes=chance.randrange(24 * 60))
			greeting = chance.choice(("Bonjou", "Bonswa", "Bonjour", "Bonsoir"))
			heard, choices, then = [greeting], [], "end"
			reply = self.guest(greeting)
			morning = 5 <= self.hotel.now.hour < 12
			in_creole = greeting in ("Bonjou", "Bonswa")
			answered = ("Bonjou," if morning else "Bonswa,") if in_creole else ("Bonjour." if morning else "Bonsoir.")
			self.assertTrue(reply["text"].startswith(answered), (greeting, self.hotel.now))
			for _turn in range(25):
				choices = reply["choices"] or choices
				self.happens(chance)
				if then in ("soon", "later") and chance.random() < 0.4:
					heard.append("(tick)")
					reply = self.call("tick")
				else:
					heard.append(chance.choice(choices) if choices and chance.random() < 0.7 else chance.choice(self.WORDS))
					reply = self.guest(heard[-1])
					if not reply["text"]:
						self.assertEqual(plain(heard[-1]), plain(heard[-2]), heard)      # silent only for a button tapped twice
				then = reply["then"]
				state = self.kept["state"]
				reached.add(state and state["screen"])
				# a question is never left without a way to answer it, nor a request without an end
				self.assertTrue(state or then == "end", heard)
				waits = self.hotel.requests and self.hotel.state(self.hotel.requests[-1]) == "waiting"
				if waits and state and state.get("code"):
					self.assertIn(then, ("soon", "later"), heard)
				if len(self.hotel.requests) == 3 and not waits:
					break
		# so many that nearly every screen has been part of it
		self.assertLessEqual(
			{"other", "prices", "address", "person", "when", "hour", "part", "day", "night", "rooms", "nights", "none_free", "name"}
			| {"summary", "change", "sent", "waiting", "arrived", "confirmed", "booked", "declined", "expired", "cancelling"},
			reached,
		)


class TestAnyRoomAndAnyPrice(Conversation):
	"""A label stays within its limit and unlike its neighbours, whatever the hotel calls its rooms."""

	def rooms(self, *kinds):
		self.new()
		self.hotel.kinds = [
			{"code": f"R{number}", "ht": label, "fr": label, "short_ht": label[:10].strip(), "short_fr": label[:10].strip(), "moment": price, "night": price}
			for number, (label, price) in enumerate(kinds)
		]
		return self.guest("Bonjou", "Pou nuit la", "Aswè a")

	def test_long_names_and_high_prices(self):
		self.assertEqual(self.rooms(("Prezidansyèl", 1250000))["choices"], ["Prezida, 1 250 000 G", "Plis nuit"])
		self.assertEqual(self.rooms(("Klimatize ak balkon", 12500.5))["choices"][0], "Klimati, 12 500,50 G")

	def test_two_kinds_that_begin_alike(self):
		self.assertEqual(self.rooms(("Chanm senp", 2500), ("Chanm senp ak vantilatè", 2500))["choices"][:2], ["1. Chanm se, 2 500 G", "2. Chanm se, 2 500 G"])

	def test_three_kinds_and_five(self):
		three = self.rooms(("Senp", 1), ("Doub", 2), ("Klimatize", 3))
		self.assertEqual(three["choices"], ["Senp, 1 G", "Doub, 2 G", "Klimatize, 3 G"])
		self.assertIn("Pou plis nuit, ekri konbyen, pa egzanp *2 nuit*.", three["text"])
		self.assertIn("Aswè a, 4 nuit.", self.guest("4 nuit")["text"])
		five = self.rooms(("A1", 1), ("B2", 2), ("C3", 3), ("D4", 4), ("E5", 5))
		self.assertEqual(five["choices"], ["A1, 1 G", "B2, 2 G", "Lòt chanm"])
		self.assertEqual(self.guest("Lòt chanm")["choices"], ["C3, 3 G", "D4, 4 G", "Lòt chanm"])
		self.assertEqual(self.guest("Lòt chanm")["choices"], ["E5, 5 G", "Lòt chanm"])
		self.assertIn("Sou ki non", self.guest("E5, 5 G")["text"])


if __name__ == "__main__":
	unittest.main()
