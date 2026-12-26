# Hospitality PMS — Front Office Guide

**Applies to:** Hospitality PMS 16.1.0 (branch `version-16`)

For reservation agents, front desk agents and front office managers.

Written against the implementation as built, not against the specification.
Where a workflow described in the baseline has no screen in the `/pms`
frontend yet, this guide says so and points you at Desk instead of pretending
a button exists.

---

## 1. Getting around

The front office works in two places:

| Surface | Path | What it is for |
|---|---|---|
| Operational frontend | `/pms` | The screens in this guide, covering availability, taking and managing a booking, arrivals, in-house, the folio, checkout and guests |
| Frappe Desk | `/desk` | The smaller set of workflows below that still have no `/pms` screen |

### Pages that exist today in `/pms`

| Page | Route | What it does |
|---|---|---|
| Dashboard | `/pms` | A landing page showing your session, language and role count. No operational data yet. |
| Availability | `/pms/availability` | Search what can be sold for a date range (section 2). |
| Requests | `/pms/requests` | Booking requests sent from outside, to confirm or decline (section 3). |
| Reservations | `/pms/reservations` | The filtered reservation list (section 3). |
| New reservation | `/pms/reservations/new` | Search or quote-and-book a stay for an existing or walk-in guest (section 3). |
| Reservation | `/pms/reservations/:id` | One reservation: its rooms, rate breakdown, and Confirm / Guarantee / Check In / Cancel buttons (sections 3–4). |
| Check-in | `/pms/check-in/:reservation` | Pick a room for each room line and check the party in (section 6). |
| In House | `/pms/in-house` | Who is currently in the house, with a link through to each stay's folio and checkout (section 7). |
| Folio | `/pms/folios/:id` | Charges and payments for one folio, with buttons to post a charge, take a payment, post an adjustment, split, reverse a charge, or move it to another status (section 8). |
| Checkout | `/pms/checkout/:stay` | The checkout summary, its blockers, and the Check Out / Reverse buttons (section 9). |
| Guests | `/pms/guests` | Guest search by name, email or mobile (section 5). |
| Guest profile | `/pms/guests/:id` | One guest's contact details, preferences, alerts and (where you are cleared to see them) identification and blacklist status (section 5). |
| Room Rack | `/pms/rooms` | Every room, its four status dimensions, and a dialog to change one (section 10). |

### What is still not in the frontend, and must be done in Desk

Read this list once, because it shapes the rest of the guide:

- **Creating a Guest record.** The New reservation screen lets you
  search for an existing guest, or type a walk-in's name straight into the
  booking, but neither the guest search nor the reservation screen creates a
  proper **Guest** record with contact details, identification and
  preferences. A guest master record — and merging a duplicate one — is
  created and maintained in Desk.
- **Editing a reservation's dates, or assigning a room ahead of arrival.**
  Once a reservation is created there is no screen to change its arrival or
  departure date (see section 4 for why), and no screen assigns a specific
  room to a line before the guest actually checks in — room assignment
  happens at the point of check-in (section 6). Both are Desk/API operations
  outside that flow.
- **Setting a deposit amount, or blacklisting a guest.** The frontend shows a
  reservation's deposit position and a guest's blacklist status, but nothing
  in `/pms` sets either one. Both are set in Desk.
- **Corporate accounts, group reservations and rate plans.** Booking against
  a rate plan is possible from the New reservation screen, but creating or
  editing rate plans, corporate accounts and credit terms, and building a
  multi-room-type group booking, are all Desk workflows (rate plans and
  corporate setup are covered in the Administrator and Setup Guide).
- **Marking an individual reservation as No Show.** The Night Audit screen
  can turn every unresolved arrival for the business date into a no-show in
  one step (section 4 below, and the Night Audit, Finance and Reconciliation
  Guide), but there is no button on the Reservation page to no-show a single
  booking outside that process — that is done in Desk.
- **Kitchen requisitions, room service, minibar orders and wastage.** These
  are Housekeeping, Maintenance and Guest Services Guide territory (see that
  guide, section 11) and have no `/pms` screen either.

Everything the server refuses to let happen (the rules in sections 2–10) holds
regardless of which surface you use to attempt it — the service layer is the
same either way.

---

## 2. Finding a room

**Availability** (`/pms/availability`) answers one question: what can
actually be sold for a date range. It calls the same engine a reservation
confirmation uses, so what you see here is not an estimate.

### What counts against availability

For every night of the stay, a room type's availability is:

```
sellable rooms  −  rooms blocked for that night  −  rooms already sold
```

- **Sellable** rooms are active rooms that are not Under Maintenance, Out of
  Service, Out of Order, Blocked, Not Assignable or Stop Sell. A room that is
  merely dirty still counts as sellable — housekeeping status never removes a
  room from availability, because otherwise the whole house would show as sold
  out every morning before it is cleaned.
- **Blocked** rooms are those covered by an active room block for that night —
  either a specific room or a quantity of a room type held for maintenance,
  a group, or house use.
- **Sold** is the number of rooms already committed to reservations in
  **Confirmed**, **Guaranteed** or **Checked In** status for that night.
  Tentative and Draft reservations do not hold inventory and are not counted.

A stay's nights run from the arrival date up to, but not including, the
departure date. A stay from the 10th to the 12th consumes the nights of the
10th and 11th; the 12th is a departure day, not a night sold.

### Reading the per-night breakdown

Each room type's result shows, per night: **sellable**, **blocked**, **sold**,
and **available**. A stay is only bookable if every one of its nights has at
least the number of rooms requested — one tight night is enough to refuse the
whole stay, even if every other night is wide open. The search screen shows
you which night is the constraint so you are not left guessing.

### One room for the whole stay

