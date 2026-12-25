"""The conversation in which a guest asks for a room, for a caller that holds no words.

`talk` decides what comes next, `creole` and `french` hold every sentence, and `spoken` what
the two languages share. Nothing in this package imports Frappe: what the hotel knows comes
through one function given by `services/booking_talk.py`, so the whole conversation is
tested with plain Python and a hotel made of paper.
"""
