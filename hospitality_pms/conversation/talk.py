"""One turn of the conversation: what the guest wrote goes in, what he reads comes out.

`turn` is the whole interface. It is given what was kept of the conversation, the event, a
function that makes one of the six calls of a booking request, and the present on the
property's clock. It gives back the reply and what to keep. It reads no clock, no database
and no session.

What is kept
------------
The screen, what the guest has answered so far, and the labels on his screen, since a tap
comes back as the words of its label. Nothing of the hotel is kept but the rooms and prices
he was shown, which have to be the ones he is asked about. A conversation that is lost, or
left for half an hour, starts again from `hello`, which knows what his number has open.

Waiting for the reception
-------------------------
While a request waits, every reply asks the caller to come back: after a minute at first,
then every five. The answer is told in two steps, a notice that says nothing and the answer
itself once the guest asks for it, because a message that arrives after a silence may light
up a telephone lying on a table.
"""

import copy
import datetime as dt

from hospitality_pms.conversation import creole, french, spoken
from hospitality_pms.utils.spoken_time import NOW, PARTS, TODAY, plain, read_name, read_nights

WAIT, SOON, LATER, END = "wait", "soon", "later", "end"

NIGHT, MOMENT = "night", "moment"

LANGUAGES = {"ht": creole, "fr": french}

#: A guest silent for this long is not in the middle of anything any more.
LEFT_AFTER = dt.timedelta(minutes=30)

#: The same button again within this time is one tap that was delivered twice.
DOUBLE_TAP = dt.timedelta(seconds=15)

#: The caller comes back every minute for this long, then every five minutes.
SOON_FOR = dt.timedelta(minutes=20)
#: A conversation may have 250 turns at the caller's. This wait takes 208 of them.
LONGEST_WAIT = dt.timedelta(hours=16)
#: Past the hour an answer is due, one reading is enough to learn it.
ONE_READING = dt.timedelta(minutes=5)

#: Answers kept, for a caller that did not receive one and calls again.
REPLIES_KEPT = 5

WRONG_ANSWERS = 3

# What a guest can write on any screen, the way `plain` leaves it. The labels of the first
# screens are here as well: they stay in the chat, and somebody may tap an old one.
COMMANDS = {
	word: command
	for command, words in {
		"cancel": "anile|anile l|anile demann nan|kite sa|sispann|annuler|l'annuler|annuler la demande|stop",
		"person": "moun|yon moun|pale ak yon moun|resepsyon|resepsyon an|rele m|quelqu'un|parler a quelqu'un|reception"
		"|la reception",
		"prices": "pri|pri yo|konbyen|prix|les prix|tarif|tarifs",
		"address": "adres|adres la|ki kote|kote nou ye|adresse|l'adresse|ou",
		"night": "nuit|nuit la|lannuit|pase nuit|pou nuit la|nuitee|la nuit|pour la nuit",
		"moment": "moman|yon moman|pou yon moman|moment|un moment|pour un moment",
		"back": "retounen|tounen|retour",
	}.items()
	for word in words.split("|")
}
LANGUAGE_WORDS = {
	**dict.fromkeys(("kr", "kreyol", "creole", "ht"), "ht"),
	**dict.fromkeys(("fr", "francais"), "fr"),
}
#: The first word of a conversation, which also tells its language.
GREETINGS = {
	**dict.fromkeys(("bonjou", "bonswa", "chanm", "alo"), "ht"),
	**dict.fromkeys(("bonjour", "bonsoir", "salut", "chambre", "allo"), "fr"),
}
#: Every fixed label. An old one tapped where a name is asked is not somebody's name.
BUTTONS = {plain(label) for words in LANGUAGES.values() for label in words.LABEL.values()}

YES = ("wi", "ok", "dako", "se sa", "oui", "d'accord")
NO = ("non", "pa sa", "non mesi", "non, mesi", "non merci", "non, merci")

#: Screens that can be answered by yes or no, and the place of each answer's button.
YES_AND_NO = {"summary": (0, 1), "cancelling": (0, 1), "expired": (0, 1), "released": (0, 1)}

#: Screens where a figure is the answer itself, so "2" is not the second button.
FIGURES_ARE_ANSWERS = ("when", "hour", "day", "night", "nights")

#: Screens on which the day or the hour is asked.
ASKING_WHEN = ("when", "hour", "part", "day", "night")

#: Screens "back" returns to. The others are answers or detours.
RETURN_TO = ("welcome", "other", "when", "hour", "day", "night", "rooms", "nights", "name", "summary")

#: Screens that speak of the rooms last offered.
BESIDE_AN_OFFER = ("rooms", "nights", "name", "summary", "change")

