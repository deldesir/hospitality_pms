"""Every sentence of the conversation in Haitian Creole, and how a day, an hour and a price are said.

`french` holds the same names. A guest may have the telephone in somebody else's hands, so
the first line of a message never says the kind of stay, the hours, the room or the price.
"""

from hospitality_pms.conversation import spoken
from hospitality_pms.conversation.spoken import day_of, grouped, hour_of, nearness, opened

WEEKDAYS = ("lendi", "madi", "mèkredi", "jedi", "vandredi", "samdi", "dimanch")
MONTHS = (
	"janvye", "fevriye", "mas", "avril", "me", "jen", "jiyè", "out", "septanm", "oktòb", "novanm", "desanm",
)  # fmt: skip

NEAR = {
	spoken.TONIGHT: "aswè a",
	spoken.AFTER_MIDNIGHT: "aswè a apre minwi",
	spoken.TODAY: "jodi a",
	spoken.TOMORROW: "demen",
	spoken.DAY_AFTER: "apre demen",
}

SAY = {
	"welcome_morning": "Bonjou, byenvini nan {hotel}.",
	"welcome_evening": "Bonswa, byenvini nan {hotel}.",
	"night_or_moment": "Ou bezwen yon chanm pou nuit la oswa pou yon moman?",
	"automatic": "Liy sa a otomatik. Se resepsyon an k ap konfime demann ou a.",
	"other_language": "Français : écrivez FR.",
	"other": "Ki sa nou ka fè pou ou?",
	"prices": "Pri chanm yo",
	"price_of_moment": "{price} pou yon moman",
	"price_of_night": "{price} pou nuit la",
	"room_line": "{room}: {price}",
	"pay_there": "Se sou plas ou peye, lè w rive.",
	"address": "Adrès lotèl la",
	"telephone": "Telefòn resepsyon an: {tel}",
	"person": "Pou pale ak resepsyon an, rele {tel}.",
	"write_to_person": "Ou ka ekri mesaj ou a isit la tou, n ap pase l bay resepsyon an.",
	"message_sent": "Mèsi, mesaj ou a rive nan resepsyon an. Si sa prese, pito w rele {tel}.",
	"when": "Ki lè w ap vini?\nOu ka ekri lè a tou, pa egzanp *8è diswa*.",
	"hour": "A ki lè? Ekri lè a, pa egzanp *8è* oswa *8è30*.",
	"morning_or_evening": "{morning} oswa {evening}?",
	"day": "Ki jou? Ekri jou a, pa egzanp *samdi* oswa *26*.",
	"night": "Pou ki jou?",
	"rooms": "Men sa nou genyen pou ou.",
	"which_room": "Ki chanm ou vle?",
	"other_hour_hint": "Pou yon lòt lè, ekri lè a.",
	"more_nights_hint": "Pou plis nuit, ekri konbyen, pa egzanp *2 nuit*.",
	"nights": "Konbyen nuit?",
	"none_free_moment": "Nou regrèt sa, pa gen chanm lib pou lè sa a.",
	"none_free_night": "Nou regrèt sa, pa gen chanm lib pou jou sa a.",
	"next_free": "N ap gen yon chanm lib a {hour}.",
	"room_gone": "Nou regrèt sa, chanm sa a pa lib ankò.",
	"name": "Sou ki non n ap mete demann nan? Yon prenon sifi.",
	"name_or_none": "Si w pito pa bay non, peze *San non*. Kòd la ap sifi.",
	"summary": "Men demann ou a",
	"price": "Pri: {price}, sou plas",
	"under_name": "Non: {name}",
	"send_it": "N ap voye l bay resepsyon an?",
	"what_to_change": "Ki sa w vle chanje?",
	"sent": "Mèsi{name}. Nou voye demann ou a bay resepsyon an.",
	"answer_by": "Sa poko yon rezèvasyon. Resepsyon an ap reponn ou isit la {by}.",
	"not_a_booking": "Sa poko yon rezèvasyon.",
	"desk_closed_night": "Resepsyon an pa reponn sou liy sa a lannuit.",
	"desk_closed_day": "Resepsyon an pa reponn sou liy sa a kounye a.",
	"desk_answers_by": "L ap reponn ou isit la {by}.",
	"come_or_call": "Si se pou kounye a, pito w pase dirèkteman oswa rele {tel}.",
	"code": "Kòd ou: {code}",
	"answer_arrived": "Nou gen nouvèl pou ou.",
	"confirmed": "Rezèvasyon ou a konfime{name}. Kòd ou: {code}",
	"held": "N ap kenbe chanm nan pou ou jiska {hour}. Apre lè sa a, nou ka bay yon lòt moun li.",
	"at_arrival": "Lè w rive, bay non ou oswa kòd la nan resepsyon an.",
	"at_arrival_no_name": "Lè w rive, bay kòd la nan resepsyon an.",
	"price_changed": "Gen yon ti chanjman.\nPri a se {price} kounye a, li pa {old_price} ankò.",
	"price_or_cancel": "Si sa pa bon pou ou, peze *Anile*.",
	"declined": "Nou regrèt sa{name}. Lotèl la pa ka pran demann ou a ({code}).",
	"none_left_moment": "Pa gen chanm lib ankò pou lè sa a.",
	"none_left_night": "Pa gen chanm lib ankò pou jou sa a.",
	"expired": "Eskize nou{name}. Resepsyon an poko reponn, kidonk demann ou a ({code}) pa konfime.",
	"call_or_come": "Ou ka rele {tel}, oswa pase dirèkteman, n a ba w sa ki lib.",
	"released": "Lè a pase{name}, nou pa kenbe chanm nan ankò. Demann ou a ({code}) fèmen.",
	"cancel": "Ou vle anile demann ou a ({code})?",
	"cancelled": "Sa fèt, demann ou a ({code}) anile. Mèsi dèske w fè nou konnen.",
	"too_late": "Nou pa ka anile l sou liy sa a. Tanpri rele resepsyon an nan {tel}.",
	"stopped": "Dakò, nou kanpe la. Anyen pa ale nan resepsyon an. Ekri nou lè w vle.",
	"goodbye": "Dakò. Ekri nou lè w vle.",
	"hello_again_morning": "Bonjou ankò{name}.",
	"hello_again_evening": "Bonswa ankò{name}.",
	"still_waiting": "Demann ou a ({code}) toujou nan men resepsyon an.",
	"still_answers_by": "L ap reponn ou {by}.",
	"still_confirmed": "Rezèvasyon ou a ({code}) konfime.",
	"held_short": "N ap kenbe l pou ou jiska {hour}.",
	"call_only_morning": "Bonjou. Pou yon chanm, tanpri rele resepsyon an nan {tel}.",
	"call_only_evening": "Bonswa. Pou yon chanm, tanpri rele resepsyon an nan {tel}.",
	"unclear": "Eskize nou, nou pa byen konprann.",
	"unclear_again": "Nou poko konprann. Peze youn nan bouton yo, oswa ekri *moun* pou pale ak resepsyon an.",
	"unclear_again_no_button": "Nou poko konprann. Ekri *moun* pou pale ak resepsyon an.",
	"text_only": "Sou liy sa a, nou ka li mesaj ekri sèlman. Ekri repons ou a, oswa rele {tel}.",
	"cannot_check": "Nou pa ka tcheke chanm yo kounye a. Tanpri rele resepsyon an nan {tel}.",
	"past_hour": "Lè sa a pase deja. Ban nou yon lòt lè.",
	"past_day": "Jou sa a pase deja. Ban nou yon lòt jou.",
	"too_far": "Nou pran demann pou {days} jou k ap vini yo sèlman. Pou pi lwen, rele {tel}.",
	"not_a_name": "Tanpri ekri yon non.",
	"late": "Eskize nou pou reta a. Ki sa nou ka fè pou ou?",
}

