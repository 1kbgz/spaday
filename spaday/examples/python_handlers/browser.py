"""Loaded by PyScript in the main thread. Only shared.py is imported from the app."""

from pyodide.ffi import create_proxy
from pyscript import window
from shared import Counter, select_record


def dispatch(name, event, store, writer):
    if name == "select":
        select_record(event)
        return
    if name == "local":
        counter = Counter(name, store.get(name))
        counter.decrement()
        store.set(name, counter.count)
        return
    path = f"board.{name}.{writer}"
    counter = Counter(name, store.get(path) or 0)
    counter.decrement()
    store.set(path, counter.count)


window.dispatchPython = create_proxy(dispatch)
window.dispatchEvent(window.Event.new("python-ready"))
