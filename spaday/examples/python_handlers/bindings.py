"""Event-scoped bindings for the example. Spaday still receives ordinary Actions."""

import json
from inspect import iscoroutinefunction, signature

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

    def on(self, event, handler, *, run=None, prevent_default=False, concurrency=None, **options):
        if prevent_default and options.get("passive"):
            raise ValueError("A passive listener cannot prevent the default action")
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
        if concurrency is None:
            concurrency = "latest" if event == "input" and "." not in name else "exclusive" if event == "submit" else "queue"
        if concurrency not in ("queue", "exclusive", "latest"):
            raise ValueError(f"Unknown concurrency policy: {concurrency}")
        if concurrency == "latest" and (event != "input" or target != "browser" or "." in name):
            raise ValueError("Only browser input previews can use latest")
        if target == "browser" and iscoroutinefunction(handler) and concurrency != "latest":
            raise ValueError("Async browser handlers need a captured preview input")
        self.events[event] = {"name": name, "run": target, "prevent": prevent_default, "params": params, "concurrency": concurrency}
        self.component.attr("data-python", json.dumps(self.events)).on(event, NamedJs("python"), **options)
        return self
