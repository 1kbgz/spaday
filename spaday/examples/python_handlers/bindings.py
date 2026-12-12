"""Compile ordinary callbacks to existing NamedJs actions in this example only."""

from spaday import NamedJs, element
from spaday.actions import Action


class Mount:
    def __init__(self, *, browser=None, server=None, default=None):
        self.targets = {name: handlers for name, handlers in (("browser", browser), ("server", server)) if handlers is not None}
        self.default = default
        if default is None and len(self.targets) == 1:
            self.default = next(iter(self.targets))

    def __call__(self, tag, *children, **props):
        return Binding(self, element(tag, *children, **props) if isinstance(tag, str) else tag)


class Binding:
    def __init__(self, mount, component):
        self.mount = mount
        self.component = component

    def on(self, event, handler, *, run=None, **options):
        if isinstance(handler, Action):
            return self.component.on(event, handler, **options)
        target = self.mount.default if run is None else run
        name = self.mount.targets.get(target, {}).get(handler)
        if name is None:
            reason = "ambiguous placement" if target is None else f"unregistered for {target}"
            raise ValueError(f"{self.component.tag}.{event}: {handler.__qualname__} is {reason}")
        self.component.attr("data-handler", name).attr("data-run", target)
        return self.component.on(event, NamedJs("python"), **options)