A guest keeps the same room from arrival to departure, so a stay is sold when
one room can take it for all its nights. The figure **Available all nights**
counts such rooms, and three things can differ from the rows below it:

- **A room given ahead has to change.** Every night has a free room, but not
  the same one, because rooms were already given to guests who are still to
  come. The stay can be sold, and the screen names the booking that has to
  change room, with a link to it. The same help appears where a room is chosen
  (the reservation, check-in and the walk-in) when the list of rooms is empty.
  Change that booking's room first, then give the room that comes free.
- **No room is free for all the nights.** No change of rooms helps, often
  because a room is closed on one of the dates. Choose another room type, or
  book the nights as separate stays.
- **A short stay follows a guest who leaves.** A day use or hourly stay that
  starts after check-out time can use that guest's room, so one more stay may
  fit than the rows of each night show.

A guest already in the house is never asked to change room, and two bookings
never have to swap rooms with each other. A guest who comes before check-in
time, when every room still has somebody in it, is told from what time a room
is free.

![The availability of two room types for two nights](images/one-room-for-the-whole-stay.png)

### Why a room type can show rooms free but still refuse the sale

Two things can make a room type unbookable even when `available` is greater
than zero:

1. **It does not fit the party.** The search checks the requested adults and
   children against the room type's `max_adults`, `max_children` and
   `max_occupancy` (extra beds count towards capacity). If the party does not
   fit, the row is marked "This room type cannot take the requested party
   size" and is not bookable, whatever the room count shows.
2. **A rate restriction closes the sale**, even though physical rooms exist.
   These are checked when you actually try to price or confirm the stay
   (Availability search does not evaluate them), and include:
   - **Stop sell** for the room type on a date.
   - **Closed to arrival** — you cannot start a stay on that date, even
     though the room type is open for guests already in house.
   - **Closed to departure** — the departure date itself is closed.
   - **Minimum or maximum length of stay** — set at the daily rate, the rate
     plan's own row, or a rate plan restriction; the strictest of the three
     applies.
   - **Minimum or maximum advance booking days** on the rate plan.

   Restrictions are checked for every night of the stay, not just the arrival
   night — a stay that spans a closed date is refused even if the arrival
   night itself is open.

---

## 3. Taking a booking

### Statuses and what each means

| Status | Meaning |
|---|---|
| **Draft** | Being put together. No guest or room lines are required yet. Inventory is not held. |
| **Tentative** | A soft hold with intent, but still does not hold inventory. |
| **Confirmed** | Inventory is held for every night of every room line. This is the point of no return for availability. |
| **Guaranteed** | Confirmed, plus a guarantee (a card, a deposit, a company or travel agent guarantee) is on file. |
| **Waitlisted** | Availability or a restriction could not be satisfied when it mattered; parked rather than lost. |
| **Checked In** | Every room line on the reservation has a guest physically in the room. |
| **Checked Out** | Every stay on the reservation has checked out. |
| **Closed** | Fully wrapped up. |
| **Cancelled** | Withdrawn, with a cancellation charge recorded if the policy calls for one. |
| **No Show** | The guest never arrived and the arrival date has passed. |

### Creating a reservation

**New reservation** (`/pms/reservations/new`) checks availability for a date
range and party size, lets you choose one of the bookable room types, shows
the quoted rate breakdown (the same pricing service Confirm itself will use,
so the quote and the eventual charge cannot diverge), and saves the booking as
Draft or Tentative. Room lines are still limited to one room type per
booking on this screen — a genuine multi-room-type or group booking is built
in Desk. The guest can be an existing one found by search, or a name typed in
for a walk-in; typing a name here does not create a Guest record
(section 1), so it is only a booking-time label until someone creates the
guest properly.

Reservations can also arrive already created from a channel import, or be
created directly in Desk as a **Reservation**. A few rules apply
regardless of who creates it or how:

- A new reservation may only be saved as **Draft** or **Tentative**. Nothing
  can be inserted directly as Confirmed — that would let someone hold
  inventory just by typing a status, bypassing the availability lock.
- Once the reservation leaves Draft it must have a guest and at least one
  room line.
- Every room line's dates must fall inside the reservation's own arrival and
  departure dates.
- Each room line must book at least one room, and its room type must belong
  to the reservation's property.
- A blacklisted guest cannot be attached to a live (non-Draft, non-Cancelled)
  reservation.
- The rate is priced and re-priced automatically while the reservation is
  still Draft, Tentative or Waitlisted — this is the "working draft" phase.
  Once it reaches Confirmed, Guaranteed or Checked In, the snapshot is frozen:
  re-running today's rate grid against a live reservation would silently
  change what the guest owes.

### Confirming — the moment inventory is held

Confirming is the single point where the reservation goes from a paper
booking to a hold on real rooms. From the Reservation page (or the
`reservations.confirm` action), Confirm is only offered when the server says
the reservation can reach Confirmed from its current status (Draft or
Tentative).

Behind the button:

1. The reservation is locked, then every room type on it is locked, in a
   fixed order, so two agents cannot both confirm the last room of a type at
   the same instant.
2. Availability is re-checked under that lock for every room line, every
   night. If any night no longer has room, the whole confirm is refused — you
   will see the same "Only N room(s) of type X are available on \<date\>; M
   requested" message the availability search would have shown you.
3. Only once every line clears does the reservation move to Confirmed, and
   `confirmed_on` / `confirmed_by` are stamped.

If the property allows overbooking, a manager or agent may pass an
overbooking allowance with the confirm request; the frontend's Confirm button
does not currently offer this option, so an overbooking confirm has to be
done from Desk or by API.

### Guaranteeing

Guarantee moves a **Confirmed** reservation to **Guaranteed** once you have a
credit card, deposit, company guarantee or travel agent voucher on file. It
requires a guarantee type — you cannot guarantee with "None". The frontend's
Guarantee button currently always submits "Credit Card"; if the actual
guarantee is something else, correct it in Desk.

