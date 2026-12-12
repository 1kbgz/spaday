"""Show edits run in both interpreters. Only the host can complete a sale."""

import asyncio

SHOWS = {"matinee": "2 PM", "evening": "7 PM"}
CAPACITY = 6
PRICE = 12


def quantity(value):
    if not value.isdecimal() or len(value) > 4:
        raise ValueError("Enter a whole number of tickets.")
    return int(value)


def tickets_text(number):
    return f"{number} ticket" if number == 1 else f"{number} tickets"


def limit_message(requested, limit):
    if not limit:
        return "Sold out. Choose the other show or reset this one."
    seats = "1 seat is" if limit == 1 else f"{limit} seats are"
    return f"You asked for {requested}, but only {seats} left. Enter 0 to {limit}."


class Show:
    def __init__(self, name, sold=0, tickets=0):
        self.name = name
        self.sold = sold
        self.tickets = tickets

    def add_ticket(self):
        self.tickets += 1

    def remove_ticket(self):
        self.tickets -= 1

    def set_tickets(self, tickets):
        self.tickets = quantity(tickets)

    def snapshot(self):
        return {
            "sold": self.sold,
            "tickets": self.tickets,
            "remaining": CAPACITY - self.sold - self.tickets,
            "total": self.tickets * PRICE,
        }


def select_guest(event):
    field = event.currentTarget.closest("section").querySelector("input[name=guest]")
    field.value = event.detail.id
    field.focus()


async def preview(event):
    await asyncio.sleep(0.1)
    tickets = quantity(event.value)
    limit = CAPACITY - event.sold
    if tickets > limit:
        raise ValueError(limit_message(tickets, limit))
    return f"{tickets_text(tickets)} for ${tickets * PRICE}. Press Enter or leave the field to update."


EDITS = (Show.add_ticket, Show.remove_ticket, Show.set_tickets)
DOM = (select_guest, preview)


def resolve(receiver, handler, allowed):
    for method in allowed:
        if method.__name__ == handler:
            return method.__get__(receiver) if receiver is not None else method
    raise ValueError(f"Unknown handler: {handler}")