LABEL = {
	"night": "Pou nuit la",
	"moment": "Pou yon moman",
	"other": "Lòt bagay",
	"prices": "Pri yo",
	"address": "Adrès la",
	"person": "Pale ak yon moun",
	"now": "Kounye a",
	"later": "Pita jodi a",
	"another_day": "Yon lòt jou",
	"tonight": "Aswè a",
	"tomorrow": "Demen",
	"day_after": "Apre demen",
	"change_hour": "Chanje lè a",
	"more_nights": "Plis nuit",
	"more_rooms": "Lòt chanm",
	"two_nights": "2 nuit",
	"three_nights": "3 nuit",
	"another_hour": "Yon lòt lè",
	"no_name": "San non",
	"send": "Wi, voye l",
	"change": "Chanje",
	"cancel": "Anile",
	"change_when": "Jou oswa lè a",
	"change_room": "Chanm nan",
	"change_name": "Non an",
	"cancel_request": "Anile demann nan",
	"see_answer": "Wè nouvèl la",
	"try_again": "Eseye ankò",
	"leave": "Kite sa",
	"yes_cancel": "Wi, anile l",
	"no_keep": "Non, kenbe l",
	"cancel_it": "Anile l",
}


def day(value, now, *, hour: int | None = None, night: bool = False) -> str:
	date = day_of(value)
	near = NEAR.get(nearness(date, now, hour=hour, night=night))
	number = "premye" if date.day == 1 else date.day
	return near or f"{WEEKDAYS[date.weekday()]} {number} {MONTHS[date.month - 1]}"


