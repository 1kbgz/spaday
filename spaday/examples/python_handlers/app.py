import asyncio
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field as data_field
from inspect import isawaitable, signature
from json import JSONDecodeError
from pathlib import Path
from secrets import token_urlsafe

from pydantic import BaseModel
from starlette.applications import Starlette
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Mount as StaticMount, Route, WebSocketRoute
from starlette.staticfiles import StaticFiles
from transports import Hub, autosync, ws_endpoint

from spaday import Lifecycle, SetField, Wire, add, element, field
from spaday.bootstrap import bootstrap, bundles_dir, tree_json
from spaday.examples.record_picker.picker import RecordPicker, package

from .bindings import Mount
from .shared import DOM, EDITS, NAMES, Counter, preview, resolve, select_record

ROOT = Path(__file__).parent
COOKIE = "spaday_handlers"


class HostCounter(Counter):
    async def save(self, label):
        if not label.strip():
            raise ValueError("Enter a label")
        await asyncio.sleep(0.15)  # Stand in for asynchronous storage.
        return label.strip()


COMMANDS = (*EDITS, HostCounter.save)


class Board(BaseModel):
    primary: dict
    secondary: dict


@dataclass
class Session:
    tenant: str
    write: bool
    generation: str = data_field(default_factory=token_urlsafe)
    sockets: set = data_field(default_factory=set)


def controls(mount, counter):
    label = element("input", name="label", placeholder="Snapshot label", **{"aria-label": "Snapshot label"})
    reservation = (
        mount("input", name="reserved", inputmode="numeric")
        .on("focus", SetField(f"{counter.name}Hint", ""))
        .on("input", preview, run="browser")
        .on("change", counter.reserve)
    )
    return element(
        "section",
        element("h2", counter.name.title()),
        element("output").bind("textContent", f"{counter.name}.count"),
        mount("button", "Decrement").on("click", counter.decrement),
        mount(RecordPicker(record_id="ops")).on(RecordPicker.Events.record_selected, select_record, run="browser"),
        element("label", "Reserved ", reservation),
        element("small", role="note").bind("textContent", f"{counter.name}Hint"),
        element("span", "Remaining ", element("strong").bind("textContent", f"{counter.name}.remaining")),
        element("span").bind("textContent", f"{counter.name}.availability"),
        mount("form", label, element("button", "Save", type="submit")).on("submit", counter.save, run="server", prevent_default=True),
        element("p", role="status"),
        id=counter.name,
    )


def page(default):
    counters = [HostCounter(name) for name in NAMES]
    local = Counter("local")

    def handlers(methods):
        return {method.__get__(counter): f"{counter.name}.{method.__name__}" for counter in counters for method in methods}

    browser = {**handlers(EDITS), **{fn: fn.__name__ for fn in DOM}, local.decrement: "local.decrement"}
    mount = Mount(browser=browser, server=handlers(COMMANDS), default=default)
    return element(
        "main",
        element("nav", element("a", "Browser Python", href="/"), " / ", element("a", "Server Python", href="/server")),
        element("h1", "Run in the browser" if default == "browser" else "Run on the server"),
        element("strong", id="identity"),
        element(
            "p", element("span", "Starting browser Python…", id="runtime"), " · Connected: ", element("span").bind("textContent", "board.connected")
        ),
        element("p", "Each counter has three units. Decrement uses one. Change Reserved to set units aside. The server checks both together."),
        element("div", *(controls(mount, counter) for counter in counters), id="shared", inert=True),
        element(
            "section",
            element("h2", "Offline comparison"),
            element("output").bind("textContent", "native"),
            mount("button", "Native action", id="native").on("click", SetField("native", add(field("native"), -1))),
            element("output").bind("textContent", "local"),
            mount("button", "Browser Python", id="local").on("click", local.decrement, run="browser"),
        ),
    )


def same_origin(connection):
    scheme = {"wss": "https", "ws": "http"}.get(connection.url.scheme, connection.url.scheme)
    return connection.headers.get("origin") == f"{scheme}://{connection.url.netloc}"