### Answering a booking request

When the hotel takes requests from its website or a messaging line, a new one
shows as a strip at the top of every page, with the room, the hours and the
minutes left to answer, and a short sound. The speaker beside it turns the sound
off and on for this browser. The menu shows how many wait. **Requests** lists them,
the one due soonest first. A hotel that takes no such requests sees none of this.

- **Confirm** makes the reservation and holds the room, under the same check as
  any booking. If the last room has just gone, the request is declined and the
  guest is told. If the price has changed since the guest saw it, both prices are
  shown and nothing is booked until you confirm at the new one.
- **Decline** refuses it.
- A request nobody answers expires by itself and can no longer be confirmed.
  Until you confirm, no room is held: a guest at the desk may take the last one.

A stay by the hour may come without a name. The reservation is then made for
"Guest" and the code of the request, and you write the name when the guest
arrives. The guest finds the booking with this code, which is also the external
reference of the reservation.

**Guests who are late** lists the confirmed guests who have not come by the hour
their room was held until. **Release the room** cancels the reservation and puts the
room back on sale. Nothing is released by itself, and a guest who comes late can
still be checked in until you do. Release or check in each of them before the
night audit, which stops on an arrival left open.

**Accept only calls**, beside a request, a late guest or a message, refuses the
next requests of that number, and asks the guest to telephone. The number then
appears at the bottom of the page, where **Accept requests again** lifts it. A
number that did not come for two confirmed rooms in the last 90 days is put there
by itself.

---

## 4. Changing and cancelling

### What can change after confirmation, and what cannot

Once a reservation is holding inventory (Confirmed, Guaranteed or Checked In)
or has reached a terminal state (Checked Out, Closed, Cancelled, No Show), its
**arrival date, departure date, property and guest are locked**. The server's
refusal is direct: *"\<field\> cannot be changed once a reservation is
\<status\>; cancel and rebook instead."*

This is deliberate, not a missing feature: changing those fields safely means
re-running the availability lock, and the only tool that exists for that today
is confirm itself. There is no "move" or "amend dates" operation yet — the
only correct path is to cancel and create a new booking.

Other fields (special requests, notes, guarantee type, adding a companion, and
so on) can still be edited through Desk while the reservation is in a holding
state; only the fields that availability depends on are frozen.

### Why dates are locked once inventory is held

The lock exists because the moment a reservation is Confirmed, some other
guest may already have been refused a room because this reservation took the
last one. Letting the dates move afterwards without re-running the same
lock-and-check confirm goes through would silently break that promise.

### Cancelling

Cancellation always requires a reason — the server refuses a blank one. What
happens next:

1. The cancellation charge is computed from the reservation's cancellation
   policy, evaluated at the moment you cancel:
   - **No Charge** — nothing is owed.
   - **Fixed Amount** — a flat charge.
   - **Percentage of Stay** — a percentage of the total reservation amount.
   - **Full Stay** — the whole reservation amount.
   - **First Night** — the first night's net rate, taken from the rate
     snapshot the guest was actually quoted, not today's rate grid.
   - If the policy has a **free cancellation window** (a number of hours
     before arrival) and you are cancelling outside that window, the charge is
     waived automatically regardless of the basis above.
2. **Who may waive the charge:** a Front Office Manager, Reservation Manager,
   Hotel Manager, General Manager, Hospitality Administrator or System
   Manager. Waiving is an explicit choice at the point of cancelling — anyone
   without one of these roles who tries to waive a charge is refused with
   *"This action requires one of the following roles: …"*.
