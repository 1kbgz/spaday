import json
import sys
from html import unescape
from pathlib import Path
from uuid import uuid4

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from spaday import SetField, element
from spaday.bootstrap import tree_json
from spaday.examples.python_handlers import shared
from spaday.examples.python_handlers.app import HostShow, create_app
from spaday.examples.python_handlers.bindings import Mount
from spaday.examples.python_handlers.shared import Show


@pytest.mark.parametrize("target", ["browser", "server"])
def test_handler_placement(target):
    show = HostShow(name="matinee")
    handlers = {show.add_ticket: "matinee.add_ticket"}
    single = Mount(**{target: handlers})
    mixed = Mount(browser=handlers, server=handlers, default=target)
    other = "browser" if target == "server" else "server"
    for mount, options, expected in ((single, {}, target), (mixed, {}, target), (mixed, {"run": other}, other)):
        button = mount("button").on("click", show.add_ticket, **options)
        binding = json.loads(json.loads(tree_json(button))["props"]["attr:data-python"]["Str"])["click"]
        assert binding["run"] == expected
        assert binding["name"] == "matinee.add_ticket"
    action = SetField("n", 1)
    assert tree_json(mixed("button").on("click", action)) == tree_json(element("button").on("click", action))


def test_binding_accepts_component_action_and_pilot_handler_keywords():
    mount = Mount(server={})
    action = SetField("n", 1)
    expected = tree_json(element("button").on("click", action=action))
    assert tree_json(mount("button").on("click", action=action)) == expected
    assert tree_json(mount("button").on("click", handler=action)) == expected
    with pytest.raises(TypeError, match="action"):
        mount("button").on("click", action, handler=action)
    with pytest.raises(TypeError, match="Missing event action"):
        mount("button").on("click")


def test_invalid_placement_and_concurrency_fail_when_binding():
    from spaday.python_handlers import Outcome

    with pytest.raises(ValueError, match="explicit handler maps"):
        Mount(browser=shared, server={})
    mount = Mount(browser=shared)
    button = mount("button")
    with pytest.raises(ValueError, match="unknown placement"):
        button.on("click", shared.select_guest, run="local")
    with pytest.raises(TypeError, match="named function"):
        button.on("click", lambda: None)
    with pytest.raises(ValueError, match="Unknown concurrency"):
        button.on("click", shared.select_guest, concurrency="parallel")
    with pytest.raises(ValueError, match="input preview"):
        button.on("click", shared.select_guest, concurrency="latest", into="hint")
    with pytest.raises(ValueError, match="input preview"):
        button.on("click", shared.select_guest, into="hint")
    with pytest.raises(ValueError, match="exclusive server command"):
        button.on("click", shared.select_guest, outcome=Outcome("/status", "X-ID", "id"))


def test_no_implicit_fallback_or_unregistered_receiver():
    show = HostShow(name="matinee")
    mount = Mount(browser={show.add_ticket: "matinee"}, server={show.book: "matinee.book"})
    with pytest.raises(ValueError, match="button.click.*Show.add_ticket.*ambiguous"):
        mount("button").on("click", show.add_ticket)
    with pytest.raises(ValueError, match="form.submit.*HostShow.book.*browser"):
        mount("form").on("submit", show.book, run="browser")
    with pytest.raises(ValueError, match="button.click.*Show.add_ticket.*browser"):
        mount("button").on("click", HostShow(name="matinee").add_ticket, run="browser")


def test_model_references_bind_public_snapshot_fields_and_methods():
    from spaday import any_, concat, field

    mount = Mount()
    prototype = HostShow(name="matinee", tickets=2)
    show = mount.model("matinee", prototype)
    assert show.add_ticket == prototype.add_ticket
    assert show.tickets.to_dict() == field("matinee.tickets").to_dict()
    assert show.view.seats[1].to_dict() == field("matinee.view.seats.1").to_dict()
    assert element("output").text(concat("$", show.total)).to_node() == element("output").text(concat("$", field("matinee.total"))).to_node()
    assert (
        element("button").bind("disabled", show.locked | show.view.at_limit).to_node()
        == element("button").compute("disabled", any_(field("matinee.locked"), field("matinee.view.at_limit"))).to_node()
    )
    assert element("b").bind("textContent", show.sold).to_node() == element("b").bind("textContent", "matinee.sold").to_node()
    with pytest.raises(AttributeError, match="matinee.name"):
        _ = show.name
    with pytest.raises(AttributeError, match="matinee.view.missing"):
        _ = show.view.missing
    with pytest.raises(IndexError):
        _ = show.view.seats[6]
    with pytest.raises(TypeError, match="nonnegative"):
        _ = show.view.seats[-1]
    with pytest.raises(AttributeError):
        _ = show._private


