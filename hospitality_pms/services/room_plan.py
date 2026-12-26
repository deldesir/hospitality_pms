"""Room plans: one room for the whole of a stay.

`availability` counts rooms night by night. A count cannot say whether one room is free for all
the nights of a stay: when rooms are given ahead, each night can have a free room while none has
them all. It also errs the other way, and keeps a room apart for a short stay that could follow a
guest who leaves. This module answers with a plan instead. It places every stay already sold of a
room type, and the ones asked for, each in one room for its whole length.

What may move
-------------
* A guest in the house keeps the room, and a room closed by a block stays closed on its dates.
* A stay without a room may have any room.
* The past is left out. A guest in the house is asked about from now on, whatever room they had before.
* A stay whose room was given ahead keeps it when a plan allows it. Otherwise the plan moves as few
  of them as it can, and `changes` names them, each after the one that leaves the room it takes.
  Two stays that would have to swap are no plan, since a desk gives one room at a time.
  In a house too large to try every way, the plan found may change more rooms than it needs.

What the answer means
---------------------
`fits` is True when there is a plan, and False when there is none though the stays already sold
have one. It is None when the house gives no answer: it is oversold on these dates already, or
the search was given up. The caller then goes by the count, as before.

Times are minutes from the first day of the calendar, so nights and hours share one line. A night
holds its room from check-in time to check-out time. Two short stays in one room keep the
property's cleaning time between them, and a short stay next to a night needs none, which is what
`short_stay` counts too. One night follows another in the same room even where check-in time comes
before check-out time.

Only the lines of the dates asked about are read under the caller's lock (`current`). Those that
overlap them elsewhere are read plainly: they say which room a stay could move to. A plain read
may be older than the lock, so it never adds a line to the dates the locking read answered for.
"""

from collections import defaultdict
from datetime import date, timedelta
from itertools import count

import frappe
from frappe import _
from frappe.utils import cint, getdate

from hospitality_pms.services.availability import (
	HOLDING_RESERVATION_STATES,
	RESERVATION_ROOM_DOCTYPE,
	_blocks,
	_is_sellable,
	_physical_rooms,
)
from hospitality_pms.services.property import get_business_date, get_local_now
from hospitality_pms.services.short_stay import (
	DAY,
	IN_THE_ROOM,
	OUT_OF_THE_ROOM,
	cleaning_minutes,
	house_hours,
	minutes,
	span,
)

#: The steps one question may cost, well under a second of work. Beyond it the count decides.
BUDGET = 300_000
#: The stays without a room that a search places one by one. A house with more is left to the count.
MOST_WAITING = 400
#: How many times the dates widen to the stays that overlap, and to those that overlap them.
WIDEN = 6
#: How many stays given a room ahead a plan may move before every one of them may.
FEW_CHANGES = (0, 1, 2, 3)

FIELDS = [
	"name",
	"parent",
	"rooms",
	"arrival_date",
	"departure_date",
	"arrival_time",
	"departure_time",
	"assigned_room",
]


class _GivenUp(Exception):
	"""The search has cost its budget."""


class Piece:
	"""One room's worth of a stay, or of a block, on the line of time."""

	__slots__ = ("block", "end", "first", "last", "line", "movable", "only", "room", "short", "start")

	def __init__(self, line, start, end, first, last, *, short=False, block=False, room=None, movable=False, only=None):
		self.line, self.start, self.end, self.first, self.last = line, start, end, first, last
		self.short, self.block = short, block
		self.room, self.movable = room, movable               # the room it has, and whether that may change
		self.only = only                                      # the one room it is asked about


def find_rooms(
	property_name: str,
	room_type: str,
	wanted,
	*,
	exclude_reservation: str | None = None,
	exclude_line: str | None = None,
	current: bool = False,
	since: int | None = None,
) -> frappe._dict:
	"""Whether each of the `wanted` lines can have one room for its whole length.

	`wanted` are reservation lines, or rows with the same fields. One that names a room is asked
	about with that room. `since` is the minute of the arrival date from which a guest at the desk
	needs the room, when that is before check-in time. `exclude_line` is the line a wanted one
	stands for, on its new dates or in its new room.

	Returns `fits` and `changes`, as the module says. Each change is a dict with `reservation`,
	`room_line`, `from_room` and `to_room`.
	"""
	question = _question(property_name, room_type, wanted, exclude_reservation, exclude_line, current, since)
	if not question:
		return _answer(None)
	try:
		changes = question.search([*question.held, *question.asked]).run()
		if changes is not None:
			return _answer(True, changes)
		# No room for them. The house has to have a plan without them for that to mean something.
		alone = question.search(question.held).run()
	except _GivenUp:
		return _answer(None)
	return _answer(None if alone is None else False)


