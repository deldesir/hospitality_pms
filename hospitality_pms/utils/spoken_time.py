"""A day, an hour, a number of nights and a name, as people write them in Creole and French.

A guest who asks for a room from a telephone writes "demen 3è", "samdi 8è diswa" or
"ce soir". Whoever carries that message to the hotel cannot work out the date: after
midnight a hotel that has not closed its day is still on the day before, and only the app
knows it. So the words are passed as they are and read here.

No database and no clock of its own: the caller gives the present on the property's clock
and the hotel's day in progress, which is what lets a table of cases test all of it.

Hours are minutes of a day, and the day is always the calendar date on which the hour
falls: half past midnight on the 27th is the 27th and 30, whatever day the hotel is on.
"""

import datetime as dt
import re
import unicodedata

DAY = 24 * 60
NOON = 12 * 60

#: Before this hour, "today" still belongs to the evening that has not ended.
SMALL_HOURS = 5 * 60

MORNING = "morning"
AFTERNOON = "afternoon"
EVENING = "evening"

# Words are written here the way `plain` leaves them: no accent, no capital, one space.

TODAY = ("jodi a", "jodia", "jodi", "aujourd'hui", "aujourdhui", "today")
TONIGHT = ("aswe a", "aswe", "ce soir", "tonight")
NOW = ("kounye a", "kounya", "koulye a", "touswit", "la a", "maintenant", "tout de suite", "now")
LATER = ("pita", "pi ta", "tout a l'heure", "plus tard")
TOMORROW = ("demen", "demain", "tomorrow")
DAY_AFTER = ("apre demen", "apredemen", "apres-demain", "apres demain")

WEEKDAYS = {
	"lendi": 0, "lundi": 0,
	"madi": 1, "mardi": 1,
	"mekredi": 2, "mercredi": 2,
	"jedi": 3, "jeudi": 3,
	"vandredi": 4, "vendredi": 4,
	"samdi": 5, "samedi": 5,
	"dimanch": 6, "dimanche": 6,
}  # fmt: skip
NEXT = ("k ap vini an", "k ap vini", "kap vini", "pwochen", "prochain", "qui vient")

MONTHS = {
	"janvye": 1, "janvier": 1,
	"fevriye": 2, "fevrier": 2,
	"mas": 3, "mars": 3,
	"avril": 4,
	"me": 5, "mai": 5,
	"jen": 6, "juin": 6,
	"jiye": 7, "juillet": 7,
	"out": 8, "aout": 8,
	"septanm": 9, "septembre": 9,
	"oktob": 10, "octobre": 10,
	"novanm": 11, "novembre": 11,
	"desanm": 12, "decembre": 12,
}  # fmt: skip

#: The hours that are written as one word in Creole.
HOUR_WORDS = {
	"ine": 1, "deze": 2, "twaze": 3, "katre": 4, "senke": 5, "size": 6,
	"sete": 7, "uite": 8, "neve": 9, "dize": 10, "onze": 11,
}  # fmt: skip
NOON_WORDS = ("midi",)
MIDNIGHT_WORDS = ("minwi", "minuit")

NUMBERS = {
	"en": 1, "yon": 1, "youn": 1, "un": 1, "une": 1,
	"de": 2, "deux": 2,
	"twa": 3, "trois": 3,
	"kat": 4, "quatre": 4,
	"senk": 5, "cinq": 5,
	"sis": 6, "six": 6,
	"set": 7, "sept": 7,
	"uit": 8, "huit": 8,
	"nef": 9, "neuf": 9,
	"dis": 10, "dix": 10,
	"onz": 11, "onze": 11,
	"douz": 12, "douze": 12,
}  # fmt: skip

PARTS = {
	"nan maten": MORNING, "dimaten": MORNING, "di maten": MORNING, "maten": MORNING,
	"du matin": MORNING, "matin": MORNING, "am": MORNING, "a.m": MORNING, "morning": MORNING,
	"nan apremidi": AFTERNOON, "apremidi": AFTERNOON, "apre midi": AFTERNOON,
	"de l'apres-midi": AFTERNOON, "l'apres-midi": AFTERNOON, "apres-midi": AFTERNOON, "apres midi": AFTERNOON,
	"diswa": EVENING, "di swa": EVENING, "swa": EVENING, "aswe a": EVENING, "aswe": EVENING,
	"du soir": EVENING, "soir": EVENING, "pm": EVENING, "p.m": EVENING, "evening": EVENING,
}  # fmt: skip

