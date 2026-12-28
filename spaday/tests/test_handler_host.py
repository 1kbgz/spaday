import asyncio
import json
import subprocess
import sys
from types import SimpleNamespace

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from spaday import element
from spaday.bootstrap import tree_json
from spaday.python_handlers import Mount, Reject, Shared
from spaday.python_handlers.starlette import Host


class Note:
    title = "Untitled"

    def rename(self, title):
        self.title = title
        if not title:
            raise Reject(title="Title required")
        return "private result"

    def snapshot(self):
        return {"title": self.title}


def note_host(current, validate=None, **hooks):
    notes = Shared({"note": Note()}, owner=lambda session: session.team, write=lambda session: session.editor, validate=validate)
    mount = Mount()
    note = notes.bind(mount, "note")
    root = element("article", mount("input", name="title").draft().on("change", note.rename))
    mount.page(root)
    return Host(mount, current=current, **hooks)


@pytest.fixture
def client():
    sessions = {
        name: SimpleNamespace(team=team, editor=editor, generation=name)
        for name, team, editor in (("writer", "one", True), ("reader", "one", False), ("other", "two", True))
    }
    host = note_host(lambda connection: sessions.get(connection.headers.get("user")))
    app = Starlette(routes=host.routes, lifespan=host.lifespan)
    with TestClient(app, headers={"Origin": "http://testserver", "user": "writer", "X-Generation": "writer"}) as client:
        yield client


def rename(client, title, revision=0, **headers):
    return client.post("/command/note.rename", json={"args": {"title": title}, "revision": revision}, headers=headers)


def test_host_serves_commands_without_application_callbacks(client):
    assert client.get("/identity").json() == {"generation": "writer"}
    assert rename(client, "First").json()["state"] == {"title": "First", "revision": 1}
    conflict = rename(client, "Stale")
    assert conflict.status_code == 409
    assert conflict.json()["state"] == {"title": "First", "revision": 1}
    rejected = rename(client, "", 1)
    assert rejected.status_code == 422
    assert rejected.json()["state"] == conflict.json()["state"]
    assert rejected.json()["fields"] == ["title"]
    assert rejected.json()["issues"] == [{"path": ["title"], "code": "rejected", "message": "Title required"}]
    assert rename(client, "Second", 1).status_code == 200


def test_first_subscription_includes_earlier_commands_and_only_public_state(client):
    assert rename(client, "First").status_code == 200
    with client.websocket_connect("/ws?generation=reader", headers={"user": "reader"}) as ws:
        first = ws.receive_json()
        assert first["value"]["Map"]["note"]["Map"] == {"title": {"Str": "First"}, "revision": {"Int": 1}}
        response = rename(client, "Second", 1)
        assert "private result" not in response.text
        patch = ws.receive_json()
        assert patch["t"] == "patch" and "Second" in str(patch) and "private result" not in str(patch)
    with client.websocket_connect("/ws?generation=other", headers={"user": "other"}) as ws:
        assert ws.receive_json()["value"]["Map"]["note"]["Map"] == {"title": {"Str": "Untitled"}, "revision": {"Int": 0}}


def test_host_rejects_invalid_identity_and_cross_origin(client):
    for headers in ({"user": "reader", "X-Generation": "reader"}, {"user": "missing"}, {"Origin": "https://other.test"}):
        assert rename(client, "Denied", **headers).status_code == 403
    assert rename(client, "Denied", **{"X-Generation": "old"}).status_code == 409
    with pytest.raises(WebSocketDisconnect), client.websocket_connect("/ws?generation=other"):
        pass
    assert rename(client, "Allowed").status_code == 200


@pytest.mark.parametrize("payload", [[], {"args": {}}, {"args": {"title": "new"}, "revision": False}, {"revision": 0, "args": {}, "owner": "two"}])
def test_invalid_command_envelopes_do_not_change_the_revision(client, payload):
    response = client.post("/command/note.rename", json=payload)
    assert response.status_code == 422 and response.json() == {"message": "Invalid command"}
    assert rename(client, "Valid").json()["state"] == {"title": "Valid", "revision": 1}