3. **Cancelling after arrival has passed** (the reservation's arrival date is
   before the property's current business date) also needs one of those same
   manager roles, whether or not a charge is being waived — cancelling a
   booking whose arrival has already come and gone is treated as an
   exception, not routine housekeeping.

The frontend's Cancel dialog on the Reservation page collects the reason and
submits the cancellation, but does not currently offer the waive-charge
option or show the computed charge before you confirm — check the result
after cancelling, or use Desk if you need to waive a charge up front.

### No-show

Marking a reservation as No Show is restricted to a Night Auditor, Front
Office Manager, Hotel Manager, General Manager, Hospitality Administrator or
System Manager, and is refused if the reservation's arrival date is still in
the future relative to the property's business date — *"Reservation \<name\>
arrives on \<date\>, which is after the business date \<date\>."* A no-show
charge is computed the same way a cancellation charge is, from the
reservation's no-show policy. There is no button on the Reservation page to
no-show a single booking (see section 1); it is done in Desk, or as a batch
covering every unresolved arrival on the business date from the Night Audit
screen (Night Audit, Finance and Reconciliation Guide, section 4).

---

## 5. Guests

**Guests** (`/pms/guests`) searches by name, email or mobile number and opens
onto **Guest profile** (`/pms/guests/:id`), which shows contact details,
preferences, active alerts, and — only for a user cleared to see them —
identification documents and blacklist status, exactly as described below.
Neither screen has a create, edit or merge action: a guest record is created,
corrected and merged in Desk against the **Guest** doctype and its
API (see section 1). This section describes the rules that apply wherever
that is done, and what the `/pms` screens will and will not show you.

### Searching and duplicate detection

The Guests page searches only name, email and mobile number, and never
returns a blacklisted guest to anyone who is not cleared to see the blacklist
flag. Duplicate detection is a separate, Desk-only check (`find_matches`) run
before creating a new guest record, and casts a wider net: it matches on
identification number, email, mobile number, or name (with or without date of
birth). Each signal carries a different confidence weight, and a candidate is
only surfaced once its total score reaches the threshold of 30:

| Signal | Weight |
|---|---|
| Same identification number | 60 |
| Same email address | 30 |
| Same mobile number | 30 |
| Same name and date of birth | 25 |
| Same name only | 10 |

A same-name-only match (10 points) never crosses the threshold by itself —
you need at least a second matching signal, or a name-and-DOB match, before
the system calls it a likely duplicate. This is deliberate: two different
guests can easily share a common name, and merging the wrong two records is
worse than leaving a duplicate in place.

### What to do when a guest is flagged

The system never merges automatically — it returns scored candidates and
leaves the decision to a person. Merging is done in Desk; there is no merge
action on the Guest profile page. If you find a genuine duplicate:

- Merging is restricted to a Hospitality Administrator, System Manager, Hotel
  Manager or Guest Relations Officer, and always requires a reason.
- The merge repoints every reservation, stay and folio reference from the
  source guest onto the target guest. The source record is kept, not
  deleted — its history stays intact for the ten-year retention requirement —
  but it is marked as merged and taken out of operational use.

If a guest is **blacklisted**, any operation that touches that guest
(attaching them to a live reservation, checking them in) is refused with
*"Guest \<name\> is blacklisted: \<reason, or 'no reason recorded'\>"*.

### Who can see identification

Guest data carries three tiers above the ordinary front-desk fields (name,
contact details, preferences), and each tier is gated by role:

| What | Who can see it |
|---|---|
| Identification documents | Front Office Manager, Front Office Agent, Reservation Manager, Guest Relations Officer, Night Auditor, Finance Manager, Accounts User, Hotel Manager, General Manager, Hospitality Administrator, System Manager, Read-Only Auditor |
| That a guest is blacklisted (flag only) | Front Office Manager, Front Office Agent, Reservation Manager, Reservation Agent, Night Auditor, Guest Relations Officer, Hotel Manager, General Manager, Hospitality Administrator, System Manager, Read-Only Auditor |
| Why a guest is blacklisted (the reason) | Guest Relations Officer, Hotel Manager, General Manager, Hospitality Administrator, System Manager, Read-Only Auditor |

Note the gap: a **Reservation Agent** can see that a guest is blacklisted but
not their identification documents; identification is reserved for the roles
that actually check guests in. And the blacklist *flag* is visible more
widely than the blacklist *reason* — the desk needs to know to refuse
service, not the incident detail behind it.

Guest search results shown to the front desk (name, email, mobile,
nationality, VIP status, stay history) never include identification numbers
or blacklist status directly in the list — those are only on the full guest
record, gated as above. A blacklisted guest is also excluded from a name/
email/mobile search for anyone who is not cleared to see the blacklist flag.

---

## 6. Arrivals and check-in

**Check-in** (`/pms/check-in/:reservation`, reached from the Check In button
on the Reservation page) shows one panel per room line, lets you pick a room
from the assignable list for that line, and warns you up front about the
reservation's status, arrival date and any deposit shortfall before you try.
The checks below run in this exact order on the server regardless of which
surface you use, and the first one that fails is the one you are shown —
knowing the order tells you what to fix first.

1. **The room line is not already checked in.** Checking in the same line
   twice is refused: *"This room line is already checked in."* Safe to retry
   a failed check-in — it will not create a second stay.
2. **The reservation is Confirmed or Guaranteed.** Any other status —
   including Draft, Tentative or Waitlisted — is refused: *"Reservation
   \<name\> is \<status\> and cannot be checked in."* Confirm (and guarantee,
   if required) it first.
3. **The arrival date is due.** You cannot check in before the property's
   business date reaches the reservation's arrival date: *"Reservation
   \<name\> arrives on \<date\>; the business date is \<date\>."* A stay by
   the hour is the exception: it can begin once the calendar has reached its
   date, or up to an hour before its time when that is just after midnight. A
   room booked from 00:30 is taken at 00:30 even if the night audit has not
   run. Its charge goes to the business date still open.
4. **The guest is not blacklisted.** Refused with the same blacklist message
   as section 5.
5. **Identification has been captured**, if the property requires ID at
   check-in (`require_id_at_check_in`). Refused with *"This property requires
   guest identification before check-in."* This check can be skipped for a
   specific check-in call (`skip_id_check`), but that is an explicit override
   an operator makes, not a default.
6. **Any required deposit has been received.** If the reservation has a
   `deposit_required` greater than zero and the amount received falls short
   (even by a fraction of a currency unit), you are refused: *"A deposit of
   \<required\> is required; \<received\> has been received."* Take the
   deposit first.
7. **The room is assignable** (see section 10 for what that means) — active,
   not under maintenance, not blocked from sale, not already occupied, and
   physically ready (Clean or Inspected housekeeping status) — unless you use
   the Vacant Dirty override below.

### The Vacant Dirty override

If the only thing wrong with the room is housekeeping status, a manager can
check the guest in anyway:

- **Who can authorise it:** Front Office Manager, Hotel Manager, General
  Manager, Hospitality Administrator or System Manager.
- **A reason is mandatory.** Checking in without one is refused: *"A reason is
  required to check in to a room that is not ready."*
- **The property must permit it.** If the property's
  `allow_vacant_dirty_check_in` setting is off, the override itself is
  refused — *"This property does not permit check-in to a room that is not
  ready."* — regardless of who is asking.
- The override relaxes **housekeeping only**. Maintenance, inventory,
  occupancy and the room's active flag are never overridden this way; a room
  that is Out of Order, Blocked or already Occupied still cannot be assigned,
  manager override or not.
- The override and its reason are recorded on the Stay record, so it is
  always visible afterwards who authorised checking a guest into a room that
  was not ready, and why.

### What check-in does