def rooms_to_leave(
	property_name: str, room_type: str, line, free: list, *, ask: str | None = None, exclude_line=None, since: int | None = None
) -> dict:
	"""The `free` rooms this line should not have, each with the room to give instead.

	Every room of `free` can take the line. One is to be left when a stay already sold would have no
	room without it, and another of them would do. That other is the first in the order given, not a
	smoking room for one that is not, nor a room without access for a wheelchair for one that has it.
	Where no other would do, the room is not in the answer and the desk goes on. `ask` is about one of
	them only. The rest is as `find_rooms` takes it.

	A plain read, though a room is about to be given: a lock on the lines of other bookings, taken by
	two desks that each hold their own, would make them wait for each other. That no room goes to two
	guests is answered under the room's lock (`reservations._assert_room_free`), and never here.
	"""
	question = _question(property_name, room_type, [line], None, exclude_line, False, since) if len(free) > 1 else None
	if not question:
		return {}
	[piece, *_others] = question.asked
	kept = defaultdict(list)
	for other in question.held:
		if other.room:
			kept[other.room].append((other.start, other.end, other.first, other.last, other.block, other.short, other.movable))
	known, left = {}, 2 * BUDGET

	def fits(room: str) -> bool | None:
		nonlocal left
		alike = tuple(sorted(kept[room]))                      # two rooms with the same stays get the same answer
		if alike not in known:
			if left <= 0:
				return None
			piece.only = room
			allowed = min(left, BUDGET)
			try:
				search = question.search([*question.held, *question.asked], allowed)
				known[alike] = search.run() is not None
				left -= search.spent
			except _GivenUp:
				known[alike] = None
				left -= allowed
		return known[alike]

	leave = {}
	for row in free:
		if ask in (None, row["name"]) and fits(row["name"]) is False:
			other = next((other for other in free if other is not row and _would_do(other, row) and fits(other["name"])), None)
			if other:
				leave[row["name"]] = other
	return leave


def _would_do(other, row) -> bool:
	return bool(other["is_smoking"]) == bool(row["is_smoking"]) and (other["is_accessible"] or not row["is_accessible"])


def _question(property_name, room_type, wanted, exclude_reservation, exclude_line, current, since):
	"""The `wanted` lines and all a plan for them has to respect, as pieces, or None when there is nothing to ask."""
	check_in, check_out = house_hours(property_name)
	clock = get_local_now(property_name)
	now = clock.date().toordinal() * DAY + minutes(clock)
	today = min(getdate(get_business_date(property_name)), clock.date()).toordinal()
	inside = bool(exclude_line) and not _states(property_name, [exclude_line])[exclude_line].isdisjoint(IN_THE_ROOM)
	rooms = sorted(room["name"] for room in _physical_rooms(property_name, room_type) if _is_sellable(room))
	if any(getdate(line.get("departure_date")) < getdate(line.get("arrival_date")) for line in wanted):
		return None                                           # no stay at all, which the count says
	asked = []
	for line in wanted:
		pieces = _pieces(line, check_in, check_out)
		if line.get("assigned_room") in rooms:
			pieces[0].only = line.get("assigned_room")
		if since is not None:
			for piece in pieces:
				if not piece.short:
					piece.start = min(piece.start, piece.first * DAY + since)
		if inside:                                            # in the room from now on, before check-in time too
			first = pieces[0]
			taken = max(now, first.first * DAY)
			if taken < first.end:
				first.start, first.first = taken, taken // DAY
		asked += pieces
	asked = _from(today, asked)
	if not asked:
		return None

	cleaning = cleaning_minutes(property_name)
	sold, blocks = _around(
		property_name,
		room_type,
		asked,
		rooms,
		frappe._dict(check_in=check_in, check_out=check_out, cleaning=cleaning, today=today),
		exclude_reservation,
		exclude_line,
		current,
	)
	overlap = max(check_out - check_in, 0)
	return frappe._dict(
		held=[*blocks, *sold],
		asked=asked,
		search=lambda pieces, budget=BUDGET: _Search(rooms, cleaning, pieces, overlap, budget),
	)


