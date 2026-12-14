"""Every example, smoke-tested across the integration ladder — no-HTML ``serve()``, some-HTML ``mount()``
into an existing app, full-custom-HTML ``bootstrap(fragment=…)`` / SSR, and the notebook widgets. Each
test skips if its optional extra is missing (``starlette`` / ``transports`` / ``perspective`` /
``anywidget``). ``cluster`` and ``gateway`` have their own dedicated tests (test_cluster / test_gateway).

The serve/mount examples carry background work (``autosync``/``ticker``); use ``with TestClient(app)`` so
the lifespan actually starts and stops them — exercising startup/shutdown, not just route handlers (and not
leaving unawaited-coroutine warnings)."""

import json

import pytest

pytest.importorskip("starlette", reason="examples need the [examples] extra (starlette)")


def _client(app):
    from starlette.testclient import TestClient

    return TestClient(app)  # used as `with _client(app) as client:` so the lifespan runs


# ── No HTML: serve() owns the whole app ──────────────────────────────────────────────────────────


def test_serve_form_generates_a_bootstrap_page():
    form = pytest.importorskip("spaday.examples.form", reason="needs transports + starlette")
    with _client(form.app) as client:  # runs the background lifespan (autosync)
        page = client.get("/")
        assert page.status_code == 200
        assert "connectStore(" in page.text and "mount(document.body, node, store)" in page.text
        assert client.get("/tree.json").status_code == 200  # the tree is hosted, not hand-built


def test_serve_reactive_generates_a_bootstrap_page():
    reactive = pytest.importorskip("spaday.examples.reactive", reason="needs transports + starlette")
    with _client(reactive.app) as client:
        page = client.get("/")
        assert page.status_code == 200 and "mount(document.body, node, store)" in page.text


def test_keyed_records_example_serves_scoped_actions_and_crud_routes():
    example = pytest.importorskip("spaday.examples.keyed_records", reason="needs transports + starlette")
    from spaday.bootstrap import tree_json

    tree = tree_json(example.build_page)
    assert '"tag": "spa-each"' in tree
    assert '"expr": "item"' in tree
    assert '"expr": "scope"' in tree

    with _client(example.create_app()) as client:
        assert client.get("/").status_code == 200
        added = client.post("/api/channels/stable/records").json()
        assert added["package"]
        toggled = client.post(f"/api/channels/stable/records/{added['id']}")
        assert toggled.status_code == 200
        removed = client.request("DELETE", f"/api/channels/stable/records/{added['id']}", json={"id": added["id"]})
        assert removed.status_code == 200


# ── Some HTML: mount() a wired panel into an existing app ─────────────────────────────────────────


def test_mount_embeds_a_wired_panel_into_an_existing_app():
    embed = pytest.importorskip("spaday.examples.embed", reason="needs transports + starlette")
    with _client(embed.app) as client:  # the host owns the lifespan (autosync) — run it
        home = client.get("/")
        assert home.status_code == 200 and "My existing app" in home.text  # the host's OWN homepage HTML
        assert "/spaday/" in home.text  # which links to the mounted spaday panel
        spa = client.get("/spaday/")  # spaday lives only under the prefix
        assert spa.status_code == 200
        assert "${wsProtocol}//${location.host}/spaday/ws" in spa.text  # the wire URL is prefixed to match the route
        assert client.get("/spaday/tree.json").status_code == 200
    assert any(getattr(r, "path", None) == "/spaday/ws" for r in embed.app.routes)  # supplied route, prefixed


# ── Full custom HTML: the host owns the page; spaday is a fragment / SSR island ────────────────────