Once every check above clears: the room is assigned to the reservation line
(re-checking that no other holding reservation already claims it for these
dates), a **Stay** record is created, a **Guest Folio** is opened
for it (or the existing one reused, so a retried check-in never produces a
second folio), the room is marked Occupied, and — once every room line on the
reservation has a stay — the reservation itself moves to **Checked In**. A
multi-room reservation does not become Checked In until the whole party has
arrived.

Any deposit already recorded against the reservation is moved onto the new
folio automatically as a Deposit payment, so the guest is not asked to pay it
a second time at the desk.

### Selling hours around midnight

A stay by the hour sold on the **Walk-in** page takes the date its hours fall
on, by the hotel's clock. Its charge takes the business date that is open. The
two differ when a room is sold between midnight and the night audit, or late in
the evening after an audit done early.

| Sold for two hours | Business date open | Date of the stay | Date of the charge |
|---|---|---|---|
| At 00:30 on 25 December, before the audit | 24 December | 25 December | 24 December |
| At 23:50 on 24 December, after the audit | 25 December | 24 December | 25 December |

The room is counted as taken for its real hours, and the summary before check-in
shows the date of the stay. A stay by the night sold after midnight still
arrives on the business date.

---

## 7. In house

The **In House** page (`/pms/in-house`) is a board: room, guest, arrival,
departure, occupants and rate, with **In House** / **Due Out** status badges,
summary tiles, and a link from each row through to that stay's folio and to
checkout. It carries no room-change, extend or shorten action of its own —
those, and adding a note to a stay, are still done in Desk against the
Stay record.

A stay by the hour shows the date and hour it ends, and **Time is up** once that
hour has passed. Look for it here after midnight: until the night audit has run,
a stay sold after midnight is dated tomorrow for the **Departures** page, which
lists the business date.

### Room change

Only an **In House** or **Due Out** stay can change room; anything else is
refused with *"Only an in-house stay can change room; this stay is
\<status\>."* A reason is mandatory. Both the old and new room are locked
before the check runs, so two simultaneous moves cannot cross over. Moving to
the room the guest is already in is refused outright. The new room must pass
the same assignability check as check-in (with the same Vacant Dirty
override available). When the move completes, the vacated room becomes Vacant
and Dirty, the new room becomes Occupied, and the folio's room reference
follows the guest.

### Extending a stay

Only the added nights are checked against availability — the nights already
in house are the guest's by right and are never re-questioned. The specific
room must also be free for those extra nights (no other holding reservation
already has it). A Due Out stay that is extended reverts to In House.

### Shortening a stay

The new departure must be after arrival, before the current departure, and
not before the property's business date — you cannot shorten a stay into the
past. A reason is mandatory.

---

## 8. The folio

**Folio** (`/pms/folios/:id`, reached from In House, Check-in or Checkout)
lists charges paired with any reversal, lists payments, and shows the running
balance alongside buttons to post a charge, take a payment, post an
adjustment, split charges onto another folio, reverse a charge, and move the
folio to any status the server currently allows. Everything below applies
wherever the action is taken, whether that is this screen or Desk — merging
two folios (`folio.merge_folio`) is the one folio operation with no screen of
its own and remains Desk-only.

### Posting charges and payments

Every charge and every payment carries an idempotency key. Retrying the exact
same posting — a double-click, a replayed gateway callback, a re-run of the
night audit — returns the original line unchanged instead of charging or
crediting the guest twice.

Charges can only be posted while the folio is in a postable state: **Open**,
**Under Review**, **Disputed**, **Ready for Settlement** or **Partially
Settled**. A **Settled** or **Closed** folio refuses new charges outright —
*"Folio \<name\> is \<status\> and cannot take new charges."* — which is
exactly what stops a late minibar charge landing after the guest has paid and
left; post it before checkout, or reopen the folio (below) if it is already
closed.

Payments are refused only once a folio is **Closed**: *"Folio \<name\> is
closed and cannot take payments."* Discounts are entered as a positive amount
by the operator but stored as a negative charge, so the running balance is
always a plain sum.

### Why a mistake is corrected by reversal, never by editing

A posted charge is never modified or deleted. Correcting one always means:

1. Marking the original as reversed (who reversed it, when, and why).
2. Posting a new, negative compensating line that references the original.

This requires Finance Manager, Accounts User, Hospitality Administrator or
System Manager, and always requires a reason — *"A reason is required to
reverse a charge."* Reversing an already-reversed charge is refused. This is
what keeps the folio reconcilable: an auditor can always see what was
charged, that it was corrected, by whom, and why — nothing simply
disappears or changes in place.

A manual **adjustment** (a fee waived, a goodwill credit) follows the same
audited path: Finance Manager, Front Office Manager, Hotel Manager, General
Manager, Hospitality Administrator or System Manager, and a mandatory reason.

### Splitting company-pay charges

Splitting moves selected charges onto a new folio — it does not copy them, so
a charge exists on exactly one folio and the two together never add up to
more than the guest actually owes. This is how a company-pay/guest-pay
separation works: room and breakfast go to the company's folio, incidentals
stay on the guest's own. Splitting requires the same adjustment roles as
above, and is refused on a folio that is already Settled or Closed.

### Reopening a closed folio

Moving a **Closed** folio back to **Under Review** is a controlled exception —
it reopens something that may already have been reported to ERPNext — and
requires Finance Manager, Hotel Manager, General Manager, Hospitality
Administrator or System Manager, plus a reason.

---

## 9. Checkout

**Checkout** (`/pms/checkout/:stay`, reached from In House or the folio) loads
the checkout summary first and lists its blockers before offering the Check
Out button at all — Check Out stays disabled while any blocker remains. It
also carries the Reverse action described below. The blockers below are
exactly what that summary reports before you attempt it, so read the summary
first, whether you are working from this screen or from Desk.

