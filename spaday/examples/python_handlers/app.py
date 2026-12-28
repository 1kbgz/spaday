import asyncio
from dataclasses import dataclass, field as data_field
from secrets import token_urlsafe

from pydantic import BaseModel, Field
from starlette.applications import Starlette
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Mount as StaticMount, Route
from starlette.staticfiles import StaticFiles

from spaday import SetField, add, concat, cond, element, field, not_
from spaday.bootstrap import bundles_dir, tree_json
from spaday.examples.record_picker.picker import RecordPicker, package
from spaday.python_handlers import Conflict, Mount, Outcome, Reject, Shared
from spaday.python_handlers.starlette import Host, browser_routes, response

from . import shared, styles
from .shared import CAPACITY, PRICE, SHOWS, Show, TicketCount, limit_message, preview, select_guest, tickets_text

COOKIE = "spaday_box_office"


class Booking(BaseModel, extra="forbid", str_strip_whitespace=True):
    tickets: TicketCount = Field(gt=0)
    guest: str = Field(min_length=1)


def validate_order(show):
    if show.sold + show.tickets > CAPACITY:
        raise Reject(tickets=limit_message(show.tickets, CAPACITY - show.sold))


def validation_message(path, code):
    if path == ["guest"]:
        return "Enter the guest’s name or use the sample name."
    if code == "greater_than":
        return "Choose at least one ticket before booking."
    if code == "greater_than_equal":
        return "This order is already empty. Add a ticket with +."
    return "Enter a whole number of tickets."


class HostShow(Show):
    name: str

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


RELATIVE = (Show.add_ticket, Show.remove_ticket)


@dataclass
class Session:
    tenant: str
    write: bool
    generation: str = data_field(default_factory=token_urlsafe)
    receipts: dict = data_field(default_factory=dict)


def controls(mount, shows, name):
    show = shows.bind(mount, name)
    status = mount.status(show)
    disabled = show.locked | show.view.full
    hint = f"{name}Hint"
    receipt = Outcome(
        f"/outcome/{name}", "X-Booking-ID", "booking", success="booked", unknown="Booking not confirmed. Reconnect and reload to check the sale."
    )
    tickets = (
        mount("input", name="tickets", inputmode="numeric", autocomplete="off", **{"aria-label": "Tickets", "aria-describedby": f"{name}-hint"})
        .draft(select=True)
        .bind("disabled", disabled)
        .on("focus", SetField(hint, ""))
        .on("input", preview, run="browser", into=hint)
        .on("change", show.set_tickets)
    )
    section = element(
        "section",
        element("header", element("h2", name.title()), element("time", SHOWS[name])),
        element("div", *(element("i").bind("className", show.view.seats[i]) for i in range(CAPACITY)), class_="seats", **{"aria-hidden": "true"}),
        element(
            "div",
            element("span", element("b").bind("textContent", show.sold), " sold"),
            element("span", element("b").bind("textContent", show.tickets), " in order"),
            element("span", element("b").bind("textContent", show.view.available), " free"),
            class_="legend",
        ),
        element(
            "div",
            element("div", element("strong", "Tickets"), element("small", f"${PRICE} each")),
            element(
                "div",
                mount("button", "−", **{"aria-label": "Remove one ticket"})
                .bind("disabled", show.locked | (show.tickets == 0))
                .on("click", show.remove_ticket),
                tickets,
                mount("button", "+", **{"aria-label": "Add one ticket"})
                .bind("disabled", show.locked | show.view.at_limit)
                .on("click", show.add_ticket),
                class_="stepper",
            ),
            element("output", **{"aria-label": "Order total"}).text(concat("$", show.total)),
            class_="order",
        ),
        element("small", id=f"{name}-hint", **{"aria-live": "polite"})
        .compute("className", cond(show.view.full, "hint full", "hint"))
        .text(cond(show.editing, field(hint), show.view.hint)),
        element(
            "div",
            element("label", "Guest name", **{"for": f"{name}-guest"}),
            mount(RecordPicker(record_id="Sam Lee", label="Use sample name")).on(RecordPicker.Events.record_selected, select_guest, run="browser"),
            class_="guest",
        ),
        mount(
            "form",
            element("input", name="guest", id=f"{name}-guest", placeholder="Enter a name", autocomplete="off"),
            element("button", type="submit").bind("disabled", disabled).text(cond(show.editing, "Book tickets", show.view.book)),
        ).on("submit", show.book, run="server", prevent_default=True, clear=("guest",), outcome=receipt),
        element("p", role="status").bind("textContent", status.message).bind("className", status.kind),
        mount("button", "Reset show", class_="reset")
        .bind("disabled", show.locked)
        .on("click", show.reset, run="server", concurrency="exclusive", clear=("guest",)),
        id=name,
    )
    return mount.resource(
        section,
        show,
        changed="The order changed while you were editing. Check the ticket count.",
        cancelled="Later changes to this show were cancelled.",
    )


