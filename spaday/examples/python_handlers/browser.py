"""Public handlers for the browser. Booking and authorization stay on the host."""

from shared import DOM, EDITS, Show  # ty: ignore[import-not-found]
from spaday_browser import register  # ty: ignore[import-not-found]


def restore(name, state):
    return Show(name=name, sold=state["sold"], tickets=state["tickets"])


register(events=DOM, edits=EDITS, restore=restore, invalid="Enter a whole number of tickets.")
