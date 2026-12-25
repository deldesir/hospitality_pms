"""Every sentence of the conversation in French, and how a day, an hour and a price are said.

`creole` holds the same names. A guest may have the telephone in somebody else's hands, so
the first line of a message never says the kind of stay, the hours, the room or the price.
"""

from hospitality_pms.conversation import spoken
from hospitality_pms.conversation.spoken import day_of, grouped, hour_of, nearness, opened

WEEKDAYS = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")
MONTHS = (
	"janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre",
	"décembre",
)  # fmt: skip

NEAR = {
	spoken.TONIGHT: "ce soir",
	spoken.AFTER_MIDNIGHT: "cette nuit",
	spoken.TODAY: "aujourd'hui",
	spoken.TOMORROW: "demain",
	spoken.DAY_AFTER: "après-demain",
}

SAY = {
	"welcome_morning": "Bonjour. {hotel} vous souhaite la bienvenue.",
	"welcome_evening": "Bonsoir. {hotel} vous souhaite la bienvenue.",
	"night_or_moment": "Il vous faut une chambre pour la nuit ou pour un moment ?",
	"automatic": "Cette ligne est automatique. C'est la réception qui confirme votre demande.",
	"other_language": "Kreyòl : ekri KR.",
	"other": "Que pouvons-nous faire pour vous ?",
	"prices": "Prix des chambres",
	"price_of_moment": "{price} le moment",
	"price_of_night": "{price} la nuit",
	"room_line": "{room} : {price}",
	"pay_there": "Vous payez sur place, à l'arrivée.",
	"address": "Adresse de l'hôtel",
	"telephone": "Téléphone de la réception : {tel}",
	"person": "Pour parler à la réception, appelez le {tel}.",
	"write_to_person": "Vous pouvez aussi écrire votre message ici, nous le transmettons à la réception.",
	"message_sent": "Merci, votre message est arrivé à la réception. Si c'est urgent, appelez plutôt le {tel}.",
	"when": "Quand venez-vous ?\nVous pouvez aussi écrire l'heure, par exemple *20 h*.",
	"hour": "À quelle heure ? Écrivez l'heure, par exemple *20 h* ou *20 h 30*.",
	"morning_or_evening": "{morning} ou {evening} ?",
	"day": "Quel jour ? Écrivez le jour, par exemple *samedi* ou *le 26*.",
	"night": "Pour quel jour ?",
	"rooms": "Voici ce que nous avons pour vous.",
	"which_room": "Quelle chambre voulez-vous ?",
	"other_hour_hint": "Pour une autre heure, écrivez-la.",
	"more_nights_hint": "Pour plus de nuits, écrivez combien, par exemple *2 nuits*.",
	"nights": "Combien de nuits ?",
	"none_free_moment": "Nous sommes désolés, aucune chambre n'est libre à cette heure.",
	"none_free_night": "Nous sommes désolés, aucune chambre n'est libre ce jour-là.",
	"next_free": "La première chambre libre est à {hour}.",
	"room_gone": "Nous sommes désolés, cette chambre n'est plus libre.",
	"name": "À quel nom mettons-nous la demande ? Un prénom suffit.",
	"name_or_none": "Si vous préférez ne pas donner de nom, appuyez sur *Sans nom*. Le code suffira.",
	"summary": "Voici votre demande",
	"price": "Prix : {price}, sur place",
	"under_name": "Nom : {name}",
	"send_it": "Nous l'envoyons à la réception ?",
	"what_to_change": "Que voulez-vous modifier ?",
	"sent": "Merci{name}. Votre demande est partie.",
	"answer_by": "Ce n'est pas encore une réservation. La réception vous répond ici {by}.",
	"not_a_booking": "Ce n'est pas encore une réservation.",
	"desk_closed_night": "La réception ne répond pas sur cette ligne la nuit.",
	"desk_closed_day": "La réception ne répond pas sur cette ligne pour l'instant.",
	"desk_answers_by": "Elle vous répondra ici {by}.",
	"come_or_call": "Si c'est pour maintenant, passez plutôt directement ou appelez le {tel}.",
	"code": "Votre code : {code}",
	"answer_arrived": "Nous avons du nouveau pour vous.",
	"confirmed": "C'est confirmé{name}. Votre code : {code}",
	"held": "Nous gardons la chambre pour vous jusqu'à {hour}. Passé cette heure, elle peut être donnée à quelqu'un d'autre.",
	"at_arrival": "À l'arrivée, donnez votre nom ou le code à la réception.",
	"at_arrival_no_name": "À l'arrivée, donnez le code à la réception.",
	"price_changed": "Il y a un petit changement.\nLe prix est maintenant de {price}, et non plus {old_price}.",
	"price_or_cancel": "Si cela ne vous convient pas, appuyez sur *Annuler*.",
	"declined": "Nous sommes désolés{name}. L'hôtel ne peut pas prendre la demande {code}.",
	"none_left_moment": "Il n'y a plus de chambre libre à cette heure.",
	"none_left_night": "Il n'y a plus de chambre libre ce jour-là.",
	"expired": "Excusez-nous{name}. La réception n'a pas encore répondu, la demande {code} n'est donc pas confirmée.",
	"call_or_come": "Vous pouvez appeler le {tel} ou passer directement, nous vous donnerons ce qui est libre.",
	"released": "L'heure est passée{name}, nous ne gardons plus la chambre. La demande {code} est fermée.",
	"cancel": "Voulez-vous annuler la demande {code} ?",
	"cancelled": "C'est fait, la demande {code} est annulée. Merci de nous avoir prévenus.",
	"too_late": "Nous ne pouvons pas l'annuler sur cette ligne. Merci d'appeler la réception au {tel}.",
	"stopped": "D'accord, nous en restons là. Rien n'est parti à la réception. Écrivez-nous quand vous voulez.",
	"goodbye": "D'accord. Écrivez-nous quand vous voulez.",
	"hello_again_morning": "Rebonjour{name}.",
	"hello_again_evening": "Rebonsoir{name}.",
	"still_waiting": "La demande {code} est toujours entre les mains de la réception.",
	"still_answers_by": "Elle vous répond {by}.",
	"still_confirmed": "La réservation {code} est confirmée.",
	"held_short": "Nous la gardons pour vous jusqu'à {hour}.",
	"call_only_morning": "Bonjour. Pour une chambre, merci d'appeler la réception au {tel}.",
	"call_only_evening": "Bonsoir. Pour une chambre, merci d'appeler la réception au {tel}.",
	"unclear": "Excusez-nous, nous n'avons pas bien compris.",
	"unclear_again": "Nous n'avons toujours pas compris. Appuyez sur un des boutons, ou écrivez *réception* pour parler à quelqu'un.",
	"unclear_again_no_button": "Nous n'avons toujours pas compris. Écrivez *réception* pour parler à quelqu'un.",
	"text_only": "Cette ligne ne lit que le texte. Écrivez votre réponse, ou appelez le {tel}.",
	"cannot_check": "Nous ne pouvons pas vérifier les chambres pour l'instant. Merci d'appeler la réception au {tel}.",
	"past_hour": "Cette heure est déjà passée. Donnez-nous une autre heure.",
	"past_day": "Ce jour est déjà passé. Donnez-nous un autre jour.",
	"too_far": "Nous prenons les demandes pour les {days} prochains jours seulement. Au-delà, appelez le {tel}.",
	"not_a_name": "Merci d'écrire un nom.",
	"late": "Excusez-nous pour le retard. Que pouvons-nous faire pour vous ?",
}

