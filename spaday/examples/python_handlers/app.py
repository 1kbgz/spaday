import asyncio
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field as data_field
from inspect import isawaitable, signature
from json import JSONDecodeError
from pathlib import Path
from secrets import token_urlsafe

from pydantic import BaseModel, Field, ValidationError
from starlette.applications import Starlette
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Mount as StaticMount, Route, WebSocketRoute
from starlette.staticfiles import StaticFiles
from transports import Hub, autosync, ws_endpoint

from spaday import SetField, Wire, add, any_, concat, cond, element, eq, field, not_
from spaday.bootstrap import bootstrap, bundles_dir, tree_json
from spaday.examples.record_picker.picker import RecordPicker, package
from spaday.python_handlers import Mount, Outcome, runtime

from .shared import CAPACITY, DOM, EDITS, PRICE, RELATIVE, SHOWS, Show, TicketCount, limit_message, preview, resolve, select_guest, tickets_text
from .styles import BOX_OFFICE, PAGE, THEME

ROOT = Path(__file__).parent
COOKIE = "spaday_box_office"


class Booking(BaseModel, extra="forbid", str_strip_whitespace=True):
    tickets: TicketCount = Field(gt=0)
    guest: str = Field(min_length=1)


class Reject(Exception):
    def __init__(self, **fields):
        self.issues = [{"path": [field], "code": "rejected", "message": message} for field, message in fields.items()]


def validate_order(show):
    if show.sold + show.tickets > CAPACITY:
        raise Reject(tickets=limit_message(show.tickets, CAPACITY - show.sold))


def issues_for(error):
    if isinstance(error, Reject):
        return error.issues
    issues = []
    for issue in error.errors():
        path = list(issue["loc"]) or ["tickets"]
        if path == ["guest"]:
            message = "Enter the guest’s name or use the sample name."
        elif issue["type"] == "greater_than":
            message = "Choose at least one ticket before booking."
        elif issue["type"] == "greater_than_equal":
            message = "This order is already empty. Add a ticket with +."
        else:
            message = "Enter a whole number of tickets."
        issues.append({"path": path, "code": issue["type"], "message": message})
    return issues


class HostShow(Show):
    async def book(self, guest, tickets):
        order = Booking(guest=guest, tickets=tickets)
        if order.tickets != self.tickets:
            raise Reject(tickets="The order changed. Check the ticket count before booking.")
        await asyncio.sleep(0.15)  # Simulate a read-only availability check.
        self.sold += order.tickets
        self.tickets = 0
        return order.guest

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
    receipts: dict = data_field(default_factory=dict)