def test_fragment_drops_into_a_host_owned_page_with_a_csp_nonce():
    fragment = pytest.importorskip("spaday.examples.fragment", reason="needs starlette")
    with _client(fragment.app) as client:
        home = client.get("/")
        assert home.status_code == 200
        assert "The host owns this page" in home.text  # the host's own full HTML
        assert '<div id="spaday-root"></div>' in home.text  # the host-provided mount node
        assert 'mount(document.querySelector("#spaday-root"), node)' in home.text  # the fragment mounts into it
        assert home.text.count("<!doctype html>") == 1  # ONE document — the host's, not a spaday-generated one
        # the strict-CSP seam: the per-request nonce stamps the script and is allowed by the CSP header
        nonce = home.headers["content-security-policy"].split("'nonce-")[1].split("'")[0]
        assert f'<script type="module" nonce="{nonce}">' in home.text
        assert client.get("/tree.json").status_code == 200  # the host serves spaday's tree itself


def test_ssr_ships_server_rendered_markup_to_hydrate():
    ssr = pytest.importorskip("spaday.examples.ssr", reason="needs starlette")
    assert "background: #0f172a" in ssr.build_tree().to_node()["props"]["style"]["Str"]
    with _client(ssr.app) as client:
        home = client.get("/")
        assert home.status_code == 200
        assert "spaday SSR" in home.text  # the server-rendered content is in the body (view-source paints it)
        assert "hydrate(" in home.text and 'id="tree"' in home.text  # + the tree the browser hydrates onto
        assert 'from "/js/cdn/index.js"' in home.text
        assert client.get("/js/cdn/index.js").status_code == 200


def test_pyodide_example_round_trips_a_transports_edit_into_a_tree_patch():
    pyodide = pytest.importorskip("spaday.examples.pyodide", reason="needs transports")

    snapshot = pyodide.app.start()
    assert snapshot["type"] == "snapshot"
    assert pyodide.authoritative.count == 0

    click = snapshot["tree"]["slots"]["default"][-1]["events"]["click"]
    message = pyodide.app.dispatch({"type": click["event"], "detail": {"id": click["detail"]["fields"]["id"]["value"]}})

    assert pyodide.authoritative.count == 1
    assert message["patch"]["ops"]


# ── Notebook / anywidget: a reusable component builder + a demo wrapper ────────────────────────────


def test_widget_builds_a_component_tree_and_a_widget():
    widget = pytest.importorskip("spaday.examples.widget", reason="needs the [widget] extra (anywidget)")
    assert '"tag": "section"' in json.dumps(widget.build().to_node())  # a real component tree
    assert widget.demo() is not None  # a ready-to-display Widget


def test_devices_builds_a_widget():
    devices = pytest.importorskip("spaday.examples.devices", reason="needs the [widget] extra (anywidget)")
    assert devices.demo() is not None


# ── The omnibus: serve(wire=[…]) — the multi-model page ───────────────────────────────────────────


def test_omnibus_serves_the_namespaced_multi_wire_page():
    main = pytest.importorskip("spaday.examples.__main__", reason="needs the [perspective] extra")
    from spaday.bootstrap import tree_json

    tree = tree_json(main.page)
    assert '"root-class:wa-dark"' in tree and "global.data" in tree  # namespaced declarative tree
    with _client(main.app) as client:  # runs the 3 autosync loops + the ticker
        page = client.get("/")
        assert page.status_code == 200
        assert "connectStore(store, client0" in page.text and '"global"' in page.text  # several namespaced wires
        assert 'src="/components/perspective/cdn/index.js"' in page.text  # external package, not a core bundle
        assert client.get("/tree.json").status_code == 200
        assert "const client3 = client0;" in page.text
        with client.websocket_connect("/ws") as socket:
            snapshots = [socket.receive_json(), socket.receive_json()]
            models = {frame["type"]: frame for frame in snapshots}
            assert "Device" in models and main.global_chart_id in [frame["id"] for frame in snapshots]
            device = models["Device"]
            socket.send_json(
                {
                    "t": "patch",
                    "id": device["id"],
                    "patch": {"rev": 0, "ops": [{"Set": {"path": [{"Key": "name"}], "value": {"Str": "Shared lamp"}}}]},
                }
            )
            reply = socket.receive_json()
            assert reply["t"] == "patch" and reply["id"] == device["id"]
            assert main.global_session.snapshot(device["id"])["value"]["Map"]["name"] == {"Str": "Shared lamp"}
