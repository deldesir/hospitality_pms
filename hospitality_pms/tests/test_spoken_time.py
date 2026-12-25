"""What a guest writes for a day, an hour, a number of nights and a name.

A table of cases, each worked out by hand on a calendar. Nothing here needs a site:
`python3 -m unittest hospitality_pms.tests.test_spoken_time` runs it from the repository.

The present is Thursday 24 December 2026 at five in the afternoon unless a case says
otherwise, and the hotel is on that same day.
"""

import unittest
from datetime import date, datetime

from hospitality_pms.utils.spoken_time import day_in_progress, read_name, read_nights, read_when

THURSDAY = date(2026, 12, 24)
FRIDAY = date(2026, 12, 25)
SATURDAY = date(2026, 12, 26)
SUNDAY = date(2026, 12, 27)
AFTERNOON = datetime(2026, 12, 24, 17, 0)


def at(hours: int, minutes: int = 0) -> int:
	return hours * 60 + minutes


def moment(day=None, hour=None, *, now=AFTERNOON, hotel_day=THURSDAY, part=None):
	return read_when(day, hour, now=now, hotel_day=hotel_day, with_hour=True, part=part)


def night(day=None, hour=None, *, now=AFTERNOON, hotel_day=THURSDAY):
	return read_when(day, hour, now=now, hotel_day=hotel_day, with_hour=False)


class TestTheDay(unittest.TestCase):
	def test_the_day_of_a_night(self):
		cases = {
			"jodi a": THURSDAY,
			"Jodia": THURSDAY,
			"aujourd’hui": THURSDAY,
			"aswè a": THURSDAY,
			"ce soir": THURSDAY,
			"kounye a": THURSDAY,
			"pita": THURSDAY,
			"tout à l'heure": THURSDAY,
			"demen": FRIDAY,
			"Demain !": FRIDAY,
			"apre demen": SATURDAY,
			"aprèdemen": SATURDAY,
			"après-demain": SATURDAY,
			"jedi": THURSDAY,
			"jeudi": THURSDAY,
			"samdi": SATURDAY,
			"samedi": SATURDAY,
			"mèkredi": date(2026, 12, 30),
			"jedi pwochen": date(2026, 12, 31),
			"samdi k ap vini": SATURDAY,
			"samedi prochain": SATURDAY,
			"26": SATURDAY,
			"le 26": SATURDAY,
			"24": THURSDAY,
			"23": date(2027, 1, 23),
			"31": date(2026, 12, 31),
			"26/12": SATURDAY,
			"26-12": SATURDAY,
			"26.12": SATURDAY,
			"26 desanm": SATURDAY,
			"26 décembre": SATURDAY,
			"le 1er janvier": date(2027, 1, 1),
			"3/1": date(2027, 1, 3),
			"26/12/2026": SATURDAY,
			"2026-12-26": SATURDAY,
			"demen 8è diswa": FRIDAY,
		}
		for words, day in cases.items():
			with self.subTest(words):
				self.assertEqual(night(words), {"day": day, "start": None})

	def test_the_next_31st_skips_the_short_months(self):
		in_february = datetime(2027, 2, 3, 9, 0)
		self.assertEqual(night("31", now=in_february, hotel_day=in_february.date())["day"], date(2027, 3, 31))

	def test_what_is_not_a_day(self):
		for words in ("chanm", "31/02", "45", "samdi maybe", "26 foo"):
			with self.subTest(words):
				self.assertEqual(moment(words), {"error": "unclear", "part": "day"})
		self.assertEqual(moment(None), {"need": "day"})
		self.assertEqual(moment(None, "8è diswa"), {"need": "day"})
		self.assertEqual(night("24/12/2025"), {"error": "past"})