#: Screens that tell where a request stands, and what they tell.
STANDINGS = {
	"sent": "waiting",
	"waiting": "waiting",
	"confirmed": "confirmed",
	"booked": "confirmed",
	"declined": "declined",
	"expired": "expired",
	"released": "released",
}

#: What a state of a request is told as, once the guest asks. A reservation the desk has
#: cancelled is a refusal to him, and somebody already in the room is still expected.
TOLD_AS = {
	"waiting": "waiting",
	"confirmed": "confirmed",
	"arrived": "confirmed",
	"declined": "declined",
	"cancelled": "declined",
	"expired": "expired",
	"released": "released",
	"no_show": "released",
}

#: Sentences that open with a greeting, "Bonjou" until noon and "Bonswa" from then on. The words
#: files have one of each.
GREETED = ("welcome", "hello_again", "call_only")

ASKED = ("kind", "day", "hour", "part", "nights")
STAY_FIELDS = (
	"kind", "day", "start", "end", "nights", "departure_day", "departure_hour", "currency",
)  # fmt: skip
ROOM_FIELDS = ("code", "label", "short_label", "total")


class NoAnswer(Exception):
	"""The hotel's side could not answer. Carries the telephone, all that is left to say."""

	def __init__(self, telephone: str | None = None):
		super().__init__("The hotel's side did not answer.")
		self.telephone = telephone


def turn(kept: dict | None, event: dict, ask, now: dt.datetime) -> tuple[dict, dict]:
	"""Answer one call: the reply, and what to keep until the next.

	`event` has `call`, `event` ("message" or "tick"), `text`, `attachments` and `late`.
	`ask(name, **values)` makes a call for this guest's number, or raises `NoAnswer`.
	A call that comes a second time is answered the same and changes nothing.
	"""
	kept = kept or {}
	replies = kept.get("replies", [])
	for call, reply in replies:
		if call == event["call"]:
			return reply, kept

	state = kept.get("state")
	if state and now - dt.datetime.fromisoformat(state["at"]) > LEFT_AFTER:
		state = None
	talk = _Talk(state, ask, now, event)
	try:
		reply = talk.tick() if event["event"] == "tick" else talk.hear()
		state = talk.state
	except NoAnswer as failed:
		# As if this call had not come: the guest may write the same thing in a minute.
		reply = _without_the_hotel(state, talk, failed, now)
	if reply["then"] == END:
		state = None
	if state:
		state["at"] = now.isoformat()
	return reply, {"state": state, "replies": [*replies, [event["call"], reply]][-REPLIES_KEPT:]}


def _without_the_hotel(state, talk, failed: NoAnswer, now) -> dict:
	pending = (state or {}).get("pending")
	if pending and now > dt.datetime.fromisoformat(pending["due"]) + ONE_READING:
		pending = None
	then = _pace(pending, now) if pending else WAIT if state else END
	if talk.event["event"] == "tick":
		return {"text": "", "choices": [], "then": then if pending else END}
	words = LANGUAGES[(state or talk.state).get("language") or language_of(talk.text) or "ht"]
	return {"text": words.SAY["cannot_check"].format(tel=failed.telephone or "-"), "choices": [], "then": then}


def _pace(pending: dict, now) -> str:
	waited = now - dt.datetime.fromisoformat(pending["since"])
	return SOON if waited < SOON_FOR else LATER if waited < LONGEST_WAIT else END


def language_of(text: str) -> str | None:
	"""The language of a first message, by its greeting or by the word that asks for one."""
	words = plain(text).replace(",", " ").split()
	return next((known[word] for word in words for known in (LANGUAGE_WORDS, GREETINGS) if word in known), None)


class _Screen:
	"""What a screen says. `question` is the part to repeat after an answer that was not read."""

	def __init__(self, *lines, question: str | None = None, choices=()):
		self.lines = [line for line in lines if line]
		self.question = question
		self.choices = list(choices)


