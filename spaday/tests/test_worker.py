import asyncio
import json

import pytest

from spaday import SendPatch, WorkerApp, element, lit


def test_worker_app_snapshots_then_patches_after_an_intent() -> None:
    state = {"count": 0}

    def render():
        return element("button").text(str(state["count"])).on("click", SendPatch("counter", "increment", lit(1)))

    def handle(intent: dict) -> None:
        state["count"] += intent["detail"]["value"]

    app = WorkerApp(render, handle)
    snapshot = app.start()
    message = app.dispatch({"type": "spaday:patch", "detail": {"model": "counter", "field": "increment", "value": 1}})

    assert snapshot["type"] == "snapshot"
    assert snapshot["tree"]["props"]["textContent"] == {"Str": "0"}
    assert message == {
        "type": "patch",
        "patch": {"ops": [{"SetProp": {"path": [], "name": "textContent", "value": {"Str": "1"}}}]},
    }


def test_worker_app_json_boundary() -> None:
    state = {"label": "before"}
    app = WorkerApp(lambda: element("p").text(state["label"]), lambda _intent: state.update(label="after"))

    assert json.loads(app.start_json())["tree"]["props"]["textContent"] == {"Str": "before"}
    result = json.loads(app.dispatch_json('{"type":"spaday:patch","detail":{}}'))
    assert result["patch"]["ops"][0]["SetProp"]["value"] == {"Str": "after"}


def test_worker_app_rejects_invalid_order_and_intents() -> None:
    app = WorkerApp(lambda: element("p"), lambda _intent: None)

    with pytest.raises(RuntimeError, match=r"start\(\)"):
        app.dispatch({"type": "spaday:patch"})

    app.start()
    with pytest.raises(ValueError, match="unsupported worker intent"):
        app.dispatch({"type": "other"})


def callback(tree, event="click", **values):
    action = tree["events"][event]
    assert action["event"] == "spaday:handler"
    return {"type": action["event"], "detail": {"id": action["detail"]["fields"]["id"]["value"], **values}}


def test_worker_callback_survives_rerender_but_not_restart():
    calls = []

    def increment():
        calls.append(1)

    def render():
        return element("button").text(str(len(calls))).on("click", increment)

    app = WorkerApp(render)
    intent = callback(app.start()["tree"])
    assert app.dispatch(intent)["patch"]["ops"] == [{"SetProp": {"path": [], "name": "textContent", "value": {"Str": "1"}}}]
    app.dispatch(intent)
    other = WorkerApp(render)
    other.start()
    for host in (other, app):
        host.start()
        with pytest.raises(ValueError, match="Unknown"):
            host.dispatch(intent)
    assert calls == [1, 1]


def test_worker_keeps_reused_control_active_until_removed():
    from functools import cache

    clicks = []

    @cache
    def button():
        return element("button").on("click", lambda: clicks.append(1))

    app = WorkerApp(lambda: button() if len(clicks) < 2 else element("p"))
    click = callback(app.start()["tree"])
    app.dispatch(click)
    app.dispatch(click)
    with pytest.raises(ValueError, match="Unknown Python handler"):
        app.dispatch(click)
    assert clicks == [1, 1]


def test_worker_keeps_visible_handler_when_patch_fails():
    clicks = []

    def render():
        if len(clicks) == 1:
            return element("input").prop("value", float("nan"))
        return element("button").on("click", lambda: clicks.append(1))

    app = WorkerApp(render)
    click = callback(app.start()["tree"])
    with pytest.raises(ValueError):
        app.dispatch(click)
    assert app.dispatch(click)["patch"]["ops"] == []
    assert clicks == [1, 1]


def test_worker_captures_only_declared_value_and_drops_replaced_handlers():
    from spaday import event_prop

    seen = []

    def select(value):
        seen.append(value)

    def render():
        if seen:
            return element("button").on("click", select).on("click", SendPatch("editor", "reset", 1))
        return element("button").on("click", select, value=event_prop("shiftKey"))

    app = WorkerApp(render)
    tree = app.start()["tree"]
    assert tree["events"]["click"]["detail"]["fields"]["value"] == event_prop("shiftKey").to_dict()
    intent = callback(tree, value=True)
    app.dispatch(intent)
    with pytest.raises(ValueError, match="Unknown"):
        app.dispatch(intent)
    assert seen == [True]