class TestTheHour(unittest.TestCase):
	def test_an_hour_that_says_which_half_of_the_day_it_is(self):
		cases = {
			"20h": at(20),
			"20:00": at(20),
			"20": at(20),
			"8è diswa": at(20),
			"8è aswè": at(20),
			"8 pm": at(20),
			"8pm": at(20),
			"8 h du soir": at(20),
			"8è nan maten": at(8),
			"8è dimaten": at(8),
			"8 am": at(8),
			"8 a.m.": at(8),
			"8 h du matin": at(8),
			"2è apremidi": at(14),
			"2è nan apremidi": at(14),
			"2 h de l’après-midi": at(14),
			"midi": at(12),
			"12": at(12),
			"midi edmi": at(12, 30),
			"8è30 diswa": at(20, 30),
			"8h30 pm": at(20, 30),
			"8 30 diswa": at(20, 30),
			"8è edmi diswa": at(20, 30),
			"8è eka diswa": at(20, 15),
			"9è mwen ka diswa": at(20, 45),
			"aswè 9è": at(21),
			"0h30": at(0, 30),
			"13": at(13),
		}
		for words, start in cases.items():
			with self.subTest(words):
				self.assertEqual(moment("demen", words), {"day": FRIDAY, "start": start})

	def test_the_hours_written_as_one_word(self):
		words = ("inè", "dezè", "twazè", "katrè", "senkè", "sizè", "setè", "uitè", "nevè", "dizè", "onzè")
		for hour, word in enumerate(words, start=1):
			with self.subTest(word):
				self.assertEqual(moment("demen", f"{word} nan maten"), {"day": FRIDAY, "start": at(hour)})
		self.assertEqual(moment("demain", "deux heures du matin"), {"day": FRIDAY, "start": at(2)})

	def test_an_hour_with_two_readings_is_asked_when_both_are_ahead(self):
		asked = {"need": "morning_or_evening", "day": FRIDAY, "readings": {"morning": at(8), "evening": at(20)}}
		for words in ("8è", "8 è", "8e", "8h", "8 h", "8", "uitè"):
			with self.subTest(words):
				self.assertEqual(moment("demen", words), asked)
		self.assertEqual(moment("demen 3è")["readings"], {"morning": at(3), "evening": at(15)})
		# the answer to that question, tapped or typed
		self.assertEqual(moment("demen", "8è", part="evening"), {"day": FRIDAY, "start": at(20)})
		self.assertEqual(moment("demen", "8è", part="maten"), {"day": FRIDAY, "start": at(8)})
		self.assertEqual(moment("demen 3è", part="evening"), {"day": FRIDAY, "start": at(15)})

	def test_today_takes_the_reading_that_is_still_ahead(self):
		self.assertEqual(moment("jodi a", "8è"), {"day": THURSDAY, "start": at(20)})
		self.assertEqual(moment("jodi a", "8è30"), {"day": THURSDAY, "start": at(20, 30)})
		# five o'clock is now, so it is not past
		self.assertEqual(moment("jodi a", "5"), {"day": THURSDAY, "start": at(17)})
		morning = datetime(2026, 12, 24, 7, 0)
		self.assertEqual(moment("jodi a", "8", now=morning)["need"], "morning_or_evening")

	def test_a_small_hour_already_past_twice_is_tonight_after_midnight(self):
		# two in the morning and two in the afternoon of Thursday are both behind five o'clock
		self.assertEqual(moment("jodi a", "2è"), {"day": FRIDAY, "start": at(2)})
		self.assertEqual(moment("jodi a", "2è nan maten"), {"day": FRIDAY, "start": at(2)})
		self.assertEqual(moment("jodi a", "0h30"), {"day": FRIDAY, "start": at(0, 30)})

	def test_an_hour_of_today_that_is_gone(self):
		late = datetime(2026, 12, 24, 21, 0)
		self.assertEqual(moment("jodi a", "8è", now=late), {"error": "past"})
		self.assertEqual(moment("jodi a", "2è apremidi"), {"error": "past"})
		self.assertEqual(moment("jodi a", "midi"), {"error": "past"})

	def test_tonight(self):
		self.assertEqual(moment("aswè a", "8"), {"day": THURSDAY, "start": at(20)})
		self.assertEqual(moment("ce soir 9h"), {"day": THURSDAY, "start": at(21)})
		self.assertEqual(moment("8è aswè a"), {"day": THURSDAY, "start": at(20)})
		self.assertEqual(moment("aswè a", "2è"), {"day": FRIDAY, "start": at(2)})
		self.assertEqual(moment("jodi a", "minwi"), {"day": FRIDAY, "start": at(0)})
		self.assertEqual(moment("samdi", "minuit"), {"day": SUNDAY, "start": at(0)})
		self.assertEqual(moment("jodi a", "minwi edmi"), {"day": FRIDAY, "start": at(0, 30)})

	def test_a_day_and_an_hour_in_one_answer(self):
		saturday_evening = {"day": SATURDAY, "start": at(20)}
		self.assertEqual(moment("samdi 8è diswa"), saturday_evening)
		self.assertEqual(moment("jodi a", "samdi 8è diswa"), saturday_evening)
		self.assertEqual(moment("8è diswa samdi"), saturday_evening)
		self.assertEqual(moment("samdi aswè 8è"), saturday_evening)
		self.assertEqual(moment("samdi aswè", "8"), saturday_evening)
		self.assertEqual(moment("26 desanm 20h"), saturday_evening)
		self.assertEqual(moment("8è diswa"), {"day": THURSDAY, "start": at(20)})

	def test_what_is_still_missing(self):
		self.assertEqual(moment("pita"), {"need": "hour", "day": THURSDAY})
		self.assertEqual(moment("samdi"), {"need": "hour", "day": SATURDAY})
		self.assertEqual(moment("demen maten"), {"need": "hour", "day": FRIDAY})

	def test_what_is_not_an_hour(self):
		for words in ("25", "8è konsa", "chanm", "8.30", "123"):
			with self.subTest(words):
				self.assertEqual(moment("demen", words), {"error": "unclear", "part": "hour"})