@pytest.mark.parametrize("deny_at", ["start", "commit"])
def test_guard_can_cancel_a_command_before_or_after_validation(deny_at):
    user = SimpleNamespace(team="one", editor=True, generation="writer")
    events = []

    async def validate(note):
        events.append("validate")
        await asyncio.sleep(0)

    def allowed(command):
        events.append("check")
        return deny_at == "commit" and "validate" not in events

    host = note_host(lambda request: user, validate=validate, guard=allowed, committed=lambda command, result: events.append("commit"))
    app = Starlette(routes=host.routes)
    with TestClient(app, headers={"Origin": "http://testserver", "X-Generation": "writer"}) as client:
        response = rename(client, "Unpublished")
    assert response.status_code == 409
    assert response.json()["state"] == {"title": "Untitled", "revision": 0}
    assert events == (["check"] if deny_at == "start" else ["check", "validate", "check"])


def test_closing_one_tab_keeps_the_other_subscribed(client):
    with client.websocket_connect("/ws?generation=writer") as first:
        first.receive_json()
        with client.websocket_connect("/ws?generation=writer") as second:
            second.receive_json()
            assert rename(client, "Shared").status_code == 200
            assert "Shared" in str(first.receive_json())
            assert "Shared" in str(second.receive_json())
        assert rename(client, "Later", 1).status_code == 200
        assert "Later" in str(first.receive_json())


def test_login_change_while_reading_a_command_discloses_no_state():
    user = SimpleNamespace(team="one", editor=True, generation="writer")
    replacement = SimpleNamespace(team="two", editor=True, generation="other")
    sessions = iter((user, replacement))
    host = note_host(lambda request: next(sessions))
    with TestClient(Starlette(routes=host.routes), headers={"Origin": "http://testserver", "X-Generation": "writer"}) as client:
        response = rename(client, "Private")
    assert response.status_code == 409
    assert response.json() == {"message": "Session changed"}
    assert host.shared.snapshot(user, "note") == host.shared.snapshot(replacement, "note") == {"title": "Untitled", "revision": 0}


def test_rotating_generation_during_validation_discards_the_command():
    user = SimpleNamespace(team="one", editor=True, generation="old")
    receipts = []

    async def rotate(note):
        await asyncio.sleep(0)
        user.generation = "new"

    host = note_host(lambda request: user, validate=rotate, committed=lambda command, result: receipts.append(result))
    app = Starlette(routes=host.routes, lifespan=host.lifespan)
    with TestClient(app, headers={"Origin": "http://testserver", "X-Generation": "old"}) as client:
        response = rename(client, "private draft")
        assert response.status_code == 409 and "state" not in response.json()
        assert host.shared.snapshot(user, "note") == {"title": "Untitled", "revision": 0}
        assert not receipts


def test_host_rejects_async_receipt_hook_before_a_commit():
    async def save(command, result):
        return "saved"

    with pytest.raises(TypeError, match="synchronous"):
        note_host(lambda request: None, committed=save)


def test_core_handlers_keep_server_dependencies_optional():
    code = "import sys, spaday.python_handlers; assert 'starlette' not in sys.modules and 'transports' not in sys.modules"
    subprocess.run([sys.executable, "-c", code], check=True)


def collection(*keys):
    return Shared({key: Note() for key in keys}, owner=lambda session: session.team, write=lambda session: session.editor)


def config(node, name):
    return json.loads(node["props"]["attr:data-python-" + name]["Str"])


