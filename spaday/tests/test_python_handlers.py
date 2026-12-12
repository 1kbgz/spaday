import json

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from spaday import SetField, element
from spaday.bootstrap import tree_json
from spaday.examples.python_handlers.app import HostCounter, create_app
from spaday.examples.python_handlers.bindings import Mount
from spaday.examples.python_handlers.shared import Counter, resolve


@pytest.mark.parametrize("target", ["browser", "server"])
def test_handler_placement(target):
    counter = HostCounter("primary")
    handlers = {counter.decrement: "primary.decrement"}
    single = Mount(**{target: handlers})
    mixed = Mount(browser=handlers, server=handlers, default=target)
    other = "browser" if target == "server" else "server"
    for mount, options, expected in ((single, {}, target), (mixed, {}, target), (mixed, {"run": other}, other)):
        button = mount("button").on("click", counter.decrement, **options)
        binding = json.loads(json.loads(tree_json(button))["props"]["attr:data-python"]["Str"])["click"]
        assert binding["run"] == expected
        assert binding["name"] == "primary.decrement"
    action = SetField("n", 1)
    assert tree_json(mixed("button").on("click", action)) == tree_json(element("button").on("click", action))


def test_no_implicit_fallback_or_unregistered_receiver():
    counter = HostCounter("primary")
    mount = Mount(browser={counter.decrement: "primary"}, server={counter.save: "primary.save"})
    with pytest.raises(ValueError, match="button.click.*Counter.decrement.*ambiguous"):
        mount("button").on("click", counter.decrement)
    with pytest.raises(ValueError, match="form.submit.*HostCounter.save.*browser"):
        mount("form").on("submit", counter.save, run="browser")
    with pytest.raises(ValueError, match="button.click.*Counter.decrement.*browser"):
        mount("button").on("click", HostCounter("primary").decrement, run="browser")


def test_resolver_calls_only_registered_methods_on_the_selected_receiver():
    def double(self):
        self.count *= 2

    counter = Counter("secondary", -1)
    resolve(counter, "double", (double,))()
    assert counter.count == -2
    with pytest.raises(ValueError, match="Unknown handler"):
        resolve(counter, "snapshot", (double,))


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


def command(client, method="primary.decrement", revision=0, **args):
    return client.post("/command/" + method, json={"args": args, "revision": revision})


def test_commands_use_the_authenticated_board_and_declared_arguments(client):
    assert command(client).status_code == 403
    with pytest.raises(WebSocketDisconnect), client.websocket_connect("/ws"):
        pass
    login(client, write=False)
    assert command(client).status_code == 403
    assert command(client, "primary.save", label="ops").status_code == 403
    login(client)
    assert client.get("/app.py").status_code == 404
    assert command(client, "primary.unknown").status_code == 404
    assert command(client, "unknown.decrement").status_code == 404
    assert client.post("/command/primary.decrement", content="[").status_code == 415
    assert client.post("/command/primary.decrement", content="[", headers={"content-type": "application/json"}).status_code == 400
    assert command(client, tenant="South").status_code == 422
    assert command(client).status_code == 200
    for body in ({}, {"label": " "}, {"label": 123}, {"label": "ops", "count": 5}):
        assert command(client, "primary.save", 1, **body).status_code == 422
    assert not client.app.state.saved
    assert command(client, "primary.save", label="ops").status_code == 409
    assert command(client, "primary.save", 1, label="ops").status_code == 200
    login(client, "South")
    assert command(client, "primary.save", label="ops").status_code == 200
    assert client.app.state.saved == {("North", "primary", "ops"): -1, ("South", "primary", "ops"): 0}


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


def test_limit_failure_restores_the_whole_counter_and_preserves_other_edits(client):
    login(client)
    state = command(client, "primary.reserve", reserved="2").json()["state"]
    assert state["remaining"] == 1
    assert command(client, "secondary.decrement").status_code == 200
    first = command(client, revision=1).json()["state"]
    assert first == {"revision": 2, "reserved": 2, "count": -1, "remaining": 0, "available": False}
    second = command(client, revision=1)
    assert second.status_code == 422
    assert second.json()["state"] == first
    assert set(second.json()["fields"]) == {"reserved", "count", "remaining"}
    assert command(client, "primary.reserve", 2, reserved="4").json()["state"] == first
    assert command(client, "primary.reserve", 2, reserved="0").json()["state"]["remaining"] == 2
    assert command(client, "secondary.save", 1, label="ok").status_code == 200
    assert client.app.state.saved == {("North", "secondary", "ok"): -1}