### Blockers you may see, and how to clear each

| Blocker | What it means | How to clear it |
|---|---|---|
| "The stay is \<status\>." | The stay is not In House or Due Out — it may already be checked out, or not yet checked in. | Nothing to do; checkout does not apply. |
| "The folio is disputed and must be resolved first." | The folio is in the **Disputed** state. | Resolve the dispute and move the folio out of Disputed before checking out. |
| "The folio has an outstanding balance of \<amount\>." | The guest's own folio does not net to zero. | Take payment for the balance, or use the open-balance override below. |
| "Split folio \<name\> still has a balance of \<amount\>." | A folio split off this stay (for example, a company-pay folio) is not settled. | Settle the split folio too — it must clear before the guest can leave, or the balance would walk out with them. |

### The open-balance (city ledger) override

For a corporate account whose balance is transferred to accounts receivable
rather than collected at the desk, checkout can proceed with an outstanding
balance — but only when the *only* blockers are balance blockers (a disputed
folio still stops checkout outright). This requires Front Office Manager,
Finance Manager, Hotel Manager, General Manager, Hospitality Administrator or
System Manager, and a mandatory reason: *"A reason is required to check out
with an open balance."* Letting a guest leave owing money is treated as a
credit decision, not a routine checkout. The Checkout screen does not
currently offer this override — its Check Out button stays disabled while any
blocker, including an outstanding balance, is showing — so use Desk or the
API directly when a balance genuinely needs to travel to accounts receivable.

### What checkout does, in order

1. **Validates the folio** — nothing is settled while charges are disputed.
2. **Posts the invoice to ERPNext**, so the ledger has the revenue.
3. **Posts the payments**, so the ledger has the money.
4. **Settles and closes the folio** (or, on the open-balance override, leaves
   it open for finance rather than falsely marking it settled).
5. **Closes the stay**, releases the room to **Vacant** and **Dirty**, and
   raises the departure-clean housekeeping task if the property is configured
   to create one automatically.
6. Advances the reservation to **Checked Out**, once every stay on it has
   left.

The financial steps deliberately come before the operational ones. If posting
to ERPNext fails, the guest is still in house and the room is still theirs —
nothing about the stay is lost. Reversing that order would risk selling the
room to the next guest while the previous guest's revenue was never recorded.

### Reversing a checkout

Reversing a checkout requires Front Office Manager, Finance Manager, Hotel
Manager, General Manager, Hospitality Administrator or System Manager, and a
mandatory reason. It puts the stay back to In House and the room back to
Occupied, and — if the folio had reached Settled or Closed — reopens it to
Under Review. Any invoice already submitted to ERPNext is **left standing**;
it is not cancelled by the reversal, because cancelling a submitted invoice is
a finance decision with its own approval, and doing it silently here would
break the ledger the hotel reports from. The reversal leaves a note that
finance must handle any standing invoice.

---

## 10. The room rack

The **Room Rack** (`/pms/rooms`) shows every room in the property, grouped by
room type, with a summary strip and a detail dialog per room.

### The four status dimensions

A room carries four independent dimensions at once. They are deliberately
never collapsed into a single status, because a room genuinely can be
Occupied, Dirty, Operational and Available all at the same time, and a PMS
that only has one status field cannot then answer "which occupied rooms still
need cleaning today."

| Dimension | Values |
|---|---|
| **Occupancy** | Vacant, Reserved, Due In, Occupied, Due Out, House Use |
| **Housekeeping** | Clean, Dirty, In Progress, Inspection Pending, Inspected, DND, Service Refused |
| **Maintenance** | Operational, Required, Under Maintenance, Out of Service, Out of Order |
| **Inventory** | Available, Blocked, Not Assignable, Stop Sell |

Each dimension has its own allowed transitions — the rack's dropdown will let
you pick any value, but the server refuses one that is not reachable from the
room's current value in that dimension: *"Room \<name\> cannot move from
\<current\> to \<target\>."*

### What makes a room unassignable

A room cannot be given to a guest — at check-in, room change, or reservation
room assignment — if any of the following is true, and the rack's red
highlight and "blocking reason" tell you which:

1. **Inactive** — the room is not marked active at all.
2. **Maintenance is Under Maintenance, Out of Service or Out of Order.**
3. **Inventory is Blocked, Not Assignable or Stop Sell** (see *A closed room* below).
4. **Occupancy is already Occupied or House Use.**
5. **Housekeeping is not Clean or Inspected** — unless a manager applies the
   Vacant Dirty override described in section 6, which relaxes this check
   alone and none of the others.

The order above is the order the checks run in, so it is also the order a
manager should read a refusal in: an Out of Order room is never made
assignable by cleaning it, and a Clean room that is already Occupied is not
assignable either.

### A closed room

A room is closed in one of two ways:

- **For some dates**, by a **Room Block** or a repair. The room is sold and given
  on every other date. The rack shows it **Blocked** on the days of the block
  only, and follows the hotel's business date.
- **By hand**, when somebody sets **Inventory** to Blocked, Not Assignable or Stop
  Sell. The room is then closed on every date until somebody sets it back to
  **Available**.

Setting a room to **Available** during its block ends that block. A room under
repair is opened by verifying its maintenance ticket instead, and nobody sets it
back to Operational by hand before that.

### The rooms offered for a stay

The list offers the rooms that are free for the whole stay. It leaves out a room
that another stay already sold needs, while a different room would do. For
example, room 2 is closed tomorrow, and a stay of two nights is sold without a
room. Only room 1 can take it, so a guest of one night is offered room 2. When room 2
still has to be cleaned, the list shows it as **Not ready**, so that the desk knows
which room to have prepared. When no other room would do, the desk decides, and the
room is offered.

For a later day, the list also has rooms whose repair ends before the stay, marked
**Under repair**.