def _answer(fits, changes=()) -> frappe._dict:
	return frappe._dict(fits=fits, changes=list(changes))


# ---------------------------------------------------------------------------
# The stays, as pieces
# ---------------------------------------------------------------------------


def _pieces(line, check_in: int, check_out: int) -> list[Piece]:
	"""One piece per room of a reservation line, without any room yet."""
	first, last = getdate(line.get("arrival_date")).toordinal(), getdate(line.get("departure_date")).toordinal()
	short = first == last
	if short:
		start, end = (edge + first * DAY for edge in span(line.get("arrival_time"), line.get("departure_time")))
		last = first + (1 if end > (first + 1) * DAY else 0)
	else:
		start, end = first * DAY + check_in, last * DAY + check_out
		last -= 1
	return [Piece(line, start, end, first, last, short=short) for _n in range(max(cint(line.get("rooms")), 1))]


def _sold(row, states: set, house, rooms) -> list[Piece]:
	"""The pieces of a line already sold, the first in the room it has."""
	pieces = _pieces(row, house.check_in, house.check_out)
	inside = not states.isdisjoint(IN_THE_ROOM)
	gone = not inside and not states.isdisjoint(OUT_OF_THE_ROOM)
	first = pieces[0]
	if inside:
		first.start = min(first.start, first.first * DAY)     # let in before check-in time: there all day
	elif gone and not first.short:
		first.end = (first.last + 1) * DAY                    # the last morning is given back
	if row.assigned_room in rooms:
		first.room, first.movable = row.assigned_room, not (inside or gone)
	elif inside or gone:
		return pieces[1:]                                     # in a room that is not for sale, so in nobody's way
	return pieces                                             # a room given ahead and closed since is given again


def _from(today: int, pieces: list[Piece]) -> list[Piece]:
	"""The pieces without what they held before today."""
	kept = [piece for piece in pieces if piece.end > today * DAY]
	for piece in kept:
		piece.start, piece.first = max(piece.start, today * DAY), max(piece.first, today)
	return kept


def _states(property_name: str, lines: list) -> dict:
	"""The states of the stays of these lines, a set for each."""
	states = defaultdict(set)
	if lines:
		for stay in frappe.get_all(
			"Stay",
			filters={"property": property_name, "reservation_room_line": ("in", lines)},
			fields=["reservation_room_line", "stay_status"],
			limit_page_length=0,
		):
			states[stay.reservation_room_line].add(stay.stay_status)
	return states


def _around(property_name, room_type, asked, rooms, house, exclude_reservation, exclude_line, current):
	"""The stays and the blocks a plan for `asked` has to respect.

	Those of its dates come first. A stay among them may be moved to another room, which has to be
	free on its other dates too, so the lines that overlap it there are read as well, and so on.
	A stay that still reaches beyond what was read keeps its room.
	"""
	def reach(pieces):
		# From the day before, whose short stays may end after midnight, to the day the room is clean again.
		return (
			max(min(piece.first for piece in pieces), house.today) - 1,
			max(piece.end + house.cleaning - 1 for piece in pieces) // DAY,
		)

	low, high = start, end = reach(asked)
	rows = _lines(property_name, room_type, low, high, exclude_reservation, exclude_line, current)
	lines = {row.name: row for row in rows}
	for _n in range(WIDEN):
		wider = reach([*asked, *(_pieces(row, house.check_in, house.check_out)[0] for row in lines.values())])
		if wider == (low, high):
			break
		low, high = wider
		for row in _lines(property_name, room_type, low, high, exclude_reservation, exclude_line, False):
			seen = row.arrival_date <= date.fromordinal(end) and row.departure_date >= date.fromordinal(start)
			if not (current and seen):                        # gone from these dates since this request began
				lines.setdefault(row.name, row)

	states = _states(property_name, list(lines))
	sold = [piece for name, row in lines.items() for piece in _sold(row, states[name], house, rooms)]
	sold = _from(house.today, sold)
	for piece in sold:
		if piece.first <= low or piece.end + house.cleaning > (high + 1) * DAY:
			piece.movable = False

	blocks = []
	for block in _blocks(property_name, date.fromordinal(low), date.fromordinal(high) + timedelta(days=1), room_type):
		first, last = getdate(block["from_date"]).toordinal(), getdate(block["to_date"]).toordinal()
		if block["room"]:
			if block["room"] in rooms:
				blocks.append(Piece(None, 0, 0, first, last, block=True, room=block["room"]))
		elif block["room_type"]:                              # a number of rooms, any of them, day by day
			for day in range(max(first, low), min(last, high) + 1):
				blocks += [Piece(None, 0, 0, day, day, block=True) for _n in range(max(cint(block["rooms_blocked"]), 1))]
	return sold, blocks