def test_single_shared_model_wires_page_and_session_without_paths():
    mount = Mount()
    notes = collection("note")
    note = notes.bind(mount, "note")
    panel = element("article", mount("input", name="title").draft().on("change", note.rename))
    root = mount.page(panel)
    tree = json.loads(tree_json(root))
    assert config(tree, "mount") == {"identity": "/identity", "connected": "board.connected"}
    resource = config(tree, "resource")
    assert (resource["key"], resource["source"], resource["commands"]) == ("note", "board.note", "/command/")
    assert mount.command_target("note.rename") == ("note", Note.rename)
    session = SimpleNamespace(generation="abc")
    host = Host(mount, current=lambda request: session)
    assert host.shared is notes
    assert mount.status(note).message.to_dict() == {"expr": "field", "name": "noteStatus.message"}
    assert Host.connected.to_dict() == {"expr": "field", "name": "board.connected"}
    store = {"custom": 7}
    html = host.bootstrap(session, page=root, tree="inline", layout="installed", store=store)
    assert store == {"custom": 7}
    assert "/js/cdn/python.js" in html
    assert "/ws?generation=abc" in html
    assert '"generation":"abc"' in html.replace(" ", "")
    assert '"custom":7' in html.replace(" ", "")


def test_multiple_model_panels_have_independent_wiring_and_custom_messages():
    notes = collection("left", "right")
    mount = Mount()
    panels = []
    for name in ("left", "right"):
        note = notes.bind(mount, name)
        panel = element("article", mount("input", name="title").draft().on("change", note.rename))
        panels.append(mount.resource(panel, note, changed="Check the title."))
    tree = json.loads(tree_json(mount.page(element("main", *panels))))
    assert "attr:data-python-resource" not in tree["props"]
    for key, panel in zip(("left", "right"), tree["slots"]["default"], strict=True):
        resource = config(panel, "resource")
        assert resource["changed"] == "Check the title."
        assert resource["source"] == "board." + key
        assert mount.command_key(key + ".rename") == key


def test_explicit_wiring_keeps_custom_endpoints_and_no_implicit_identity():
    notes = collection("note")
    mount = Mount()
    note = notes.bind(mount, "note")
    panel = element("article", mount("button").on("click", note.rename))
    mount.resource(panel, key="note", source="published", commands="/edit/")
    tree = json.loads(tree_json(mount.page(panel)))
    assert config(tree, "mount") == {"identity": None, "connected": None}
    assert config(tree, "resource")["source"] == "published"
    assert config(tree, "resource")["commands"] == "/edit/"
    assert Host(mount, notes, current=lambda request: None).shared is notes


def test_ambiguous_or_foreign_model_references_fail_during_page_construction():
    notes = collection("left", "right")
    mount = Mount()
    left = notes.bind(mount, "left")
    right = notes.bind(mount, "right")
    with pytest.raises(ValueError, match="resource"):
        mount.page(element("main", mount("button").on("click", left.rename), mount("button").on("click", right.rename)))
    with pytest.raises(ValueError, match="mount"):
        Mount().resource(element("article"), left)
    with pytest.raises(ValueError, match="model"):
        mount.resource(element("article"), left.title)
    with pytest.raises(ValueError, match="key"):
        mount.resource(element("article"), left, key="right")
    with pytest.raises(ValueError, match="collection"):
        Host(mount, collection("left", "right"), current=lambda request: None)


def test_local_model_panel_stays_local_with_a_shared_sibling():
    from spaday.examples.python_handlers import shared

    mount = Mount(browser=shared)
    note = collection("note").bind(mount, "note")
    local = mount.model("practice", shared.Show())
    panel = mount.resource(element("article", mount("button").on("click", note.rename, run="server")), note)
    practice = mount.resource(element("aside", mount("button").on("click", local.add_ticket)), local)
    tree = json.loads(tree_json(mount.page(element("main", panel, practice))))
    assert config(tree["slots"]["default"][1], "resource")["source"] is None
    with pytest.raises(ValueError, match="Unknown handler"):
        mount.resolve("practice.add_ticket", shared.Show())


@pytest.mark.parametrize("key", ["connected", "board", "generation", "python"])
def test_inferred_resource_cannot_overwrite_runtime_state(key):
    mount = Mount()
    collection(key).bind(mount, key)
    with pytest.raises(ValueError, match="shared runtime"):
        mount.page(element("article"))