def test_model_bindings_require_distinct_keys_and_receivers():
    mount = Mount()
    prototype = Show()
    mount.model("first", prototype)
    with pytest.raises(ValueError, match="unique model key"):
        mount.model("first", Show())
    with pytest.raises(ValueError, match="two resource keys"):
        mount.model("second", prototype)

    class Order(Show):
        def snapshot(self):
            return {"locked": True}

    with pytest.raises(ValueError, match="reserves locked"):
        mount.model("order", Order())


def test_model_bindings_cannot_silently_freeze_or_bypass_edits():
    mount = Mount()
    show = mount.model("matinee", HostShow(name="matinee"))
    with pytest.raises(TypeError, match="truth"):
        bool(show.tickets)
    with pytest.raises(TypeError, match="truth"):
        bool(show.tickets == 0)
    with pytest.raises(TypeError, match="concat"):
        str(show.total)
    with pytest.raises(ValueError, match="read-only"):
        element("input").bind("value", show.tickets, mode="two-way")


def test_model_expressions_use_existing_boolean_operations():
    from spaday import all_, eq, field, not_

    show = Mount().model("film", Show())
    disabled = ~show.locked & (show.tickets != 0)
    expected = all_(not_(field("film.locked")), not_(eq(field("film.tickets"), 0)))
    assert element("button").bind("disabled", disabled).to_node() == element("button").compute("disabled", expected).to_node()


def test_model_method_cannot_be_attached_to_a_different_resource():
    mount = Mount()
    show = mount.model("matinee", HostShow(name="matinee"))
    panel = mount.resource(element("section", mount("button").on("click", show.reset)), key="evening", source="board.evening", commands="/edit/")
    with pytest.raises(ValueError, match="matinee.*evening"):
        mount.page(element("main", panel))


def test_handler_from_another_mount_cannot_register_a_command():
    mount = Mount()
    other = Mount()
    button = other("button").on("click", Show().add_ticket)
    with pytest.raises(ValueError, match="same mount"):
        mount.page(mount.resource(element("section", button), key="order", source="board.order", commands="/edit/"))
    with pytest.raises(ValueError, match="Unknown handler"):
        mount.resolve("order.add_ticket", Show())


def test_model_bindings_work_with_plain_python_properties():
    class Article:
        title = "First draft"

        @property
        def words(self):
            return len(self.title.split())

        def snapshot(self):
            return {"title": self.title, "words": self.words}

    article = Article()
    ref = Mount().model("article", article)
    text = element("output").text(ref.words)
    assert text.to_node()["bindings"]["textContent"]["compute"] == {"expr": "field", "name": "article.words"}
    assert "First draft" not in tree_json(text)
    article.title = "An updated draft"
    assert article.snapshot()["words"] == 3


def test_mounted_method_resolves_only_on_a_fresh_host_receiver():
    mount = Mount(browser=shared)
    example = HostShow(name="matinee")
    button = mount("button").on("click", example.add_ticket)
    mount("button").on("click", example.reset, run="server")
    section = mount.resource(element("section", button), key="matinee", source="board.matinee", commands="/command/")
    mount.page(element("main", section))
    current = HostShow(name="matinee", tickets=1)
    mount.resolve("matinee.add_ticket", current)()
    assert current.tickets == 2 and example.tickets == 0
    for name in ("matinee.reset", "matinee.snapshot", "matinee.__init__", "evening.add_ticket"):
        with pytest.raises(ValueError, match="Unknown handler"):
            mount.resolve(name, current)
    with pytest.raises(ValueError, match="Expected a HostShow"):
        mount.resolve("matinee.add_ticket", Show())
    with pytest.raises(ValueError, match="restore"):
        mount.runtime()


