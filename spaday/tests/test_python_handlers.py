import json

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from spaday import SetField, element
from spaday.bootstrap import tree_json
from spaday.examples.python_handlers.app import HostCounter, create_app
from spaday.examples.python_handlers.bindings import Mount


@pytest.mark.parametrize("target", ["browser", "server"])
def test_handler_placement(target):
    counter = HostCounter("primary")
    handlers = {counter.decrement: "primary.decrement"}
    single = Mount(**{target: handlers})
    mixed = Mount(browser=handlers, server=handlers, default=target)
    other = "browser" if target == "server" else "server"
    for mount, options, expected in ((single, {}, target), (mixed, {}, target), (mixed, {"run": other}, other)):
        button = mount("button").on("click", counter.decrement, **options)
        props = json.loads(tree_json(button))["props"]
        assert props["attr:data-run"]["Str"] == expected
        assert props["attr:data-handler"]["Str"] == "primary.decrement"
    action = SetField("n", 1)
    assert tree_json(mixed("button").on("click", action)) == tree_json(element("button").on("click", action))


def test_no_implicit_fallback_or_unregistered_receiver():
    counter = HostCounter("primary")
    mount = Mount(browser={counter.decrement: "primary"}, server={counter.save: "primary.save"})
    with pytest.raises(ValueError, match="button.click.*Counter.decrement.*ambiguous"):
        mount("button").on("click", counter.decrement)
    with pytest.raises(ValueError, match="form.submit.*HostCounter.save.*browser"):
        mount(element("form")).on("submit", counter.save, run="browser")
    with pytest.raises(ValueError, match="button.click.*Counter.decrement.*browser"):
        mount("button").on("click", HostCounter("primary").decrement, run="browser")


def test_commands_use_the_authenticated_board_and_declared_arguments():
    app = create_app()
    tokens = {role: token for token, role in app.state.sessions.items()}
    with TestClient(app) as client:
        decrement = "/command/primary.decrement"
        save = "/command/primary.save"
        assert client.post(decrement, json={}).status_code == 403
        with pytest.raises(WebSocketDisconnect), client.websocket_connect("/ws"):
            pass
        client.get("/login/" + tokens["North", False])
        assert client.post(decrement, json={}).status_code == 403
        assert client.post(save, json={"label": "ops"}).status_code == 403
        client.get("/login/" + tokens["North", True])
        assert client.get("/app.py").status_code == 404
        assert client.post("/command/primary.unknown", json={}).status_code == 404
        assert client.post("/command/unknown.decrement", json={}).status_code == 404
        assert client.post(decrement, content="[").status_code == 400
        assert client.post(decrement, json={"tenant": "South"}).status_code == 422
        assert client.post(decrement, json={}).status_code == 200
        for body in ({}, {"label": " "}, {"label": 123}, {"label": "ops", "count": 5}):
            assert client.post(save, json=body).status_code == 422
        assert not app.state.saved
        assert client.post(save, json={"label": "ops"}).status_code == 200
        client.get("/login/" + tokens["South", True])
        assert client.post(save, json={"label": "ops"}).status_code == 200
        assert app.state.saved == {("North", "primary", "ops"): -1, ("South", "primary", "ops"): 0}
