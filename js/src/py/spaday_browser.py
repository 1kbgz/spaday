"""Standalone PyScript module. No server packages or application imports."""

import asyncio
from inspect import isawaitable, iscoroutinefunction

from pyodide.ffi import create_proxy, to_js  # ty: ignore[import-not-found]
from pyscript.js_modules import spaday_handlers  # ty: ignore[import-not-found]

from js import Object, Promise  # ty: ignore[missing-module-member]


def _schedule(awaitable, signal):
    # Return a native promise. The asyncio task itself never crosses the JS boundary.
    def start(resolve, reject):
        task = asyncio.ensure_future(awaitable)
        cancel = create_proxy(lambda event: task.cancel())
        if signal.aborted:
            task.cancel()
        else:
            signal.addEventListener("abort", cancel)

        def finish(done):
            signal.removeEventListener("abort", cancel)
            cancel.destroy()
            if done.cancelled():
                resolve(None)
            elif done.exception():
                reject("Browser handler failed")
            else:
                resolve(done.result())

        task.add_done_callback(finish)

    return Promise.new(start)


def restore_models(models):
    """Use only the public model's fields. A snapshot can include derived display values."""

    def restore(key, state):
        model = models[key]
        aliases = model.model_config.get("validate_by_alias", True)
        data = {}
        for name, field in model.model_fields.items():
            alias = field.validation_alias if aliases else None
            data[name if alias is None else alias] = state[name]
        return model.model_validate(data)

    return restore


def register(*, events=(), edits=(), restore=None, invalid="Invalid value.", qualified=False):
    """Register public handlers once per page. Only synchronous events receive a live DOM event."""
    if edits and not restore:
        raise TypeError("Browser edits require a restore function")
    if any(iscoroutinefunction(fn) for fn in edits):
        raise TypeError("Browser edits must be synchronous")
    attribute = "__qualname__" if qualified else "__name__"
    callbacks = {getattr(fn, attribute): fn for fn in events}
    methods = {getattr(fn, attribute): fn for fn in edits}
    if len(callbacks.keys() | methods.keys()) != len(events) + len(edits):
        raise ValueError("Browser handler names must be unique")

    def dispatch(name, key, event, state, args, signal):
        if name in callbacks:
            result = callbacks[name](event) if event is not None else callbacks[name](args.value, state.to_py())
            return _schedule(result, signal) if isawaitable(result) else result
        assert restore is not None
        try:
            model = restore(key, state.to_py())
            methods[name](model, **args.to_py())
            return to_js({"state": model.snapshot()}, dict_converter=Object.fromEntries)
        except ValueError:
            return to_js({"error": invalid}, dict_converter=Object.fromEntries)

    spaday_handlers.register(create_proxy(dispatch))