def test_implicit_server_binding_only_exposes_the_final_action():
    def rename(title):
        return title.upper()

    def remove():
        return None

    mount = Mount()
    button = mount("button").on("click", remove).on("click", rename)
    replaced = mount("button").on("click", remove).on("click", SetField("n", 1))
    editor = mount.resource(element("article", button, replaced), key="note", source="published", commands="/edit/")
    mount.page(element("main", editor))
    assert mount.resolve("note.rename")("hello") == "HELLO"
    with pytest.raises(ValueError, match="Unknown handler"):
        mount.resolve("note.remove")
    assert "head" not in mount.runtime()


def test_native_actions_remain_available_while_browser_drafts_wait_for_python():
    mount = Mount(browser=shared)
    show = mount.model("film", Show())
    native = SetField("selected", True)
    button = mount("button").on("focus", shared.select_guest).on("click", native)
    draft = mount("input", name="tickets").draft().on("focus", native).on("change", show.set_tickets)
    root = mount.page(element("section", button, draft))
    controls = json.loads(tree_json(root))["slots"]["default"]
    assert "attr:data-python-mixed" in controls[0]["props"]
    assert "attr:data-python-mixed" not in controls[1]["props"]


def test_browser_module_is_an_explicit_boundary():
    mount = Mount(browser=shared)
    show = HostShow(name="matinee")
    for fn in (show.book, show.reset, create_app):
        with pytest.raises(ValueError, match="public browser module"):
            mount("button").on("click", fn)
    with pytest.raises(ValueError, match="before mount.runtime"):
        mount.runtime()
    with pytest.raises(ValueError, match="captured preview"):
        mount("input").on("input", shared.preview)
    with pytest.raises(ValueError, match="command URL"):
        mount.page(element("section", mount("button").on("click", show.reset, run="server")))
    with pytest.raises(ValueError, match="new Mount"):
        mount.runtime()


def test_browser_module_rejects_local_functions():
    def nested(event):
        pass

    mount = Mount(browser=sys.modules[__name__])
    with pytest.raises(ValueError, match="button.click.*public module function"):
        mount("button").on("click", nested)


def test_browser_module_rejects_replaced_functions_and_missing_source(monkeypatch):
    from spaday.python_handlers.starlette import browser_routes

    mount = Mount(browser=shared)
    original = shared.select_guest
    button = mount("button").on("click", original)
    monkeypatch.setattr(shared, "select_guest", shared.preview)
    with pytest.raises(ValueError, match="Cannot resolve"):
        mount("button").on("click", original)
    mount.page(button)
    monkeypatch.setattr(shared, "__file__", None)
    with pytest.raises(ValueError, match="Python source file"):
        browser_routes(mount)
    monkeypatch.setattr(shared, "__name__", "example.spaday_browser")
    with pytest.raises(ValueError, match="Invalid browser module"):
        mount.runtime()


def test_conflicting_commands_cannot_shadow_one_another():
    def rename(title):
        return title

    def alternate():
        def rename(title):
            return title.lower()

        return rename

    mount = Mount()
    first = mount("button").on("click", rename)
    second = mount("button").on("click", alternate())
    root = mount.resource(element("section", first, second), key="note", source="noteData", commands="/edit/")
    with pytest.raises(ValueError, match="Conflicting handlers for note.rename"):
        mount.page(root)


def test_one_bound_control_cannot_target_two_resources():
    mount = Mount()
    reset = mount("button").on("click", HostShow(name="matinee").reset)
    panels = [mount.resource(element("section", reset), key=name, source=f"board.{name}", commands="/command/") for name in ("matinee", "evening")]
    with pytest.raises(ValueError, match="reused across resources"):
        mount.page(element("main", *panels))
    with pytest.raises(ValueError, match="Unknown handler"):
        mount.resolve("matinee.reset", HostShow(name="matinee"))


def test_mixed_receivers_cannot_share_a_resource():
    mount = Mount(browser=shared)
    section = element(
        "section",
        mount("button").on("click", Show().add_ticket),
        mount("button").on("click", Show().remove_ticket),
    )
    with pytest.raises(ValueError, match="Different receivers"):
        mount.page(section)


