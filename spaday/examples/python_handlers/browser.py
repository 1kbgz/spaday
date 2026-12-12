"""Main-thread PyScript bridge. Snapshot async input during synchronous dispatch."""

import asyncio
from inspect import iscoroutinefunction
from types import SimpleNamespace

from pyodide.ffi import create_proxy, to_js
from pyscript import window
from shared import DOM, EDITS, NAMES, Counter, resolve


async def invoke(callback, captured, signal):
    if signal.aborted:
        return
    task = asyncio.current_task()
    cancel = create_proxy(lambda event: task.cancel())
    signal.addEventListener("abort", cancel)
    try:
        return await callback(captured)
    except ValueError as error:
        return str(error)
    finally:
        signal.removeEventListener("abort", cancel)
        cancel.destroy()


def dispatch(name, event, state, args, signal=None):
    scope, _, method = name.rpartition(".")
    if not scope:
        callback = resolve(None, method, DOM)
        if iscoroutinefunction(callback):
            target = event.currentTarget
            captured = SimpleNamespace(currentTarget=target, value=target.value)
            return asyncio.ensure_future(invoke(callback, captured, signal))
        return callback(event)
    if scope not in (*NAMES, "local"):
        raise ValueError("Unknown counter")
    counter = Counter(scope, state.count, state.reserved)
    resolve(counter, method, EDITS)(**args.to_py())
    return to_js(counter.snapshot(), dict_converter=window.Object.fromEntries)


window.dispatchPython = create_proxy(dispatch)
window.dispatchEvent(window.Event.new("python-ready"))
