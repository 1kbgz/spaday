"""Capture ordinary Python callbacks while a worker or widget builds its tree."""

from __future__ import annotations

from collections.abc import Callable
from contextvars import ContextVar
from inspect import Parameter, signature
from types import BuiltinMethodType, FunctionType, MethodType
from uuid import uuid4

from .actions import Emit, Expr, event_value, obj

_current: ContextVar[Callable | None] = ContextVar("spaday_callback", default=None)


def bind(handler: Callable, value: Expr | None) -> Emit:
    register = _current.get()
    if register is None:
        raise TypeError("Python callbacks require a WorkerApp or Widget render function")
    params = list(signature(handler).parameters.values())
    if len(params) > 1 or any(p.kind not in (Parameter.POSITIONAL_ONLY, Parameter.POSITIONAL_OR_KEYWORD) for p in params):
        raise TypeError("Expected a Python handler taking no arguments or one captured value")
    if value is not None and (not params or not isinstance(value, Expr)):
        raise TypeError("value= requires an expression and a one-argument Python handler")
    fields = {"id": register(handler, bool(params))}
    if params:
        fields["value"] = event_value() if value is None else value
    return Emit("spaday:handler", obj(fields))


def _identity(fn):
    if isinstance(fn, MethodType):
        return id(fn.__self__), id(fn.__func__)
    if isinstance(fn, BuiltinMethodType):
        # Built-in methods compare by receiver and function, even after a fresh lookup.
        return (fn,)
    if isinstance(fn, FunctionType) and not fn.__defaults__ and not fn.__kwdefaults__:
        # A render can rebuild the same lambda. Never reuse its ID for different captures.
        return id(fn.__code__), id(fn.__globals__), tuple(map(id, fn.__closure__ or ()))
    return (id(fn),)


def _attached(node):
    for action in node.get("events", {}).values():
        if action.get("kind") == "emit" and action.get("event") == "spaday:handler":
            match action.get("detail"):
                case {"fields": {"id": {"value": str(key)}}}:
                    yield key
    for children in node.get("slots", {}).values():
        for child in children:
            yield from _attached(child)


class Callbacks:
    def __init__(self, render: Callable[[], dict]):
        self._render = render
        self._active = {}

    def render(self, finish=None):
        # Keep stable methods wired across patches without comparing user objects.
        ids = {_identity(fn): key for key, (fn, _) in self._active.items()}
        # Reused controls already have IDs and won't call register again.
        pending = self._active.copy()

        def register(fn, takes_value):
            identity = _identity(fn)
            key = ids.get(identity) or uuid4().hex
            ids[identity] = key
            pending[key] = (fn, takes_value)
            return key

        token = _current.set(register)
        try:
            tree = self._render()
        finally:
            _current.reset(token)
        active = {key: pending[key] for key in _attached(tree) if key in pending} if pending else {}
        # If patch creation fails, the browser still displays the previous tree.
        result = finish(tree) if finish is not None else tree
        self._active = active
        return result

    def lookup(self, detail):
        if not isinstance(detail, dict) or not isinstance(detail.get("id"), str):
            return None
        entry = self._active.get(detail["id"])
        if entry is None:
            return None
        fn, takes_value = entry
        return fn, (detail.get("value"),) if takes_value else ()