def test_browser_entry_lists_only_used_public_handlers():
    mount = Mount(browser=shared, default="server")
    show = HostShow(name="matinee")
    control = mount("input").draft().on("input", shared.preview, run="browser", into="hint").on("change", show.set_tickets)
    section = mount.resource(element("section", control), key="matinee", source="board.matinee", commands="/command/")
    mount.page(element("main", section))
    head = mount.runtime()["head"]
    assert "public.preview" in head
    assert "set_tickets" not in head and "select_guest" not in head
    assert mount.resolve("matinee.set_tickets", show) == show.set_tickets
    with pytest.raises(ValueError, match="Unknown handler"):
        mount.resolve("matinee.preview", show)


def test_browser_edits_restore_only_public_model_fields():
    mount = Mount(browser=shared)
    show = mount.model("film</script>", HostShow(name="private label"))
    mount.page(mount("button").on("click", show.add_ticket))
    head = mount.runtime()["head"]
    assert '"packages": ["pydantic"]' in unescape(head)
    assert "HostShow" not in head and "private label" not in head
    assert "film</script>" not in head
    assert "public.Show.add_ticket" in head
    assert "public.Show}" in head
    assert '"packages": []' in unescape(mount.runtime(packages=[])["head"])


def test_browser_model_restores_aliases_and_skips_derived_fields(monkeypatch):
    from runpy import run_path
    from types import SimpleNamespace

    from pydantic import BaseModel, Field, ValidationError

    from spaday.bootstrap import bundles_dir

    class Counter(BaseModel, extra="forbid"):
        count: int = Field(0, alias="n", ge=0)

    monkeypatch.setitem(sys.modules, "pyodide.ffi", SimpleNamespace(create_proxy=None, to_js=None))
    monkeypatch.setitem(sys.modules, "pyscript.js_modules", SimpleNamespace(spaday_handlers=None))
    monkeypatch.setitem(sys.modules, "js", SimpleNamespace(Object=None, Promise=None))
    adapter = run_path(str(bundles_dir("installed") / "cdn/spaday_browser.py"))
    restore = adapter["restore_models"]({"counter": Counter, "order": Show})
    assert restore("counter", {"count": 4, "total": 8}).count == 4
    assert restore("order", Show(tickets=3).snapshot()).tickets == 3
    with pytest.raises(ValidationError):
        restore("counter", {"count": -1})


def test_browser_model_rejects_ambiguous_validation_aliases(monkeypatch):
    from pydantic import AliasChoices

    mount = Mount(browser=shared)
    show = mount.model("order", Show())
    mount.page(mount("button").on("click", show.add_ticket))
    for alias in ("tickets", AliasChoices("sold", "booked")):
        monkeypatch.setattr(Show.model_fields["sold"], "validation_alias", alias)
        with pytest.raises(ValueError, match="distinct, simple field aliases"):
            mount.runtime()


def test_browser_module_using_only_a_type_adapter_loads_pydantic(monkeypatch):
    from pydantic import TypeAdapter

    from spaday.examples.word_count import words

    monkeypatch.setattr(words, "TypeAdapter", TypeAdapter, raising=False)
    mount = Mount(browser=words)
    mount.page(mount("textarea").on("input", words.count))
    assert '"packages": ["pydantic"]' in unescape(mount.runtime()["head"])


class PracticeOrder(Show):
    def increment(self):
        self.add_ticket()

    def snapshot(self):
        return {"tickets": self.tickets}


def restore_order(key, state):
    return PracticeOrder(tickets=state["tickets"])


def test_partial_snapshot_requires_an_explicit_public_restore():
    mount = Mount(browser=sys.modules[__name__])
    order = mount.model("order", PracticeOrder())
    mount.page(mount("button").on("click", order.increment))
    with pytest.raises(ValueError, match="order.*restore"):
        mount.runtime()
    with pytest.raises(ValueError, match="public browser module"):
        mount.runtime(restore=create_app)
    with pytest.raises(TypeError, match="synchronous"):
        mount.runtime(restore=shared.preview)
    head = mount.runtime(restore=restore_order, packages=["pydantic", "numpy"])["head"]
    assert "restore=public.restore_order" in head
    assert '"packages": ["pydantic", "numpy"]' in unescape(head)


def test_browser_routes_reject_conflicting_module_names(monkeypatch):
    from spaday.examples.word_count import words
    from spaday.python_handlers.starlette import browser_routes

    first = Mount(browser=shared)
    first.page(first("button").on("click", shared.select_guest))
    monkeypatch.setattr(words, "__name__", "other.shared")
    monkeypatch.setattr(words.count, "__module__", "other.shared")
    counter = Mount(browser=words)
    counter.page(counter("textarea").on("input", words.count))
    with pytest.raises(ValueError, match="Conflicting browser modules at /shared.py"):
        browser_routes(first, counter)