def create_app():
    # The printed links are demo credentials. Each login creates a distinct, revocable session.
    accounts = {token_urlsafe(): role for role in (("North", True), ("North", False), ("South", True))}
    sessions = {}
    saved = {}
    hub = Hub(key=lambda connection: connection.state.tenant)
    boards = {}
    models = {}
    for tenant in ("North", "South"):
        boards[tenant] = Board(**{name: dict(Counter(name).snapshot(), revision=0) for name in NAMES})
        models[tenant] = hub.share(boards[tenant])
        # All sockets are observers. Only a validated host command can change the board.
        hub.subscribe(tenant, models[tenant])

    def current(request):
        return sessions.get(request.cookies.get(COOKIE))

    async def revoke(token):
        session = sessions.pop(token, None)
        if session:
            for socket in tuple(session.sockets):
                with suppress(RuntimeError, OSError):
                    await socket.close(code=4001)

    async def login(request):
        account = accounts.get(request.path_params["token"])
        if account is None:
            return JSONResponse("Unknown login", 403)
        await revoke(request.cookies.get(COOKIE))
        token = token_urlsafe()
        sessions[token] = Session(*account)
        asyncio.get_running_loop().call_later(3600, lambda: asyncio.create_task(revoke(token)))
        response = RedirectResponse("/")
        response.set_cookie(COOKIE, token, httponly=True, samesite="strict", max_age=3600)
        return response

    async def identity(request):
        session = current(request)
        return JSONResponse({"generation": session.generation if session else None}, headers={"Cache-Control": "no-store"})

    connect = ws_endpoint(hub)

    async def socket(websocket):
        session = current(websocket)
        if not session or not same_origin(websocket) or websocket.query_params.get("generation") != session.generation:
            await websocket.close()
            return
        websocket.state.tenant = session.tenant
        session.sockets.add(websocket)
        try:
            await connect(websocket)
        finally:
            session.sockets.discard(websocket)

    async def command(request):
        session = current(request)
        if not session or not session.write or not same_origin(request):
            return JSONResponse({"message": "Editor access required"}, 403)
        if request.headers.get("x-generation") != session.generation:
            return JSONResponse({"message": "Session changed"}, 409)
        if request.headers.get("content-type", "").split(";")[0] != "application/json":
            return JSONResponse({"message": "Expected JSON"}, 415)
        try:
            body = await request.json()
        except (JSONDecodeError, UnicodeDecodeError):
            return JSONResponse({"message": "Expected JSON"}, 400)
        if not isinstance(body, dict) or set(body) != {"args", "revision"} or type(body["revision"]) is not int:
            return JSONResponse({"message": "Invalid command"}, 422)
        if current(request) is not session:
            return JSONResponse({"message": "Session changed"}, 409)

        tenant = session.tenant
        name, _, method = request.path_params["handler"].partition(".")
        if name not in NAMES:
            return JSONResponse({"message": "Unknown counter"}, 404)
        board = boards[tenant]
        state = getattr(board, name)
        counter = HostCounter(name, state["count"], state["reserved"])
        try:
            callback = resolve(counter, method, COMMANDS)
        except ValueError:
            return JSONResponse({"message": "Unknown handler"}, 404)
        args = body["args"]
        if not isinstance(args, dict) or set(args) != set(signature(callback).parameters) or not all(isinstance(v, str) for v in args.values()):
            return JSONResponse({"message": "Invalid arguments"}, 422)

        def reject(message, fields, status=422):
            return JSONResponse({"message": message, "fields": fields, "state": getattr(board, name)}, status)

        # Decrements compose against the latest state. Assignments and saves require the observed revision.
        if method != "decrement" and body["revision"] != state["revision"]:
            return reject("The counter changed. Review it and try again.", [], 409)
        try:
            result = callback(**args)
            if isawaitable(result):
                result = await result
        except ValueError as error:
            return reject(str(error), list(args))
        if current(request) is not session:
            return JSONResponse({"message": "Session changed"}, 409)
        if getattr(board, name) is not state:
            return reject("The counter changed. Review it and try again.", [], 409)

        if callback == counter.save:
            saved[tenant, name, result] = counter.count
            return JSONResponse({"message": f"Saved {result} at {counter.count}", "state": state})
        next_state = counter.snapshot()
        if next_state["remaining"] < 0:
            return reject("No units left for that change. Check the reservation.", ["reserved", "count", "remaining"])
        updated = dict(next_state, revision=state["revision"] + 1)
        setattr(board, name, updated)
        hub.set_shared(models[tenant], board)
        return JSONResponse({"state": updated})

    async def tree(request):
        return Response(tree_json(page("server" if request.url.path.startswith("/server/") else "browser")), media_type="application/json")

    async def view(request):
        session = current(request)
        if not session:
            return HTMLResponse("Open a login link from the server terminal.")
        default = "server" if request.url.path == "/server" else "browser"
        html = bootstrap(
            tree_url="/server/tree.json" if default == "server" else "/tree.json",
            title="Python event handlers",
            packages=[package],
            layout="installed",
            lifecycle=Lifecycle(elements=("record-picker",)),
            wire=Wire(f"/ws?generation={session.generation}", namespace="board", flatten=False, reconnect=True),
            store={"native": 0, "local": 0, "generation": session.generation, "tenant": session.tenant, "write": session.write},
            scripts=["/bridge.js"],
            stylesheets=["/example.css"],
            head="""<script type="module" src="https://pyscript.net/releases/2026.7.2/core.js"></script>
<script type="py" src="/browser.py" config='{"files":{"/shared.py":"./shared.py"}}'></script>""",
        )
        return HTMLResponse(html, headers={"Cache-Control": "no-store"})

    @asynccontextmanager
    async def lifespan(_app):
        task = asyncio.create_task(autosync(hub))
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    routes = [
        Route("/", view),
        Route("/server", view),
        Route("/tree.json", tree),
        Route("/server/tree.json", tree),
        Route("/login/{token}", login),
        Route("/identity", identity),
        WebSocketRoute("/ws", socket),
        Route("/command/{handler}", command, methods=["POST"]),
        StaticMount("/js", StaticFiles(directory=bundles_dir("installed"))),
        StaticMount("/components/record-picker", StaticFiles(directory=package.assets_dir)),
    ]
    for asset in ("bridge.js", "shared.py", "browser.py", "example.css"):

        async def serve_asset(request, asset=asset):
            return FileResponse(ROOT / asset)

        routes.append(Route(f"/{asset}", serve_asset))
    app = Starlette(routes=routes, lifespan=lifespan)
    app.state.accounts = accounts
    app.state.saved = saved
    return app