def _lines(property_name, room_type, low, high, exclude_reservation, exclude_line, current) -> list:
	"""The holding lines of the type that touch the days from `low` to `high`."""
	filters = {
		"property": property_name,
		"reservation_status": ("in", HOLDING_RESERVATION_STATES),
		"room_type": room_type,
		"arrival_date": ("<=", date.fromordinal(high)),
		"departure_date": (">=", date.fromordinal(low)),
	}
	if exclude_reservation:
		filters["parent"] = ("!=", exclude_reservation)
	if exclude_line:
		filters["name"] = ("!=", exclude_line)
	if current:
		return frappe.db.get_values(RESERVATION_ROOM_DOCTYPE, filters, FIELDS, as_dict=True, order_by=None, for_update=True) or []
	return frappe.get_all(RESERVATION_ROOM_DOCTYPE, filters=filters, fields=FIELDS, limit_page_length=0)


# ---------------------------------------------------------------------------
# The search
# ---------------------------------------------------------------------------


class _Search:
	"""Places the pieces in the rooms, moving as few stays given a room ahead as it can."""

	def __init__(self, rooms, cleaning: int, pieces, overlap: int = 0, budget: int = BUDGET):
		self.rooms, self.cleaning, self.left, self.budget = rooms, cleaning, budget, budget
		self.spent = 0
		self.overlap = overlap                                # of the guest who leaves and the one who comes, in minutes
		self.taken = {room: [] for room in rooms}
		self.waiting: list[Piece] = []
		self.moved: set[Piece] = set()
		self.asked_by_name = {piece.only for piece in pieces if piece.only}
		self.known: dict = {}                                 # what keeps a piece out of a room, and when it was read
		self.changed = count(1)
		self.version = dict.fromkeys(rooms, 0)
		for piece in sorted(pieces, key=lambda piece: piece.movable):
			# A room given ahead where somebody else is now is not this stay's any more.
			if piece.room and not (piece.movable and self.against(piece.room, piece)):
				self.taken[piece.room].append(piece)
			else:
				self.waiting.append(piece)
		self.given = {piece for taken in self.taken.values() for piece in taken}
		self.known.clear()
		self.waiting.sort(key=lambda piece: (piece.first, piece.start, -piece.last))

	def run(self) -> list | None:
		"""The changes the plan needs, or None when there is no plan. Raises `_GivenUp`."""
		if self.too_many():
			return None
		if self.first_fit():
			changes = self.in_order()
			if changes is not None:
				return changes
			self.start_again()
		before = dict(self.taken)
		try:
			if len(self.waiting) > MOST_WAITING:
				raise _GivenUp
			ahead = sum(piece.movable for piece in self.given)
			for moves in [*(few for few in FEW_CHANGES if few < ahead), ahead]:
				if self.place(self.waiting, moves):
					return self.in_order()
		except _GivenUp:
			self.left = self.budget
			changes = self.one_pass(before)
			if changes is None:
				raise
			return changes
		return None

	def one_pass(self, before) -> list | None:
		"""A plan for a house too large to try them all: each stay once, in the order they begin.

		It takes its own room, or the free one that is given ahead to the fewest others. The changes
		are ones a desk can make, though fewer might do. None says nothing about the house.
		"""
		ahead = [piece for taken in before.values() for piece in taken if piece.movable]
		for room, taken in before.items():
			self.put(room, [piece for piece in taken if not piece.movable])
		own = {room: [piece for piece in taken if piece.movable] for room, taken in before.items()}
		self.moved = set()
		for piece in sorted([*self.waiting, *ahead], key=lambda piece: (piece.only is None, piece.first, piece.start, -piece.last)):
			best = None
			for room in [piece.only] if piece.only else self.rooms:
				self.spend(1 + len(own[room]))
				if self.against(room, piece):
					continue
				others = sum(1 for other in own[room] if other is not piece and self.clash(piece, other))
				idle = piece.start - max((other.end for other in self.taken[room] if other.end <= piece.start), default=0)
				found = (piece in self.given and piece.room != room, others, idle, room)
				if best is None or found < best:
					best = found
			if best is None:
				return None
			room = best[-1]
			self.put(room, [*self.taken[room], piece])
			if piece in self.given:
				own[piece.room].remove(piece)
				if piece.room != room:
					self.moved.add(piece)
		return self.in_order()

	def spend(self, steps: int):
		self.left -= steps
		self.spent += steps
		if self.left < 0:
			raise _GivenUp

	def clash(self, a: Piece, b: Piece) -> bool:
		if a.block or b.block:
			return a.first <= b.last and b.first <= a.last
		gap = 0
		if a.short and b.short:
			gap = self.cleaning
		elif not a.short and not b.short:
			gap = -self.overlap
		return a.start < b.end + gap and b.start < a.end + gap

	def against(self, room: str, piece: Piece) -> list[Piece]:
		"""The pieces of the room that keep this one out. Read again only when the room has changed."""
		version, found = self.known.get((piece, room), (None, None))
		if version != self.version[room]:
			self.spend(len(self.taken[room]))
			found = [other for other in self.taken[room] if self.clash(piece, other)]
			self.known[piece, room] = (self.version[room], found)
		return found

	def too_many(self) -> bool:
		"""More stays at one moment than there are rooms, which no plan can hold."""
		edges = []
		for piece in [*self.waiting, *(other for taken in self.taken.values() for other in taken)]:
			if not piece.block:
				edges += [(piece.start, 1), (piece.end - (0 if piece.short else self.overlap), -1)]
		here = 0
		for _moment, step in sorted(edges):
			here += step
			if here > len(self.rooms):
				return True
		return False

	def first_fit(self) -> bool:
		"""Each in the order they begin, in the free room that has been empty for the shortest time."""
		for piece in sorted(self.waiting, key=lambda piece: piece.only is None):
			best = None
			for room in [piece.only] if piece.only else self.rooms:
				self.spend(1)
				if self.against(room, piece):
					continue
				before = max((other.end for other in self.taken[room] if other.end <= piece.start), default=0)
				if best is None or before > best[0]:
					best = (before, room)
			if best is None:
				break
			self.put(best[1], [*self.taken[best[1]], piece])
		else:
			return True
		self.start_again()
		return False

	def start_again(self):
		"""Only the pieces that had a room of their own are in the rooms."""
		for room, taken in self.taken.items():
			self.put(room, [piece for piece in taken if piece in self.given])

	def put(self, room: str, pieces: list[Piece]):
		self.taken[room] = pieces
		self.version[room] = next(self.changed)

	def place(self, waiting: list[Piece], moves: int) -> bool:
		"""Try every room for the piece with the fewest, and so on until all have one."""
		if not waiting:
			return self.in_order() is not None
		fewest = None
		for piece in waiting:
			options = self.options(piece, moves)
			if fewest is None or len(options) < len(fewest[1]):
				fewest = (piece, options)
			if len(options) < 2:
				break
		piece, options = fewest
		rest = [other for other in waiting if other is not piece]
		for room, against in sorted(options, key=lambda option: len(option[1])):
			before, version = self.taken[room], self.version[room]
			self.put(room, [*(other for other in before if other not in against), piece])
			self.moved.update(against)
			if self.place([*rest, *against], moves - len(against)):
				return True
			self.moved.difference_update(against)
			self.taken[room], self.version[room] = before, version
		return False

	def options(self, piece: Piece, moves: int) -> list[tuple]:
		"""The rooms the piece can have, each with the stays that have to leave it first."""
		found, empty = [], False
		for room in [piece.only] if piece.only else self.rooms:
			self.spend(1)
			if not self.taken[room] and room not in self.asked_by_name:
				if empty:
					continue                                      # one empty room is like another, unless one was asked for
				empty = True
			against = self.against(room, piece)
			if not against or (len(against) <= moves and all(self.may_leave(other) for other in against)):
				found.append((room, against))
		return found

	def may_leave(self, piece: Piece) -> bool:
		"""A stay given its room ahead, moved once at most: from there on the search tries every room for it."""
		return piece.movable and piece in self.given and piece not in self.moved

	def in_order(self) -> list[dict] | None:
		"""The stays that change room, each after the one whose room it takes has left it.

		They are those moved to make room, and those whose room somebody else has already. None when
		some of them wait for one another in a ring.
		"""
		now = {piece: room for room, taken in self.taken.items() for piece in taken}
		lost = [piece for piece in self.waiting if piece.room]
		todo = [(piece, now[piece]) for piece in [*lost, *self.moved] if now[piece] != piece.room]
		done = []
		while todo:
			ready = next(
				(
					(piece, room)
					for piece, room in todo
					if not any(other is not piece and other.room == room and self.clash(other, piece) for other, _to in todo)
				),
				None,
			)
			if ready is None:
				return None
			todo.remove(ready)
			done.append(ready)
		return [
			{"reservation": piece.line.parent, "room_line": piece.line.name, "from_room": piece.room, "to_room": room}
			for piece, room in done
		]


