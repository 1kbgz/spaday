"""Run a Python-owned component tree behind a browser Web Worker.

The worker transports snapshots and intents; the browser runtime owns the DOM. ``WorkerApp`` keeps
the last rendered tree and returns core-generated incremental patches after Python handles an intent.
"""

import asyncio
import json
from collections.abc import Callable
from inspect import isawaitable, iscoroutine, iscoroutinefunction

from ._callbacks import Callbacks
from .component import Component
from .spaday import diff
from .ui.design import Design, resolve, select_design

Tree = Component | dict
Intent = dict


def _node(tree: Tree, design: Design | str | None) -> dict:
    return resolve(tree.to_node() if isinstance(tree, Component) else tree, select_design(design))


class WorkerApp:
    """Build a tree in a worker and patch it after each Python callback.

    Bind functions with ``.on()`` inside ``render``. Supply ``on_intent`` to
    handle explicit ``SendPatch`` messages alongside Python callbacks.
    """

    def __init__(
        self, render: Callable[[], Tree], on_intent: Callable[[Intent], object] | None = None, *, design: Design | str | None = None
    ) -> None:
        self._render = render
        self._design = design  # renders the tree's generic controls (spaday.ui); None is the native baseline
        self._on_intent = on_intent
        self._tree: str | None = None
        self._callbacks: Callbacks
        self._lock = asyncio.Lock()

    def start(self) -> dict:
        """Render and return the initial tree snapshot message."""
        if self._lock.locked():
            raise RuntimeError("Cannot restart during an async dispatch")
        callbacks = Callbacks(lambda: _node(self._render(), self._design))
        tree = callbacks.render()
        self._tree = json.dumps(tree)
        self._callbacks = callbacks
        return {"type": "snapshot", "tree": tree}

    def _handler(self, intent):
        if self._tree is None:
            raise RuntimeError("start() must be called before dispatch()")
        if intent.get("type") == "spaday:handler":
            entry = self._callbacks.lookup(intent.get("detail"))
            if entry is None:
                raise ValueError("Unknown Python handler")
            return entry
        if intent.get("type") == "spaday:patch" and self._on_intent is not None:
            return self._on_intent, (intent,)
        raise ValueError(f"unsupported worker intent: {intent.get('type')!r}")

    def _patch(self, node):
        assert self._tree is not None
        tree = json.dumps(node)
        patch = json.loads(diff(self._tree, tree))
        self._tree = tree
        return {"type": "patch", "patch": patch}

    def dispatch(self, intent: Intent) -> dict:
        """Handle a synchronous intent. Use dispatch_async for asynchronous callbacks."""
        if self._lock.locked():
            raise RuntimeError("Cannot dispatch synchronously during an async dispatch")
        fn, args = self._handler(intent)
        if iscoroutinefunction(fn):
            raise TypeError("Use dispatch_async for asynchronous callbacks")
        result = fn(*args)
        if isawaitable(result):
            if iscoroutine(result):
                result.close()
            raise TypeError("Use dispatch_async for asynchronous callbacks")
        return self._callbacks.render(self._patch)

    async def dispatch_async(self, intent: Intent) -> dict:
        """Process sync and async handlers in order, rendering after each completion."""
        async with self._lock:
            fn, args = self._handler(intent)
            result = fn(*args)
            if isawaitable(result):
                await result
            return self._callbacks.render(self._patch)

    async def dispatch_json_async(self, intent: str) -> str:
        """Return the next patch as JSON after the handler completes."""
        return json.dumps(await self.dispatch_async(json.loads(intent)))

    def start_json(self) -> str:
        """Return :meth:`start` as JSON for a JavaScript worker boundary."""
        return json.dumps(self.start())

    def dispatch_json(self, intent: str) -> str:
        """Decode a JSON intent and return :meth:`dispatch` as JSON."""
        return json.dumps(self.dispatch(json.loads(intent)))
