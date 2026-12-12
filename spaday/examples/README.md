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

## Python event handlers at the box office

Run `python -m spaday.examples.python_handlers` and open the North editor link printed
in the terminal. Each theatre has a matinee and an evening show, each with six seats.

1. Type `2` in **Tickets** and press Tab. Two seats turn purple and the total becomes $24.
1. Select **Use sample name** or type a guest name, then **Book 2 tickets**. Those seats
   turn dark and the order clears. Four seats are still free.
1. Try to order five more. The preview tells you how many fit. When you leave the field,
   the server rejects the edit and restores the previous order. **Reset show** clears
   that show's sales and order so you can try again.

Open the same page in two tabs. Switch one to **Server Python**. Both tabs see the same
order and sales, while the guest name stays in the tab where you entered it. Compare
the [bindings](./python_handlers/app.py) for the two pages.

```python
mount("button", "+").on("click", show.add_ticket)
mount("input", name="tickets").on("input", preview, run="browser", concurrency="latest").on("change", show.set_tickets)
mount("form", ...).on("submit", show.book, run="server", prevent_default=True)
```

The mount sets the default. `run=` overrides it for one event. Browser Python previews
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

The [adapter](./python_handlers/bindings.py) and [bridge](./python_handlers/bridge.js)
belong to this example. Spaday's public `.on()` API is unchanged. From `js/`, run
`pnpm exec playwright test tests/python-handlers.spec.js` for the server and lifecycle tests.
Set `SPADAY_PYSCRIPT=1` to include the live PyScript cases.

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