### Which statuses you can change yourself

Each dimension has its own list of roles, so a Room Attendant can finish
cleaning a room without being handed the ability to take it out of sale:

| Dimension | Who may change it |
|---|---|
| **Occupancy** | Front Office Manager, Front Office Agent, Night Auditor, Hotel Manager, General Manager, Hospitality Administrator, System Manager |
| **Housekeeping** | Room Attendant, Housekeeping Supervisor, Housekeeping Manager, Front Office Manager, Front Office Agent, Hotel Manager, General Manager, Hospitality Administrator, System Manager |
| **Maintenance** | Maintenance Technician, Maintenance Manager, Hotel Manager, General Manager, Hospitality Administrator, System Manager |
| **Inventory** | Front Office Manager, Reservation Manager, Revenue Manager, Housekeeping Manager, Maintenance Manager, Hotel Manager, General Manager, Hospitality Administrator, System Manager |

Two maintenance values need more than the dimension role: moving a room to
**Out of Service** or **Out of Order** additionally requires a Maintenance
Manager, Hotel Manager or General Manager (or an administrator role) —
taking sellable inventory out of the house is an accountable decision, not a
routine technician action.

Every change — whoever makes it — is written to the room's status log with
who changed it, when, from what, to what, and the reason given, visible in
the rack's room detail dialog.

---

## 11. When something is refused

The wording below is copied from the service that raises it, so it is what
you will actually see on screen or in the error toast.

