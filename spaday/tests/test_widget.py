import pytest

pytest.importorskip("anywidget")  # the optional `widget` extra

import spaday
from spaday import Toggle, by_id, element
from spaday.widget import Widget


def test_serializes_the_tree():
    w = Widget(element("div").prop("id", "root").text("hi"))
    assert w._tree["tag"] == "div"
    assert "id" in w._tree["props"]


def test_accepts_a_prebuilt_node_dict():
    node = {"tag": "section", "props": {"id": {"Str": "x"}}}
    assert Widget(node)._tree == node


def test_comm_open_carries_the_tree_and_state(monkeypatch):
    import comm
    from ipywidgets.widgets import widget as ipywidget

    opened = []

    class RecordingComm(comm.base_comm.BaseComm):
        def publish_msg(self, msg_type, data=None, metadata=None, buffers=None, **keys):
            opened.append((msg_type, data))

    monkeypatch.setattr(ipywidget.comm, "create_comm", lambda **kwargs: RecordingComm(**kwargs))
    Widget(element("div").text("hi"), state={"on": True})
    [state] = [data["state"] for kind, data in opened if kind == "comm_open" and "_tree" in data["state"]]
    assert state["_tree"]["tag"] == "div"
    assert state["_state"] == {"on": True}
    assert not [data for kind, data in opened if kind == "comm_msg" and data.get("method") == "update"]


def test_tree_observer_can_update_during_construction():
    import traitlets

    class Wrapping(Widget):
        @traitlets.observe("_tree")
        def _wrap(self, change):
            if change["new"].get("tag") == "span":
                self.update(element("div").text("wrapped"))

    assert Wrapping(element("span"))._tree["tag"] == "div"


def test_update_reassigns_the_synced_tree():
    w = Widget(element("div").text("a"))
    before = w._tree
    w.update(element("section").text("b"))
    assert w._tree != before
    assert w._tree["tag"] == "section"


def test_close_after_subclass_validation_fails_before_initialization():
    class InvalidWidget(Widget):
        def __init__(self):
            raise ValueError("invalid component")

    widget = InvalidWidget.__new__(InvalidWidget)
    with pytest.raises(ValueError, match="invalid component"):
        widget.__init__()
    widget.close()
    widget.close()


def test_state_seeds_and_is_settable():
    w = Widget(element("div"), state={"on": True})
    assert w._state == {"on": True}
    assert w.state == {"on": True}
    w.state = {"on": False, "level": 3}
    assert w._state == {"on": False, "level": 3}


def test_on_state_fires_on_change():
    w = Widget(element("div"), state={"on": True})
    seen = []
    w.on_state(seen.append)
    w.state = {"on": False}
    assert seen == [{"on": False}]


def test_on_intent_receives_frontend_messages():
    w = Widget(element("button").on("click", Toggle(by_id("x"), "hidden")))
    seen = []
    w.on_intent(seen.append)
    msg = {"type": "spaday:patch", "detail": {"model": "m", "field": "f", "value": True}}
    w._on_msg(w, msg, [])
    w._on_msg(w, {"type": "other", "x": 1}, [])  # non-intent messages are ignored
    w._on_msg(w, "not a dict", [])
    assert seen == [msg]


def test_extension_assets_are_present():
    from spaday import widget as widget_mod

    # installed wheels must ship spaday/extension/** (artifacts in pyproject); otherwise the _esm
    # the widget loads goes missing and it fails to render. (The wasm core is inlined into the _esm
    # bundle at build time, so there is no separate wasm file to load at runtime.)
    assert widget_mod._ESM.exists()
    assert not list(widget_mod._EXT.rglob("*.whl"))


def test_widget_is_lazily_exported_from_the_package():
    assert spaday.Widget is Widget  # resolves via spaday.__getattr__, no eager anywidget import


def test_widget_callable_render_updates_only_the_owning_widget():
    names = []

    def rename(value):
        names.append(value)

    def render():
        return element("input", placeholder=names[-1] if names else "").on("change", rename)

    w, other = Widget(render), Widget(render)
    try:
        token = w._tree["events"]["change"]["detail"]["fields"]["id"]["value"]
        message = {"type": "spaday:handler", "detail": {"id": token, "value": "new"}}
        other._on_msg(other, message, [])
        assert not names
        w._on_msg(w, message, [])
        assert w._tree["props"]["placeholder"]["Str"] == "new"
        w.update(element("p").text("replaced"))
        w._on_msg(w, message, [])
        assert names == ["new"]
    finally:
        w.close()
        other.close()


@pytest.mark.parametrize("close", [False, True])
def test_async_widget_handler_cannot_repaint_after_replacement_or_close(close):
    import asyncio

    async def run():
        started = asyncio.Event()
        stopped = asyncio.Event()
        calls = []

        async def click():
            calls.append(True)
            started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                stopped.set()

        w = Widget(lambda: element("button").text(str(len(calls))).on("click", click))
        token = w._tree["events"]["click"]["detail"]["fields"]["id"]["value"]
        for _ in range(2):
            w._on_msg(w, {"type": "spaday:handler", "detail": {"id": token}}, [])
        await asyncio.wait_for(started.wait(), 1)
        if close:
            w.close()
        else:
            w.update(element("p").text("new"))
        await asyncio.wait_for(stopped.wait(), 1)
        assert calls == [True]
        assert w._tree["props"]["textContent"]["Str"] == ("0" if close else "new")
        w.close()

    asyncio.run(run())


def test_widget_reports_callback_errors_and_can_replace_itself():
    import asyncio

    async def run():
        finished = []
        errors = []
        loop = asyncio.get_running_loop()
        loop.set_exception_handler(lambda loop, context: errors.append(context["exception"]))

        async def change(value):
            if value == "fail":
                raise ValueError("bad input")
            widget.update(element("p").text("new"))
            await asyncio.sleep(0)
            finished.append(value)

        widget = Widget(lambda: element("input").on("input", change))
        token = widget._tree["events"]["input"]["detail"]["fields"]["id"]["value"]
        for value in ("fail", "replace"):
            widget._on_msg(widget, {"type": "spaday:handler", "detail": {"id": token, "value": value}}, [])
        await asyncio.gather(*widget._callback_tasks, return_exceptions=True)
        assert finished == ["replace"]
        assert [str(error) for error in errors] == ["bad input"]
        assert widget._tree["tag"] == "p"
        widget.close()

    asyncio.run(run())