def page(mount, shows):
    local = mount.model("local", Show())

    root = element(
        "main",
        element(
            "header",
            element("strong", id="identity").text(concat(field("tenant"), " Theatre · ", cond(field("write"), "Box office", "Read only"))),
            element(
                "nav",
                *(
                    element("a", label, href=url, **{"aria-current": "page" if mode == mount.default else None})
                    for mode, label, url in (("browser", "Browser Python", "/"), ("server", "Server Python", "/server"))
                ),
            ),
        ),
        element("h1", "Box office"),
        element("p", f"Each show has {CAPACITY} seats. Choose tickets, enter a guest name and book. Reset a show to start over."),
        element("div", *(controls(mount, shows, name) for name in SHOWS), id="shared").compute("inert", not_(field("write"))),
        element(
            "footer",
            element("span", id="connection").text(cond(Host.connected, "Live updates on", "Reconnecting…")),
            element("span", id="runtime", **{"aria-live": "polite"}).bind("textContent", "python.status"),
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
                    element("output").bind("textContent", local.tickets),
                    class_="practice",
                ),
                local,
            ),
        ),
        class_="box-office",
    )

    return mount.page(root)


def check_booking(command):
    if command.handler is HostShow.book:
        booking_id = command.headers.get("x-booking-id")
        if not booking_id or len(booking_id) > 64:
            raise Reject("Missing or invalid booking ID.")
        if booking_id in command.session.receipts:
            raise Conflict("This booking ID was already used.")
    return True


def order_feedback(command, message, fields):
    if not fields and command.handler is Show.set_tickets:
        fields = ["tickets"]
    if "tickets" in fields:
        message += f" Restored {tickets_text(command.before['tickets'])}."
        fields.extend(["remaining", "total"])
    return message, fields


def create_app(*, watch_styles=False):
    # The printed links are demo credentials. Each login creates a distinct, revocable session.
    accounts = {token_urlsafe(): role for role in (("North", True), ("North", False), ("South", True))}
    mounts = {mode: Mount(browser=shared, default=mode) for mode in ("browser", "server")}
    shows = Shared(
        {name: HostShow(name=name) for name in SHOWS},
        owner=lambda session: session.tenant,
        write=lambda session: session.write,
        relative=RELATIVE,
        validate=validate_order,
        message=validation_message,
    )
    trees = {mode: tree_json(page(mount, shows)) for mode, mount in mounts.items()}
    sessions = {}
    bookings = {}

    def current(request):
        return sessions.get(request.cookies.get(COOKIE))

    def record_sale(command, guest):
        name = command.key
        session = command.session
        key = (session.tenant, name)
        if command.handler is HostShow.book:
            count = command.before["tickets"]
            bookings.setdefault(key, []).append((guest, count))
            message = f"Booked {tickets_text(count)} for {guest} · ${command.before['total']}."
            session.receipts[command.headers["x-booking-id"]] = (name, message)
            return message
        if command.handler is HostShow.reset:
            bookings.pop(key, None)
            return f"{name.title()} reset. All {CAPACITY} seats are free."
        return ""

    host = Host(mounts["server"], current=current, guard=check_booking, committed=record_sale, rejected=order_feedback)

    host.use_styles(styles, "PAGE", "BOX_OFFICE", watch=watch_styles)
    runtimes = {mode: host.runtime(mount, invalid="Enter a whole number of tickets.", elements=("record-picker",)) for mode, mount in mounts.items()}

    async def revoke(token):
        session = sessions.pop(token, None)
        if session:
            await host.disconnect(session)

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

    async def outcome(request, session):
        name = request.path_params["name"]
        booking_id = request.headers.get("x-booking-id")
        if name not in SHOWS or not booking_id or len(booking_id) > 64:
            return JSONResponse({"message": "Unknown booking"}, 400)
        # If the original request is delayed, close the ID before reporting no sale.
        receipt = session.receipts.setdefault(booking_id, None)
        booked = receipt is not None and receipt[0] == name
        message = receipt[1] if booked else "No sale was recorded in this session. Check any earlier booking before trying again."
        return response(shows.snapshot(session, name), message=message, booked=booked)

    async def tree(request):
        return Response(trees["server" if request.url.path.startswith("/server/") else "browser"], media_type="application/json")

    async def view(request):
        session = current(request)
        if not session:
            return HTMLResponse("Open a login link from the server terminal.")
        default = "server" if request.url.path == "/server" else "browser"
        html = host.bootstrap(
            session,
            tree_url="/server/tree.json" if default == "server" else "/tree.json",
            title="Box office · Spaday",
            packages=[package],
            layout="installed",
            store={
                "native": 0,
                "local": Show().snapshot(),
                "tenant": session.tenant,
                "write": session.write,
            },
            runtime=runtimes[default],
        )
        return HTMLResponse(html, headers={"Cache-Control": "no-store"})

    routes = [
        *browser_routes(*mounts.values()),
        Route("/", view),
        Route("/server", view),
        Route("/tree.json", tree),
        Route("/server/tree.json", tree),
        Route("/login/{token}", login),
        Route("/outcome/{name}", host.editor(outcome), methods=["POST"]),
        *host.routes,
        StaticMount("/js", StaticFiles(directory=bundles_dir("installed"))),
        StaticMount("/components/record-picker", StaticFiles(directory=package.assets_dir)),
    ]
    app = Starlette(routes=routes, lifespan=host.lifespan)
    app.state.accounts = accounts
    app.state.bookings = bookings
    return app