def controls(mount, show):
    name = show.name
    locked = field(f"{name}.locked")
    full = field(f"{name}.view.full")
    editing = field(f"{name}.editing")
    hint = f"{name}Hint"
    receipt = Outcome(
        f"/outcome/{name}", "X-Booking-ID", "booking", success="booked", unknown="Booking not confirmed. Reconnect and reload to check the sale."
    )
    tickets = (
        mount("input", name="tickets", inputmode="numeric", autocomplete="off", **{"aria-label": "Tickets", "aria-describedby": f"{name}-hint"})
        .draft(select=True)
        .compute("disabled", any_(locked, full))
        .on("focus", SetField(hint, ""))
        .on("input", preview, run="browser", into=hint)
        .on("change", show.set_tickets)
    )
    section = element(
        "section",
        element("header", element("h2", name.title()), element("time", SHOWS[name])),
        element(
            "div", *(element("i").bind("className", f"{name}.view.seats.{i}") for i in range(CAPACITY)), class_="seats", **{"aria-hidden": "true"}
        ),
        element(
            "div",
            element("span", element("b").bind("textContent", f"{name}.sold"), " sold"),
            element("span", element("b").bind("textContent", f"{name}.tickets"), " in order"),
            element("span", element("b").bind("textContent", f"{name}.view.available"), " free"),
            class_="legend",
        ),
        element(
            "div",
            element("div", element("strong", "Tickets"), element("small", f"${PRICE} each")),
            element(
                "div",
                mount("button", "−", **{"aria-label": "Remove one ticket"})
                .compute("disabled", any_(locked, eq(field(f"{name}.tickets"), 0)))
                .on("click", show.remove_ticket),
                tickets,
                mount("button", "+", **{"aria-label": "Add one ticket"})
                .compute("disabled", any_(locked, field(f"{name}.view.at_limit")))
                .on("click", show.add_ticket),
                class_="stepper",
            ),
            element("output", **{"aria-label": "Order total"}).text(concat("$", field(f"{name}.total"))),
            class_="order",
        ),
        element("small", id=f"{name}-hint", **{"aria-live": "polite"})
        .compute("className", cond(full, "hint full", "hint"))
        .text(cond(editing, field(hint), field(f"{name}.view.hint"))),
        element(
            "div",
            element("label", "Guest name", **{"for": f"{name}-guest"}),
            mount(RecordPicker(record_id="Sam Lee", label="Use sample name")).on(RecordPicker.Events.record_selected, select_guest, run="browser"),
            class_="guest",
        ),
        mount(
            "form",
            element("input", name="guest", id=f"{name}-guest", placeholder="Enter a name", autocomplete="off"),
            element("button", type="submit").compute("disabled", any_(locked, full)).text(cond(editing, "Book tickets", field(f"{name}.view.book"))),
        ).on("submit", show.book, run="server", prevent_default=True, clear=("guest",), outcome=receipt),
        element("p", role="status").bind("textContent", f"{name}Status.message").bind("className", f"{name}Status.kind"),
        mount("button", "Reset show", class_="reset")
        .bind("disabled", f"{name}.locked")
        .on("click", show.reset, run="server", concurrency="exclusive", clear=("guest",)),
        id=name,
    )
    return mount.resource(
        section,
        key=name,
        source=f"board.{name}",
        commands="/command/",
        changed="The order changed while you were editing. Check the ticket count.",
        cancelled="Later changes to this show were cancelled.",
    )