LABEL = {
	"night": "Pour la nuit",
	"moment": "Pour un moment",
	"other": "Autre chose",
	"prices": "Les prix",
	"address": "L'adresse",
	"person": "Parler à quelqu'un",
	"now": "Maintenant",
	"later": "Tout à l'heure",
	"another_day": "Un autre jour",
	"tonight": "Ce soir",
	"tomorrow": "Demain",
	"day_after": "Après-demain",
	"change_hour": "Changer l'heure",
	"more_nights": "Plus de nuits",
	"more_rooms": "D'autres chambres",
	"two_nights": "2 nuits",
	"three_nights": "3 nuits",
	"another_hour": "Une autre heure",
	"no_name": "Sans nom",
	"send": "Oui, envoyer",
	"change": "Modifier",
	"cancel": "Annuler",
	"change_when": "Le jour ou l'heure",
	"change_room": "La chambre",
	"change_name": "Le nom",
	"cancel_request": "Annuler la demande",
	"see_answer": "Voir le message",
	"try_again": "Réessayer",
	"leave": "Non, merci",
	"yes_cancel": "Oui, annuler",
	"no_keep": "Non, la garder",
	"cancel_it": "L'annuler",
}


def day(value, now, *, hour: int | None = None, night: bool = False) -> str:
	date = day_of(value)
	near = NEAR.get(nearness(date, now, hour=hour, night=night))
	number = "1er" if date.day == 1 else date.day
	return near or f"{WEEKDAYS[date.weekday()]} {number} {MONTHS[date.month - 1]}"