def test_browser_routes_serve_only_used_modules():
    from starlette.applications import Starlette

    from spaday.examples.word_count import words
    from spaday.python_handlers.starlette import browser_routes

    first = Mount(browser=shared)
    second = Mount(browser=shared)
    counter = Mount(browser=words)
    for mount in (first, second):
        mount.page(mount("button").on("click", shared.select_guest))
    with pytest.raises(ValueError, match="mount.page"):
        browser_routes(counter)
    counter.page(counter("textarea").on("input", words.count))
    assert '"packages": []' in unescape(counter.runtime()["head"])
    routes = browser_routes(first, second, counter)
    assert len(routes) == 2
    with TestClient(Starlette(routes=routes)) as client:
        assert "class Show" in client.get("/shared.py").text
        assert "def count" in client.get("/words.py").text
        assert client.get("/app.py").status_code == 404
        assert client.get("/__init__.py").status_code == 404
    unused = Mount(browser=shared)
    unused.page(element("main"))
    assert browser_routes(unused) == []
    assert "head" not in unused.runtime()


@pytest.fixture
def client():
    with TestClient(create_app(), headers={"Origin": "http://testserver"}) as client:
        yield client


def login(client, tenant="North", write=True):
    tokens = {role: token for token, role in client.app.state.accounts.items()}
    assert client.get("/login/" + tokens[tenant, write]).status_code == 200
    generation = client.get("/identity").json()["generation"]
    client.headers["X-Generation"] = generation
    return generation


def command(client, method="matinee.add_ticket", revision=0, **args):
    return client.post("/command/" + method, headers={"X-Booking-ID": str(uuid4())}, json={"args": args, "revision": revision})


def test_commands_use_the_authenticated_board_and_declared_arguments(client):
    assert command(client).status_code == 403
    with pytest.raises(WebSocketDisconnect), client.websocket_connect("/ws"):
        pass
    login(client, write=False)
    assert command(client).status_code == 403
    assert command(client, "matinee.book", guest="Sam", tickets="1").status_code == 403
    login(client)
    assert client.get("/app.py").status_code == 404
    assert command(client, "matinee.unknown").status_code == 404
    assert command(client, "unknown.add_ticket").status_code == 404
    assert client.post("/command/matinee.add_ticket", content="[").status_code == 415
    assert client.post("/command/matinee.add_ticket", content="[", headers={"content-type": "application/json"}).status_code == 400
    assert command(client, tenant="South").status_code == 422
    assert command(client).status_code == 200
    for body in ({}, {"guest": " "}, {"guest": 123}, {"guest": "Sam", "tickets": 5}):
        assert command(client, "matinee.book", 1, **body).status_code == 422
    assert not client.app.state.bookings
    assert command(client, "matinee.book", guest="Sam", tickets="1").status_code == 409
    assert command(client, "matinee.book", 1, guest="Sam", tickets="1").status_code == 200
    login(client, "South")
    assert command(client, "matinee.book", guest="Sam", tickets="1").status_code == 422
    assert command(client, "matinee.set_tickets", tickets="3").status_code == 200
    assert command(client, "matinee.book", 1, guest="Sam", tickets="3").status_code == 200
    assert client.app.state.bookings == {("North", "matinee"): [("Sam", 1)], ("South", "matinee"): [("Sam", 3)]}


@pytest.mark.parametrize(("tenant", "write"), [("South", True), ("North", False)])
def test_switch_login_revokes_commands_sockets_and_reconnect(client, tenant, write):
    old = login(client)
    url = "/ws?generation=" + old
    with client.websocket_connect(url) as socket:
        assert socket.receive_json()["t"] == "snapshot"
        login(client, tenant, write)
        with pytest.raises(WebSocketDisconnect):
            socket.receive_json()
    with pytest.raises(WebSocketDisconnect), client.websocket_connect(url):
        pass
    client.headers["X-Generation"] = old
    assert command(client).status_code in (403, 409)


