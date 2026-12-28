# How to run a spaday app in Pyodide

This guide shows you how to run Python UI logic in a Web Worker and apply its component-tree patches
on the browser's main thread.

## Build the wheel and browser runtime

Install the development dependencies once, then build the runtime and Pyodide wheel:

```bash
make develop
make build-js
make test-pyodide
```

The Python 3.14 WebAssembly wheel is written to `dist/pyodide/`.

## Open the example

Serve the repository root:

```bash
python -m http.server 8000
```

Open the example with the wheel URL in its query string, replacing `<wheel>` with the filename in
`dist/pyodide/`:

```text
http://127.0.0.1:8000/js/examples/pyodide.html?wheel=/dist/pyodide/<wheel>
```

Click **Increment in Python**. The Python handler sends a transports client proposal through its
authoritative session, renders the accepted model as a new component tree, and returns the diff.
`connectWorker` applies that patch without replacing the button.

The Python application is in [`spaday/examples/pyodide.py`](../../spaday/examples/pyodide.py). The
worker loader is in [`js/examples/pyodide-worker.js`](../../js/examples/pyodide-worker.js), and the page
is in [`js/examples/pyodide.html`](../../js/examples/pyodide.html).

## Connect your own worker

Pass a render function to `WorkerApp` to run Python callbacks in the worker.
The same function works with [Widget](notebook.md) in a notebook.

```python
from spaday import WorkerApp, element

count = 0


def increment():
    global count
    count += 1


def render():
    return element("button").text(f"Count {count}").on("click", increment)


app = WorkerApp(render)
```

Keep the callback outside `render` to preserve its identity across patches.
If a render replaces a callback, the worker rejects queued clicks for the
old callback and the container emits `spaday:error`. For lists, pass the
row ID to a stable callback with `value=lit(row.id)`.

A zero-argument handler receives no event data. A one-argument handler receives
the control value. Pass `value=event_prop("shiftKey")` to capture a modifier
or use `value=event_value("id")` for a custom control. A missing event field
becomes `None`. Use JSON values only.

For applications that route explicit `SendPatch` actions, supply an intent
handler as the second argument.

```python
from spaday import SendPatch, WorkerApp, element, lit

count = 0


def render():
    return element("button").text(str(count)).on(
        "click", SendPatch("counter", "increment", lit(1))
    )


def on_intent(intent):
    global count
    count += intent["detail"]["value"]


app = WorkerApp(render, on_intent)
```

After a `start` message, return the snapshot from `app.start_json()`.
For each subsequent message, use `await app.dispatch_json_async(intent_json)`
for synchronous or asynchronous handlers. The synchronous `app.dispatch_json`
remains available for synchronous handlers. Send the resulting patches in order.
Echo the start message's `connection` on responses so a replacement link can
discard late replies. See the [worker loader](../../js/examples/pyodide-worker.js).

On the main thread, initialize the runtime and connect the worker.

```javascript
import { connectWorker, init } from "/js/dist/esm/index.js";

await init({ module_or_path: "/js/dist/pkg/spaday_bg.wasm" });
const worker = new Worker("/worker.js", { type: "module" });
const link = connectWorker(document.querySelector("#app"), worker);
await link.ready;
```

Call `link.dispose()` on the object returned by `connectWorker` to detach a view.
This leaves the worker alive for a new connection. Listen for `spaday:error` on
the container to report handler or capture failures after startup.

Keep DOM and custom-element work on the main thread. Keep Python rendering, state changes, and
tree diffing in the worker.

## Run the browser test

Run the focused Playwright test against the wheel already in `dist/pyodide/`:

```bash
make test-pyodide-browser
```

To test an unpublished transports wheel alongside spaday, copy its Pyodide wheel into
`js/dist/pyodide/` and pass its served URL:

```bash
TRANSPORTS_PYODIDE_WHEEL=/dist/pyodide/<transports-wheel>.whl make test-pyodide-browser
```

For a manual browser run, add `&transports-wheel=<wheel-url>` to the example URL. Without an
override, the worker installs transports from the supported release range.

## Browse the standalone examples

[Open the standalone gallery](https://1kbgz.github.io/spaday/lite/js/examples/standalone.html) to run
the focused examples without installing Python. Use the picker to switch among seven core examples.
Peer packages host their own standalone examples, including [spaday-trees](https://1kbgz.github.io/spaday-trees/lite/)
and [spaday-diffs](https://1kbgz.github.io/spaday-diffs/lite/). The Diffs example runs file updates,
line-selection handlers, and transports synchronization in Python through Pyodide.

The page installs the Python wheels in a Pyodide Web Worker and loads each wheel's browser assets on
the main thread. When an example exports a transports `Server`, the runner detects it and uses
`postMessage` as an in-browser wire:

```text
browser Store → transports JS Client → Web Worker → Python Server/Session
              ← authoritative accepted patch ←
```

This preserves Python model validation, background updates, and server-authoritative edits. No HTTP
or WebSocket server is created.

Use the deployed server examples for behavior that inherently crosses browser processes: shared state
between tabs or users, clustering, SSR, host-framework mounting, and external services. When Pyodide
does connect to a deployed service, transports already detects `sys.platform == "emscripten"` and
implements `Client.connect()` with the browser's native `WebSocket` or `EventSource`.

## Run the notebook examples in JupyterLite

Both ends WebAssembly: the Pyodide kernel runs your Python, and the [notebook widget](notebook.md)
(which bundles the spaday runtime and wasm core) renders the tree in the notebook frontend — no
server. [Open the interactive examples](https://1kbgz.github.io/spaday/lite/lab/index.html?path=spaday-demo.ipynb)
and run all cells. The notebook runs these packaged examples directly:

- [`widget.py`](../../spaday/examples/widget.py) for rendering and client-side actions;
- [`devices.py`](../../spaday/examples/devices.py) for reactive device controls;

The [standalone worker example](https://1kbgz.github.io/spaday/lite/js/examples/pyodide.html) runs
[`pyodide.py`](../../spaday/examples/pyodide.py) with fully interactive Python-owned state and
rendering. Its worker loads the Pyodide wheel published with the documentation site.

```bash
make jupyterlite        # builds the site into dist/lite (wheel + demo notebook included)
make test-jupyterlite   # or: drive the site's REPL in Chromium end-to-end
```

Serve `dist/lite` from any static host. The build copies the core wheel, dependency wheels and browser
assets, standalone runner, and notebook into the site. The spaday wheel installs from the site's own wheel index
(`%pip install spaday anywidget`); `anywidget` and `pydantic` come from PyPI. Widget **frontend**
extensions cannot be `%pip install`ed at runtime — the site build bundles them (`jupyterlab_widgets`
for the ipywidgets manager plus `anywidget`; see the `jupyterlite` Make target). A Lite site built
without them shows the widget's text repr instead of the rendered tree.

**If a previously visited site misbehaves after a redeploy** (e.g. an old wheel version, or missing
files): JupyterLite caches hard — a service worker plus browser storage can keep serving the previous
build's kernel and packages. Hard refresh (Cmd/Ctrl+Shift+R), or clear the site's data (service
worker + IndexedDB) and reload.
