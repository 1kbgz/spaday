# How spaday compares to alternatives

This page is for someone choosing how to put a Python-backed UI in front of users. It compares spaday
with the other ways to do that and says when each one is the better pick. Read
[How spaday works](concepts.md) first; this page repeats only what the comparison needs.

## Where does the code run?

Consider a dashboard with a Details button and a Save button. In spaday, Python attaches
`Toggle(by_id("details"), "hidden")` to the Details button. The browser can open and close the
panel after the Python process that built the tree exits. Save can use `CallEndpoint` to submit
edits to an existing API, or a two-way binding can keep a field in sync with a hosted model.
The choice is per interaction. [Actions and bindings](behavior.md) · [Model synchronization](transports.md)

The component tree, including those actions, is serializable. An application can serve it as a
page, mount it inside an existing site, or display it through an anywidget in a notebook. The host
supplies the component assets and any endpoints or model connections the tree uses. This is useful
when the same controls belong in both an analyst's notebook and a production dashboard.
[Serving and embedding](serving.md) · [Notebook widgets](notebook.md)

## Side by side

The state column describes a typical server deployment. Browser-only exports and client-side
handlers can change which interactions reach Python.

| Tool                                                                               | Where an interaction runs                                                           | State per viewer                                                   | Components                                            | Common hosts                            |
| ---------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------- | ------------------------------------------------------------------ | ----------------------------------------------------- | --------------------------------------- |
| [Streamlit](https://docs.streamlit.io/develop/concepts/architecture/session-state) | Python reruns the script or a fragment                                              | Session per browser tab                                            | Built-in widgets and custom components                | Web app                                 |
| [Gradio](https://gradio.app/guides/state-in-blocks)                                | Python function or a browser-side listener                                          | Optional session state in `gr.State`                               | Gradio controls and custom HTML components            | Web app, notebook, Gradio-Lite          |
| [Dash](https://dash.plotly.com/sharing-data-between-callbacks)                     | Python callback or clientside JavaScript                                            | Stateless callback workers, browser or shared storage for app data | React components with Python bindings                 | Web app, Jupyter                        |
| [NiceGUI](https://nicegui.io/documentation/element)                                | Python event handler or browser-side JavaScript                                     | Python can keep per-client state                                   | Vue, Quasar, arbitrary HTML tags                      | Web app, native window                  |
| [Reflex](https://reflex.dev/docs/advanced-onboarding/how-reflex-works/)            | Backend Python handlers, browser-side expressions and event actions                 | Backend state per client                                           | React components and Python wrappers                  | Web app                                 |
| [Panel](https://panel.holoviz.org/)                                                | Reactive Python functions or JavaScript links                                       | Bokeh document per server session                                  | Panel components, Bokeh models, ipywidgets            | Web app, notebook, Pyodide export       |
| [Shiny for Python](https://shiny.posit.co/py/)                                     | Reactive Python functions                                                           | Reactive state per server session                                  | Shiny inputs and outputs, ipywidgets via shinywidgets | Web app, Shinylive                      |
| [Solara](https://solara.dev/documentation/advanced/understanding/solara-server)    | Python components and widget callbacks                                              | Virtual kernel per page on Solara server                           | React-style Python components, ipywidgets             | Web app, notebook                       |
| [Voilà](https://voila.readthedocs.io/)                                             | Notebook callbacks in Python                                                        | Kernel per viewer                                                  | Notebook outputs and ipywidgets                       | Web app served from a notebook          |
| JavaScript frontend + Python API                                                   | Browser JavaScript, Python for API requests                                         | App chooses browser, server, or both                               | React, Vue, Svelte, or other npm packages             | Web app, embedded UI                    |
| [Templates + htmx](https://htmx.org/docs/)                                         | Server renders HTML on request, browser swaps fragments                             | App chooses what persists between requests                         | HTML from the app's templates                         | Web app                                 |
| spaday                                                                             | Browser actions and bindings, Python through an endpoint, model, or browser runtime | Browser Store, optional shared or per-session model                | HTML, custom elements, typed design-system packages   | Web app, embedded UI, notebook, Pyodide |

## Choosing a Python UI framework

**Gradio** is a good fit for a model demo. Give `Interface` a Python function and its input and output types. For expensive work, event
listeners can share a queue and a concurrency limit, such as two jobs for two GPUs. Supported property
updates can run in the browser with `js=True`. [Quickstart](https://gradio.app/guides/quickstart) ·
[Queuing](https://gradio.app/guides/queuing) · [Client-side
functions](https://gradio.app/guides/client-side-functions)

**NiceGUI** fits an internal tool where buttons call Python services. Its Vue and Quasar controls accept Python event handlers. A handler can be async, throttle
frequent events, or receive selected event fields. Use a JavaScript handler for a browser-only action
such as copying to the clipboard. [NiceGUI events](https://nicegui.io/documentation/generic_events)

**Reflex** compiles the UI to React. Var expressions run in the browser. A backend state handler runs
Python and sends state changes over a WebSocket. This fits a team that wants to wrap an existing React
library and manage page state with Python classes. [How Reflex
works](https://reflex.dev/docs/advanced-onboarding/how-reflex-works/)

**Streamlit** fits an analysis you can already run top to bottom. The script describes the page in
execution order, and Session State retains values across reruns in the same tab. A fragment can rerun
just the part that depends on a changed input. [Streamlit fragments](https://docs.streamlit.io/develop/concepts/architecture/fragments)

**Dash** fits a dashboard whose figures share inputs. Declare a component tree in Python and connect
component properties with callbacks. A server callback can run on any available worker, so store
shared data somewhere each worker can reach. A clientside callback runs JavaScript in the browser.
[Dash callbacks and shared state](https://dash.plotly.com/sharing-data-between-callbacks) ·
[Clientside callbacks](https://dash.plotly.com/clientside-callbacks)

**spaday** can combine controls from several packages, keep a draft in the browser, and sync selected fields. The author learns
an action vocabulary and supplies services for work that requires Python. [Components and design
systems](components.md) · [Actions and bindings](behavior.md)

## Bring your own UI components

Suppose your team already ships `<team-picker>`. Its JavaScript `teams` property takes an array of
objects, and selecting a team emits a `team-selected` DOM event with the ID in `detail.id`. Load the
element's JavaScript and any styles on the page. The Python side can then use that contract directly:

```python
from spaday import SetField, element, event_prop

picker = (
    element("team-picker")
    .prop("teams", [{"id": "ops", "name": "Operations"}])
    .on("team-selected", SetField("team_id", event_prop("detail.id")))
)
```

Mount the tree with a Store, and selecting Operations writes `"ops"` to its `team_id` field in the
browser. This takes no Python wrapper or manifest. For a whole design system, generate typed Python
classes from its Custom Elements Manifest. A `ComponentPackage` can supply the same JavaScript and
CSS to a served page and a notebook widget. For a library such as Lightweight Charts, whose API
expects calls to `setData`, write a custom element with a property setter that makes that call.
[Generate typed classes](cem.md) · [Package assets](serving.md#install-an-external-component-package)
· [Wrap an imperative library](wrappers.md)

The component you already own matters. NiceGUI also accepts arbitrary HTML tags through
`ui.element` and supports browser-side event handlers. Gradio's `gr.HTML` accepts HTML, CSS and
JavaScript and exposes `trigger` for Gradio events. Reflex provides a Python wrapper API for React
components, a good fit for an existing React library. Spaday is a good fit when a team's shared UI
already exposes web components and the same controls and event bindings belong on a page and in a
notebook. [NiceGUI elements](https://nicegui.io/documentation/element) ·
[Gradio custom HTML components](https://gradio.app/guides/custom-HTML-components) ·
[Reflex React wrappers](https://reflex.dev/docs/wrapping-react/overview/)

## What does a click handler refer to?

In Reflex, the Python expression `rx.button("−", on_click=State.decrement)` reads like the
operation the user requested. The author defines `decrement` once on an `rx.State` class.
When the user clicks, Reflex sends an event to the backend, runs the method against that
client's state, and sends the changed values to the React frontend. A method can read the
current count and subtract one in ordinary Python. Triggers such as input changes can also
supply arguments to a handler. [Reflex architecture](https://reflex.dev/docs/advanced-onboarding/how-reflex-works/)
· [Event arguments](https://reflex.dev/docs/events/event-arguments/)

In spaday the second argument to `.on` is an action. Naming an action once gives the button
a similarly short spelling. For a Python-owned counter in a browser worker:

```python
from spaday import SendPatch, element

decrement = SendPatch("counter", "step", -1)
button = element("button", type="button").text("−").on("click", decrement)
```

The click sends the model name, field name and value to the worker. The application's
`WorkerApp` intent handler interprets `step`, subtracts one from the count, and renders the
updated tree. The browser applies the diff. That dispatch is extra code compared with the
Reflex method reference. For a boolean control, a named `ToggleField("expanded")` can
update the browser Store directly. Both bindings serialize with the tree.
[Worker counter example](pyodide.md) · [Store actions](behavior.md)

Which spelling is useful depends on what the handler needs. NiceGUI can pass event arguments
to a Python callable. Gradio's `button.click(fn, inputs, outputs)` makes the component values
a function consumes and produces visible at the binding site. PyScript's `@when` can attach
Python running in the browser to a DOM event, including a custom event. A spaday component
can publish such an event with `Emit`. The host page supplies the Python runtime and listener.
[NiceGUI events](https://nicegui.io/documentation/generic_events) ·
[Gradio event listeners](https://gradio.app/guides/blocks-and-event-listeners) ·
[PyScript events](https://docs.pyscript.net/2026.6.2/api/events/)

For a shared counter, a PyScript listener can call the same Python `decrement` method that runs
on the host. Bind the button to `Emit("counter-decrement")`, load the handler in the browser,
and have it write the result to the counter's Spaday Store. Once PyScript and the model are ready,
the local display can update during the click. Transports carries the change to the other views.

Concurrent clicks need a merge rule. For example, give each active writer its own entry in a
transports CRDT map and display their sum. If two views both start at zero and click before either
receives the other's update, each shows −1 immediately and both settle on −2. The host can
decrement its own entry through the same method. Assigning −1 twice to a single shared register
would lose one click. [Collaborative fields](transports.md#bind-collaborative-crdt-fields)

## Server-side reactivity: Panel, Shiny, and Solara

Panel, Shiny for Python, and Solara give you a reactive graph in Python. Widgets are inputs to it,
dependent values recompute when inputs change, and a server deployment maintains reactive state for each session. When
the interesting work is in Python, this is a strong model: you write the analysis as a reactive graph and
the UI comes with it. Panel runs on the [Bokeh](https://bokeh.org) server and also offers JavaScript links between widgets
for cases that should not round trip. Shiny's reactivity is per session and fine-grained. Solara writes
React-style components in Python on top of [ipywidgets](https://ipywidgets.readthedocs.io).

spaday's reactive engine lives in the browser and is narrower by design: it evaluates field bindings
and computed expressions over a signal store rather than arbitrary Python. That narrowness is what makes
it shippable as data and lets a two-way control or a derived value update with no server. These tools
and spaday also combine. spaday's widget is an [anywidget](https://anywidget.dev), so a spaday tree can sit inside a Panel,
Solara, Shiny, or [Marimo](https://marimo.io) app when one of those is the host you want.

## Notebook widgets: ipywidgets and Voilà

ipywidgets sync widget state over the Jupyter comm, and [Voilà](https://voila.readthedocs.io) turns a notebook into an app by running a
kernel per viewer. spaday's notebook host is the same engine as its web host with a different wire. A
tree developed in a notebook is served as a web app unchanged, and the web app needs no kernel per
viewer.

## A Python server with a JavaScript frontend

A [FastAPI](https://fastapi.tiangolo.com) or [Django](https://www.djangoproject.com) API with a frontend written in React, Vue, or Svelte is the most flexible option and
the one most web teams reach for. Everything the browser can do is available, the frontend scales as far
as the API does, and the component ecosystem is all of npm. The costs are a second codebase, a build
pipeline, an API contract between the two, and the fact that people who only write Python cannot change
the UI.

spaday keeps this architecture (client-side logic, static assets, a plain API) and lets you write it
from Python. The components are real web components, the assets are static files, and any Python server
can serve the tree. The difference is where JavaScript goes. In a frontend you write it inline,
anywhere. In spaday the tree carries a fixed action vocabulary, and JavaScript lives in handlers
registered on the page and called by name with `NamedJs`, or in a [wrapper](wrappers.md) around an
imperative library. You can still write any JavaScript you need; it is referenced from the tree instead
of embedded in it, which is what keeps the tree serializable. If you already have a JavaScript frontend,
spaday does not replace it. The `fragment` rung of the integration ladder puts a spaday tree in one node
of a page you own.

## Server-rendered HTML: templates and htmx

Django or [Jinja](https://jinja.palletsprojects.com) templates, with [htmx](https://htmx.org) or [Turbo](https://turbo.hotwired.dev) for partial updates, render HTML on the server and swap
fragments into the page. This fits CRUD apps where the server already renders the result of an edit. A spaday page loads
a browser runtime and component assets up front. Subsequent local actions can update the mounted tree
without fetching another fragment.

## Python in the browser

[PyScript](https://pyscript.net/), [Shinylive](https://shinylive.io/py/), [Gradio-Lite](https://gradio.app/4.44.1/guides/gradio-lite),
and [Panel's Pyodide export](https://panel.holoviz.org/how_to/wasm/convert.html) let application code
run in browser Python. Choose that model when a callback needs a Python library that runs in Pyodide.

spaday can also build its tree in [Pyodide](pyodide.md). If Python builds the tree ahead of time,
the browser needs only the tree, the spaday runtime, and the selected component assets to execute
local actions.

## The Quansight criteria, with spaday added

In 2022 Quansight published
[Dash, Voilà, Panel, and Streamlit: our thoughts on the big four dashboarding tools](https://quansight.com/post/dash-voila-panel-streamlit-our-thoughts-on-the-big-four-dashboarding-tools/).
The table revisits its eight criteria with current framework APIs. For scalability, it lists the
resources a deployment keeps for each viewer. For ease of use, it shows what an author starts with.

| Criterion      | Dash                                                                                 | Voilà                                                                                             | Panel                                                                                                | Streamlit                                                                                            | spaday                                                             |
| -------------- | ------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------ |
| Built for      | Interactive analytical dashboards                                                    | Publishing an existing notebook                                                                   | Reactive data applications                                                                           | Turning Python scripts into apps                                                                     | Browser UIs with local interactions and optional shared models     |
| Jupyter        | [Run Dash in a notebook](https://dash.plotly.com/dash-in-jupyter)                    | Notebook is the application                                                                       | Display and develop components in cells                                                              | An app runs as a Streamlit script                                                                    | Display the same tree as an anywidget or web page                  |
| Scalability    | Stateless callback workers, app chooses storage                                      | One kernel per connected viewer                                                                   | Per-session document on the Bokeh server                                                             | Per-tab session with Python reruns                                                                   | Browser Store, optional transports session or shared model         |
| Multi-page     | [Dash Pages](https://dash.plotly.com/urls)                                           | Serve a directory of notebooks                                                                    | [Serve multiple apps at distinct paths](https://panel.holoviz.org/tutorials/intermediate/serve.html) | [Page and navigation APIs](https://docs.streamlit.io/develop/api-reference/navigation/st.navigation) | URL-bound `Switch` within a page, `mount_site` for separate routes |
| Ease of use    | Declare a layout and connect properties with callbacks                               | Run Voilà on a working widget notebook                                                            | Bind a Python function to widgets                                                                    | Add widget and output calls to a script                                                              | Build a tree, attach actions or bindings, and serve it             |
| Authentication | [Basic Auth or Dash Enterprise](https://dash.plotly.com/authentication)              | Use the [host deployment](https://voila.readthedocs.io/en/stable/deploy.html), such as JupyterHub | [OAuth providers](https://panel.holoviz.org/how_to/authentication/configuration.html)                | [OpenID Connect with `st.login`](https://docs.streamlit.io/develop/api-reference/user/st.login)      | Protect page, asset, API and wire routes in the host framework     |
| Big data       | [Fetch grid rows in blocks](https://dash.plotly.com/dash-ag-grid/infinite-row-model) | Aggregate in the kernel before displaying results                                                 | Dask and Datashader for server-side aggregation                                                      | [Dataframes and lazy data sources](https://docs.streamlit.io/develop/concepts/design/dataframes)     | Virtualized tables, browser or server-side Perspective engine      |
| Styling        | Component props and CSS                                                              | [Notebook templates](https://voila.readthedocs.io/en/latest/customize.html)                       | Templates and themes                                                                                 | App theme and custom components                                                                      | Design-system packages and CSS custom properties via `css()`       |

Three choices matter when deploying spaday:

- **Who owns the page?** A notebook view can use widget comms. On a website, `mount_site` lets several pages share assets and the host's authentication middleware. Within one page, a URL-bound `Switch` supports back and forward navigation, and `Lazy` can fetch a branch when it first opens. A static tree with local actions needs only its browser assets. [Serve and embed](serving.md)
- **Where is the data processed?** Panel integrates with Dask and Datashader for server-side computation. In spaday, regular-table renders the visible cells. A Perspective viewer can aggregate Arrow data in the browser, or connect to a server-side engine. Virtualizing a table limits the cells rendered. Memory use also depends on which engine holds the rows. [spaday-regular-table](https://github.com/1kbgz/spaday-regular-table) · [spaday-perspective](https://github.com/1kbgz/spaday-perspective)
- **Who supplies the controls?** Choose a design for spaday's generic controls or use a package's concrete elements directly. A team with an existing design system can bind its manifest, set theme tokens from Python and replace individual elements with its own variants. [Customizing components](customizing.md)

## Trade-offs

**Interactions that need Python.** Exploratory analysis and per-click model inference are the
clearest cases. In Streamlit, Panel, or Shiny the handler is a Python function. In spaday it is the same
function behind an endpoint, called with `CallEndpoint`, or a model edit sent with `SendPatch` that the
server answers. With an endpoint, the application owns the computation and its deployment. Local actions on the page can continue while the request is pending.

**Custom JavaScript: any you need, by reference.** The action vocabulary is small so that a tree
stays data that is safe to serialize and ship. When a page needs more, `NamedJs` calls a handler
registered on the page by name, and a [wrapper](wrappers.md) puts an imperative library behind a
component with typed props. Both keep the tree serializable. Both are about as much JavaScript as a
Dash clientside callback or a Panel link, written once and referenced from Python instead of pasted
inline.

**An existing frontend: embed spaday in it.** The integration ladder runs from `serve` down to a
`fragment`, which renders a spaday tree in one node of a page you own, and the assets can be mounted
under a prefix of your app. A team with a React or Vue frontend adds a Python-authored region without
giving anything up, and two libraries on one page can [share one engine](customizing.md).

**Shared and private state.** A dashboard can show a shared live feed while each viewer edits a
private form. A transports `Hub` routes connections to tenant sessions, and separate namespaces let
the tree bind controls to different models. Capacity depends on model sizes, update frequency, and
how many viewers receive each update. [Sync a UI to a server](transports.md)

**Age: behind.** Streamlit and Dash have had years of components, hosting options, and answered
questions. spaday and its component packages are newer, and its ecosystem is the web-component libraries
it binds to rather than a catalog of its own. That is a bet that web-component libraries outlast any one
Python catalog, and the bet is too young to judge.
