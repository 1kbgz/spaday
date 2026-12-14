"""Experimental, opt-in Python event bindings for a bootstrapped Spaday page."""

import json
from dataclasses import asdict, dataclass
from html import escape
from inspect import iscoroutinefunction, isfunction, ismethod
from keyword import iskeyword
from pathlib import Path
from types import ModuleType

from pydantic import BaseModel

from spaday import Lifecycle, NamedJs, element
from spaday.actions import Action, field
from spaday.component import Component

from .model import _Reference
from .shared import (
    _BOARD,
    _COMMANDS,
    _CONNECTED,
    _IDENTITY,
    Conflict as Conflict,
    InvalidArguments as InvalidArguments,
    Reject as Reject,
    Shared as Shared,
    UnknownCommand as UnknownCommand,
    _check_key,
    _command_signature,
)

ADAPTER = "/js/cdn/python.js"


def _uses_pydantic(module):
    for obj in vars(module).values():
        origin = obj.__name__ if isinstance(obj, ModuleType) else getattr(obj, "__module__", None)
        if isinstance(origin, str) and origin.partition(".")[0] == "pydantic":
            return True
        if isinstance(obj, type) and issubclass(obj, BaseModel):
            return True
    return False


def runtime(*, entry=None, files=(), packages=(), elements=()):
    """Pass as **runtime(...) to bootstrap. Server-only pages need no interpreter."""
    script = f' src="{escape(entry)}"' if entry else None
    return _runtime(script, "", files, packages, elements)


