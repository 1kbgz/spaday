"""Read the published shape of a model as browser-side binding expressions."""

from dataclasses import dataclass
from inspect import getattr_static, isfunction
from typing import Any

from spaday.actions import Expr, all_, any_, eq, field, not_


@dataclass(frozen=True, eq=False, repr=False)
class _Signal(Expr):
    _expr: Expr
    _read_only = True

    def to_dict(self):
        return self._expr.to_dict()

    def __bool__(self):
        raise TypeError("Reactive values have no Python truth value. Use &, |, ~ or cond().")

    def __str__(self):
        raise TypeError("Use concat() to combine reactive text.")

    def __eq__(self, other):
        return _Signal(eq(self, other))

    def __ne__(self, other):
        return _Signal(not_(eq(self, other)))

    def __or__(self, other):
        return _Signal(any_(self, other))

    def __and__(self, other):
        return _Signal(all_(self, other))

    def __invert__(self):
        return _Signal(not_(self))


@dataclass(frozen=True, eq=False, repr=False)
class _Reference(_Signal):
    _path: str
    _value: Any
    _model: Any = None

    def __getattr__(self, name: str) -> Any:
        if not name.startswith("_"):
            if isinstance(self._value, dict) and name in self._value:
                return self[name]
            method = getattr_static(type(self._model), name, None)
            if self._model is not None and isfunction(method):
                return method.__get__(self._model)
        raise AttributeError(f"Unknown model field or method: {self._path}.{name}")

    def __getitem__(self, key):
        if isinstance(self._value, dict) and isinstance(key, str) and key and "." not in key:
            value = self._value[key]
        elif isinstance(self._value, (list, tuple)) and type(key) is int and key >= 0:
            value = self._value[key]
        else:
            raise TypeError(f"Expected a field name or nonnegative list index for {self._path}")
        path = f"{self._path}.{key}"
        return _Reference(field(path), path, value)
