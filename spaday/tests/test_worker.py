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
    import asyncio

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