| You did this | Message | What it means | What to do |
|---|---|---|---|
| Searched or booked dates the wrong way round | "Departure \<date\> must be after arrival \<date\>." | The departure is not after the arrival. | Fix the dates. |
| Requested more rooms than are left | "Only \<n\> room(s) of type \<type\> are available on \<date\>; \<m\> requested." | One night of the stay does not have enough rooms of that type. | Reduce the room count, shorten the stay to avoid that night, or choose another room type. |
| Booked a room type with no active rooms | "Room type \<type\> has no active rooms in property \<property\>." | The room type is not actually stocked for this property. | Choose a different room type, or ask setup to add rooms. |
| Chose a rate plan that does not apply | "Rate plan \<plan\> does not cover room type \<type\>." | The named plan does not sell this room type. | Choose an applicable plan, or leave the plan blank to let the system pick the standard one. |
| Priced a room type with no plan at all | "No active rate plan covers room type \<type\> on \<date\>." | Nothing is configured to sell this room type on this date. | This is a setup gap — raise it with whoever manages rates. |
| Tried to sell a stopped date | "Room type \<type\> is closed for sale on \<date\>." / "Sale is stopped for \<type\> on \<date\>." | A stop-sell restriction is in force. | The date genuinely cannot be sold; offer different dates. |
| Tried to start a stay on a closed arrival date | "Arrivals are closed on \<date\>." | Closed-to-arrival restriction. | Guests already in house can stay through that date; new arrivals cannot start on it. |
| Tried to end a stay on a closed departure date | "Departures are closed on \<date\>." | Closed-to-departure restriction. | Move the departure date. |
| Booked fewer nights than a minimum-stay rule allows | "A minimum stay of \<n\> night(s) applies on \<date\>." | Min-length-of-stay restriction. | Extend the stay to meet the minimum, or choose a different rate plan. |
| Booked more nights than a maximum-stay rule allows | "A maximum stay of \<n\> night(s) applies on \<date\>." | Max-length-of-stay restriction. | Shorten the stay, or split it across a booking that changes plan. |
| Booked too close to, or too far from, arrival | "This rate plan must be booked at least \<n\> day(s) in advance." / "…cannot be booked more than \<n\> day(s) in advance." | Advance-booking restriction on the rate plan. | Choose a different rate plan, or adjust the booking date. |
| Tried to confirm a reservation with no rooms | "A reservation must have at least one room line before it can be confirmed." | Nothing to hold inventory for. | Add a room line first. |
| Tried to guarantee without a guarantee type | "A guarantee type is required to guarantee a reservation." | Guarantee needs to know what the guarantee actually is. | Pick a guarantee type (card, deposit, company, travel agent, cash). |
| Cancelled without a reason | "A reason is required to cancel a reservation." | Cancellation always needs a stated reason. | Enter a reason. |
| Tried to waive a cancellation charge without the role | "This action requires one of the following roles: …" | Waiving is a manager decision. | Ask a Front Office Manager, Reservation Manager, Hotel Manager, General Manager, Hospitality Administrator or System Manager. |
| Tried to mark a no-show before the arrival date has passed | "Reservation \<name\> arrives on \<date\>, which is after the business date \<date\>." | You cannot no-show a guest on a day that has not ended yet. | Wait for the business date to reach or pass the arrival date. |
| Tried to check in a Draft, Tentative or Waitlisted reservation | "Reservation \<name\> is \<status\> and cannot be checked in." | Only Confirmed or Guaranteed reservations can check in. | Confirm (and guarantee, if required) first. |
| Tried to check in before the business date reaches arrival | "Reservation \<name\> arrives on \<date\>; the business date is \<date\>." | Too early. | Wait for the business date. |
| Tried to check in a room line twice | "This room line is already checked in." | Safe to have retried; nothing further to do. | Look up the existing stay instead. |
| Tried to check in without required identification | "This property requires guest identification before check-in." | The property's ID-at-check-in setting is on and no ID is recorded. | Capture identification, or use the documented skip if the operator is authorised to bypass it. |
| Tried to check in with a deposit still owing | "A deposit of \<required\> is required; \<received\> has been received." | The reservation's required deposit has not been fully paid. | Take the balance of the deposit first. |
| Tried to check in / assign / move to a room that is not ready | "Room \<label\> is \<status\> and is not ready for a guest." | Housekeeping status is not Clean or Inspected. | Wait for the room to be cleaned, or have a manager apply the Vacant Dirty override with a reason. |
| Tried to check in / assign / move to a room that is out of order or blocked | "Room \<label\> is \<status\> and cannot be assigned." / "…is \<status\> and is not available for sale." | Maintenance or inventory status blocks the room outright — never overridable from the front desk. | Choose another room. |
| Gave a room that another stay needs | "Room \<number\> is needed for another stay already sold. Give room \<number\> instead." | A stay sold without a room fits only in this one. | Give the room named in the message. When it has to be cleaned, ask housekeeping for it first. |
| Gave a room that is closed during the stay | "Room \<room\> is closed from \<date\> to \<date\>. Choose another room." | A Room Block or a repair covers a day of the stay. | Choose another room, or have the block released or its date moved. |
| Tried to sell several nights when no room is free for all of them | "No room of type \<type\> is free for the whole stay from \<date\> to \<date\>, so the guest would have to change rooms." | Each night has a free room, but never the same one, and no change of the rooms given ahead helps. | Choose another room type, or book the nights as separate stays. |
| Tried to keep a stay in a room that another one needs | "Room \<number\> cannot be kept for all of this stay: it is closed, or needed for another stay already sold." | Another room can take the stay, and this one cannot. | Choose another room. For a guest in the house, change the room first and then the departure date. |
| Tried to assign / move to a room that is already taken | "Room \<label\> is already \<status\>." / "Room \<room\> is already assigned to reservation \<other\> for these dates." | The room is occupied, or already promised to another holding reservation for overlapping dates. | Choose another room. |
| Tried to change room to the room the guest is already in | "The guest is already in room \<room\>." | Nothing to do. | — |
| Changed room, extended, or shortened a stay that is not in house | "Only an in-house stay can change room; this stay is \<status\>." / "Only an in-house stay can be extended; this stay is \<status\>." | Only In House or Due Out stays support these actions. | Check the stay status. |
| Shortened a stay to before arrival, after current departure, or before today's business date | "The departure must be after the arrival date." / "The new departure must be before the current departure." / "A stay cannot be shortened to a date before the business date." | Basic date sanity for a shortened stay. | Pick a valid new departure date. |
| Changed room / shortened stay without a reason | "A reason is required to change room." / "A reason is required to shorten a stay." | Both operations are always reasoned for audit. | Enter a reason. |
| Posted a charge or payment to a settled/closed folio | "Folio \<name\> is \<status\> and cannot take new charges." / "Folio \<name\> is closed and cannot take payments." | The folio is done. | Reopen the folio first (Finance/manager role, with a reason), or post to a new folio. |
| Tried to reverse a charge without the role, or without a reason | "A reason is required to reverse a charge." plus a role check | Reversal is a finance-authorised, always-reasoned action. | Ask Finance Manager, Accounts User, Hospitality Administrator or System Manager. |
| Tried to reverse an already-reversed charge | "Charge \<row\> has already been reversed." | Nothing further to reverse. | Check the folio history for the original reversal. |
| Tried to move a folio to Settled or Closed with money still owing | "Folio \<name\> has an outstanding balance of \<amount\> and cannot be \<status\>." | The balance is not zero. | Take payment, or use the open-balance checkout override. |
| Tried to close a folio with charges never posted to ERPNext | "Folio \<name\> has \<n\> charge(s) that have not reached ERPNext. Post the folio before closing it." | Closing must not strand revenue outside the ledger. | Post the folio (or retry the failed posting) before closing. |
| Tried to split or merge a settled/closed folio | "A \<status\> folio cannot be split." / "Folio \<name\> is \<status\> and cannot be merged." | Nothing further can move once a folio is done. | — |
| Tried checkout with the folio disputed | "This stay cannot be checked out: The folio is disputed and must be resolved first." | Disputed charges block checkout outright, even with the open-balance override. | Resolve the dispute first. |
| Tried checkout with money owing, without the override | "This stay cannot be checked out: The folio has an outstanding balance of \<amount\>." | Balance is not zero and no override was requested. | Take payment, or have a manager authorise the open-balance override with a reason. |
| Tried the open-balance override without a reason, or without the role | "A reason is required to check out with an open balance." plus a role check | Letting a guest leave owing money is a credit decision. | Ask Front Office Manager, Finance Manager, Hotel Manager, General Manager, Hospitality Administrator or System Manager, and give a reason. |
| Tried to reverse a checkout without a reason, or without the role | "A reason is required to reverse a checkout." plus a role check | Reopening settled money needs both front office and finance authority. | Ask Front Office Manager, Finance Manager, Hotel Manager, General Manager, Hospitality Administrator or System Manager. |
| Tried to reverse a checkout on a stay that is not Checked Out | "Stay \<name\> is \<status\>; only a checked out stay can be reversed." | Nothing to reverse. | — |
| Tried to change a room status the transition table does not allow | "Room \<name\> cannot move from \<from\> to \<to\>." | That dimension cannot jump straight there from its current value. | Move it through the intermediate status the transition table expects (see section 10). |
| Tried to change a room status without the dimension role | "This action requires one of the following roles: …" | Each status dimension is gated to specific roles. | Ask someone holding the right role for that dimension (section 10). |
| Attached a blacklisted guest, or tried to check one in | "Guest \<name\> is blacklisted: \<reason, or 'no reason recorded'\>." | The guest record is blacklisted. | This needs a manager decision outside the system — the block is deliberate. |

---

**Related guides:** the Administrator and Setup Guide covers configuring
properties, room types, rate plans and restrictions; the Night Audit, Finance
and Reconciliation Guide covers business date rollover, ERPNext posting and
reconciliation in more depth than section 9 here.
