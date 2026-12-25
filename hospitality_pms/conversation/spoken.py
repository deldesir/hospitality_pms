"""What both languages need before a day, an hour or a price can be said.

Which day is "tonight" is worked out on the property's clock, `now`, and never on the
hotel's business date: the guest reads a calendar. After midnight "today" and "tomorrow" mean
two different days to two people, so until five o'clock every day but the evening that has
not ended is said by its name and date.
"""

import datetime as dt

#: Before this hour the evening of the day before has not ended (as `utils.spoken_time` reads it).
SMALL_HOURS = 5

#: A button of the messaging line, in characters.
LABEL_LENGTH = 20

GOURDE = "HTG"

TONIGHT, AFTER_MIDNIGHT, TODAY, TOMORROW, DAY_AFTER = "tonight", "after_midnight", "today", "tomorrow", "day_after"


def day_of(value) -> dt.date:
	return dt.date.fromisoformat(str(value)[:10])


def hour_of(value) -> tuple[int, int]:
	"""The hour and the minute of "20:30", or of a date and time."""
	text = str(value)
	hour, minute = text[text.find("T") + 1 :].split(":")[:2]
	return int(hour), int(minute)


def nearness(day: dt.date, now: dt.datetime, *, hour: int | None = None, night: bool = False) -> str | None:
	"""How a day stands to the present, or None when it has to be named.

	`hour` for something that happens at an hour, `night` for a night that begins that evening.
	"""
	small = now.hour < SMALL_HOURS
	evening = now.date() - dt.timedelta(days=int(small))
	if night and day == evening:
		return TONIGHT
	if hour is not None and hour < SMALL_HOURS:
		return AFTER_MIDNIGHT if day - dt.timedelta(days=1) == evening else None
	if small:
		return None
	return {0: TODAY, 1: TOMORROW, 2: DAY_AFTER}.get((day - now.date()).days)


def grouped(amount) -> str:
	"""1250 as "1 250", and 1250.5 as "1 250,50"."""
	amount = round(float(amount or 0), 2)
	whole = f"{int(amount):,}".replace(",", " ")
	cents = round((amount - int(amount)) * 100)
	return f"{whole},{cents:02d}" if cents else whole


def short_price(amount, currency: str | None) -> str:
	return f"{grouped(amount)} {'G' if currency == GOURDE else currency or ''}".strip()


def room_buttons(rooms: list[dict], currency: str | None) -> list[str]:
	"""One label per kind of room, its short name and its price, never over the length allowed.

	The name gives way and not the price. Two kinds that would then read the same are
	numbered, because a tap comes back as the words of its label.
	"""
	prices = [short_price(room["total"], currency) for room in rooms]
	labels = [f"{_cut(room['short_label'], price)}, {price}" for room, price in zip(rooms, prices, strict=True)]
	if len(set(labels)) == len(labels):
		return labels
	return [
		f"{place}. {_cut(room['short_label'], price, 3)}, {price}"
		for place, (room, price) in enumerate(zip(rooms, prices, strict=True), 1)
	]


def _cut(name: str, price: str, taken: int = 0) -> str:
	return name[: max(1, LABEL_LENGTH - len(price) - 2 - taken)].strip(" ,")


def duration(stay: dict) -> float:
	"""The hours of a stay sold by the hour."""
	begins, ends = (hour * 60 + minute for hour, minute in (hour_of(stay["start"]), hour_of(stay["end"])))
	hours = ((ends - begins) % (24 * 60) or 24 * 60) / 60
	return int(hours) if hours == int(hours) else hours


def opened(sentence: str) -> str:
	"""With a capital, and the rest as it is written."""
	return sentence[:1].upper() + sentence[1:]
