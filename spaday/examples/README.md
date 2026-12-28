# spaday examples

This directory contains focused starting points and complete integration examples. Choose the smallest
example that matches how spaday will fit into your application.

## Setup

From a source checkout, install the serving dependencies and build the browser assets:

```bash
pip install -e ".[examples]"
```

Examples using Perspective need the larger extra instead:

```bash
pip install -e ".[perspective]"
```

The multi-worker example needs:

```bash
pip install -e ".[cluster]"
```

Notebook examples need:

```bash
pip install -e ".[widget]"
```

The [Pyodide example](../../js/examples/pyodide.html) runs
[`pyodide.py`](./pyodide.py) inside a Web Worker. Follow
[Run a spaday app in Pyodide](../../docs/src/pyodide.md) to build its wheel and browser runtime.
The [hosted standalone gallery](https://1kbgz.github.io/spaday/lite/js/examples/standalone.html) runs
the focused component examples without a local install. Peer packages host their own examples; open
the [spaday-trees example](https://1kbgz.github.io/spaday-trees/lite/) directly.

## Python event handlers in the box office example

Run `python -m spaday.examples.python_handlers` and open the North editor link printed
in the terminal. Each theatre has a matinee and an evening show, each with six seats.

1. Type `2` in **Tickets** and press Tab. Two seats turn purple and the total becomes \$24.
1. Select **Use sample name** or type a guest name, then **Book 2 tickets**. Those seats
   turn dark and the order clears. Four seats are still free.
1. Try to order five more. The preview tells you how many fit. When you leave the field,
   the server rejects the edit and restores the previous order. **Reset show** clears
   that show's sales and order so you can try again.

Open the same page in two tabs. Switch one to **Server Python**. Both tabs see the same
order and sales, while the guest name stays in the tab where you entered it.
Both pages use the same [bindings](./python_handlers/app.py). Each page has
its own mount and binds the show to the same [shared collection](#share-a-model-within-a-theatre).

```python
mount = Mount(browser=shared, default=mode)
show = shows.bind(mount, name)

mount("button", "+").bind("disabled", show.locked | show.view.at_limit).on("click", show.add_ticket)
element("output").text(concat("$", show.total))

tickets = mount("input", name="tickets").draft(select=True)
tickets.on("input", preview, run="browser", into=hint)
tickets.on("change", show.set_tickets)
mount("form", guest, submit).on(
    "submit",
    show.book,
    run="server",
    prevent_default=True,
    clear=("guest",),
    outcome=receipt,
)
```

Set `mode` to `"browser"` or `"server"` for each page. `run=` overrides
that default for one event. Browser Python previews
edits with the [shared methods](./python_handlers/shared.py). Server Python waits for
confirmation. The sample name picker uses the live DOM event. The async price preview
captures the text and the number of sold seats before it starts. Only the latest
preview can update the hint.

The server validates the proposed show with Pydantic, checks availability and publishes
accepted changes through transports. Adding or removing one ticket uses the current
order. Setting a quantity, booking and resetting require the expected revision. A rejected
edit cancels dependent actions for that show. The other show and unsent guest names
keep their values.

Booking and resetting lock the order controls until the server responds. The guest
field stays editable. A sale must match the submitted quantity. If the connection
drops, the tab checks the booking ID with the server. Reload in the same tab and
session to check an unresolved booking. The example stores receipts in memory.

**How to test this demo** includes two local practice orders that work offline after
startup. Both pages load PyScript and Pydantic from the network for the async price
preview and the sample guest picker. Shared commands require the host and never retry automatically.

Logging in again ends the previous session in that browser profile. Use separate profiles
for the North viewer and South editor. Sessions last one hour. Restarting the server
clears all bookings and invalidates the printed links.

### Bind a model to the page

`mount.model(key, instance)` uses the public dictionary returned by
`instance.snapshot()` to check field names while building the page. Pass the
model to `mount.resource(panel, model)` to group its controls. Keys cannot contain dots because dots separate
store paths. Use brackets for fields that share a name with a Python method,
such as `show["to_dict"]`. The model can be a plain Python class or a
Pydantic model. Its methods work directly with `.on()`.

```python
show = mount.model("matinee", HostShow(name="matinee"))
element("b").bind("textContent", show.tickets)
element("i").bind("className", show.view.seats[0])
mount("button", "−").bind("disabled", show.locked | (show.tickets == 0)).on("click", show.remove_ticket)
```

These references read the current browser store. A preview, confirmation or
rollback updates them together. The runtime supplies `locked` and `editing`.
Model references are read-only. Submit edits through handlers so the host can
check them.

Use `==`, `!=`, `&`, `|` and `~` to build conditions. Put parentheses around
comparisons. Use `concat()` for reactive text and `cond()` for choices. Python
truth tests and f-strings would run when building the page, so the adapter
rejects them. For other calculations, publish a Python property in
`snapshot()`. For example, [Show](./python_handlers/shared.py) computes
`total` and `remaining` on the same model in the browser and on the host.

### Share a model within a theatre

Create one `Shared` collection on the host. Both pages bind to it. The host
chooses the theatre from the signed-in session, so the same button edits
different orders at North and South.

```python
from spaday.examples.python_handlers.app import HostShow
from spaday.examples.python_handlers.shared import SHOWS, Show
from spaday.python_handlers import Mount, Reject, Shared


def validate_order(show):
    if show.remaining < 0:
        raise Reject(tickets="Choose fewer tickets.")


shows = Shared(
    {name: HostShow(name=name) for name in SHOWS},
    owner=lambda session: session.tenant,
    write=lambda session: session.write,
    relative=(Show.add_ticket, Show.remove_ticket),
    validate=validate_order,
)

mount = Mount()
show = shows.bind(mount, "matinee")
add_ticket = mount("button", "+").on("click", show.add_ticket)
```

### Connect a Starlette app

The [Starlette host](../python_handlers/starlette.py) serves commands, identity
checks and read-only WebSocket updates. Install the `examples` extra for this
adapter. The core Python bindings and the browser runtime remain independent
of Starlette.

For the shared show above, finish building the page and register the host.
Here `current(connection)` looks up the active session from a cookie for both
HTTP requests and sockets. It returns the same session object throughout a
login and `None` after logout. Give each login a distinct `generation` string.

```python
from starlette.applications import Starlette

from spaday import element
from spaday.python_handlers.starlette import Host

root = mount.page(element("section", add_ticket, element("output").text(show.tickets)))
host = Host(mount, current=current)
app = Starlette(routes=[*page_routes, *host.routes], lifespan=host.lifespan)
```

Supply your page and asset routes in `page_routes`. With one shared model,
the page owns its controls. `mount.page` sets the store path, command URL and
session checks. In the authenticated page route, render the page with
`host.bootstrap(session, page=root, tree="inline", layout="installed")`.
This connects the socket and commands to the same login. To preview edits in
browser Python, use `Mount(browser=shared)` when building the page and add
`*browser_routes(mount)` to the Starlette routes as described below.
`host.bootstrap` uses the mount's runtime by default.

Use a fresh `Mount` for each page build, including retries after an error.
Reuse the finished tree when serving a new session. Several views can share one host. Use `host.runtime(other_mount, ...)`
to check an alternate view against the host's collection and registered
methods before passing its runtime to `host.bootstrap`. The box office example
uses this approach for its browser and server views.

For several models, group each one's controls with the corresponding model
reference. Each panel gets independent drafts and a command queue. For example,
build these panels on a fresh mount.

```python
mount = Mount()


def panel(name):
    show = shows.bind(mount, name)
    button = mount("button", "+").on("click", show.add_ticket)
    feedback = element("p").text(mount.status(show).message)
    return mount.resource(element("section", button, feedback), show)


root = mount.page(element("main", panel("matinee"), panel("evening")))
```

Use `Host.connected` in an expression to display connection status. A panel
bound with `mount.model` stays local. The explicit `key=`, `source=` and
`commands=` form of `mount.resource` still works for custom endpoints.
On logout, remove the login from the session lookup and call
`await host.disconnect(session)` to close its sockets. The host publishes
only `snapshot()` values and revisions to readers with the same owner.

The [box office example](./python_handlers/app.py) uses three optional synchronous
callbacks. `guard(command)` checks the booking ID before the method runs
and again before commit. It must return `True` both times.
`committed(command, result)` records the sale and returns a private confirmation.
The model has already changed when this callback runs. An exception here cannot
undo the sale. Save the receipt before any work that could fail so a retry
can find the original confirmation.
`rejected(command, message, fields)` returns the explanation and affected
fields for a validation failure. These callbacks run on the host. Put work
that needs to await a result in the model method or validator.

For a different HTTP backend, call `Shared.apply` after checking the session,
origin, generation and request shape. Only pass `args` and `revision` from
the request body.

```python
snapshot, result = await shows.apply(mount, handler, session=session, current=lambda: current(request), args=body["args"], revision=body["revision"])
```

Each method edits a private copy. For a Pydantic model, Spaday validates the
updated fields together, including nested models, before calling the optional
sync or async `validate` function. A plain Python class can use `validate`
on its own. Use models that can be rebuilt from their fields with distinct
string aliases. Shared Pydantic models reject `PrivateAttr` because rebuilding
the model would reset it. For host-only state, use a declared field and omit
it from `snapshot()`. Keep session data and external effects outside the model.
Validation errors include public fields and list or tuple indexes. Spaday omits dynamic
dictionary keys and excluded fields from error paths.

A successful edit returns the public snapshot with a new revision and the
method's return value. The host keeps the result private. If validation
raises `Reject`, the host sends the issues and the confirmed snapshot
back to that tab. The runtime restores the last confirmed values and drops
queued edits that depended on the rejected change.

Only the listed relative methods may start from a newer revision. Every
method must still pass the final permission and revision checks after async
work. This pilot keeps state in one server event loop. Restarting clears it.

### Styling the box office example

The [styles](./python_handlers/styles.py) use the same `--spa-*` theme tokens as
the rest of Spaday. Change `THEME["spa_accent"]` to recolor the selected seats
and booking buttons. Only the standalone page includes `PAGE`, which sets the
document background and margins. `BOX_OFFICE` uses CSS `@scope` to keep control
styles inside `.box-office`. It requires a browser that supports `@scope`.

```python
from css_pydantic import media, rule, stylesheet

stylesheet(
    rule(".stepper", display="flex", gap=".3rem"),
    rule(".stepper button", color="var(--spa-accent)"),
    media("(max-width: 400px)", rule(".stepper button", width="2.15rem")),
    scope=".box-office",
)
```

[css-pydantic](https://github.com/1kbgz/css-pydantic) ships with the `examples`
extra. It checks property names and common keywords and preserves declaration
order. Spaday receives ordinary CSS strings through `styles=`.

To preview style changes while editing an order, run the example with
`python -m spaday.examples.python_handlers --watch-styles`. Open the North editor
link, enter a guest name and change `THEME["spa_accent"]` in
[styles.py](./python_handlers/styles.py). When you save, the booking button
changes color and the guest name stays in the input.

In a Starlette app, register the module and its CSS strings before adding
`host.routes` to the app. The host adds the module's styles after any CSS
passed to `host.bootstrap(styles=...)`.

```python
from . import styles

host.use_styles(styles, "PAGE", "BOX_OFFICE", watch=True)
```

Use `watch=True` only for local development with a trusted module. Open tabs
check for edits twice a second. The server runs the file in a fresh namespace
on the first check and after each edit, so keep unrelated startup work out of
the module. It returns only the selected CSS strings. If Python raises an error,
the server logs it and the tab keeps the previous styles until the next valid
save. Changes to imported modules require a restart. Omit `watch` to include
the styles without installing the development endpoint.

If you use Uvicorn's `--reload`, exclude the styles file from its watch list.
Otherwise a save restarts the server and clears in-memory orders and sessions.

### Using the experimental Python handler adapter

Choose the execution context once when building the view. Pass an ordinary
function or a bound method to `.on()`. A `run=` argument overrides the default
for that event. A handler that cannot run there raises an error when you build
the page.

| Mount                                     | Default                                       |
| ----------------------------------------- | --------------------------------------------- |
| `Mount()`                                 | Server Python                                 |
| `Mount(browser=words)`                    | Browser Python from the public `words` module |
| `Mount(browser=shared, default="server")` | Server Python with explicit browser events    |

The [word counter](./word_count/__init__.py) needs only browser Python. Run
`python -m uvicorn spaday.examples.word_count:app`, open `http://127.0.0.1:8000/`
and type in the text area. After Python loads you can disconnect and keep typing.
The [handlers](./word_count/words.py) read the live DOM event and select text
synchronously. This example needs no model or command endpoint.

```python
from spaday import element
from spaday.examples.word_count import words
from spaday.python_handlers import Mount
from spaday.python_handlers.starlette import browser_routes

mount = Mount(browser=words)
draft = mount("textarea", id="draft", rows=8).on("input", words.count)
select = mount("button", "Select all").on("click", words.select_all)
root = mount.page(element("section", draft, element("output"), select))
routes = [*page_routes, *browser_routes(mount)]
```

Pass `page=root` and `**mount.runtime()` to `bootstrap`. Spaday loads PyScript
only for pages with browser handlers. After building the page, `browser_routes`
serves the selected module at `/words.py`. **The entire file is public.** Keep
credentials and host code in a separate module. Browser handlers must be public,
importable functions or methods in the selected module. Pass several finished
mounts to `browser_routes` to serve each file once. With other servers, serve
the same files at the site root.

### Show browser Python startup progress

Server actions and native controls work while PyScript downloads. Browser-only
controls wait for Python. A shared control also waits for its first snapshot.
To display progress or a load error, bind a status element to `python.status`.
The word counter supplies `store={"python": {}}` to `bootstrap` to enable
reactive bindings on a page without other state.

```python
element("p", role="status").bind("textContent", "python.status")
```

A failed PyScript download or module import updates the status immediately.
For a stalled download the status suggests what to check after 30 seconds.
A late registration still enables the controls. Remounting the same view
reuses the page's interpreter and handler registry. Reload the page to
change modules or retry a failed download.

### Restore a model for a browser edit

The [box office example](./python_handlers/app.py) uses one [public module](./python_handlers/shared.py)
for local previews and shared edits. Spaday detects Pydantic classes and
helpers such as `TypeAdapter` in the module's globals. For other dependencies
or imports inside functions, pass the complete list to `mount.runtime(packages=...)`.

For a bound Pydantic model, include every public model field by name in
`snapshot()` with a value the model accepts as input. Spaday applies simple
validation aliases and rebuilds the public model for each browser edit. For
example, it validates `sold` and `tickets` on `Show`, then recomputes the
total and seat labels after the edit.
The host subclass keeps the show name and booking method on the server.
For plain classes, custom projections or complex aliases, define a synchronous
function in your public module that takes `(key, state)` and returns a fresh
model. Pass that function to `mount.runtime(restore=...)`.

The host selects the theatre and the current show from the session and command
URL. `Shared.apply` calls `mount.resolve` to bind the registered method to
the working copy. A method
without a binding has no command URL. On a shared resource, a browser method
also registers a host command. The browser previews the change and the host
validates it. A browser edit that raises `ValueError` displays the configured
`invalid` message. Other exceptions display a generic failure.

A server-only title editor can use the same API. Assume the host defines
`rename(title)`, serves the installed assets under `/js` and accepts
`POST /edit/note.rename`.

```python
from spaday import element
from spaday.bootstrap import bootstrap
from spaday.python_handlers import Mount

mount = Mount()
editor = element(
    "article",
    mount("input", name="title").draft().on("change", rename),
    element("output").bind("textContent", "note.title"),
    element("aside").bind("textContent", "noteStatus.message"),
)
mount.resource(editor, key="note", source="published", commands="/edit/")
root = mount.page(element("div", editor))
html = bootstrap(
    page=root,
    tree="inline",
    layout="installed",
    store={"published": {"title": "Original", "revision": 3}},
    **mount.runtime(),
)
```

- Each resource owns its named fields, drafts and command queue. Use one unique
  key per resource and one control per field name. The draft keeps local text until
  change. Each command captures named parameters in its Python signature as
  strings. Missing controls use Python defaults when available. A present
  control with no text sends an empty string. Variadic parameters capture no
  fields. Commands with positional-only parameters fail at binding time.
- The adapter posts `{"args": {"title": "Revised"}, "revision": 3}`. The host
  authenticates, validates, commits and returns
  `{"state": {"title": "Revised", "revision": 4}}`.
  A rejection returns an HTTP error with the current state,
  `message` and any invalid field names in `fields`. It can also return
  `issues` with a `path`, `code` and public `message` per error. Bind to
  `noteStatus.issues` for the full list. Revisions increase on each commit.
  An optional `view` object holds derived display values. The adapter exposes
  `note.locked`, `note.editing`, `noteStatus.message` and `noteStatus.kind`.
- For a session-bound page, provide a `generation` store value and an identity URL to
  `mount.page`. Commands include `X-Generation`. The host still resolves the user,
  permissions and tenant. An exclusive command with an `Outcome` uses a private
  receipt ID. If the reply is lost, the adapter asks the host for the result.
- A browser input handler with `into=` receives the captured text and a snapshot.
  Use `.draft()` on the named input to track pending edits. A preview can await work.
  Only the latest result can update the specified store field. Browser edits run
  synchronously on a restored copy of the public model.
- Existing explicit handler maps and the standalone `runtime(entry=..., files=...)`
  helper still support a custom browser entry point. With explicit maps,
  `Shared.apply` resolves only server names attached to controls on the page.
  The owning resource comes from the control, even when the mapped name
  differs from the method name.

This adapter targets installed, bootstrapped pages. Spaday's ordinary `.on()` API is
unchanged. From `js/`, run `pnpm exec playwright test tests/python-handlers.spec.js`
for the server and lifecycle tests. Set `SPADAY_PYSCRIPT=1` to include live PyScript.

## Omnibus: the complete application

[`__main__.py`](./__main__.py) combines the major spaday features in one Python-authored application:

- shell layout and theming;
- client-side actions, bindings, computed values, and conditional structure;
- global and per-session models synchronized through transports;
- namespaced stores and server-authoritative edits;
- a form generated from a nested Pydantic model;
- a Lightweight Charts component;
- a Perspective workspace whose configuration and data use separate channels;
- generated bootstrap, routes, background tasks, and package-provided browser assets.

Install the Perspective extra, run the package, and open <http://127.0.0.1:8000>:

```bash
python -m spaday.examples
```

Open the page in two tabs. Global chart changes synchronize between tabs; per-session chart changes stay
within one tab. The example contains no hand-written HTML page or page-specific JavaScript.

## Focused component examples

Each module below exposes a pure `build_page()` function and an optional `create_app()` runner. Run one
with `python -m`, then open its listed URL.

| Goal                           | Module                                                   | URL                     | Demonstrates                                                                             |
| ------------------------------ | -------------------------------------------------------- | ----------------------- | ---------------------------------------------------------------------------------------- |
| Build a reactive settings form | [`webawesome_forms.py`](./webawesome_forms.py)           | <http://127.0.0.1:8010> | local store, two-way bindings, computed props, actions, conditional content, REST result |
| Build application navigation   | [`webawesome_navigation.py`](./webawesome_navigation.py) | <http://127.0.0.1:8011> | page layout, breadcrumbs, tabs, tree, menus, dialog, drawer, popover                     |
| Show status and feedback       | [`webawesome_feedback.py`](./webawesome_feedback.py)     | <http://127.0.0.1:8012> | progress, loading states, callouts, badges, animation, popup, `AppShell`                 |
| Present rich content           | [`webawesome_content.py`](./webawesome_content.py)       | <http://127.0.0.1:8013> | cards, carousel, comparison, formatters, Markdown, QR code, split and scroller layouts   |
| Use browser utility components | [`webawesome_observers.py`](./webawesome_observers.py)   | <http://127.0.0.1:8014> | include, mutation, intersection and resize observers, zoomable frame                     |
| Build a local data dashboard   | [`data_dashboard.py`](./data_dashboard.py)               | <http://127.0.0.1:8015> | shell regions, reactive table, tabs, conditional chart, local theme                      |
| Build a live actionable list   | [`keyed_records.py`](./keyed_records.py)                 | <http://127.0.0.1:8017> | nested keyed collections, item-scoped actions, server CRUD, identity-preserving moves    |

Run one, for example:

```bash
python -m spaday.examples.webawesome_forms
```

The five `webawesome_*` modules collectively instantiate every generated component from the
`spaday-webawesome` catalog. `spaday/tests/test_example_gallery.py` enforces that coverage.

## Focused data and rendering examples

| Goal                                            | Module                                   | Extra         | Run                                                           |
| ----------------------------------------------- | ---------------------------------------- | ------------- | ------------------------------------------------------------- |
| Bind controls to a server-authoritative model   | [`reactive.py`](./reactive.py)           | `examples`    | `python -m spaday.examples.reactive`                          |
| Synchronize browser-owned state and binary data | [`playback.py`](./playback.py)           | `examples`    | `python -m spaday.examples.playback`                          |
| Generate a bound form from a Pydantic model     | [`form.py`](./form.py)                   | `examples`    | `python -m spaday.examples.form`                              |
| Share one live chart across multiple workers    | [`cluster.py`](./cluster.py)             | `cluster`     | `uvicorn spaday.examples.cluster:app --workers 4 --port 8003` |
| Server-render and hydrate a themed tree         | [`ssr.py`](./ssr.py)                     | `examples`    | `python -m spaday.examples.ssr`                               |
| Build a REST and Perspective gateway UI         | [`gateway.py`](./gateway.py)             | `perspective` | `python -m spaday.examples.gateway`                           |
| Build a keyed server-driven staging queue       | [`keyed_records.py`](./keyed_records.py) | `examples`    | `python -m spaday.examples.keyed_records`                     |

The applications listen on:

| Module             | URL                     | Key behavior to verify                                                |
| ------------------ | ----------------------- | --------------------------------------------------------------------- |
| `reactive.py`      | <http://127.0.0.1:8001> | edits synchronize between two tabs through `connectStore`             |
| `playback.py`      | <http://127.0.0.1:8001> | binary samples, Python commands, and browser ownership handover       |
| `form.py`          | <http://127.0.0.1:8002> | generated controls edit the hosted Pydantic model                     |
| `cluster.py`       | <http://127.0.0.1:8003> | clients connected to different workers receive the same bounded chart |
| `ssr.py`           | <http://127.0.0.1:8005> | page source contains rendered elements that the browser hydrates      |
| `gateway.py`       | <http://127.0.0.1:8006> | validated REST orders appear in the Perspective blotter               |
| `keyed_records.py` | <http://127.0.0.1:8017> | per-record actions patch nested lists without replacing live row DOM  |

`cluster.py` uses `tcp://127.0.0.1:5599` and `tcp://127.0.0.1:5600` for its default ZeroMQ backplane.
Set `SPADAY_CLUSTER_FRONT` and `SPADAY_CLUSTER_BACK` when running multiple independent clusters.

## Embedding examples

These examples show the integration ladder from a spaday-owned application to a host-owned page.

| Ownership model                           | Module                                                       | URL                     | Integration seam                                  |
| ----------------------------------------- | ------------------------------------------------------------ | ----------------------- | ------------------------------------------------- |
| spaday owns the page                      | [`reactive.py`](./reactive.py) and the other served examples | varies                  | `serve(page, ...)`                                |
| host application owns routes and lifespan | [`embed.py`](./embed.py)                                     | <http://127.0.0.1:8007> | `mount(app, page, prefix="/spaday", ...)`         |
| host owns the complete HTML page          | [`fragment.py`](./fragment.py)                               | <http://127.0.0.1:8008> | `bootstrap(fragment=True, target="#spaday-root")` |

Run the host-application example:

```bash
python -m spaday.examples.embed
```

Its root page links to the mounted spaday application at `/spaday/`. The host owns the Starlette lifespan
and runs transports synchronization.

Run the host-page example:

```bash
python -m spaday.examples.fragment
```

The host serves its own HTML, CSS, Content Security Policy, spaday assets, and tree endpoint. spaday mounts
only into `#spaday-root`; the generated inline module receives the host's CSP nonce.

## Notebook examples

[`widget.py`](./widget.py) demonstrates native components, client-side actions, browser-to-Python
intents, and incremental tree updates:

```python
from spaday.examples.widget import demo

widget = demo()
widget
```

[`devices.py`](./devices.py) demonstrates two-way state synchronization between device switches and the
Python kernel:

```python
from spaday.examples.devices import demo

widget = demo()
widget
widget.state = {**widget.state, "Kitchen": True}
```

Both return `spaday.widget.Widget` instances and run without an application server. With Panel installed
(`pip install panel`), they also render through its anywidget bridge:

```python
import panel as pn

pn.extension()
pn.panel(widget)
```

## File index

| File                                                     | Purpose                               |
| -------------------------------------------------------- | ------------------------------------- |
| [`__main__.py`](./__main__.py)                           | omnibus application                   |
| [`reactive.py`](./reactive.py)                           | transports and reactive-store seam    |
| [`form.py`](./form.py)                                   | schema-generated form                 |
| [`cluster.py`](./cluster.py)                             | multi-worker shared state             |
| [`ssr.py`](./ssr.py)                                     | server rendering and hydration        |
| [`gateway.py`](./gateway.py)                             | REST and Perspective integration      |
| [`embed.py`](./embed.py)                                 | mounting into an existing application |
| [`fragment.py`](./fragment.py)                           | mounting into host-owned HTML         |
| [`widget.py`](./widget.py)                               | general notebook widget               |
| [`devices.py`](./devices.py)                             | notebook device-state widget          |
| [`webawesome_forms.py`](./webawesome_forms.py)           | form controls and local actions       |
| [`webawesome_navigation.py`](./webawesome_navigation.py) | navigation and overlays               |
| [`webawesome_feedback.py`](./webawesome_feedback.py)     | status and feedback                   |
| [`webawesome_content.py`](./webawesome_content.py)       | rich content                          |
| [`webawesome_observers.py`](./webawesome_observers.py)   | browser observers and utilities       |
| [`data_dashboard.py`](./data_dashboard.py)               | shell, table, and chart dashboard     |
| [`keyed_records.py`](./keyed_records.py)                 | keyed server-driven record actions    |

## Editor and table presence

The [CodeMirror shared-table example](https://github.com/1kbgz/spaday-codemirror/blob/main/spaday_codemirror/shared_table.py)
combines editor and table selections on one connection using independent awareness scopes. Its Python
page displays remote state as lists; applications choose their own indicators and overlays.

## Upload a file

Run `python -m spaday.examples.file_upload` and open the local address printed by Uvicorn.
The [file upload example](./file_upload.py) posts a native multipart form to Starlette.
The browser sends the file directly. For a single-file submission the route checks size and encoding and returns
a result with another file input so the user can retry. The 64 KiB check applies to the
parsed file. Set an ingress request-size limit in the host deployment if uploads need a
network limit. This workflow requires no custom JavaScript or upload action.

## Follow a queued export

Run `python -m spaday.examples.export_jobs` and open two tabs. Start a sample export in each.
The [host](./export_jobs.py) admits one running export, returns a job ID immediately and
publishes progress to a read-only transports model. Cancel the running export to let the
queued one proceed. Reload the second tab to resume viewing its job via the ID in the URL.
The incomplete sample demonstrates a failed export.

The example is a shared workspace in a single process. All viewers can see and cancel its
exports. It retains up to 32 jobs and evicts completed entries when space is needed. For
private exports, scope model subscriptions and HTTP commands to the authenticated user.
Use the host’s job store and worker pool when jobs must survive a process restart.