def test_cross_origin_and_direct_writes_are_denied(client):
    generation = login(client)
    url = "/ws?generation=" + generation
    with client.websocket_connect(url) as socket:
        snapshot = socket.receive_json()
        socket.send_json({"t": "patch", "id": snapshot["id"], "patch": {"rev": 1, "ops": []}})
        assert socket.receive_json()["t"] == "reject"
    client.headers["Origin"] = "http://testserver:9999"
    assert command(client).status_code == 403
    with pytest.raises(WebSocketDisconnect), client.websocket_connect(url):
        pass


def test_limit_failure_restores_the_whole_order_and_preserves_the_other_show(client):
    login(client)
    state = command(client, "matinee.set_tickets", tickets="5").json()["state"]
    assert state["remaining"] == 1
    assert command(client, "evening.add_ticket").status_code == 200
    first = command(client, revision=1).json()["state"]
    assert first == {"revision": 2, "tickets": 6, "sold": 0, "remaining": 0, "total": 72}
    second = command(client, revision=1)
    assert second.status_code == 422
    assert second.json()["state"] == first
    assert set(second.json()["fields"]) == {"tickets", "remaining", "total"}
    assert command(client, "matinee.set_tickets", 2, tickets="7").json()["state"] == first
    assert command(client, "matinee.remove_ticket", 2).json()["state"]["remaining"] == 1
    assert command(client, "evening.book", 1, guest="Sam", tickets="1").status_code == 200
    assert client.app.state.bookings == {("North", "evening"): [("Sam", 1)]}


def test_booking_and_reset_are_scoped_to_the_show(client):
    login(client)
    assert command(client, "matinee.remove_ticket").status_code == 422
    for name in ("matinee", "evening"):
        assert command(client, f"{name}.set_tickets", tickets="6").status_code == 200
        result = command(client, f"{name}.book", 1, guest="Alex", tickets="6").json()
        assert result["state"] == {"revision": 2, "tickets": 0, "sold": 6, "remaining": 0, "total": 0}
        assert command(client, f"{name}.book", 1, guest="Alex", tickets="6").status_code == 409
        assert command(client, f"{name}.add_ticket", 2).status_code == 422
    assert command(client, "matinee.reset", 1).status_code == 409
    assert command(client, "matinee.reset", 2).json()["state"]["remaining"] == 6
    assert client.app.state.bookings == {("North", "evening"): [("Alex", 6)]}


def test_booking_validates_both_fields_without_leaking_guest_input(client):
    login(client)
    command(client)
    result = command(client, "matinee.book", 1, guest=" ", tickets="1.5")
    assert result.status_code == 422
    assert [issue["path"] for issue in result.json()["issues"]] == [["tickets"], ["guest"]]
    assert all(set(issue) == {"path", "code", "message"} for issue in result.json()["issues"])
    mismatch = command(client, "matinee.book", 1, guest="Alex", tickets="2")
    assert mismatch.status_code == 422
    assert mismatch.json()["state"]["tickets"] == 1
    assert not client.app.state.bookings


def test_receipt_is_private_and_outcome_closes_a_delayed_booking(client):
    login(client)
    command(client)
    payload = {"args": {"tickets": "1", "guest": "Sam"}, "revision": 1}
    headers = {"X-Booking-ID": "first"}
    assert client.post("/command/matinee.book", json=payload, headers=headers).status_code == 200
    receipt = client.post("/outcome/matinee", headers=headers).json()
    assert receipt["booked"] and "Sam" in receipt["message"]
    assert command(client, revision=2).status_code == 200
    payload["revision"] = 3
    payload["args"]["guest"] = "Alex"
    assert client.post("/command/matinee.book", json=payload, headers=headers).status_code == 409
    login(client)
    lookup = client.post("/outcome/matinee", headers=headers).json()
    assert not lookup["booked"] and "this session" in lookup["message"] and "Sam" not in lookup["message"]
    assert client.post("/command/matinee.book", json=payload, headers=headers).status_code == 409
    assert client.app.state.bookings == {("North", "matinee"): [("Sam", 1)]}


def test_passive_listener_cannot_cancel_submit():
    show = HostShow(name="matinee")
    mount = Mount(server={show.book: "matinee.book"})
    with pytest.raises(ValueError, match="passive"):
        mount("form").on("submit", show.book, passive=True, prevent_default=True)