def clock(value) -> str:
	"""On twenty-four hours, "20 h 30"."""
	hour, minute = hour_of(value)
	if not minute and hour in (0, 12):
		return "midi" if hour else "minuit"
	return f"{hour} h {minute:02d}" if minute else f"{hour} h"


def reading(value) -> str:
	"""An hour as it is said when it has to be told from its twin twelve hours away."""
	return f"{_twelve(value)} {_part(value)}"


def reading_label(value) -> str:
	"""The same on a button, where "3 h 30 de l'après-midi" is too long."""
	said = reading(value)
	return said if len(said) <= spoken.LABEL_LENGTH else f"{_twelve(value)}, après-midi"


def by(value, now) -> str:
	"""The hour before which something happens."""
	date, (hour, _minute) = day_of(value), hour_of(value)
	if date == now.date():
		return f"avant {clock(value)}"
	if nearness(date, now) == spoken.TOMORROW and spoken.SMALL_HOURS <= hour < 12:
		return f"demain matin avant {clock(value)}"
	return f"{day(date, now, hour=hour)} avant {clock(value)}"


def nights(count: int) -> str:
	return f"{count} nuit" if count == 1 else f"{count} nuits"


def hours(count) -> str:
	return f"{str(count).replace('.', ',')} heure{'s' if count >= 2 else ''}"


def money(amount, currency: str | None) -> str:
	return f"{grouped(amount)} {'gourdes' if currency == spoken.GOURDE else currency or ''}".strip()


def stay(stay: dict, now) -> str:
	"""When a stay begins and ends, inside a sentence."""
	return _stay(stay, now, "")


def stay_line(offer: dict, now) -> str:
	"""The same on a line of its own, above the rooms."""
	line = opened(_stay(offer, now, ","))
	return f"{line} ({hours(spoken.duration(offer))})" if offer["start"] else line


def _stay(stay: dict, now, comma: str) -> str:
	if not stay["start"]:
		begins = f"{day(stay['day'], now, night=True)}, {nights(stay['nights'])}"
		return f"{begins}. Départ {day(stay['departure_day'], now)} avant {clock(stay['departure_hour'])}."
	begins = day(stay["day"], now, hour=hour_of(stay["start"])[0])
	return f"{begins}{comma} de {clock(stay['start'])} à {clock(stay['end'])}"


def _twelve(value) -> str:
	hour, minute = hour_of(value)
	return f"{hour % 12 or 12} h {minute:02d}" if minute else f"{hour % 12 or 12} h"


def _part(value) -> str:
	hour = hour_of(value)[0]
	return "du matin" if hour < 12 else "de l'après-midi" if hour < 18 else "du soir"