def page(default):
    shows = [HostShow(name=name) for name in SHOWS]
    local = Show(name="local")

    def handlers(methods):
        return {method.__get__(show): f"{show.name}.{method.__name__}" for show in shows for method in methods}

    browser = {**handlers(EDITS), **{fn: fn.__name__ for fn in DOM}, local.add_ticket: "local.add_ticket"}
    mount = Mount(browser=browser, server=handlers(COMMANDS), default=default)
    root = element(
        "main",
        element(
            "header",
            element("strong", id="identity").text(concat(field("tenant"), " Theatre · ", cond(field("write"), "Box office", "Read only"))),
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
        element("div", *(controls(mount, show) for show in shows), id="shared").compute("inert", not_(field("write"))),
        element(
            "footer",
            element("span", id="connection").text(cond(field("board.connected"), "Live updates on", "Reconnecting…")),
            element("span", id="runtime").bind("textContent", "python.status"),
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
            mount.resource(
                element(
                    "div",
                    mount("button", "Add ticket · Native action", id="native").on("click", SetField("native", add(field("native"), 1))),
                    element("output").bind("textContent", "native"),
                    mount("button", "Add ticket · Browser Python", id="local").on("click", local.add_ticket, run="browser"),
                    element("output").bind("textContent", "local.tickets"),
                    class_="practice",
                ),
                key="local",
            ),
        ),
        class_="box-office",
    ).css(**THEME)

    return mount.page(root, identity="/identity", connected="board.connected")


def response_state(snapshot):
    # Preserve the command API's numeric state for existing readers.
    state = snapshot.copy()
    projection = state.pop("view")
    return {"state": state, "view": projection}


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
        boards[tenant] = Board(**{name: dict(Show(name=name).snapshot(), revision=0) for name in SHOWS})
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
        show = HostShow(name=name, sold=state["sold"], tickets=state["tickets"])
        try:
            callback = resolve(show, method, COMMANDS)
        except ValueError:
            return JSONResponse({"message": "Unknown handler"}, 404)
        args = body["args"]
        if not isinstance(args, dict) or set(args) != set(signature(callback).parameters) or not all(isinstance(v, str) for v in args.values()):
            return JSONResponse({"message": "Invalid arguments"}, 422)

        def reject(message, fields=(), status=422, issues=()):
            return JSONResponse({"message": message, "fields": fields, "issues": issues, **response_state(getattr(board, name))}, status)

        conflict = "Another tab changed this order. Check the ticket count and try again."
        if callback.__func__ not in RELATIVE and body["revision"] != state["revision"]:
            return reject(conflict, status=409)
        booking_id = request.headers.get("x-booking-id")
        if callback == show.book:
            if not booking_id or len(booking_id) > 64:
                return reject("Missing or invalid booking ID.")
            if booking_id in session.receipts:
                return reject("This booking ID was already used.", status=409)

        try:
            result = callback(**args)
            if isawaitable(result):
                result = await result
            # Revalidate fresh fields. Validating an existing model can skip assignment errors.
            candidate = Show.model_validate(dict(show))
            validation = validate_order(candidate)
            if isawaitable(validation):
                await validation
        except (ValidationError, Reject) as error:
            issues = issues_for(error)
            message = issues[0]["message"]
            fields = [issue["path"][0] for issue in issues]
            if "tickets" in fields:
                message += f" Restored {tickets_text(state['tickets'])}."
                fields.extend(["remaining", "total"])
            return reject(message, fields, issues=issues)

        # No await between the final checks and publication on this single host loop.
        if current(request) is not session or not session.write or session.tenant != tenant:
            return JSONResponse({"message": "Session changed"}, 409)
        if getattr(board, name) is not state:
            return reject(conflict, status=409)
        if callback == show.book and booking_id in session.receipts:
            return reject("This booking was already resolved.", status=409)
        next_state = candidate.snapshot()
        message = ""
        if callback == show.book:
            bookings.setdefault((tenant, name), []).append((result, state["tickets"]))
            message = f"Booked {tickets_text(state['tickets'])} for {result} · ${state['total']}."
            session.receipts[booking_id] = (name, message)
        elif callback == show.reset:
            bookings.pop((tenant, name), None)
            message = f"{name.title()} reset. All {CAPACITY} seats are free."
        updated = dict(next_state, revision=state["revision"] + 1)
        setattr(board, name, updated)
        hub.set_shared(models[tenant], board)
        return JSONResponse({**response_state(updated), "message": message})

    async def outcome(request):
        session = current(request)
        if not session or not session.write or not same_origin(request):
            return JSONResponse({"message": "Editor access required"}, 403)
        if request.headers.get("x-generation") != session.generation:
            return JSONResponse({"message": "Session changed"}, 409)
        name = request.path_params["name"]
        booking_id = request.headers.get("x-booking-id")
        if name not in SHOWS or not booking_id or len(booking_id) > 64:
            return JSONResponse({"message": "Unknown booking"}, 400)
        # If the original request is delayed, close the ID before reporting no sale.
        receipt = session.receipts.setdefault(booking_id, None)
        booked = receipt is not None and receipt[0] == name
        message = receipt[1] if booked else "No sale was recorded. Review the order before booking."
        return JSONResponse({**response_state(getattr(boards[session.tenant], name)), "message": message, "booked": booked})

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
            wire=Wire(f"/ws?generation={session.generation}", namespace="board", flatten=False, reconnect=True),
            store={
                "native": 0,
                "local": Show(name="local").snapshot(),
                "generation": session.generation,
                "tenant": session.tenant,
                "write": session.write,
            },
            styles=[PAGE, BOX_OFFICE],
            **runtime(entry="/browser.py", files=["/shared.py"], packages=["pydantic"], elements=("record-picker",)),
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
        Route("/outcome/{name}", outcome, methods=["POST"]),
        Route("/command/{handler}", command, methods=["POST"]),
        StaticMount("/js", StaticFiles(directory=bundles_dir("installed"))),
        StaticMount("/components/record-picker", StaticFiles(directory=package.assets_dir)),
    ]
    for asset in ("shared.py", "browser.py"):

        async def serve_asset(request, asset=asset):
            return FileResponse(ROOT / asset)

        routes.append(Route(f"/{asset}", serve_asset))
    app = Starlette(routes=routes, lifespan=lifespan)
    app.state.accounts = accounts
    app.state.bookings = bookings
    return app
