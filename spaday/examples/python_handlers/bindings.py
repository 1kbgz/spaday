"""Event-scoped bindings for the example. Spaday still receives ordinary Actions."""

import json
from inspect import signature

from spaday import NamedJs, element
from spaday.actions import Action
from spaday.component import Component


class Mount:
    def __init__(self, *, browser=None, server=None, default=None):
        self.targets = {name: handlers for name, handlers in (("browser", browser), ("server", server)) if handlers is not None}
        self.default = default
        if default is None and len(self.targets) == 1:
            self.default = next(iter(self.targets))

    def __call__(self, tag, *children, **props):
        if isinstance(tag, Binding):
            return tag
        return Binding(self, element(tag, *children, **props) if isinstance(tag, str) else tag)


class Binding(Component):
    def __init__(self, mount, component):
        self.mount = mount
        self.component = component
        self.tag = component.tag
        self.events = {}

    def to_node(self):
        return self.component.to_node()

    def on(self, event, handler, *, run=None, prevent_default=False, **options):
        if isinstance(handler, Action):
            if self.events.pop(event, None):
                self.component.attr("data-python", json.dumps(self.events) if self.events else None)
            self.component.on(event, handler, **options)
            return self
        target = self.mount.default if run is None else run
        name = self.mount.targets.get(target, {}).get(handler)
        if name is None:
            reason = "ambiguous placement" if target is None else f"unregistered for {target}"
            label = getattr(handler, "__qualname__", type(handler).__name__)
            raise ValueError(f"{self.tag}.{event}: {label} is {reason}")
        params = list(signature(handler).parameters) if "." in name else []
        self.events[event] = {"name": name, "run": target, "prevent": prevent_default, "params": params}
        self.component.attr("data-python", json.dumps(self.events)).on(event, NamedJs("python"), **options)
        return self