class TestNowAndMidnight(unittest.TestCase):
	"""Half past midnight on Friday the 25th, in a hotel that has not closed Thursday."""

	now = datetime(2026, 12, 25, 0, 30)

	def moment(self, day=None, hour=None):
		return moment(day, hour, now=self.now, hotel_day=day_in_progress(THURSDAY, self.now))

	def test_now_is_the_hour_it_is(self):
		for words in ("kounye a", "Kounya", "koulye a", "touswit", "la a", "maintenant", "tout de suite", "now"):
			with self.subTest(words):
				self.assertEqual(self.moment(words), {"day": FRIDAY, "start": at(0, 30)})
		self.assertEqual(self.moment("jodi a", "kounye a"), {"day": FRIDAY, "start": at(0, 30)})
		self.assertEqual(moment("kounye a"), {"day": THURSDAY, "start": at(17)})

	def test_today_is_still_the_evening_that_has_not_ended(self):
		self.assertEqual(night("jodi a", now=self.now, hotel_day=THURSDAY)["day"], THURSDAY)
		self.assertEqual(night("demen", now=self.now, hotel_day=THURSDAY)["day"], FRIDAY)
		self.assertEqual(self.moment("jodi a", "2è"), {"day": FRIDAY, "start": at(2)})
		self.assertEqual(self.moment("aswè a", "2è"), {"day": FRIDAY, "start": at(2)})
		# eight o'clock of Thursday is gone twice, eight o'clock of Friday is ahead twice
		self.assertEqual(self.moment("jodi a", "8è")["day"], FRIDAY)
		self.assertEqual(self.moment("jodi a", "8è diswa"), {"day": FRIDAY, "start": at(20)})

	def test_an_evening_whose_audit_is_already_done(self):
		late = datetime(2026, 12, 24, 23, 30)
		hotel_day = day_in_progress(FRIDAY, late)
		self.assertEqual(hotel_day, FRIDAY)
		self.assertEqual(moment("kounye a", now=late, hotel_day=hotel_day), {"day": THURSDAY, "start": at(23, 30)})
		self.assertEqual(moment("jodi a", "23:45", now=late, hotel_day=hotel_day), {"day": THURSDAY, "start": at(23, 45)})

	def test_the_day_in_progress(self):
		cases = [
			(THURSDAY, datetime(2026, 12, 24, 17, 0), THURSDAY),
			(THURSDAY, datetime(2026, 12, 25, 0, 30), THURSDAY),
			(FRIDAY, datetime(2026, 12, 25, 0, 30), FRIDAY),
			(FRIDAY, datetime(2026, 12, 24, 23, 30), FRIDAY),
			# an audit forgotten until ten in the morning, or for a week, does not move the guest's day
			(THURSDAY, datetime(2026, 12, 25, 10, 0), FRIDAY),
			(date(2026, 12, 17), datetime(2026, 12, 25, 0, 30), FRIDAY),
		]
		for business_date, now, day in cases:
			with self.subTest(business_date=business_date, now=now):
				self.assertEqual(day_in_progress(business_date, now), day)


class TestNightsAndNames(unittest.TestCase):
	def test_nights(self):
		cases = {"2": 2, "2 nuit": 2, "de nuit": 2, "deux nuits": 2, "yon nuit": 1, "une nuit": 1, "twa": 3, "10": 10}
		for words, nights in cases.items():
			with self.subTest(words):
				self.assertEqual(read_nights(words), nights)
		for words in ("0", "", None, "anpil", "nuit", "-2"):
			with self.subTest(words):
				self.assertIsNone(read_nights(words))

	def test_names(self):
		cases = {
			"Marie Joseph": "Marie Joseph",
			"  non mwen se  Jean-Paul ": "Jean-Paul",
			"Mwen rele Élise": "Élise",
			"je m’appelle René": "René",
			"se pou Ti Jo": "Ti Jo",
			"C'est Anne": "Anne",
		}
		for words, name in cases.items():
			with self.subTest(words):
				self.assertEqual(read_name(words), name)
		for words in ("non", "Wi", "anile", "kreyòl", "rele m", "12", "J", "", None, "a" * 41):
			with self.subTest(words):
				self.assertIsNone(read_name(words))


if __name__ == "__main__":
	unittest.main()