@pytest.mark.parametrize("interruption", ["reset", "resolve"])
def test_booking_interrupted_during_async_validation_cannot_commit(request, monkeypatch, interruption):
    import asyncio
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from spaday.examples.python_handlers import app

    started = Event()
    release = Event()
    validate = app.validate_order

    async def hold_sale(show):
        if show.sold:
            started.set()
            assert await asyncio.to_thread(release.wait, 5)
        validate(show)

    monkeypatch.setattr(app, "validate_order", hold_sale)
    client = request.getfixturevalue("client")
    login(client)
    command(client)
    with ThreadPoolExecutor(max_workers=1) as executor:
        headers = {"X-Booking-ID": "delayed"}
        payload = {"args": {"guest": "Alex", "tickets": "1"}, "revision": 1}
        sale = executor.submit(client.post, "/command/matinee.book", json=payload, headers=headers)
        try:
            assert started.wait(5)
            if interruption == "reset":
                assert command(client, "matinee.reset", 1).status_code == 200
            else:
                assert not client.post("/outcome/matinee", headers=headers).json()["booked"]
        finally:
            release.set()
        assert sale.result().status_code == 409
        assert sale.result().json()["state"]["tickets"] == (0 if interruption == "reset" else 1)
    assert not client.app.state.bookings


def test_adapter_is_opt_in_and_app_has_no_script_bridge(client):
    from spaday.bootstrap import bootstrap
    from spaday.examples.python_handlers import app
    from spaday.python_handlers import runtime

    assert not list(Path(app.__file__).parent.glob("*.js"))
    assert "python.js" not in bootstrap(layout="installed")
    assert "pyscript" not in bootstrap(layout="installed", **runtime())
    login(client)
    html = client.get("/").text
    assert "bridge.js" not in html
    assert "/js/cdn/python.js" in html
    assert "/js/cdn/spaday_browser.py" in html
    assert client.get("/bridge.js").status_code == 404
    assert client.get("/browser.py").status_code == 404
    assert "public.Show.add_ticket" in html
    assert "HostShow" not in html
    assert "class HostShow" not in client.get("/shared.py").text
    assert command(client, "matinee.snapshot").status_code == 404
    assert command(client, "matinee.select_guest").status_code == 404
    assert command(client, "local.add_ticket").status_code == 404


def test_resource_keys_and_endpoints_must_be_unambiguous():
    mount = Mount(server={})
    with pytest.raises(ValueError, match="command URL"):
        mount.resource(element("div"), key="note", source="published")
    mount.resource(element("div"), key="note", source="published", commands="/edit/")
    with pytest.raises(ValueError, match="unique"):
        mount.resource(element("div"), key="note")


def test_snapshot_projects_the_same_labels_for_preview_and_rollback():
    show = Show(sold=4, tickets=2)
    view = show.snapshot()["view"]
    assert view["book"] == "Book 2 tickets"
    assert view["seats"] == ["sold"] * 4 + ["selected"] * 2
    show.tickets = 4
    preview = show.snapshot()["view"]
    assert preview["available"] == 0
    assert preview["book"] == "Book tickets"
    assert preview["at_limit"]
    show.tickets = 2
    assert show.snapshot()["view"] == view


def test_box_office_uses_inline_scoped_styles(client):
    from spaday.examples.python_handlers.styles import BOX_OFFICE, PAGE

    login(client)
    html = client.get("/server").text
    assert "example.css" not in html
    assert PAGE in html and BOX_OFFICE in html
    assert BOX_OFFICE.startswith("@scope (.box-office)")
    assert "body{" not in BOX_OFFICE


def test_model_fields_named_after_expression_methods_use_brackets():
    class Model:
        def snapshot(self):
            return {"to_dict": "a field"}

    note = Mount().model("note", Model())
    assert note["to_dict"].to_dict() == {"expr": "field", "name": "note.to_dict"}


def test_word_counter_registers_live_events_without_an_explicit_resource():
    from spaday.examples.word_count import words

    mount = Mount(browser=words)
    root = mount.page(element("section", mount("textarea").on("input", words.count)))
    tree = json.loads(tree_json(root))
    assert json.loads(tree["props"]["attr:data-python-resource"]["Str"])["key"] == "page"
    assert "public.count" in mount.runtime()["head"]
    assert "attr:data-python" in tree["slots"]["default"][0]["props"]