def test_model_resource_respects_custom_transport_and_identity_paths():
    mount = Mount()
    note = collection("note").bind(mount, "note")
    panel = mount.resource(element("section"), note, source="mine.note", commands="/custom/")
    root = mount.page(panel, identity="/me", connected="mine.connected")
    tree = json.loads(tree_json(root))
    assert config(tree, "mount") == {"identity": "/me", "connected": "mine.connected"}
    assert config(tree, "resource")["source"] == "mine.note"
    assert config(tree, "resource")["commands"] == "/custom/"


@pytest.mark.parametrize("explicit", [True, False])
def test_rebuilding_a_page_cannot_replace_the_host_commands(explicit):
    mount = Mount()
    notes = collection("note")
    note = notes.bind(mount, "note")
    panel = element("article", mount("input").on("change", note.rename))
    if explicit:
        mount.resource(panel, key="note", source="published", commands="/edit/")
    mount.page(panel)
    with pytest.raises(ValueError, match="new Mount"):
        mount.page(element("article"))
    assert mount.command_target("note.rename") == ("note", Note.rename)


def test_explicit_status_collision_never_registers_a_command():
    mount = Mount()
    note = collection("note").bind(mount, "note")
    editor = mount.resource(mount("input").on("change", note.rename), key="note", source="published", commands="/edit/")
    other = mount.resource(element("aside"), key="noteStatus")
    with pytest.raises(ValueError, match="noteStatus"):
        mount.page(element("main", editor, other))
    with pytest.raises(ValueError, match="new Mount"):
        mount.page(editor)
    with pytest.raises(ValueError, match="new Mount"):
        Host(mount, current=lambda request: None)
    with pytest.raises(ValueError, match="Unknown handler"):
        mount.resolve("note.rename", Note())


def test_alternate_view_must_use_the_same_collection_and_registered_methods():
    host = note_host(lambda request: None)
    with pytest.raises(ValueError, match="mount.page"):
        host.runtime(Mount())

    def view(notes, handler):
        mount = Mount()
        note = notes.bind(mount, "note")
        mount.page(element("article", mount("button").on("click", handler(note))))
        return mount

    matching = view(host.shared, lambda note: note.rename)
    assert host.runtime(matching) == matching.runtime()
    with pytest.raises(ValueError, match="collection"):
        host.runtime(view(collection("note"), lambda note: note.rename))
    with pytest.raises(ValueError, match="note.snapshot"):
        host.runtime(view(host.shared, lambda note: note.snapshot))
    with pytest.raises(ValueError, match="Unknown handler"):
        host.mount.resolve("note.snapshot", Note())

    failed = Mount()
    host.shared.bind(failed, "note")
    with pytest.raises(ValueError, match="Different receivers"):
        failed.page(failed("input").on("change", Note().rename))
    with pytest.raises(ValueError, match="new Mount"):
        host.runtime(failed)


def test_failed_page_cannot_reuse_partially_inferred_wiring():
    mount = Mount()
    note = collection("note").bind(mount, "note")
    wrong = mount("input").on("change", Note().rename)
    with pytest.raises(ValueError, match="Different receivers"):
        mount.page(element("article", wrong))
    with pytest.raises(ValueError, match="new Mount"):
        mount.page(element("article", mount("input").on("change", note.rename)))
    with pytest.raises(ValueError, match="Unknown handler"):
        mount.resolve("note.rename", Note())