def test_worker_awaits_callbacks_in_order():
    seen = []

    async def record(value):
        await asyncio.sleep(0)
        seen.append(value)

    app = WorkerApp(lambda: element("input").on("input", record))
    tree = app.start()["tree"]
    assert tree["events"]["input"]["detail"]["fields"]["value"] == {"expr": "event"}

    async def send():
        await asyncio.gather(*(app.dispatch_json_async(json.dumps(callback(tree, "input", value=x))) for x in ["a", "ab"]))

    asyncio.run(send())
    assert seen == ["a", "ab"]


def test_worker_rejects_sync_dispatch_and_restart_during_async_handler():
    async def run():
        started = asyncio.Event()
        release = asyncio.Event()

        async def save():
            started.set()
            await release.wait()

        app = WorkerApp(lambda: element("button").on("click", save))
        click = callback(app.start()["tree"])
        with pytest.raises(TypeError, match="dispatch_async"):
            app.dispatch(click)
        task = asyncio.create_task(app.dispatch_async(click))
        await asyncio.wait_for(started.wait(), 1)
        with pytest.raises(RuntimeError, match="restart"):
            app.start()
        with pytest.raises(RuntimeError, match="synchronously"):
            app.dispatch(click)
        release.set()
        assert (await task)["patch"]["ops"] == []
        assert app.start()["type"] == "snapshot"

    asyncio.run(run())


def test_worker_accepts_bound_methods_and_callable_objects_across_patches():
    calls = []

    class Editor:
        async def save(self):
            calls.append("saved")

        def __call__(self):
            return self.save()

        def reset(self):
            calls.clear()

    editor = Editor()
    app = WorkerApp(lambda: element("button").on("click", editor).on("reset", editor.reset))
    tree = app.start()["tree"]
    save = callback(tree)
    with pytest.raises(TypeError, match="dispatch_async"):
        app.dispatch(save)
    assert not calls
    asyncio.run(app.dispatch_async(save))
    assert calls == ["saved"]
    asyncio.run(app.dispatch_async(callback(tree, "reset")))
    assert not calls


def test_worker_checks_callback_signature_and_restores_context_after_render_error():
    button = element("button")
    with pytest.raises(TypeError, match="one captured value"):
        WorkerApp(lambda: button.on("click", lambda a, b: None)).start()
    with pytest.raises(TypeError, match="render function"):
        button.on("click", lambda: None)
    with pytest.raises(TypeError, match="one-argument"):
        WorkerApp(lambda: button.on("click", lambda: None, value=lit("id"))).start()
    with pytest.raises(TypeError, match="only to Python callbacks"):
        button.on("click", SendPatch("editor", "reset", 1), value=lit("id"))


def test_malformed_callback_cannot_invoke_a_registered_handler():
    seen = []
    app = WorkerApp(lambda: element("input").on("input", seen.append))
    tree = app.start()["tree"]
    for detail in (None, {}, {"id": []}):
        with pytest.raises(ValueError, match="Unknown Python handler"):
            app.dispatch({"type": "spaday:handler", "detail": detail})
    for value in ("a", "ab"):
        app.dispatch(callback(tree, "input", value=value))
    assert seen == ["a", "ab"]


def test_rapid_clicks_can_reuse_a_closure_but_never_target_a_replacement():
    seen = []

    def button(label):
        return element("button").on("click", lambda: seen.append(label))

    count = 0

    def render():
        nonlocal count
        count += 1
        if count < 3:
            return element("button").on("click", lambda: seen.append("first"))
        return button("second")

    app = WorkerApp(render)
    click = callback(app.start()["tree"])
    app.dispatch(click)
    app.dispatch(click)
    assert seen == ["first", "first"]
    with pytest.raises(ValueError, match="Unknown"):
        app.dispatch(click)