HALF = ("edmi", "e demi", "et demie", "et demi", "demi")
QUARTER_PAST = ("eka", "e ka", "et quart", "ka")
QUARTER_TO = ("mwen ka", "moins le quart", "moins quart")

#: Words that are answers or orders in a conversation, so never somebody's name.
NEVER_A_NAME = frozenset(
	"""anile annuler kite sa sispann stop moun resepsyon reception pri konbyen prix tarif adres adresse nuit lannuit
	nuitee moman moment retounen tounen retour fr kr francais kreyol wi non ok dako oui d'accord se sa pa sa yes no"""
	.split()
) | {"kite sa", "yon moun", "quelqu'un", "rele m", "ki kote", "kote nou ye", "pase nuit", "yon moman", "se sa", "pa sa"}

NAME_OPENINGS = ("non mwen se", "mwen se", "mwen rele", "je m'appelle", "se pou", "c'est")


def plain(text) -> str:
	"""Lower case, no accent, one kind of apostrophe, single spaces, no closing punctuation."""
	text = unicodedata.normalize("NFKD", str(text or "").replace("’", "'"))
	text = "".join(char for char in text if not unicodedata.combining(char)).lower()
	return re.sub(r"\s+", " ", text).strip(" .,;!?")


def day_in_progress(business_date: dt.date, now: dt.datetime) -> dt.date:
	"""The day a guest means by "today".

	The hotel's own day when the calendar has only just left it (after midnight, before the
	night audit) or not reached it yet (an evening whose audit is already done). A day left
	open into the morning is late paperwork, and nobody at ten o'clock means yesterday.
	"""
	calendar = now.date()
	if business_date == calendar + dt.timedelta(days=1):
		return business_date
	if business_date == calendar - dt.timedelta(days=1) and _minutes(now) < SMALL_HOURS:
		return business_date
	return calendar


def read_when(day_text, hour_text=None, *, now: dt.datetime, hotel_day: dt.date, with_hour: bool, part=None) -> dict:
	"""When the guest wants to come.

	`with_hour` for a stay sold by the hour; a night needs its day only. `part` answers the
	question "morning or evening" of an earlier reading. One of:

	* `{"day": date, "start": minutes}`, the start being None for a night;
	* `{"need": "day"}`, `{"need": "hour", "day": date}`, or `{"need": "morning_or_evening",
	  "day": date, "readings": {"morning": minutes, "evening": minutes}}`;
	* `{"error": "unclear", "part": "day" | "hour"}` or `{"error": "past"}`.
	"""
	day_words, hour_words = plain(day_text), plain(hour_text)
	day, rest = _split_day(day_words, hotel_day)
	if day_words and day is None:
		if _read_hour(day_words) is None:
			return _unclear("day")
		day, rest = _Day(hotel_day, today=True), day_words       # "8è diswa" to "which day?" is today
	if hour_words and hour_words not in PARTS:
		other_day, rest_of_hour = _split_day(hour_words, hotel_day, for_day=False)
		if other_day and not other_day.wrong:                    # "demen 3è" to "what time?"
			day, rest, hour_words = other_day, "", rest_of_hour
	if day is None:
		return {"need": "day"}
	if day.wrong:
		return _unclear("day")
	if not with_hour:
		return {"error": "past"} if day.date < hotel_day else {"day": day.date, "start": None}
	if day.now:
		return {"day": now.date(), "start": _minutes(now)}

	words = hour_words or rest
	if not words or words in PARTS:
		return {"need": "hour", "day": day.date}
	hour = _read_hour(words)
	if hour is None:
		return _unclear("hour" if hour_words else "day")
	day.evening = day.evening or PARTS.get(rest) == EVENING          # "demen aswè", then "8"
	return _place(*hour, answered=PARTS.get(plain(part)) or PARTS.get(rest), day=day, now=now)