# ---------------------------------------------------------------------------
# For the desk
# ---------------------------------------------------------------------------


def describe(changes: list[dict]) -> list[dict]:
	"""The changes with what a desk reads: the guest, the dates and the door numbers."""
	if not changes:
		return []
	numbers = dict(
		frappe.get_all(
			"Hotel Room",
			filters={"name": ("in", [change[key] for change in changes for key in ("from_room", "to_room")])},
			fields=["name", "room_number"],
			as_list=True,
		)
	)
	told = []
	for change in changes:
		line = frappe.db.get_value(
			RESERVATION_ROOM_DOCTYPE, change["room_line"], ["arrival_date", "departure_date"], as_dict=True
		)
		told.append(
			{
				**change,
				"guest_name": frappe.db.get_value("Reservation", change["reservation"], "guest_name"),
				"arrival_date": str(line.arrival_date),
				"departure_date": str(line.departure_date),
				"from_number": numbers.get(change["from_room"]) or change["from_room"],
				"to_number": numbers.get(change["to_room"]) or change["to_room"],
			}
		)
	return told


def not_this_room(rooms) -> str:
	"""Why a stay is refused the room it names, though another one could take it."""
	numbers = frappe.get_all("Hotel Room", filters={"name": ("in", rooms)}, pluck="room_number", order_by="room_number")
	return _(
		"Room {0} cannot be kept for all of this stay: it is closed, or needed for another stay already sold. "
		"Choose another room."
	).format(", ".join(numbers))


