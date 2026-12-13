"""Experimental, opt-in Python event bindings for a bootstrapped Spaday page."""

import json
from dataclasses import asdict, dataclass
from html import escape
from inspect import iscoroutinefunction, signature
from pathlib import Path

from spaday import Lifecycle, NamedJs, element
from spaday.actions import Action
from spaday.component import Component

ADAPTER = "/js/cdn/python.js"


def runtime(*, entry=None, files=(), packages=(), elements=()):
    """Pass as **runtime(...) to bootstrap. Server-only pages need no interpreter."""
    options = {"scripts": [ADAPTER], "lifecycle": Lifecycle(elements=elements)}
    if not entry:
        return options
    config = {
        "packages": list(packages),
        "files": {"/js/cdn/spaday_browser.py": "./spaday_browser.py", **{url: "./" + Path(url).name for url in files}},
        "js_modules": {"main": {ADAPTER: "spaday_handlers"}},
    }
    return {
        **options,
        "head": '<script type="module" src="https://pyscript.net/releases/2026.7.2/core.js"></script>\n'
        f'<script type="py" src="{escape(entry)}" config="{escape(json.dumps(config))}"></script>',
    }


@dataclass(frozen=True)
class Outcome:
    """A server command that can be resolved by ID after a lost response."""

    url: str
    header: str
    storage: str
    success: str = "committed"
    unknown: str = "Outcome unknown. Reconnect and reload to check."


class Mount:
    def __init__(self, *, browser=None, server=None, default=None):
        self.targets = {name: handlers for name, handlers in (("browser", browser), ("server", server)) if handlers is not None}
        self.keys = set()
        self.default = default
        if default is None and len(self.targets) == 1:
            self.default = next(iter(self.targets))

    def __call__(self, tag, *children, **props):
        return Binding(self, element(tag, *children, **props) if isinstance(tag, str) else tag)

    def page(self, root, *, identity=None, connected=None):
        """Optionally recheck the session generation on focus and reconnect."""
        return root.attr("data-python-mount", json.dumps({"identity": identity, "connected": connected}))

    def resource(self, root, *, key, source=None, commands=None, changed=None, cancelled=None):
        """Bind a local store key or a revisioned resource mirrored from source."""
        if bool(source) != bool(commands):
            raise ValueError("A shared resource needs both a source and a command URL")
        if not key or key in self.keys:
            raise ValueError(f"Expected a unique resource key, got {key!r}")
        self.keys.add(key)
        config = {"key": key, "source": source, "commands": commands, "changed": changed, "cancelled": cancelled}
        return root.attr("data-python-resource", json.dumps(config))


class Binding(Component):
    """Delegate component state to the original element, including generated custom elements."""

    def __init__(self, mount, component):
        self.mount = mount
        self.component = component
        self.tag = component.tag
        self.events = {}

    def __getattr__(self, name):
        return getattr(self.component, name)

    def to_node(self):
        return self.component.to_node()

    def draft(self, *, select=False):
        """Keep a named input's local text until change, including during composition."""
        return self.attr("data-python-draft", "select" if select else "edit")

    def on(
        self, event, action=None, *, handler=None, run=None, prevent_default=False, concurrency=None, into=None, clear=(), outcome=None, **options
    ):
        if action is not None:
            if handler is not None:
                raise TypeError("Provide either action or handler")
            handler = action
        if handler is None:
            raise TypeError("Missing event action")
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
        command = handler in self.mount.targets.get("server", {}) or getattr(handler, "__self__", None) is not None
        if concurrency is None:
            concurrency = "latest" if event == "input" and not command else "exclusive" if event == "submit" else "queue"
        if concurrency not in ("queue", "exclusive", "latest"):
            raise ValueError("Unknown concurrency policy: " + concurrency)
        if concurrency == "latest" and (event != "input" or target != "browser" or command or not into):
            raise ValueError("An input preview needs a browser function and an output field")
        if target == "browser" and iscoroutinefunction(handler) and concurrency != "latest":
            raise ValueError("Async browser handlers need a captured preview input")
        if outcome and (target != "server" or concurrency != "exclusive"):
            raise ValueError("Outcome lookup requires an exclusive server command")
        self.events[event] = {
            "name": name,
            "callback": handler.__name__ if target == "browser" else None,
            "run": target,
            "prevent": prevent_default,
            "concurrency": concurrency,
            "params": list(signature(handler).parameters) if command else None,
            "into": into,
            "clear": clear,
            "outcome": asdict(outcome) if outcome else None,
        }
        self.component.attr("data-python", json.dumps(self.events)).on(event, NamedJs("spaday.python"), **options)
        return self