def read_nights(text) -> int | None:
	"""A number of nights: "2", "2 nuit", "de nuit", "deux nuits"."""
	found = re.fullmatch(r"(\d{1,3}|[a-z]+)(?: (?:nuits?|nwit|lannuit|nuitees?))?", plain(text))
	if not found:
		return None
	word = found.group(1)
	nights = int(word) if word.isdigit() else NUMBERS.get(word)
	return nights or None


def read_name(text) -> str | None:
	"""The name alone, without the words people put before it; None when it is not one."""
	name = unicodedata.normalize("NFC", str(text or "").replace("’", "'"))
	name = re.sub(r"\s+", " ", name).strip(" .,;!?")
	for opening in NAME_OPENINGS:
		if plain(name).startswith(opening + " "):
			name = name[len(opening) :].strip()
			break
	if not 2 <= len(name) <= 40 or not any(char.isalpha() for char in name):
		return None
	return None if plain(name) in NEVER_A_NAME else name


# ---------------------------------------------------------------------------
# The day
# ---------------------------------------------------------------------------


class _Day:
	"""A day as it was written, and what its words said about the hour."""

	def __init__(self, date, *, today=False, evening=False, now=False, wrong=False):
		self.date = date
		self.today = today
		self.evening = evening
		self.now = now
		self.wrong = wrong


def _split_day(text: str, today: dt.date, *, for_day: bool = True) -> tuple[_Day | None, str]:
	"""The day named at the start of `text`, or at its end, and the words left over.

	`for_day` when the words answer "which day?". There "26" is the 26th and "aswè" is
	tonight; in an answer to "what time?" the first is an hour that does not exist and the
	second is the evening of the day already given.
	"""
	if not text:
		return None, ""
	days = {word: _Day(today, now=True) for word in NOW}
	days |= {word: _Day(today, today=True) for word in TODAY + LATER}
	if for_day:
		days |= {word: _Day(today, today=True, evening=True) for word in TONIGHT}
	days |= {word: _Day(today + dt.timedelta(days=1)) for word in TOMORROW}
	days |= {word: _Day(today + dt.timedelta(days=2)) for word in DAY_AFTER}
	for word, weekday in WEEKDAYS.items():
		ahead = (weekday - today.weekday()) % 7
		days[word] = _Day(today + dt.timedelta(days=ahead), today=not ahead)
		days |= {f"{word} {following}": _Day(today + dt.timedelta(days=ahead or 7)) for following in NEXT}

	phrases = sorted(days, key=len, reverse=True)
	for phrase in phrases:
		if text == phrase or text.startswith(phrase + " "):
			return days[phrase], text[len(phrase) :].strip()
	day, rest = _split_date(text, today, for_day)
	if day:
		return day, rest
	for phrase in phrases:
		if text.endswith(" " + phrase):
			return days[phrase], text[: -len(phrase)].strip()
	return None, text


def _split_date(text: str, today: dt.date, for_day: bool) -> tuple[_Day | None, str]:
	found = re.match(r"(\d{4})-(\d{2})-(\d{2})(?!\d)", text)
	if found:
		year, month, number = (int(group) for group in found.groups())
		return _dated(number, month, year, today), text[found.end() :].strip()

	found = re.match(r"(?:le )?(\d{1,2})(?:er)? ?(?:([/.-]) ?(\d{1,2})(?: ?\2 ?(\d{4}))?|([a-z]+)(?: (\d{4}))?)(?![\d:])", text)
	if found:
		number, _sign, month, year, name, named_year = found.groups()
		month = int(month) if month else MONTHS.get(name)
		if month:
			return _dated(int(number), month, int(year or named_year or 0), today), text[found.end() :].strip()

	found = re.match(r"le (\d{1,2})(?![\d:])", text) or (for_day and re.fullmatch(r"(\d{1,2})", text))
	if found:
		return _next_numbered(int(found.group(1)), today), text[found.end() :].strip()
	return None, text


def _dated(number: int, month: int, year: int, today: dt.date) -> _Day:
	"""That date, this year or the next when the year is not written."""
	for candidate in [year] if year else [today.year, today.year + 1]:
		try:
			date = dt.date(candidate, month, number)
		except ValueError:
			continue
		if year or date >= today:
			return _Day(date, today=date == today)
	return _Day(None, wrong=True)