def _runtime(script, source, files, packages, elements):
    options = {"scripts": [ADAPTER], "lifecycle": Lifecycle(elements=elements)}
    if script is None:
        return options
    config = {
        "packages": list(packages),
        "files": {"/js/cdn/spaday_browser.py": "./spaday_browser.py", **{url: "./" + Path(url).name for url in files}},
        "js_modules": {"main": {ADAPTER: "spaday_handlers"}},
    }
    return {
        **options,
        "head": f'<script type="py" data-spaday-python{script} config="{escape(json.dumps(config))}">{source}</script>',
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
    """Infer handlers from the mounted controls, or accept explicit handler maps.

    Mount() uses the host. Mount(browser=module) uses that public Python module by
    default. Pass default="server" to opt into the browser one event at a time.
    """

    def __init__(self, *, browser=None, server=None, default=None):
        self.module = browser if isinstance(browser, ModuleType) else None
        self.automatic = self.module is not None or (browser is None and server is None)
        if self.module is not None and server is not None:
            raise ValueError("Use a public module or explicit handler maps, not both")
        self._models = {}
        self._shared = {}
        self._inferred = set()
        self._commands = {}
        self._callbacks = None
        self._page_started = False
        self.targets = {name: handlers for name, handlers in (("browser", browser), ("server", server)) if handlers is not None}
        self.keys = set()
        self.default = default
        if self.automatic:
            self.default = default if default is not None else "browser" if self.module else "server"
        elif default is None and len(self.targets) == 1:
            self.default = next(iter(self.targets))

    def __call__(self, tag, *children, **props):
        return Binding(self, element(tag, *children, **props) if isinstance(tag, str) else tag)

    def model(self, key, instance):
        """Use public snapshot fields as reactive expressions and instance methods as handlers."""
        _check_key(key)
        if key in self._models:
            raise ValueError(f"Expected a unique model key, got {key!r}")
        if any(ref._model is instance for ref in self._models.values()):
            raise ValueError("A model instance cannot represent two resource keys")
        snapshot = instance.snapshot()
        if "locked" in snapshot or "editing" in snapshot:
            raise ValueError("The handler runtime reserves locked and editing")
        reference = _Reference(field(key), key, {**snapshot, "locked": False, "editing": False}, instance)
        self._models[key] = reference
        return reference

    def _model_key(self, model):
        if not isinstance(model, _Reference) or self._models.get(model._path) is not model:
            raise ValueError("Expected a model bound to this mount")
        return model._path

    def status(self, model):
        """Bind to the latest command feedback for this model."""
        path = self._model_key(model) + "Status"
        return _Reference(field(path), path, {"kind": "", "message": "", "issues": []})

    def _public(self, fn):
        """Only references defined in the author-selected browser module may cross the boundary."""
        if not self.module or not (isfunction(fn) or isinstance(fn, type)) or fn.__module__ != self.module.__name__:
            label = getattr(fn, "__qualname__", type(fn).__name__)
            raise ValueError(f"{label} is not defined in the public browser module")
        obj = self.module
        for part in fn.__qualname__.split("."):
            if not part.isidentifier() or iskeyword(part) or part.startswith("_") or not hasattr(obj, part):
                raise ValueError(f"Expected a public module function or method, got {fn.__qualname__}")
            obj = getattr(obj, part)
        if obj is not fn:
            raise ValueError(f"Cannot resolve browser handler {fn.__qualname__}")
        return fn.__qualname__

    def _collect(self, root):
        commands = {}
        callbacks = {}
        receivers = {key: ref._model for key, ref in self._models.items()}
        model_keys = {id(model): key for key, model in receivers.items()}
        resources = set()
        owners = {}

        def visit(node, resource=None):
            if "attr:data-python-resource" in node._props:
                resource = json.loads(node._props["attr:data-python-resource"])
                resources.add(resource["key"])
            if isinstance(node, Binding) and node.handlers:
                if node.mount is not self or resource is None:
                    raise ValueError("Python handlers require a resource on the same mount")
                key = resource["key"]
                if owners.setdefault(id(node.component), key) != key:
                    raise ValueError(f"{node.tag} binding reused across resources")
                for event, handler in node.handlers.items():
                    binding = node.events[event]
                    method = ismethod(handler)
                    fn = handler.__func__ if method else handler
                    if binding["run"] == "browser":
                        keys = callbacks.setdefault(binding["callback"], [])
                        if method and key not in keys:
                            keys.append(key)
                    elif not resource["commands"]:
                        raise ValueError(f"{node.tag}.{event} needs a command URL for {key}")
                    if method:
                        expected = model_keys.get(id(handler.__self__), key)
                        if expected != key:
                            raise ValueError(f"Handler for {expected} cannot run on {key}")
                        if receivers.setdefault(key, handler.__self__) is not handler.__self__:
                            raise ValueError(f"Different receivers for resource {key}")
                    if resource["commands"] and binding["params"] is not None:
                        name = f"{key}.{fn.__name__}" if self.automatic else binding["name"]
                        command = (key, fn, type(handler.__self__) if method else None)
                        if commands.setdefault(name, command) != command:
                            raise ValueError(f"Conflicting handlers for {name}")
                        binding["name"] = name
                node.component.attr("data-python", json.dumps(node.events))
            for children in node._slots.values():
                for child in children:
                    if isinstance(child, Component):
                        visit(child, resource)

        visit(root)
        return resources, commands, callbacks

    def command_target(self, name):
        """Return the owning resource and function for an attached command, including aliases."""
        if name not in self._commands:
            raise UnknownCommand("Unknown handler")
        key, fn, _ = self._commands[name]
        return key, fn

    def command_key(self, name):
        return self.command_target(name)[0]

    def resolve(self, name, receiver=None):
        """Resolve a mounted command against the host's current, authorized working copy."""
        command = self._commands.get(name)
        if command is None:
            raise ValueError(f"Unknown handler: {name}")
        _, fn, model = command
        if model is None:
            return fn
        if type(receiver) is not model:
            raise ValueError(f"Expected a {model.__name__} for {name}")
        return fn.__get__(receiver)

    def _check_build(self):
        if self._page_started and self._callbacks is None:
            raise ValueError("The page build failed. Use a new Mount to retry.")

    def _browser_module(self):
        self._check_build()
        if self.module is not None and self._callbacks is None:
            raise ValueError("Call mount.page(root) before mount.runtime() or browser_routes()")
        if self.module is None or not self._callbacks:
            return None
        module = self.module.__name__.split(".")[-1]
        if not module.isidentifier() or iskeyword(module) or module == "spaday_browser":
            raise ValueError(f"Invalid browser module name: {module}")
        return module

    def _browser_model(self, key):
        ref = self._models.get(key)
        if ref is not None and self.module is not None:
            for cls in type(ref._model).__mro__:
                if cls.__module__ != self.module.__name__ or not issubclass(cls, BaseModel):
                    continue
                if not callable(getattr(cls, "snapshot", None)) or not cls.model_fields.keys() <= ref._value.keys() - {"locked", "editing"}:
                    break
                if cls.model_config.get("validate_by_alias", True):
                    aliases = [name if field.validation_alias is None else field.validation_alias for name, field in cls.model_fields.items()]
                    if not all(isinstance(alias, str) for alias in aliases) or len(set(aliases)) != len(aliases):
                        raise ValueError(f"Browser edits for {key!r} need distinct, simple field aliases or an explicit restore function")
                return self._public(cls)
        raise ValueError(
            f"Browser edits for {key!r} require a bound public Pydantic model with all fields in snapshot() or an explicit restore function"
        )

    def runtime(self, *, restore=None, invalid="Invalid value.", packages=None, elements=()):
        """Build a PyScript entry point only for browser handlers used by this page."""
        module = self._browser_module()
        if module is None:
            return runtime(elements=elements)
        assert self.module is not None and self._callbacks
        if packages is None:
            packages = ["pydantic"] if _uses_pydantic(self.module) else []
        if restore is not None and (not isfunction(restore) or iscoroutinefunction(restore)):
            raise TypeError("Expected a synchronous public restore function")
        events, edits = [], []
        models = {}
        for name, keys in self._callbacks.items():
            (edits if keys else events).append(f"public.{name}")
            if restore is None:
                for key in keys:
                    if key not in models:
                        models[key] = self._browser_model(key)
        factory = "public." + self._public(restore) if restore is not None else "None"
        if models:
            entries = ", ".join(f"{ascii(key)}: public.{cls}" for key, cls in models.items()).replace("<", r"\x3c")
            factory = f"restore_models({{{entries}}})"
        message = ascii(str(invalid)).replace("<", r"\x3c")
        source = (
            "from pyscript.js_modules import spaday_handlers\n"
            "try:\n"
            f"    import {module} as public\n"
            "    from spaday_browser import register, restore_models\n"
            f"    register(events=[{', '.join(events)}], edits=[{', '.join(edits)}], restore={factory}, invalid={message}, qualified=True)\n"
            "except Exception as error:\n"
            "    spaday_handlers.startupFailed(isinstance(error, ImportError))\n"
            "    import traceback\n"
            "    from js import console\n"
            "    console.error(traceback.format_exc())"
        )
        return _runtime("", source, [f"/{module}.py"], packages, elements)

    def page(self, root, *, identity=None, connected=None):
        """A single shared model owns the page. Mark separate panels when there are several."""
        if self._page_started:
            raise ValueError("Use a new Mount for each page build, including retries.")
        self._page_started = True
        if not self.keys and self._shared:
            if len(self._models) != 1:
                raise ValueError("Use mount.resource(panel, model) for each model on a mixed page")
            self.resource(root, next(iter(self._models.values())))
        elif self.module is not None and not self.keys:
            self.resource(root, key=next(iter(self._models), "page"))
        resources, commands, callbacks = self._collect(root)
        reserved = {key + "Status" for key in resources}
        if resources & self._inferred:
            reserved.update({_BOARD, "connected", "generation", "python"})
            if identity is None:
                identity = _IDENTITY
            if connected is None:
                connected = _CONNECTED
        if collisions := resources & reserved:
            raise ValueError(f"Resource keys conflict with the shared runtime: {sorted(collisions)}")
        self._commands = commands
        self._callbacks = callbacks
        return root.attr("data-python-mount", json.dumps({"identity": identity, "connected": connected}))

    def resource(self, root, model=None, *, key=None, source=None, commands=None, changed=None, cancelled=None):
        """Scope controls to a bound model, or supply the store key and endpoints explicitly."""
        if model is not None:
            if key is not None:
                raise ValueError("Supply a model or a key, not both")
            key = self._model_key(model)
        if bool(source) != bool(commands):
            raise ValueError("A shared resource needs both a source and a command URL")
        _check_key(key)
        if key in self.keys:
            raise ValueError(f"Expected a unique resource key, got {key!r}")
        if model is not None and key in self._shared and source is None and commands is None:
            source, commands = f"{_BOARD}.{key}", _COMMANDS
            self._inferred.add(key)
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
        self.handlers = {}

    def __getattr__(self, name):
        return getattr(self.component, name)

    def to_node(self):
        node = self.component.to_node()
        if self.events:
            native = node["events"].keys() - self.events.keys()
            # A draft still needs its browser commit handler even with native focus actions.
            if (native and "attr:data-python-draft" not in node["props"]) or "inert" in node.get("bindings", {}):
                node["props"]["attr:data-python-mixed"] = {"Str": ""}
        return node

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
            self.handlers.pop(event, None)
            if self.events.pop(event, None):
                self.component.attr("data-python", json.dumps(self.events) if self.events else None)
            self.component.on(event, handler, **options)
            return self
        target = self.mount.default if run is None else run
        callback = None
        if self.mount.automatic:
            if target not in ("browser", "server"):
                raise ValueError(f"{self.tag}.{event}: unknown placement {target!r}")
            if not (ismethod(handler) or isfunction(handler)) or not handler.__name__.isidentifier():
                raise TypeError(f"{self.tag}.{event}: expected a named function or bound method")
            name = handler.__name__
            command = target == "server" or ismethod(handler)
            if target == "browser":
                try:
                    callback = self.mount._public(handler.__func__ if ismethod(handler) else handler)
                except ValueError as error:
                    raise ValueError(f"{self.tag}.{event}: {error}") from error
        else:
            name = self.mount.targets.get(target, {}).get(handler)
            command = handler in self.mount.targets.get("server", {}) or getattr(handler, "__self__", None) is not None
            if target == "browser" and name is not None:
                callback = handler.__name__
        if name is None:
            reason = "ambiguous placement" if target is None else f"unregistered for {target}"
            label = getattr(handler, "__qualname__", type(handler).__name__)
            raise ValueError(f"{self.tag}.{event}: {label} is {reason}")
        if concurrency is None:
            preview = event == "input" and not command and (into or not self.mount.automatic)
            concurrency = "latest" if preview else "exclusive" if event == "submit" else "queue"
        if concurrency not in ("queue", "exclusive", "latest"):
            raise ValueError("Unknown concurrency policy: " + concurrency)
        if concurrency == "latest" and (event != "input" or target != "browser" or command or not into):
            raise ValueError("An input preview needs a browser function and an output field")
        if self.mount.automatic and into is not None and concurrency != "latest":
            raise ValueError("An output field requires a browser input preview")
        if target == "browser" and iscoroutinefunction(handler) and concurrency != "latest":
            raise ValueError("Async browser handlers need a captured preview input")
        if outcome and (target != "server" or concurrency != "exclusive"):
            raise ValueError("Outcome lookup requires an exclusive server command")
        if self.mount.automatic or self.mount.targets.get("server", {}).get(handler) == name:
            self.handlers[event] = handler
        else:
            self.handlers.pop(event, None)
        parameters = _command_signature(handler).parameters if command else {}
        self.events[event] = {
            "name": name,
            "callback": callback,
            "run": target,
            "prevent": prevent_default,
            "concurrency": concurrency,
            "params": list(parameters) if command else None,
            "optional": [name for name, param in parameters.items() if param.default is not param.empty],
            "into": into,
            "clear": clear,
            "outcome": asdict(outcome) if outcome else None,
        }
        self.component.attr("data-python", json.dumps(self.events)).on(event, NamedJs("spaday.python"), **options)
        return self
