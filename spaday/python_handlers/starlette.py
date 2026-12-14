"""Optional Starlette endpoints for a shared Python handler mount."""

import asyncio
from collections.abc import Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from inspect import iscoroutinefunction
from json import JSONDecodeError
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from starlette.datastructures import Headers
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route, WebSocketRoute
from transports import Hub, autosync, to_value, ws_endpoint

from spaday import Wire, field
from spaday.bootstrap import bootstrap

from .shared import _BOARD, _COMMANDS, _CONNECTED, _IDENTITY, Conflict, InvalidArguments, Reject, UnknownCommand


@dataclass(frozen=True)
class Command:
    """Host-only context for synchronous checks and private responses."""

    session: Any
    key: str
    handler: Callable
    headers: Headers
    before: dict


def _same_origin(connection):
    scheme = {"wss": "https", "ws": "http"}.get(connection.url.scheme, connection.url.scheme)
    return connection.headers.get("origin") == f"{scheme}://{connection.url.netloc}"


def response(snapshot, *, status=200, **data):
    """Return a revisioned state, keeping derived display values separate for older clients."""
    state = snapshot.copy()
    if "view" in state:
        data["view"] = state.pop("view")
    return JSONResponse({"state": state, **data}, status)


def browser_routes(*mounts):
    """Publish only the selected Python source files used by finished pages."""
    files = {}
    for mount in mounts:
        name = mount._browser_module()
        if name is None:
            continue
        source = getattr(mount.module, "__file__", None)
        if not source or Path(source).suffix != ".py" or not Path(source).is_file():
            raise ValueError(f"Expected a Python source file for {name}")
        url = f"/{name}.py"
        if files.setdefault(url, source) != source:
            raise ValueError(f"Conflicting browser modules at {url}")

    def route(url, source):
        async def serve(request):
            return FileResponse(source)

        return Route(url, serve)

    return [route(url, source) for url, source in files.items()]