def _next_numbered(number: int, today: dt.date) -> _Day:
	"""The next 26th, today included; the next 31st skips the months that have none."""
	if not 1 <= number <= 31:
		return _Day(None, wrong=True)
	date = today
	while date.day != number:
		date += dt.timedelta(days=1)
	return _Day(date, today=date == today)


# ---------------------------------------------------------------------------
# The hour
# ---------------------------------------------------------------------------


def _read_hour(text: str) -> tuple[int, int, str | None] | None:
	"""An hour as written: its number, the minutes to add, the part of the day it names."""
	text = re.sub(r"^(?:a|ve|vers) ", "", text)
	for word in sorted(PARTS, key=len, reverse=True):
		if text.startswith(word + " "):                      # "aswè 8è"
			text = f"{text[len(word) :].strip()} {word}"
			break

	figures = re.match(r"(\d{1,2})(?: ?(?:heures?|h|e|:)(?![a-z])(?: ?([0-5]\d)(?!\d))?| ([0-5]\d)(?!\d))?", text)
	letters = re.match(r"([a-z]+)( heures?)?", text)
	minutes = 0
	if figures:
		number, minutes = int(figures.group(1)), int(figures.group(2) or figures.group(3) or 0)
		rest = text[figures.end() :].strip()
	elif letters:
		word = letters.group(1)
		number = {**dict.fromkeys(NOON_WORDS, 12), **dict.fromkeys(MIDNIGHT_WORDS, 24), **HOUR_WORDS}.get(word)
		if number is None and letters.group(2):                      # "deux heures"
			number = NUMBERS.get(word)
		rest = text[letters.end() :].strip()
	else:
		return None
	if number is None or number > 24:
		return None

	for phrases, shift in ((HALF, 30), (QUARTER_PAST, 15), (QUARTER_TO, -15)):
		for phrase in phrases:
			if rest == phrase or rest.startswith(phrase + " "):
				rest, minutes = rest[len(phrase) :].strip(), minutes + shift
				break
	if rest and rest not in PARTS:
		return None
	return number, minutes, PARTS.get(rest)


def _place(number: int, extra: int, part: str | None, *, answered: str | None, day: _Day, now: dt.datetime) -> dict:
	"""Put an hour on its day: which of its readings is still ahead."""
	small = number * 60 + extra
	said = part or answered
	if number == 24 or (number == 12 and said in (MORNING, EVENING)):
		readings = [DAY + extra]                             # midnight ends the day it is said of
	elif not 1 <= number <= 11 or said == MORNING:
		readings = [small]
	elif day.evening and part is None and small < SMALL_HOURS:
		readings = [small + DAY]                             # "aswè a 2è" is after midnight
	elif said or day.evening:
		readings = [small + NOON]
	else:
		readings = [small, small + NOON]

	date = day.date
	ahead = _ahead(date, readings, now)
	if day.today and date > now.date():
		# The audit is done and the evening is not over: an hour still to come tonight is meant
		tonight = _ahead(now.date(), readings, now)
		if tonight:
			date, ahead = now.date(), tonight
	elif day.today and not ahead:
		if readings[0] < SMALL_HOURS:                        # "2è" said at five in the afternoon
			ahead = _ahead(date, [readings[0] + DAY], now)
		if not ahead and date < now.date():                  # "jodi a 8è" said after midnight
			date = now.date()
			ahead = _ahead(date, readings, now)
	if not ahead:
		return {"error": "past"}
	if len(ahead) > 1:
		return {"need": "morning_or_evening", "day": date, "readings": {MORNING: ahead[0], EVENING: ahead[1]}}
	return {"day": date + dt.timedelta(days=ahead[0] // DAY), "start": ahead[0] % DAY}


def _ahead(date: dt.date, readings: list[int], now: dt.datetime) -> list[int]:
	"""The readings not yet past, to the minute."""
	midnight = dt.datetime.combine(date, dt.time.min)
	present = now.replace(second=0, microsecond=0)
	return [reading for reading in readings if midnight + dt.timedelta(minutes=reading) >= present]


def _minutes(moment: dt.datetime) -> int:
	return moment.hour * 60 + moment.minute


def _unclear(part: str) -> dict:
	return {"error": "unclear", "part": part}
