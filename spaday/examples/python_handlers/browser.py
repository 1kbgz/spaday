"""Main-thread PyScript handlers. Live DOM access ends with synchronous dispatch."""

import asyncio
from inspect import isawaitable

from pydantic import ValidationError
from pyodide.ffi import create_proxy, to_js
from pyscript import window
from shared import DOM, EDITS, SHOWS, Show, resolve


def schedule(awaitable, signal):
    task = asyncio.ensure_future(awaitable)
    cancel = create_proxy(lambda event: task.cancel())
    signal.addEventListener("abort", cancel)

    def release(_):
        signal.removeEventListener("abort", cancel)
        cancel.destroy()

    task.add_done_callback(release)
    return task


async def hint(callback, value, sold):
    try:
        result = callback(value, sold)
        return await result if isawaitable(result) else result
    except ValidationError:
        return "Enter a whole number of tickets."
    except ValueError as error:
        return str(error)


def dispatch(name, event, state, args, signal=None):
    scope, _, method = name.rpartition(".")
    if not scope:
        callback = resolve(None, method, DOM)
        captured = args.to_py()
        result = hint(callback, captured["value"], state.sold) if "value" in captured else callback(event)
        return schedule(result, signal) if isawaitable(result) else result
    if scope not in (*SHOWS, "local"):
        raise ValueError("Unknown show")
    show = Show(name=scope, sold=state.sold, tickets=state.tickets)
    try:
        resolve(show, method, EDITS)(**args.to_py())
    except ValidationError:
        raise ValueError("Enter a whole number of tickets.") from None
    return to_js(show.snapshot(), dict_converter=window.Object.fromEntries)


window.dispatchPython = create_proxy(dispatch)
window.dispatchEvent(window.Event.new("python-ready"))
