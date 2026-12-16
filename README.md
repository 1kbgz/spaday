<a href="https://github.com/1kbgz/spaday">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://github.com/1kbgz/spaday/raw/main/docs/img/logo-dark.webp?raw=true">
    <img alt="spaday logo, a face with a facemask and lemon slices bounded by a browser window" src="https://github.com/1kbgz/spaday/raw/main/docs/img/logo-light.webp?raw=true" width="500">
  </picture>
</a>

[![Build Status](https://github.com/1kbgz/spaday/actions/workflows/build.yaml/badge.svg?branch=main&event=push)](https://github.com/1kbgz/spaday/actions/workflows/build.yaml)
[![codecov](https://codecov.io/gh/1kbgz/spaday/branch/main/graph/badge.svg)](https://codecov.io/gh/1kbgz/spaday)
[![License](https://img.shields.io/github/license/1kbgz/spaday)](https://github.com/1kbgz/spaday)
[![PyPI](https://img.shields.io/pypi/v/spaday.svg)](https://pypi.python.org/pypi/spaday)

Reactive web-component UIs **configured in Python, executed in the browser**.

**[Browse the standalone examples](https://1kbgz.github.io/spaday/lite/js/examples/standalone.html)**
or [open the interactive notebook](https://1kbgz.github.io/spaday/lite/lab/index.html?path=spaday-demo.ipynb).
Python runs in Pyodide, so nothing needs to be installed locally.

## Overview

Build a Python tree from standard HTML tags, your own web components, and controls from opt-in packages.
Once the page loads a custom element, use its tag, JavaScript properties, and DOM events directly.
If your design system ships a [Custom Elements Manifest](https://github.com/webcomponents/custom-elements-manifest),
you can [generate typed Python classes](docs/src/cem.md) for the catalog.
Attach behavior as **declarative data**: an action DSL (toggle a prop, send a model edit, call an
endpoint) and reactive **bindings** (a control two-way-bound to a state field, or a prop computed from
others). spaday's JavaScript runtime renders the tree to real web components and interprets that
behavior **client-side** — so a toggle or a derived value updates with no round-trip to Python.

That UI state is a [transports](https://github.com/1kbgz/transports) model, so it syncs over any
connection (WebSocket, SSE, Jupyter comm) and any codec; the same tree drops into a web app or a Jupyter
notebook unchanged.

Like transports, spaday is a **Rust core with thin bindings**: the component tree, the diff engine, the
CEM parser, the action interpreter, and the reactive engine live in Rust and compile to **PyO3** (Python
authors the tree) and **wasm** (the browser runs it). One core, two bindings.

```python
from spaday import Widget, element

# a checkbox two-way-bound to a state field, rendered in a Jupyter cell
ui = element("input", type="checkbox").bind("checked", "on", mode="two-way")
w = Widget(ui, state={"on": True})
w  # flip the switch → w.state["on"] flips in Python; set w.state → the switch follows
```

## Install

```bash
pip install spaday            # core: author + serialize component trees
pip install "spaday[widget]"  # + the Jupyter / anywidget host
```

## Component ecosystem

Install only the integrations an application uses. Each package provides typed Python components and
registers its browser assets with spaday:

### Design Systems

- [spaday-blueprint](https://github.com/1kbgz/spaday-blueprint) — [BlueprintUI](https://blueprintui.dev/docs/components).
- [spaday-calcite](https://github.com/1kbgz/spaday-calcite) — [Calcite Design System](https://developers.arcgis.com/calcite-design-system/components/).
- [spaday-evangelion](https://github.com/1kbgz/spaday-evangelion) — 47 [Evangelion UI](https://www.ff.bio/ui/evangelion) components with a [live gallery](https://1kbgz.github.io/spaday-evangelion/lite/?example=gallery).
- [spaday-fluent](https://github.com/1kbgz/spaday-fluent) — [Fluent UI](https://storybooks.fluentui.dev/react/).
- [spaday-lion](https://github.com/1kbgz/spaday-lion) — [Lion](https://lion.js.org/components/).
- [spaday-magicui](https://github.com/1kbgz/spaday-magicui) — 79 [Magic UI](https://magicui.design) components with a [live gallery](https://1kbgz.github.io/spaday-magicui/lite/?example=gallery).
- [spaday-spectrum](https://github.com/1kbgz/spaday-spectrum) — [Adobe Spectrum Web Components](https://opensource.adobe.com/spectrum-web-components/).
- [spaday-ui5](https://github.com/1kbgz/spaday-ui5) — [UI5](https://ui5.github.io/webcomponents/).
- [spaday-vaadin](https://github.com/1kbgz/spaday-vaadin) — [vaadin](https://vaadin.com/docs/latest/components).
- [spaday-webawesome](https://github.com/1kbgz/spaday-webawesome) — [WebAwesome](https://webawesome.com).

### Individual Components

- [spaday-codemirror](https://github.com/1kbgz/spaday-codemirror) — [CodeMirror 6](https://codemirror.net/) code editor.
- [spaday-collab](https://github.com/1kbgz/spaday-collab) — optional shared pointers and hover outlines for collaborative applications.
- [spaday-dagre](https://github.com/1kbgz/spaday-dagre) — interactive directed-graph rendering with [dagre](https://github.com/dagrejs/dagre) layout.
- [spaday-diffs](https://github.com/1kbgz/spaday-diffs) — read-only file comparisons and patches with line selection and annotations from [Pierre Diffs](https://diffs.com).
- [spaday-lightweight-charts](https://github.com/1kbgz/spaday-lightweight-charts) — reactive [TradingView Lightweight Charts](https://github.com/tradingview/lightweight-charts).
- [spaday-perspective](https://github.com/1kbgz/spaday-perspective) — live [Perspective](https://perspective-dev.github.io) workspaces and datagrids.
- [spaday-regular-layout](https://github.com/1kbgz/spaday-regular-layout) — [serializable resizable panel layouts](https://github.com/texodus/regular-layout).
- [spaday-regular-table](https://github.com/1kbgz/spaday-regular-table) — [viewport-virtualized high-performance data tables](https://github.com/finos/regular-table).
- [spaday-studio](https://github.com/1kbgz/spaday-studio) — AI-native visual development environment.
- [spaday-trees](https://github.com/1kbgz/spaday-trees) — virtualized project and repository trees from [Pierre](https://trees.software/docs).
- [spaday-vega](https://github.com/1kbgz/spaday-vega) — [Vega](https://vega.github.io/vega/) and [Vega-Lite](https://vega.github.io/vega-lite/) visualizations.

The [spaday-shoelace](https://github.com/1kbgz/spaday-shoelace) compatibility package installs `spaday-webawesome`.

Select an installed integration by its entry-point name, for example `serve(page, packages=["trees"])`.

Peer authors can use [spaday-shadcn](https://github.com/1kbgz/spaday-shadcn) to expose React components as custom elements from JavaScript.

## Documentation

- **[Tutorial](docs/src/tutorial.md)** — build your first interactive UI, step by step (in a notebook).
- **How-to guides** — [author a component tree](docs/src/components.md),
  [add behavior and reactivity](docs/src/behavior.md),
  [serve and embed an app](docs/src/serving.md),
  [theme it and ship your own variant](docs/src/customizing.md),
  [use it in a notebook](docs/src/notebook.md),
  [run Python UI logic in Pyodide](docs/src/pyodide.md),
  [sync to a server over transports](docs/src/transports.md),
  [wrap an imperative JS library](docs/src/wrappers.md),
  [generate typed classes from a manifest](docs/src/cem.md).
- **[API reference](docs/src/api.md)** — the Python surface.
- **[How spaday works](docs/src/concepts.md)** — the architecture and the reasoning behind it.
- **[How spaday compares to alternatives](docs/src/comparison.md)** — Streamlit, Dash, Panel, NiceGUI, Gradio, Reflex, notebook apps, and a JavaScript frontend with a Python API.

> [!NOTE]
> This library was generated using [copier](https://copier.readthedocs.io/en/stable/) from the [Base Python Project Template repository](https://github.com/python-project-templates/base)