def give_another(room: str, other) -> str:
	"""Why a room is not given though it is free, and which one to give instead."""
	number = frappe.db.get_value("Hotel Room", room, "room_number") or room
	if other["ready"]:
		return _("Room {0} is needed for another stay already sold. Give room {1} instead.").format(number, other["room_number"])
	if other["under_repair"]:
		return _(
			"Room {0} is needed for another stay already sold. Give room {1} instead. Its repair should end before this stay."
		).format(number, other["room_number"])
	return _(
		"Room {0} is needed for another stay already sold. Give room {1} instead, once it is ready for a guest."
	).format(number, other["room_number"])


def no_single_room(room_type: str, lines) -> str:
	"""Why a booking is refused though each of its nights has a free room."""
	longest = max(lines, key=lambda line: getdate(line.get("departure_date")) - getdate(line.get("arrival_date")))
	arrival, departure = getdate(longest.get("arrival_date")), getdate(longest.get("departure_date"))
	if (departure - arrival).days < 2:
		return _("No room of type {0} is free for the whole of this stay. Choose another room type or another date.").format(
			room_type
		)
	return _(
		"No room of type {0} is free for the whole stay from {1} to {2}, so the guest would have to change rooms. "
		"Choose another room type, or book the nights as separate stays."
	).format(room_type, arrival, departure)
