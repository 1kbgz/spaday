"""Show edits run in both interpreters. Only the host can complete a sale."""

import asyncio
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, Field, StrictInt, TypeAdapter

SHOWS = {"matinee": "2 PM", "evening": "7 PM"}
CAPACITY = 6
PRICE = 12


def quantity(value):
    if not isinstance(value, str) or not value.isascii() or not value.isdecimal() or len(value) > 4:
        raise ValueError("Enter a whole number of tickets.")
    return int(value)


TicketCount = Annotated[StrictInt, BeforeValidator(quantity)]
count_adapter = TypeAdapter(TicketCount)


def tickets_text(number):
    return f"{number} ticket" if number == 1 else f"{number} tickets"


def limit_message(requested, limit):
    if not limit:
        return "Sold out. Choose the other show or reset this one."
    seats = "1 seat is" if limit == 1 else f"{limit} seats are"
    return f"You asked for {requested}, but only {seats} left. Enter 0 to {limit}."


class Show(BaseModel, extra="forbid"):
    name: str
    sold: StrictInt = Field(default=0, ge=0, le=CAPACITY)
    tickets: StrictInt = Field(default=0, ge=0)

    def add_ticket(self):
        self.tickets += 1

    def remove_ticket(self):
        self.tickets -= 1

    def set_tickets(self, tickets: TicketCount):
        self.tickets = count_adapter.validate_python(tickets)

    def snapshot(self):
        limit = CAPACITY - self.sold
        count = self.tickets
        return {
            "sold": self.sold,
            "tickets": self.tickets,
            "remaining": CAPACITY - self.sold - self.tickets,
            "total": count * PRICE,
            "view": {
                "seats": ["sold" if i < self.sold else "selected" if i < self.sold + count else "" for i in range(CAPACITY)],
                "available": max(0, limit - count),
                "full": not limit,
                "at_limit": count >= limit,
                "book": f"Book {tickets_text(count)}" if 0 < count <= limit else "Book tickets",
                "hint": f"Choose 0 to {limit} tickets." if limit else "Sold out. Reset this show or choose the other time.",
            },
        }


def select_guest(event):
    from pyodide.ffi import to_js  # ty: ignore[import-not-found]

    from js import Event, Object  # ty: ignore[missing-module-member]

    field = event.currentTarget.closest("section").querySelector("input[name=guest]")
    field.value = event.detail.id
    field.dispatchEvent(Event.new("input", to_js({"bubbles": True}, dict_converter=Object.fromEntries)))
    field.focus()


async def preview(value, state):
    try:
        tickets = count_adapter.validate_python(value)
    except ValueError:
        return "Enter a whole number of tickets."
    await asyncio.sleep(0.1)
    limit = CAPACITY - state["sold"]
    if tickets > limit:
        return limit_message(tickets, limit)
    return f"{tickets_text(tickets)} for ${tickets * PRICE}. Press Enter or leave the field to update."


RELATIVE = (Show.add_ticket, Show.remove_ticket)
EDITS = (*RELATIVE, Show.set_tickets)
DOM = (select_guest, preview)


def resolve(receiver, handler, allowed):
    for method in allowed:
        if method.__name__ == handler:
            return method.__get__(receiver) if receiver is not None else method
    raise ValueError(f"Unknown handler: {handler}")
