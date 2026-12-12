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
from .shared import CAPACITY, DOM, EDITS, PRICE, SHOWS, Show, limit_message, preview, resolve, select_guest, tickets_text

ROOT = Path(__file__).parent
COOKIE = "spaday_box_office"


class HostShow(Show):
    async def book(self, guest):
        if not self.tickets:
            raise ValueError("Choose at least one ticket before booking.")
        if not guest.strip():
            raise ValueError("Enter the guest’s name or use the sample name.")
        await asyncio.sleep(0.15)  # Stand in for asynchronous storage.
        self.sold += self.tickets
        self.tickets = 0
        return guest.strip()

    def reset(self):
        self.sold = self.tickets = 0


COMMANDS = (*EDITS, HostShow.book, HostShow.reset)


class Board(BaseModel):
    matinee: dict
    evening: dict


@dataclass
class Session:
    tenant: str
    write: bool
    generation: str = data_field(default_factory=token_urlsafe)
    sockets: set = data_field(default_factory=set)


def controls(mount, show):
    name = show.name
    tickets = (
        mount("input", name="tickets", inputmode="numeric", autocomplete="off", **{"aria-label": "Tickets", "aria-describedby": f"{name}-hint"})
        .on("focus", SetField(f"{name}Hint", ""))
        .on("input", preview, run="browser")
        .on("change", show.set_tickets)
    )
    return element(
        "section",
        element("header", element("h2", name.title()), element("time", SHOWS[name])),
        element("div", *(element("i") for _ in range(CAPACITY)), class_="seats", **{"aria-hidden": "true"}),
        element(
            "div",
            element("span", element("b").bind("textContent", f"{name}.sold"), " sold"),
            element("span", element("b").bind("textContent", f"{name}.tickets"), " in order"),
            element("span", element("b").bind("textContent", f"{name}.remaining"), " free"),
            class_="legend",
        ),
        element(
            "div",
            element("div", element("strong", "Tickets"), element("small", f"${PRICE} each")),
            element(
                "div",
                mount("button", "−", **{"aria-label": "Remove one ticket"}).on("click", show.remove_ticket),
                tickets,
                mount("button", "+", **{"aria-label": "Add one ticket"}).on("click", show.add_ticket),
                class_="stepper",
            ),
            element("output", **{"aria-label": "Order total"}).bind("textContent", f"{name}.price"),
            class_="order",
        ),
        element("small", id=f"{name}-hint", class_="hint", **{"aria-live": "polite"}).bind("textContent", f"{name}Hint"),
        element(
            "div",
            element("label", "Guest name", **{"for": f"{name}-guest"}),
            mount(RecordPicker(record_id="Sam Lee")).on(RecordPicker.Events.record_selected, select_guest, run="browser"),
            class_="guest",
        ),
        mount(
            "form",
            element("input", name="guest", id=f"{name}-guest", placeholder="Enter a name", autocomplete="off"),
            element("button", "Book tickets", type="submit"),
        ).on("submit", show.book, run="server", prevent_default=True),
        element("p", role="status"),
        mount("button", "Reset show", class_="reset").on("click", show.reset, run="server"),
        id=name,
    )


def page(default):
    shows = [HostShow(name) for name in SHOWS]
    local = Show("local")

    def handlers(methods):
        return {method.__get__(show): f"{show.name}.{method.__name__}" for show in shows for method in methods}

    browser = {**handlers(EDITS), **{fn: fn.__name__ for fn in DOM}, local.add_ticket: "local.add_ticket"}
    mount = Mount(browser=browser, server=handlers(COMMANDS), default=default)
    return element(
        "main",
        element(
            "header",
            element("strong", id="identity"),
            element(
                "nav",
                *(
                    element("a", label, href=url, **{"aria-current": "page" if mode == default else None})
                    for mode, label, url in (("browser", "Browser Python", "/"), ("server", "Server Python", "/server"))
                ),
            ),
        ),
        element("h1", "Box office"),
        element("p", f"Each show has {CAPACITY} seats. Choose tickets, enter a guest name and book. Reset a show to start over."),
        element("div", *(controls(mount, show) for show in shows), id="shared", inert=True),
        element(
            "footer",
            element("span", id="connection"),
            element("span", "Starting browser Python…", id="runtime"),
        ),
        element(
            "details",
            element("summary", "How to test this demo"),
            element(
                "p",
                "Open this page in two tabs. Switch one to Server Python. They share ticket counts at this theatre, but guest names stay in each tab.",
            ),
            element(
                "p",
                f"Try entering {CAPACITY + 1} tickets. The server rejects the order and restores your last quantity. The other show stays unchanged.",
            ),
            element("p", "Browser Python previews edits immediately. Server Python waits for confirmation. The server checks every booking."),
            element("h3", "Offline practice"),
            element("p", "Add a ticket to each practice order. These counts stay in this tab and work offline after Python loads."),
            element(
                "div",
                mount("button", "Add ticket · Native action", id="native").on("click", SetField("native", add(field("native"), 1))),
                element("output").bind("textContent", "native"),
                mount("button", "Add ticket · Browser Python", id="local").on("click", local.add_ticket, run="browser"),
                element("output").bind("textContent", "local"),
                class_="practice",
            ),
        ),
    )


