import asyncio
from contextlib import asynccontextmanager, suppress
from json import JSONDecodeError
from pathlib import Path
from secrets import token_urlsafe

from pydantic import BaseModel, Field
from starlette.applications import Starlette
from starlette.responses import FileResponse, JSONResponse, RedirectResponse
from starlette.routing import Route, WebSocketRoute
from transports import READ, WRITE, CrdtDocument, CrdtSpec, Hub, autosync, ws_endpoint

from spaday import Lifecycle, SetField, Wire, add, element, field
from spaday.backends.starlette import PageSpec, build_site
from spaday.examples.record_picker.picker import RecordPicker, package

from .bindings import Mount
from .shared import Counter, select_record

ROOT = Path(__file__).parent
NAMES = ("primary", "secondary")
SPEC = CrdtSpec({"kind": "map", "fields": {name: {"kind": "map"} for name in NAMES}})


class Board(BaseModel):
    primary: dict[str, int] = Field(default_factory=dict)
    secondary: dict[str, int] = Field(default_factory=dict)


class HostCounter(Counter):
    async def save(self, label):
        if not label.strip():
            raise ValueError("Enter a label")
        await asyncio.sleep(0.15)  # Stand in for asynchronous storage.
        return label.strip(), self.count


def controls(mount, counter):
    return element(
        "section",
        element("h2", counter.name.title()),
        element("output").bind("textContent", counter.name),
        mount("button", "Decrement").on("click", counter.decrement),
        mount(RecordPicker(record_id="ops")).on(RecordPicker.Events.record_selected, select_record, run="browser"),
        mount(
            "form",
            element("input", name="label", placeholder="Snapshot label", **{"aria-label": "Snapshot label"}),
            element("button", "Save", type="submit"),
        ).on("submit", counter.save, run="server"),
        element("p", role="status"),
        id=counter.name,
    )


def page(default):
    counters = [HostCounter(name) for name in NAMES]
    local = Counter("local")
    browser = {select_record: "select", local.decrement: "local", **{counter.decrement: counter.name for counter in counters}}
    server = {method: f"{counter.name}.{method.__name__}" for counter in counters for method in (counter.decrement, counter.save)}
    mount = Mount(browser=browser, server=server, default=default)
    return element(
        "main",
        element("nav", element("a", "Browser Python", href="/"), " / ", element("a", "Server Python", href="/server")),
        element("h1", "Run in the browser" if default == "browser" else "Run on the server"),
        element("strong", id="identity"),
        element(
            "p", element("span", "Starting browser Python…", id="runtime"), " · Connected: ", element("span").bind("textContent", "board.connected")
        ),
        element("p", "Counters sync across tabs. Choose a record in the browser and save a snapshot on the server."),
        element("div", *(controls(mount, counter) for counter in counters), id="shared"),
        element(
            "section",
            element("h2", "Offline comparison"),
            element("output").bind("textContent", "native"),
            mount("button", "Native action", id="native").on("click", SetField("native", add(field("native"), -1))),
            element("output").bind("textContent", "local"),
            mount("button", "Browser Python", id="local").on("click", local.decrement, run="browser"),
        ),
    )


def create_app():
    # Local demo credentials are printed once by __main__. Both protocols use the same opaque cookie.
    sessions = {token_urlsafe(): role for role in (("North", True), ("North", False), ("South", True))}
    hub = Hub(key=lambda connection: connection.cookies["session"])
    boards = {tenant: hub.share(Board(), crdt_spec=SPEC) for tenant in ("North", "South")}
    saved = {}
    for token, (tenant, write) in sessions.items():
        hub.subscribe(token, boards[tenant], WRITE if write else READ)

    async def login(request):
        token = request.path_params["token"]
        if token not in sessions:
            return JSONResponse("Unknown session", 403)
        response = RedirectResponse("/")
        response.set_cookie("session", token, httponly=True, samesite="strict")
        return response

    async def identity(request):
        tenant, write = sessions.get(request.cookies.get("session"), (None, False))
        return JSONResponse({"tenant": tenant, "write": write}, headers={"Cache-Control": "no-store"})

    connect = ws_endpoint(hub)

    async def socket(websocket):
        if websocket.cookies.get("session") not in sessions:
            await websocket.close()
            return
        await connect(websocket)

    async def command(request):
        tenant, write = sessions.get(request.cookies.get("session"), (None, False))
        if not write:
            return JSONResponse("Editor access required", 403)
        name, _, method = request.path_params["handler"].partition(".")
        if name not in NAMES or method not in ("save", "decrement"):
            return JSONResponse("Unknown handler", 404)
        try:
            body = await request.json()
        except (JSONDecodeError, UnicodeDecodeError):
            return JSONResponse("Expected JSON", 400)
        model = boards[tenant]
        document = CrdtDocument.from_state(SPEC, hub.snapshot_shared(model)["crdt_state"], "host")
        value = document.value
        parts = value[name]
        if method == "decrement" and body == {}:
            counter = HostCounter(name, parts.get("host", 0))
            counter.decrement()
            parts["host"] = counter.count
            hub.mutate_shared_crdt(model, document.diff(value))
            return JSONResponse("")
        if method == "save" and isinstance(body, dict) and set(body) == {"label"} and isinstance(body["label"], str):
            try:
                label, count = await HostCounter(name, sum(parts.values())).save(body["label"])
            except ValueError as error:
                return JSONResponse(str(error), 422)
            saved[tenant, name, label] = count
            return JSONResponse(f"Saved {label} at {count}")
        return JSONResponse("Invalid arguments", 422)

    @asynccontextmanager
    async def lifespan(_app):
        task = asyncio.create_task(autosync(hub))
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    pages = {
        path: PageSpec(
            lambda default=default: page(default),
            title="Python event handlers",
            packages=[package],
            lifecycle=Lifecycle(elements=("record-picker",)),
            wire=Wire("/ws", namespace="board", flatten=False, reconnect=True),
            store={"local": 0, "native": 0},
            scripts=["/bridge.js"],
            stylesheets=["/example.css"],
            head="""<script type="module" src="https://pyscript.net/releases/2026.7.2/core.js"></script>
<script type="py" src="/browser.py" config='{"files":{"/shared.py":"./shared.py"}}'></script>""",
        )
        for path, default in (("/", "browser"), ("/server", "server"))
    }
    routes = [
        Route("/login/{token}", login),
        Route("/identity", identity),
        WebSocketRoute("/ws", socket),
        Route("/command/{handler}", command, methods=["POST"]),
    ]
    for asset in ("bridge.js", "shared.py", "browser.py", "example.css"):

        async def serve_asset(request, asset=asset):
            return FileResponse(ROOT / asset)

        routes.append(Route(f"/{asset}", serve_asset))
    app = Starlette(routes=build_site(pages, layout="installed", routes=routes).all(), lifespan=lifespan)
    app.state.sessions = sessions
    app.state.saved = saved
    return app
