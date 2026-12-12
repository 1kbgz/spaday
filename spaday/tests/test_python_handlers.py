import json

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
    show = HostShow("matinee")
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


def test_no_implicit_fallback_or_unregistered_receiver():
    show = HostShow("matinee")
    mount = Mount(browser={show.add_ticket: "matinee"}, server={show.book: "matinee.book"})
    with pytest.raises(ValueError, match="button.click.*Show.add_ticket.*ambiguous"):
        mount("button").on("click", show.add_ticket)
    with pytest.raises(ValueError, match="form.submit.*HostShow.book.*browser"):
        mount("form").on("submit", show.book, run="browser")
    with pytest.raises(ValueError, match="button.click.*Show.add_ticket.*browser"):
        mount("button").on("click", HostShow("matinee").add_ticket, run="browser")


def test_resolver_calls_only_registered_methods_on_the_selected_receiver():
    def double(self):
        self.tickets *= 2

    show = Show("evening", tickets=1)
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
    return client.post("/command/" + method, json={"args": args, "revision": revision})


def test_commands_use_the_authenticated_board_and_declared_arguments(client):
    assert command(client).status_code == 403
    with pytest.raises(WebSocketDisconnect), client.websocket_connect("/ws"):
        pass
    login(client, write=False)
    assert command(client).status_code == 403
    assert command(client, "matinee.book", guest="Sam").status_code == 403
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
    assert command(client, "matinee.book", guest="Sam").status_code == 409
    assert command(client, "matinee.book", 1, guest="Sam").status_code == 200
    login(client, "South")
    assert command(client, "matinee.book", guest="Sam").status_code == 422
    assert command(client, "matinee.set_tickets", tickets="3").status_code == 200
    assert command(client, "matinee.book", 1, guest="Sam").status_code == 200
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
    assert command(client, "evening.book", 1, guest="Sam").status_code == 200
    assert client.app.state.bookings == {("North", "evening"): [("Sam", 1)]}


def test_booking_and_reset_are_scoped_to_the_show(client):
    login(client)
    assert command(client, "matinee.remove_ticket").status_code == 422
    for name in ("matinee", "evening"):
        assert command(client, f"{name}.set_tickets", tickets="6").status_code == 200
        result = command(client, f"{name}.book", 1, guest="Alex").json()
        assert result["state"] == {"revision": 2, "tickets": 0, "sold": 6, "remaining": 0, "total": 0}
        assert command(client, f"{name}.book", 1, guest="Alex").status_code == 409
        assert command(client, f"{name}.add_ticket", 2).status_code == 422
    assert command(client, "matinee.reset", 1).status_code == 409
    assert command(client, "matinee.reset", 2).json()["state"]["remaining"] == 6
    assert client.app.state.bookings == {("North", "evening"): [("Alex", 6)]}