class _Talk:
	"""One turn. `state` is a copy, so a turn that fails leaves what was kept as it was."""

	def __init__(self, state, ask, now, event):
		self.state = copy.deepcopy(state) or {}
		self.ask = ask
		self.now = now
		self.event = event
		self.text = str(event.get("text") or "").strip()
		self.said = plain(self.text)
		self.opening = False
		self._facts = None
		self._hello = None

	# -- the two events -------------------------------------------------------

	def tick(self) -> dict:
		"""Time has passed: say nothing, or that there is news."""
		if not self.state:
			standing = self.hello()["number"]["open"]
			self.state["language"] = self.hello()["number"]["language"] or "ht"
			if not standing:
				return self.silence(END)
			if standing["state"] == "waiting":
				self.tell(standing)
				return self.silence()
			self.state["code"] = standing["code"]
			return self.show("arrived")
		self.state.pop("tapped", None)
		if not self.state.get("pending"):
			return self.silence()
		facts = self.ask("status", code=self.state["code"], language=self.state["language"])
		if facts.get("state") == "waiting":
			return self.silence()
		if "error" in facts or facts["state"] == "arrived":
			return self.silence(END)                             # he is at the hotel, or was forgotten
		del self.state["pending"]
		return self.show("arrived")

	def hear(self) -> dict:
		"""The guest has written, or tapped."""
		greeted = self.said in GREETINGS and self.screen != "person"
		if not self.state or self.event.get("late") or greeted:
			return self.open()
		tapped = self.state.pop("tapped", None)
		if self.now - dt.datetime.fromisoformat(self.state["at"]) > DOUBLE_TAP:
			tapped = None
		if not self.text:
			return self.reply([self.say("text_only")], self.state["choices"])
		action = self._choice()
		if action:
			reply = self.act(action)
			if not self.said.isdigit():
				self.state["tapped"] = self.said
			return reply
		if tapped == self.said:
			return self.silence()                                # the last button, tapped twice
		if self.said in LANGUAGE_WORDS:
			return self.speak(LANGUAGE_WORDS[self.said])
		command = COMMANDS.get(self.said)
		if self.screen == "arrived" and command not in ("cancel", "person"):
			return self.tell(self.facts())                       # whatever he writes, he is there to read it
		return self.act(command) if command else self.read()

	def open(self) -> dict:
		"""The first words of a conversation, or of one that starts again."""
		before = self.state
		language = language_of(self.text) or before.get("language")
		self.state = {"language": language} if language else {}
		number = self.hello()["number"]
		self.state["language"] = language or number["language"] or "ht"
		self.opening = True
		standing = number["open"]
		command = COMMANDS.get(self.said)
		if standing:
			self.state["code"] = standing["code"]
			if before.get("pending") and before["code"] == standing["code"]:
				self.state["pending"] = before["pending"]
			if standing["state"] == "waiting":
				self._wait_for(standing)
			if command in ("cancel", "person"):
				return self.act(command)
			return self.tell(standing)
		if number["standing"] == "call_only":
			return self.end("call_only")
		if command == "person":
			return self.act(command)
		if self.event.get("late"):
			return self.show("late")
		return self.show("welcome", None if self.text else self.say("text_only"))

	# -- reading an answer ----------------------------------------------------

	def _choice(self) -> str | None:
		"""What the button does that was tapped, or named by its place or by yes and no."""
		choices = self.state["choices"]
		for label, action in choices:
			if plain(label) == self.said:
				return action
		place = None
		if self.said in ("1", "2", "3") and self.screen not in FIGURES_ARE_ANSWERS:
			place = int(self.said) - 1
		elif self.screen in YES_AND_NO and self.said in YES + NO:
			place = YES_AND_NO[self.screen][self.said in NO]
		return choices[place][1] if place is not None and place < len(choices) else None

	def act(self, action: str) -> dict:
		name, _colon, value = action.partition(":")
		return getattr(self, f"do_{name}")(*([value] if value else []))

	def read(self) -> dict:
		"""An answer in the guest's own words, to the question on his screen."""
		if self.screen == "person":
			return self.pass_on()
		if self.screen in ("sent", "waiting"):
			return self.tell(self.facts())                       # there is no question: he wants to know
		if not self.said:
			return self.not_read()                               # "???"
		if self.screen == "name":
			for label, code in self._room_buttons():
				if plain(label) == self.said:
					return self.do_room(code)                    # he changes his mind on the screen above
			name = None if self.said in BUTTONS else read_name(self.text)
			if not name:
				return self.not_read("not_a_name")
			self.state["name"] = name
			return self.show("summary")
		if self.screen == "part":
			return self.look(part=self.said) if self.said in PARTS else self._look_at_hour()
		if self.screen == "hour":
			return self._look_at_hour()
		if self.screen in ("when", "day", "night"):
			return self.look(day=self.text, hour=None, part=None)
		if self.screen in ("rooms", "nights", "none_free"):
			return self._read_beside_the_rooms()
		return self.not_read()

	def _read_beside_the_rooms(self) -> dict:
		"""A room by its name, another number of nights, or another hour."""
		if self.screen == "rooms":
			named = [
				room["code"]
				for room in self.state["offer"]["rooms"]
				if self.said in (plain(room["label"]), plain(room["short_label"]))
			]
			if len(named) == 1:
				return self.do_room(named[0])
		if self.state["kind"] == MOMENT:
			return self._look_at_hour()
		if self.screen == "none_free":
			return self.look(day=self.text)
		return self.look(nights=self.text) if read_nights(self.text) else self.not_read()

	def _look_at_hour(self) -> dict:
		"""The hour he has just written, on the day he chose before. "Now" is no day to put an hour on."""
		day = self.state.get("day")
		return self.look(day=TODAY[0] if plain(day) in NOW else day, hour=self.text, part=None)

	def not_read(self, line: str | None = None) -> dict:
		"""Ask the same question again. The third time in a row, offer a person instead."""
		count = self.state.get("wrong", 0) + 1
		if count >= WRONG_ANSWERS:
			return self.show("person")
		screen = getattr(self, f"_{self.screen}")()
		self.state["wrong"] = count
		if not line:
			line = "unclear" if count == 1 else "unclear_again" if screen.choices else "unclear_again_no_button"
		return self.reply([self.say(line), screen.question], screen.choices)

	def speak(self, language: str) -> dict:
		"""The same screen in the other language, the names of the rooms included."""
		self.state["language"] = language
		screen, trail = self.screen, list(self.state.get("trail", []))
		if screen in BESIDE_AN_OFFER:
			reply = self.look()
			if self.screen != "rooms" or not self._keeps_its_room() or screen == "rooms":
				return reply
			self.state.update(screen=screen, trail=trail)
		if screen in STANDINGS and STANDINGS[screen] != TOLD_AS[self.facts()["state"]]:
			return self.tell(self.facts())                       # it has moved on meanwhile
		return self.show(screen)

	def _keeps_its_room(self) -> bool:
		return not self.state.get("room") or self._room() is not None

	# -- what the hotel is asked ----------------------------------------------

	def hello(self) -> dict:
		if not self._hello:
			self._hello = self.ask("hello", language=self.state.get("language"))
		return self._hello

	def facts(self) -> dict:
		"""Where the guest's request stands now."""
		if not self._facts:
			self._facts = self.ask("status", code=self.state["code"], language=self.state["language"])
			if "error" in self._facts:
				raise NoAnswer(self.hello()["hotel"]["telephone"])
		return self._facts

	def look(self, *lead, **asked) -> dict:
		"""Ask for the rooms of what the guest has said so far, and go where the answer leads."""
		asked = {**{name: self.state.get(name) for name in ASKED}, **asked}
		answer = self.ask("quote", **asked, language=self.state["language"])
		error, need = answer.get("error"), answer.get("need")
		if error == "unclear":
			return self.not_read()
		if error in ("past", "too_far"):
			past = "past_day" if asked["kind"] == NIGHT else "past_hour"
			line = self.say(past if error == "past" else "too_far", days=self.hello()["offer"]["days_ahead"])
			if self.screen not in ASKING_WHEN:
				return self.show(self._asks_when(), line)
			screen = getattr(self, f"_{self.screen}")()
			return self.reply([line, screen.question], screen.choices)
		if error == "too_long":
			return self.show("person")
		if error not in (None, "none_free", "closed"):
			raise NoAnswer(self.hello()["hotel"]["telephone"])

		self.state.update(asked)
		if need == "morning_or_evening":
			self.state["readings"] = answer["readings"]
			return self.show("part")
		if need:
			return self.show(self._asks_when() if need == "day" else "hour")
		self.state.pop("readings", None)
		if {plain(asked["day"]), plain(asked["hour"])} & set(NOW):
			self.state.update(day=NOW[0], hour=None, part=None)
		elif answer.get("day"):
			# Said as a date from here on, so that "tomorrow" is not read again after midnight.
			self.state.update(day=answer["day"], hour=answer["start"], part=None)
		if error:
			self.state["next_free"] = answer.get("next_free")
			return self.show("none_free")
		self.state["offer"] = {
			**{name: answer[name] for name in STAY_FIELDS},
			"rooms": [{name: room[name] for name in ROOM_FIELDS} for room in answer["rooms"] if room["free"]],
			"asked": {name: self.state.get(name) for name in ASKED},
		}
		self.state["page"] = 0
		return self.show("rooms", *lead)

	def _asks_when(self) -> str:
		return "night" if self.state["kind"] == NIGHT else "when"

	def _room_buttons(self) -> list[tuple[str, str]]:
		rooms = self.state["offer"]["rooms"]
		labels = spoken.room_buttons(rooms, self.state["offer"]["currency"])
		return [(label, room["code"]) for label, room in zip(labels, rooms, strict=True)]

	def _room(self) -> dict | None:
		return next((room for room in self.state["offer"]["rooms"] if room["code"] == self.state.get("room")), None)

	# -- what a button or a word does -----------------------------------------

	def do_night(self) -> dict:
		return self._begin(NIGHT)

	def do_moment(self) -> dict:
		return self._begin(MOMENT)

	def _begin(self, kind: str) -> dict:
		if self.is_open():
			return self.tell(self.facts())                       # one request at a time
		for name in ("code", "over", "offer", "room", "next_free", "readings", *ASKED):
			self.state.pop(name, None)
		self.state.update(kind=kind, screen=None, trail=["welcome"])
		return self.show(self._asks_when())

	def do_again(self) -> dict:
		return self._begin(self.state["kind"])

	def do_other(self) -> dict:
		return self.show("other")

	def do_prices(self) -> dict:
		return self.show("prices")

	def do_address(self) -> dict:
		return self.show("address")

	def do_person(self) -> dict:
		return self.show("person")

	def do_say(self, words: str) -> dict:
		"""A button that stands for words the hotel reads."""
		return self.look(day=words, hour=None, part=None)

	def do_day(self) -> dict:
		return self.show("day")

	def do_when(self) -> dict:
		return self.show(self._asks_when())

	def do_another_hour(self) -> dict:
		"""Another hour of the day already chosen, or the whole question for today."""
		today = self.state["day"] in (NOW[0], str(self.now.date()))
		return self.show(self._asks_when() if today or self.state["kind"] == NIGHT else "hour")

	def do_part(self, part: str) -> dict:
		return self.look(part=part)

	def do_more_nights(self) -> dict:
		return self.show("nights")

	def do_nights(self, nights: str) -> dict:
		return self.look(nights=nights)

	def do_more_rooms(self) -> dict:
		self.state["page"] = self.state.get("page", 0) + 1
		return self.show("rooms")

	def do_room(self, code: str) -> dict:
		"""A room is chosen. The name is asked once, and a moment needs none."""
		self.state["room"] = code
		known = self.state.get("name") or (self.state["kind"] == MOMENT and "name" in self.state)
		return self.show("summary" if known else "name")

	def do_no_name(self) -> dict:
		self.state["name"] = None
		return self.show("summary")

	def do_change(self) -> dict:
		return self.show("change")

	def do_rooms(self) -> dict:
		return self.look()

	def do_name(self) -> dict:
		return self.show("name")

	def do_send(self) -> dict:
		"""Put the request in front of the reception, under the name of this very call."""
		offer, room = self.state["offer"], self._room()
		answer = self.ask(
			"request",
			key=self.event["call"],
			kind=offer["kind"],
			day=offer["day"],
			start=offer["start"],
			nights=offer["nights"],
			room=room["code"],
			name=self.state.get("name"),
			language=self.state["language"],
			total=room["total"],
		)
		error = answer.get("error")
		if not error:
			self._facts = answer
			self.state = {"language": self.state["language"], "code": answer["code"], "sent": 1}
			if answer["state"] != "waiting":
				return self.tell(answer)                         # sent before, and answered since
			self._wait_for(answer)
			return self.show("sent")
		if error == "open_request_exists":
			return self.tell(answer["request"])
		if error == "call_only":
			return self.end("call_only")
		if error == "price_changed":
			money = self.words.money
			return self.look(
				self.say(
					"price_changed",
					price=money(answer["total"], answer["currency"]),
					old_price=money(room["total"], offer["currency"]),
				)
			)
		if error in ("none_free", "closed"):
			return self.look(self.say("room_gone"))
		if error in ("past", "too_far", "too_long"):
			return self.look()
		raise NoAnswer(self.hello()["hotel"]["telephone"])

	def do_see(self) -> dict:
		return self.tell(self.facts())

	def do_cancel(self) -> dict:
		if self.is_open():
			return self.show("cancelling")
		return self.do_leave()

	def do_leave(self) -> dict:
		"""The end, without saying that nothing was sent when something was."""
		return self.end("goodbye" if self.state.get("sent") or self.state.get("code") else "stopped")

	def do_yes_cancel(self) -> dict:
		code = self.state["code"]
		if "error" not in self.ask("cancel", code=code):
			return self.end("cancelled", code=code)
		facts = self.ask("status", code=code, language=self.state["language"])
		if TOLD_AS.get(facts.get("state"), "confirmed") == "confirmed":
			return self.end("too_late")
		return self.tell(facts)                                  # it was answered or has expired in between

	def do_keep(self) -> dict:
		return self.tell(self.facts())

	def do_back(self) -> dict:
		if self.is_open():
			return self.tell(self.facts())
		trail = self.state.get("trail") or [self.screen]
		self.state["trail"] = trail[:-1]
		self.state["screen"] = trail[-1]                         # so that it is not added to the trail again
		if trail[-1] in BESIDE_AN_OFFER:
			self.state.update(self.state["offer"]["asked"])      # and not what was asked for since
		return self.show(trail[-1])

	def pass_on(self) -> dict:
		"""Give the guest's words to the reception."""
		answer = self.ask(
			"message",
			text=self.text,
			language=self.state["language"],
			code=self.state["code"] if self.is_open() else None,
		)
		error = answer.get("error")
		if error == "call_only":
			return self.end("call_only")
		if error == "too_many":
			return self.end("person")
		if error:
			raise NoAnswer(self.hello()["hotel"]["telephone"])
		self.state["sent"] = 1
		return self.reply([self.say("message_sent")], [])

	# -- a request that has been sent -----------------------------------------

	def is_open(self) -> bool:
		"""Whether the guest has a request that waits or a room that is held."""
		return bool(self.state.get("code")) and not self.state.get("over")

	def tell(self, facts: dict) -> dict:
		"""Say where a request stands, and let the hotel know that the guest has read it."""
		self._facts = facts
		self.state["code"] = facts["code"]
		told_as = TOLD_AS[facts["state"]]
		if told_as == "waiting":
			self._wait_for(facts)
			return self.show("waiting")
		self.state.pop("pending", None)
		if told_as == "confirmed":
			reply = self.show("booked" if facts["told"] else "confirmed")
		else:
			# What is needed to ask again: a refused request leaves nothing else behind.
			self.state.update(over=1, kind=facts["kind"])
			if facts["name"]:
				self.state["name"] = facts["name"]
			reply = self.show(told_as)
		if not facts["told"]:
			self.ask("status", code=facts["code"], shown=facts["state"], language=self.state["language"])
		return reply

	def _wait_for(self, facts: dict):
		self.state.setdefault("pending", {"since": self.now.isoformat(), "due": facts["answer_due_by"]})

	# -- the reply ------------------------------------------------------------

	@property
	def screen(self) -> str | None:
		return self.state.get("screen")

	@property
	def words(self):
		return LANGUAGES[self.state["language"]]

	def say(self, key: str, **values) -> str:
		if key in GREETED:
			key += "_morning" if spoken.SMALL_HOURS <= self.now.hour < 12 else "_evening"
		sentence = self.words.SAY[key]
		if "{tel}" in sentence:
			values["tel"] = self.hello()["hotel"]["telephone"] or "-"
		if "{name}" in sentence and "name" not in values:
			name = self.facts()["name"]
			values["name"] = f", {name}" if name else ""
		return sentence.format(**values)

	def button(self, label: str, action: str | None = None) -> list[str]:
		return [self.words.LABEL[label], action or label]

	def show(self, screen: str, *lead) -> dict:
		"""Go to a screen, after a line of its own when something has to be said first."""
		if screen == "summary" and not self._room():
			screen = "rooms"                                     # the one he chose has gone since
		trail = self.state.get("trail", [])
		if self.screen != screen and self.screen in RETURN_TO:
			trail = [*trail, self.screen]
		if screen in trail:
			trail = trail[: trail.index(screen)]
		self.state.update(screen=screen, trail=[] if screen in STANDINGS else trail, wrong=0)
		shown = getattr(self, f"_{screen}")()
		return self.reply([*lead, *shown.lines], shown.choices)

	def reply(self, lines, choices) -> dict:
		self.state["choices"] = [list(choice) for choice in choices]
		pending = self.state.get("pending")
		return {
			"text": "\n".join(line for line in lines if line),
			"choices": [label for label, _action in choices],
			"then": _pace(pending, self.now) if pending else WAIT,
		}

	def silence(self, then: str | None = None) -> dict:
		"""Nothing to say. The buttons on the guest's screen stay good."""
		pending = self.state.get("pending")
		return {"text": "", "choices": [], "then": then or (_pace(pending, self.now) if pending else WAIT)}

	def end(self, key: str, **values) -> dict:
		return {"text": self.say(key, **values), "choices": [], "then": END}

	# -- the screens ----------------------------------------------------------

	def _welcome(self):
		question = self.say("night_or_moment")
		return _Screen(
			self.say("welcome", hotel=self.hello()["hotel"]["name"]),
			question,
			self.say("automatic"),
			self.say("other_language"),
			question=question,
			choices=self._first_choices(),
		)

	def _late(self):
		question = self.say("other")
		return _Screen(self.say("late"), question=question, choices=self._first_choices())

	def _first_choices(self):
		return [self.button("night"), self.button("moment"), self.button("other")]

	def _other(self):
		question = self.say("other")
		return _Screen(question, question=question, choices=[self.button(name) for name in ("prices", "address", "person")])

	def _prices(self):
		offer = self.hello()["offer"]
		rows = []
		for number, room in enumerate(offer["prices"]):
			said = []
			if room["moment"]:
				price = self.say("price_of_moment", price=self.words.money(room["moment"], offer["currency"]))
				length = f" ({self.words.hours(offer['moment_hours'])})" if not number and offer["moment_hours"] else ""
				said.append(price + length)
			if room["night"]:
				said.append(self.say("price_of_night", price=self.words.money(room["night"], offer["currency"])))
			rows.append(self.say("room_line", room=room["label"], price=", ".join(said)))
		return _Screen(self.say("prices"), *rows, self.say("pay_there"), choices=self._after_a_detour("address"))

	def _address(self):
		hotel = self.hello()["hotel"]
		return _Screen(
			self.say("address"),
			hotel["address"],
			hotel["map_link"],
			self.say("telephone"),
			choices=self._after_a_detour("person"),
		)

	def _after_a_detour(self, last: str):
		"""The way on. With a request open there is nothing to begin."""
		first = [] if self.is_open() else [self.button("night"), self.button("moment")]
		return [*first, self.button(last)]

	def _person(self):
		return _Screen(self.say("person"), self.say("write_to_person"))

	def _when(self):
		question = self.say("when")
		choices = [self.button("now", "say:kounye a"), self.button("later", "say:pita"), self.button("another_day", "day")]
		return _Screen(question, question=question, choices=choices)

	def _hour(self):
		question = self.say("hour")
		return _Screen(question, question=question)

	def _part(self):
		morning, evening = (self.state["readings"][part] for part in ("morning", "evening"))
		words = self.words
		question = self.say(
			"morning_or_evening", morning=words.reading(morning), evening=words.reading(evening)
		)
		return _Screen(
			question,
			question=question,
			choices=[[words.reading_label(morning), "part:morning"], [words.reading_label(evening), "part:evening"]],
		)

	def _day(self):
		question = self.say("day")
		return _Screen(question, question=question, choices=self._next_days())

	def _night(self):
		question = self.say("night")
		choices = [self.button("tonight", "say:aswe a"), self.button("tomorrow", "say:demen"), self.button("another_day", "day")]
		return _Screen(question, question=question, choices=choices)

	def _next_days(self):
		return [self.button("tomorrow", "say:demen"), self.button("day_after", "say:apre demen")]

	def _rooms(self):
		"""Three buttons at most: two kinds of room and the way to change, three kinds, or pages of two."""
		offer = self.state["offer"]
		rooms, words, by_the_hour = offer["rooms"], self.words, offer["kind"] == MOMENT
		change = self.button("change_hour", "another_hour") if by_the_hour else self.button("more_nights")
		hint = None
		if len(rooms) > 2:
			hint = self.say("other_hour_hint" if by_the_hour else "more_nights_hint")
			change = None
		if len(rooms) > 3:
			first = self.state.get("page", 0) * 2 % (len(rooms) + len(rooms) % 2)
			rooms = rooms[first : first + 2]
			change = self.button("more_rooms")
		labels = spoken.room_buttons(rooms, offer["currency"])
		question = self.say("which_room")
		return _Screen(
			self.say("rooms"),
			words.stay_line(offer, self.now),
			*(
				self.say("room_line", room=room["label"], price=words.money(room["total"], offer["currency"]))
				for room in rooms
			),
			hint,
			question,
			question=question,
			choices=[
				*([label, f"room:{room['code']}"] for label, room in zip(labels, rooms, strict=True)),
				*([change] if change else []),
			],
		)

	def _nights(self):
		question = self.say("nights")
		choices = [self.button("two_nights", "nights:2"), self.button("three_nights", "nights:3")]
		return _Screen(question, question=question, choices=choices)

	def _none_free(self):
		by_the_hour = self.state["kind"] == MOMENT
		following = self.state.get("next_free")
		return _Screen(
			self.say(f"none_free_{self.state['kind']}"),
			self.say("next_free", hour=self.words.clock(following["start"])) if following else None,
			choices=[
				self._another(by_the_hour),
				self.button("night") if by_the_hour else self.button("moment"),
				self.button("person"),
			],
		)

	def _another(self, by_the_hour: bool):
		return self.button("another_hour") if by_the_hour else self.button("another_day", "when")

	def _name(self):
		question = self.say("name")
		if self.state["kind"] == NIGHT:
			return _Screen(question, question=question)
		question = f"{question}\n{self.say('name_or_none')}"
		return _Screen(question, question=question, choices=[self.button("no_name")])

	def _summary(self):
		offer, room, name = self.state["offer"], self._room(), self.state.get("name")
		question = self.say("send_it")
		return _Screen(
			self.say("summary"),
			f"{room['label']}, {self.words.stay(offer, self.now)}",
			self.say("price", price=self.words.money(room["total"], offer["currency"])),
			self.say("under_name", name=name) if name else None,
			question,
			question=question,
			choices=[self.button("send"), self.button("change"), self.button("cancel")],
		)

	def _change(self):
		question = self.say("what_to_change")
		choices = [self.button("change_when", "when"), self.button("change_room", "rooms"), self.button("change_name", "name")]
		return _Screen(question, question=question, choices=choices)

	def _sent(self):
		facts = self.facts()
		return _Screen(
			self.say("sent"),
			*self._when_it_is_answered(facts["answer_due_by"]),
			self.say("code", code=facts["code"]),
			choices=[self.button("cancel_request", "cancel")],
		)

	def _when_it_is_answered(self, due: str) -> list[str]:
		"""The hour promised. With nobody at the desk, no promise that ends before it opens."""
		if self.hello()["desk"]["answering"]:
			return [self.say("answer_by", by=self.words.by(due, self.now))]
		return [self.say("not_a_booking"), self._desk_closed(due), self.say("come_or_call")]

	def _desk_closed(self, due: str) -> str:
		"""That nobody answers now, and by when somebody will if the desk opens before that hour."""
		opens = dt.time(*spoken.hour_of(self.hello()["desk"]["from"]))
		opening = dt.datetime.combine(self.now.date(), opens, self.now.tzinfo)
		if opening < self.now:
			opening += dt.timedelta(days=1)
		at_night = self.now.hour >= 18 or self.now.hour < spoken.SMALL_HOURS
		closed = self.say("desk_closed_night" if at_night else "desk_closed_day")
		if dt.datetime.fromisoformat(due) <= opening:
			return closed
		return f"{closed} {self.say('desk_answers_by', by=self.words.by(due, self.now))}"

	def _waiting(self):
		facts = self.facts()
		due = facts["answer_due_by"]
		if self.hello()["desk"]["answering"]:
			answer = self.say("still_answers_by", by=self.words.by(due, self.now))
		else:
			answer = self._desk_closed(due)
		said = f"{self.say('still_waiting', code=facts['code'])} {answer}"
		return _Screen(self._again(said, name=""), choices=[self.button("cancel_it", "cancel"), self.button("person")])

	def _again(self, said: str, **values) -> str:
		return f"{self.say('hello_again', **values)} {said}" if self.opening else said

	def _confirmed(self):
		facts, money = self.facts(), self.words.money
		price = money(facts["total"], facts["currency"])
		if facts["price_changed"]:
			old_price = money(facts["shown_total"], facts["currency"])
			prices = [self.say("price_changed", price=price, old_price=old_price), self.say("price_or_cancel")]
		else:
			prices = [self.say("price", price=price)]
		return _Screen(
			self.say("confirmed", code=facts["code"]),
			f"{facts['room_label']}, {self.words.stay(facts, self.now)}",
			*prices,
			self.say("held", hour=self.words.clock(facts["held_until"])) if facts["held_until"] else None,
			self.say("at_arrival" if facts["name"] else "at_arrival_no_name"),
			choices=[self.button("address"), self.button("cancel")],
		)

	def _booked(self):
		facts = self.facts()
		stay = f"{facts['room_label']}, {self.words.stay(facts, self.now)}".rstrip(".")
		held = self.say("held_short", hour=self.words.clock(facts["held_until"])) if facts["held_until"] else ""
		return _Screen(
			self._again(self.say("still_confirmed", code=facts["code"])),
			f"{stay}. {held}".strip(),
			choices=[self.button("address"), self.button("cancel_it", "cancel"), self.button("person")],
		)

	def _arrived(self):
		return _Screen(self.say("answer_arrived"), choices=[self.button("see_answer", "see")])

	def _declined(self):
		facts = self.facts()
		none_left = self.say(f"none_left_{facts['kind']}") if facts["reason"] == "none_free" else None
		again = self.button("another_hour" if facts["kind"] == MOMENT else "another_day", "again")
		return _Screen(self.say("declined", code=facts["code"]), none_left, choices=[again, self.button("person")])

	def _expired(self):
		return _Screen(
			self.say("expired", code=self.facts()["code"]), self.say("call_or_come"), choices=self._try_again()
		)

	def _released(self):
		return _Screen(self.say("released", code=self.facts()["code"]), choices=self._try_again())

	def _try_again(self):
		return [self.button("try_again", "again"), self.button("leave")]

	def _cancelling(self):
		question = self.say("cancel", code=self.state["code"])
		return _Screen(question, question=question, choices=[self.button("yes_cancel"), self.button("no_keep", "keep")])