def test_live_styles_keep_last_successful_edit_and_require_current_login(tmp_path, caplog):
    path = tmp_path / "styles.py"
    # A save between importing the module and starting the watcher must still be noticed.
    path.write_text('PAGE = "body{margin:0}"\nPANEL = ".panel{color:blue}"')
    styles = SimpleNamespace(__file__=str(path), __name__="styles", __package__="", PAGE="body{margin:0}", PANEL=".panel{color:red}")
    session = SimpleNamespace(generation="first")
    host = note_host(lambda request: session)
    host.use_styles(styles, "PAGE", "PANEL", watch=True)
    html = host.bootstrap(session, tree_url="/tree.json", nonce="testnonce")
    assert '<script nonce="testnonce">' in html and "/_spaday/styles" in html
    headers = {"X-Generation": "first"}
    with TestClient(Starlette(routes=host.routes)) as client:

        def poll():
            return client.get("/_spaday/styles", headers=headers)

        assert client.get("/_spaday/styles").status_code == 403
        original = poll()
        assert original.json() == [styles.PAGE, ".panel{color:blue}"]
        headers["If-None-Match"] = original.headers["etag"]
        assert poll().status_code == 304
        path.write_text("from missing_spaday_styles import PAGE")
        assert poll().status_code == 304
        assert "missing_spaday_styles" in caplog.text
        for invalid in (
            'PAGE = "body{margin:0}"',
            'PAGE = "x"\nPANEL = 42',
            'PAGE = "x"\nPANEL = "</STYLE>"',
            'PAGE = "x"\nPANEL = "\\ud800"',
            "raise SystemExit(1)",
        ):
            path.write_text(invalid)
            assert poll().status_code == 304
            assert ".panel{color:blue}" in host.bootstrap(session, tree_url="/tree.json")
        path.write_text('PAGE = "body{margin:0}"\nPANEL = ".panel{color:tan}"')
        updated = poll()
        assert updated.json() == [styles.PAGE, ".panel{color:tan}"]
        assert updated.headers["etag"] != original.headers["etag"]
        assert ".panel{color:tan}" in host.bootstrap(session, tree_url="/tree.json")
        assert styles.PANEL == ".panel{color:red}"
        caplog.clear()
        path.unlink()
        assert poll().json() == poll().json() == updated.json()
        assert len(caplog.records) == 1 and "styles.py" in caplog.text
        path.write_text('PAGE = "body{margin:0}"\nPANEL = ".panel{color:green}"')
        assert poll().json() == [styles.PAGE, ".panel{color:green}"]
        session.generation = "second"
        assert poll().status_code == 403
        session = None
        assert poll().status_code == 403


def test_static_styles_do_not_install_a_watcher():
    session = SimpleNamespace(generation="first")
    host = note_host(lambda request: session)
    host.use_styles(SimpleNamespace(PAGE="body{margin:0}"), "PAGE")
    with pytest.raises(ValueError, match="one call"):
        host.use_styles(SimpleNamespace(PAGE=""), "PAGE", watch=True)
    html = host.bootstrap(session, tree_url="/tree.json", styles=["p{margin:0}"])
    assert "<style>body{margin:0}</style>" in html and "<style>p{margin:0}</style>" in html
    assert "/_spaday/styles" not in html
    with TestClient(Starlette(routes=host.routes)) as client:
        assert client.get("/_spaday/styles").status_code == 404


@pytest.mark.parametrize("watch", [False, True])
def test_host_styles_preserve_runtime_and_page_head(tmp_path, watch):
    path = tmp_path / "styles.py"
    path.write_text('PAGE = "p{color:red}"')
    module = SimpleNamespace(__file__=str(path), __name__="styles", __package__="", PAGE="p{color:red}")
    session = SimpleNamespace(generation="first")
    host = note_host(lambda request: session)
    host.use_styles(module, "PAGE", watch=watch)
    runtime = {"head": '<script type="py">pass</script>'}
    extra = '<meta name="theme-color" content="red">'
    html = host.bootstrap(session, runtime=runtime, styles=["p{color:blue}"], head=extra, nonce="xyz")
    assert html.index("p{color:blue}") < html.index(module.PAGE) < html.index(runtime["head"]) < html.index(extra)
    assert ("data-spaday-live-styles=" in html) == watch
    assert html.count('nonce="xyz"') >= 2
