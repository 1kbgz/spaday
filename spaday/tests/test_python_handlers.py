import json
from uuid import uuid4

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from spaday import SetField, element
from spaday.bootstrap import tree_json
from spaday.examples.python_handlers.app import HostShow, create_app
from spaday.examples.python_handlers.bindings import Mount
from spaday.examples.python_handlers.shared import Show, resolve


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


def test_no_implicit_fallback_or_unregistered_receiver():
    show = HostShow(name="matinee")
    mount = Mount(browser={show.add_ticket: "matinee"}, server={show.book: "matinee.book"})
    with pytest.raises(ValueError, match="button.click.*Show.add_ticket.*ambiguous"):
        mount("button").on("click", show.add_ticket)
    with pytest.raises(ValueError, match="form.submit.*HostShow.book.*browser"):
        mount("form").on("submit", show.book, run="browser")
    with pytest.raises(ValueError, match="button.click.*Show.add_ticket.*browser"):
        mount("button").on("click", HostShow(name="matinee").add_ticket, run="browser")


def test_resolver_calls_only_registered_methods_on_the_selected_receiver():
    def double(self):
        self.tickets *= 2

    show = Show(name="evening", tickets=1)
    resolve(show, "double", (double,))()
    assert show.tickets == 2
    with pytest.raises(ValueError, match="Unknown handler"):
        resolve(show, "snapshot", (double,))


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
    assert not client.post("/outcome/matinee", headers=headers).json()["booked"]
    assert client.post("/command/matinee.book", json=payload, headers=headers).status_code == 409
    assert client.app.state.bookings == {("North", "matinee"): [("Sam", 1)]}


def test_passive_listener_cannot_cancel_submit():
    show = HostShow(name="matinee")
    mount = Mount(server={show.book: "matinee.book"})
    with pytest.raises(ValueError, match="passive"):
        mount("form").on("submit", show.book, passive=True, prevent_default=True)


def test_peer_reset_during_async_validation_prevents_a_stale_commit(client, monkeypatch):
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
    login(client)
    command(client)
    with ThreadPoolExecutor(max_workers=1) as executor:
        sale = executor.submit(command, client, "matinee.book", 1, guest="Alex", tickets="1")
        try:
            assert started.wait(5)
            assert command(client, "matinee.reset", 1).status_code == 200
        finally:
            release.set()
        assert sale.result().status_code == 409
    assert not client.app.state.bookings


def test_adapter_is_opt_in_and_app_has_no_script_bridge(client):
    from spaday.bootstrap import bootstrap
    from spaday.examples.python_handlers import app
    from spaday.python_handlers import runtime

    assert not list(app.ROOT.glob("*.js"))
    assert "python.js" not in bootstrap(layout="installed")
    assert "pyscript" not in bootstrap(layout="installed", **runtime())
    login(client)
    html = client.get("/").text
    assert "bridge.js" not in html
    assert "/js/cdn/python.js" in html
    assert "/js/cdn/spaday_browser.py" in html
    assert client.get("/bridge.js").status_code == 404


def test_resource_keys_and_endpoints_must_be_unambiguous():
    mount = Mount(server={})
    with pytest.raises(ValueError, match="command URL"):
        mount.resource(element("div"), key="note", source="published")
    mount.resource(element("div"), key="note", source="published", commands="/edit/")
    with pytest.raises(ValueError, match="unique"):
        mount.resource(element("div"), key="note")


def test_snapshot_projects_the_same_labels_for_preview_and_rollback():
    show = Show(name="matinee", sold=4, tickets=2)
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