def same_origin(connection):
    scheme = {"wss": "https", "ws": "http"}.get(connection.url.scheme, connection.url.scheme)
    return connection.headers.get("origin") == f"{scheme}://{connection.url.netloc}"


def create_app():
    # The printed links are demo credentials. Each login creates a distinct, revocable session.
    accounts = {token_urlsafe(): role for role in (("North", True), ("North", False), ("South", True))}
    sessions = {}
    bookings = {}
    hub = Hub(key=lambda connection: connection.state.tenant)
    boards = {}
    models = {}
    for tenant in ("North", "South"):
        boards[tenant] = Board(**{name: dict(Show(name).snapshot(), revision=0) for name in SHOWS})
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
        if name not in SHOWS:
            return JSONResponse({"message": "Unknown show"}, 404)
        board = boards[tenant]
        state = getattr(board, name)
        show = HostShow(name, state["sold"], state["tickets"])
        try:
            callback = resolve(show, method, COMMANDS)
        except ValueError:
            return JSONResponse({"message": "Unknown handler"}, 404)
        args = body["args"]
        if not isinstance(args, dict) or set(args) != set(signature(callback).parameters) or not all(isinstance(v, str) for v in args.values()):
            return JSONResponse({"message": "Invalid arguments"}, 422)

        def reject(message, fields, status=422):
            return JSONResponse({"message": message, "fields": fields, "state": getattr(board, name)}, status)

        # Relative edits can use current inventory. An absolute quantity or sale needs the revision the clerk saw.
        conflict = "Another tab changed this order. Check the ticket count and try again."
        if method not in ("add_ticket", "remove_ticket") and body["revision"] != state["revision"]:
            return reject(conflict, [], 409)
        try:
            result = callback(**args)
            if isawaitable(result):
                result = await result
        except ValueError as error:
            return reject(str(error), list(args))
        if current(request) is not session:
            return JSONResponse({"message": "Session changed"}, 409)
        if getattr(board, name) is not state:
            return reject(conflict, [], 409)

        next_state = show.snapshot()
        if show.tickets < 0:
            return reject("This order is already empty. Add a ticket with +.", ["tickets"])
        if next_state["remaining"] < 0:
            message = limit_message(show.tickets, CAPACITY - show.sold)
            return reject(f"{message} Restored {tickets_text(state['tickets'])}.", ["tickets", "remaining", "total"])

        message = ""
        if callback == show.book:
            bookings.setdefault((tenant, name), []).append((result, state["tickets"]))
            message = f"Booked {tickets_text(state['tickets'])} for {result} · ${state['total']}."
        elif callback == show.reset:
            bookings.pop((tenant, name), None)
            message = f"{name.title()} reset. All {CAPACITY} seats are free."
        updated = dict(next_state, revision=state["revision"] + 1)
        setattr(board, name, updated)
        hub.set_shared(models[tenant], board)
        return JSONResponse({"state": updated, "message": message})

    async def tree(request):
        return Response(tree_json(page("server" if request.url.path.startswith("/server/") else "browser")), media_type="application/json")

    async def view(request):
        session = current(request)
        if not session:
            return HTMLResponse("Open a login link from the server terminal.")
        default = "server" if request.url.path == "/server" else "browser"
        html = bootstrap(
            tree_url="/server/tree.json" if default == "server" else "/tree.json",
            title="Box office · Spaday",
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
    app.state.bookings = bookings
    return app
