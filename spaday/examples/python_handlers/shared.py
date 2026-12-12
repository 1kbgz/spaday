"""Explicitly shipped to the browser. No host credentials or persistence code."""

import asyncio

NAMES = ("primary", "secondary")


class Counter:
    def __init__(self, name, count=0, reserved=0):
        self.name = name
        self.count = count
        self.reserved = reserved

    def decrement(self):
        self.count -= 1

    def reserve(self, reserved):
        if not reserved.isdecimal() or len(reserved) > 4:
            raise ValueError("Enter a whole number from 0 to 9999")
        self.reserved = int(reserved)

    def snapshot(self):
        remaining = 3 + self.count - self.reserved
        return {"count": self.count, "reserved": self.reserved, "remaining": remaining, "available": remaining > 0}


def select_record(event):
    field = event.currentTarget.closest("section").querySelector("input[name=label]")
    field.value = event.detail.id
    field.focus()


async def preview(event):
    await asyncio.sleep(0.1)
    if not event.value.isdecimal() or len(event.value) > 4:
        raise ValueError("Enter a whole number")
    return f"Reserve {event.value} on change"


# Only these methods may run optimistically. The host repeats them on the current aggregate.
EDITS = (Counter.decrement, Counter.reserve)
DOM = (select_record, preview)


def resolve(receiver, handler, allowed):
    for method in allowed:
        if method.__name__ == handler:
            return method.__get__(receiver) if receiver is not None else method
    raise ValueError(f"Unknown handler: {handler}")