class Host:
    """Serve one shared collection on one event loop.

    current(connection) returns the active session or None. Each login needs a
    distinct generation string. Remove the session before calling disconnect().
    """

    connected = field(_CONNECTED)

    def __init__(self, mount, shared=None, *, current, guard=None, committed=None, rejected=None):
        if shared is None:
            shared = next(iter(mount._shared.values()), None)
        if shared is None or any(collection is not shared for collection in mount._shared.values()):
            raise ValueError("Host requires one shared collection matching the mounted models")
        mount._check_build()
        for callback in (current, guard, committed, rejected):
            if iscoroutinefunction(callback):
                raise TypeError("Host callbacks must be synchronous. Use async methods or Shared(validate=...) for awaited work.")
        self.mount = mount
        self.shared = shared
        self.current = current
        self.guard = guard
        self.committed = committed
        self.rejected = rejected
        self._hub = Hub(key=lambda connection: connection.state.owner)
        self._connect = ws_endpoint(self._hub)
        self._subscriptions = {}
        self._sockets = {}
        self._styles = []
        self._live_styles = None
        self.routes = [
            Route(_IDENTITY, self.identity),
            WebSocketRoute("/ws", self.socket),
            Route(_COMMANDS + "{handler}", self.editor(self.command), methods=["POST"]),
        ]

    @asynccontextmanager
    async def lifespan(self, app):
        task = asyncio.create_task(autosync(self._hub))
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    def wire(self, session):
        return Wire("/ws?" + urlencode({"generation": session.generation}), namespace=_BOARD, flatten=False, reconnect=True)

    def runtime(self, mount, **options):
        """Build another view's runtime without extending the host's command list."""
        mount._check_build()
        if mount._callbacks is None:
            raise ValueError("Call mount.page(root) before host.runtime(mount)")
        if any(collection is not self.shared for collection in mount._shared.values()):
            raise ValueError("Alternate views must use the host's shared collection")
        for name, command in mount._commands.items():
            if self.mount._commands.get(name) != command:
                raise ValueError(f"View command {name} does not match the host")
        return mount.runtime(**options)

    def use_styles(self, module, *names, watch=False):
        """Include CSS strings from one module. In development, watch the file for edits."""
        from ._styles import URL, LiveStyles, read_styles

        if not names or self._styles:
            raise ValueError("Configure the stylesheet names together in one call")
        self._styles = read_styles(vars(module), names)
        if watch:
            self._live_styles = LiveStyles(module, names, self._styles, self.current)
            self.routes.append(Route(URL, self._live_styles.poll))

    def bootstrap(self, session, *, store=None, runtime=None, **options):
        """Bind the wire and command generation to the same authenticated login."""
        if runtime is None:
            runtime = self.mount.runtime()
        if self._styles:
            live = self._live_styles
            options["styles"] = [*options.get("styles", ()), *(live.styles if live else self._styles)]
            if live:
                runtime = dict(runtime)
                options["head"] = live.script(session.generation, options.get("nonce")) + runtime.pop("head", "") + options.get("head", "")
        return bootstrap(wire=self.wire(session), store={**(store or {}), "generation": session.generation}, **runtime, **options)

    async def identity(self, request):
        session = self.current(request)
        return JSONResponse({"generation": session.generation if session is not None else None}, headers={"Cache-Control": "no-store"})

    async def disconnect(self, session):
        for socket in tuple(self._sockets.get(session.generation, ())):
            with suppress(RuntimeError, OSError):
                await socket.close(code=4001)

    async def socket(self, websocket):
        session = self.current(websocket)
        if session is None or not _same_origin(websocket) or websocket.query_params.get("generation") != session.generation:
            await websocket.close()
            return
        owner = websocket.state.owner = self.shared.owner(session)
        if owner not in self._subscriptions:
            sid = self._hub.share(to_value(self.shared.snapshots(session)), type_name="Board")
            self._hub.subscribe(owner, sid)
            self._subscriptions[owner] = sid
        generation = session.generation
        sockets = self._sockets.setdefault(generation, set())
        sockets.add(websocket)
        try:
            await self._connect(websocket)
        finally:
            sockets.discard(websocket)
            if not sockets:
                self._sockets.pop(generation, None)

    def editor(self, endpoint):
        """Apply the same session, origin and write checks to a private POST endpoint."""

        async def protected(request):
            session = self.current(request)
            if session is None or not _same_origin(request) or self.shared.write(session) is not True:
                return JSONResponse({"message": "Editor access required"}, 403)
            if request.headers.get("x-generation") != session.generation:
                return JSONResponse({"message": "Session changed"}, 409)
            return await endpoint(request, session)

        return protected

    async def command(self, request, session):
        if request.headers.get("content-type", "").split(";")[0] != "application/json":
            return JSONResponse({"message": "Expected JSON"}, 415)
        owner, generation = self.shared.owner(session), session.generation

        def current():
            if self.current(request) is session and session.generation == generation and self.shared.owner(session) == owner:
                return session
            return None

        try:
            body = await request.json()
        except (JSONDecodeError, UnicodeDecodeError):
            return JSONResponse({"message": "Expected JSON"}, 400)
        if not isinstance(body, dict) or set(body) != {"args", "revision"} or type(body["revision"]) is not int:
            return JSONResponse({"message": "Invalid command"}, 422)
        if current() is None or self.shared.write(session) is not True:
            return JSONResponse({"message": "Session changed"}, 409)

        handler = request.path_params["handler"]
        try:
            key, method = self.mount.command_target(handler)
            before = self.shared.snapshot(session, key)
        except UnknownCommand:
            return JSONResponse({"message": "Unknown handler"}, 404)
        command = Command(session, key, method, request.headers, before)

        def allowed():
            return self.guard is None or self.guard(command) is True

        try:
            if not allowed():
                raise Conflict
            updated, result = await self.shared.apply(self.mount, handler, session=session, current=current, guard=allowed, **body)
        except PermissionError:
            return JSONResponse({"message": "Session changed"}, 409)
        except UnknownCommand:
            return JSONResponse({"message": "Unknown handler"}, 404)
        except InvalidArguments:
            return JSONResponse({"message": "Invalid arguments"}, 422)
        except Conflict as error:
            message = str(error) or "Another tab changed this value. Review and try again."
            return response(self.shared.snapshot(session, key), status=409, message=message, fields=[], issues=[])
        except Reject as error:
            fields = [issue["path"][0] for issue in error.issues if issue["path"]]
            message = error.issues[0]["message"] if error.issues else "Change rejected."
            if self.rejected:
                message, fields = self.rejected(command, message, fields)
            return response(self.shared.snapshot(session, key), status=422, message=message, fields=fields, issues=error.issues)

        # No await between the commit, private receipt and public projection.
        try:
            message = self.committed(command, result) if self.committed else ""
        finally:
            if owner in self._subscriptions:
                sid = self._subscriptions[owner]
                board = self._hub.snapshot_shared(sid)["value"]["Map"]
                self._hub.set_shared(sid, {"Map": {**board, key: to_value(updated)}})
        return response(updated, message=message)