def clock(value, *, part: bool = True) -> str:
	""" "8è30 diswa", and without the part of the day when the next hour carries it."""
	hour, minute = hour_of(value)
	if hour in (0, 12):
		return ("midi" if hour else "minwi") + {0: "", 15: " eka", 30: " edmi"}.get(minute, f" {minute:02d}")
	said = f"{hour % 12}è{minute:02d}" if minute else f"{hour % 12}è"
	return f"{said} {_part(hour)}" if part else said


def reading(value) -> str:
	return clock(value)


reading_label = reading


def by(value, now) -> str:
	"""The hour before which something happens."""
	date, (hour, _minute) = day_of(value), hour_of(value)
	if date == now.date():
		return f"anvan {clock(value)}"
	if nearness(date, now) == spoken.TOMORROW and spoken.SMALL_HOURS <= hour < 12:
		return f"demen maten anvan {clock(value, part=False)}"
	return f"{day(date, now, hour=hour)} anvan {clock(value)}"


def nights(count: int) -> str:
	return f"{count} nuit"


def hours(count) -> str:
	return f"{str(count).replace('.', ',')} èdtan"


def money(amount, currency: str | None) -> str:
	return f"{grouped(amount)} {'goud' if currency == spoken.GOURDE else currency or ''}".strip()


def stay(stay: dict, now) -> str:
	"""When a stay begins and ends, inside a sentence."""
	if not stay["start"]:
		begins = f"{day(stay['day'], now, night=True)}, {nights(stay['nights'])}"
		return f"{begins}. W ap remèt chanm nan {day(stay['departure_day'], now)} anvan {clock(stay['departure_hour'])}."
	begins, ends = hour_of(stay["start"])[0], hour_of(stay["end"])[0]
	same_part = 0 not in (begins % 12, ends % 12) and _part(begins) == _part(ends)
	return (
		f"{day(stay['day'], now, hour=begins)}, "
		f"soti {clock(stay['start'], part=not same_part)} pou rive {clock(stay['end'])}"
	)


def stay_line(offer: dict, now) -> str:
	"""The same on a line of its own, above the rooms."""
	line = opened(stay(offer, now))
	return f"{line} ({hours(spoken.duration(offer))})" if offer["start"] else line


def _part(hour: int) -> str:
	return "nan maten" if hour < 12 else "nan apremidi" if hour < 18 else "diswa"
