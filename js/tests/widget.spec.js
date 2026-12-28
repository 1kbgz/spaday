import { test, expect } from "@playwright/test";
import { widgetKernel } from "./widget-kernel";

// The spaday anywidget ESM (dist/cdn/widget.js) end-to-end against a fake anywidget model: it mounts a
// tree, applies a minimal diff when `_tree` changes (live elements preserved), runs the action DSL
// client-side, and forwards a SendPatch intent to the kernel over the model. The wasm core is inlined
// in the bundle, so there is no kernel and nothing to fetch.

test.beforeEach(async ({ page }) => {
  await page.goto("/tests/widget.html");
  await page.waitForFunction(() => window.__widget);
});

test("renders the tree, then patches the live DOM on a _tree change", async ({
  page,
}) => {
  const result = await page.evaluate(async () => {
    const { widget, fakeModel } = window.__widget;
    const span = (s) => ({ tag: "span", props: { textContent: { Str: s } } });
    const tree = (s) => ({
      tag: "div",
      props: { id: { Str: "root" } },
      slots: { default: [span(s)] },
    });

    const model = fakeModel({ _tree: tree("a") });
    const el = document.createElement("div");
    await widget.initialize();
    const cleanup = await widget.render({ model, el });

    const before = el.innerHTML;
    el.querySelector("span").__orig = true; // prove the next update reuses this node
    model.set("_tree", tree("b")); // a Python-side widget.update(...) lands as this change
    const after = el.innerHTML;
    const sameNode = el.querySelector("span").__orig === true;

    cleanup();
    return {
      before,
      after,
      sameNode,
      childrenAfterCleanup: el.children.length,
    };
  });

  expect(result.before).toBe('<div id="root"><span>a</span></div>');
  expect(result.after).toBe('<div id="root"><span>b</span></div>');
  expect(result.sameNode).toBe(true); // incremental diff/applyPatch, not a re-render
  expect(result.childrenAfterCleanup).toBe(0); // cleanup detaches the mounted root
});

test("runs a client-side action and forwards a SendPatch intent to the model", async ({
  page,
}) => {
  const result = await page.evaluate(async () => {
    const { widget, fakeModel } = window.__widget;
    // a button carrying two actions in sequence: a client-side Toggle (no round-trip) and a SendPatch
    // (the model-edit intent the host forwards to Python).
    const tree = {
      tag: "div",
      slots: {
        default: [
          {
            tag: "button",
            props: { id: { Str: "b" } },
            events: {
              click: {
                kind: "seq",
                actions: [
                  { kind: "toggle", target: { ref: "this" }, prop: "hidden" },
                  {
                    kind: "patch",
                    model: "demo",
                    field: "ping",
                    value: { expr: "lit", value: true },
                  },
                ],
              },
            },
          },
        ],
      },
    };

    const model = fakeModel({ _tree: tree });
    const el = document.createElement("div");
    document.body.appendChild(el);
    await widget.initialize();
    await widget.render({ model, el });

    const button = el.querySelector("#b");
    button.click();
    return { hidden: button.hidden, sent: model._sent };
  });

  expect(result.hidden).toBe(true); // the Toggle ran in the browser
  expect(result.sent).toHaveLength(1); // exactly the SendPatch intent
  expect(result.sent[0]).toEqual({
    type: "spaday:patch",
    detail: { model: "demo", field: "ping", value: true },
  });
});

test("two-way binds a control to the widget _state (notebook reactive)", async ({
  page,
}) => {
  const result = await page.evaluate(async () => {
    const { widget, fakeModel } = window.__widget;
    const model = fakeModel({
      _state: { on: false },
      _tree: {
        tag: "input",
        props: { type: { Str: "checkbox" } },
        bindings: { checked: { field: "on", mode: "two-way" } },
      },
    });
    const el = document.createElement("div");
    document.body.appendChild(el);
    await widget.initialize();
    await widget.render({ model, el });

    const box = el.querySelector("input");
    const seededUnchecked = box.checked; // inbound: _state.on=false → unchecked on mount
    box.checked = true;
    box.dispatchEvent(new Event("change")); // outbound: control → _state
    const stateAfterToggle = model.get("_state");
    model.set("_state", { on: false }); // inbound from "Python": _state → control
    return { seededUnchecked, stateAfterToggle, recheckedFalse: box.checked };
  });
  expect(result.seededUnchecked).toBe(false); // initial _state flowed to the control
  expect(result.stateAfterToggle).toEqual({ on: true }); // the control wrote _state back
  expect(result.recheckedFalse).toBe(false); // a Python-side _state change updated the control
});

test("widget cleanup aborts pending managed requests", async ({ page }) => {
  expect(
    await page.evaluate(async () => {
      const { widget, fakeModel } = window.__widget;
      let signal;
      window.fetch = (_url, options) => {
        signal = options.signal;
        return new Promise(() => {});
      };
      const model = fakeModel({
        _tree: {
          tag: "button",
          events: {
            click: {
              kind: "call",
              method: "GET",
              url: "/test",
              request: { key: "test" },
            },
          },
        },
      });
      const el = document.createElement("div");
      document.body.append(el);
      const cleanup = await widget.render({ model, el });
      el.firstElementChild.click();
      cleanup();
      return signal.aborted;
    }),
  ).toBe(true);
});

test("Python callbacks patch both notebook views and detach when a view closes", async ({
  page,
}) => {
  const kernel = await widgetKernel("-u", [
    "-c",
    `
import json,sys
from spaday.examples.widget import word_count
widget=word_count()
for line in sys.stdin:
    message=json.loads(line)
    if message:
        widget._msg_callbacks(widget, message, [])
    print(json.dumps(widget._tree))
widget.close()
`,
  ]);
  try {
    const tree = await kernel.call({});
    await page.exposeFunction("updateWords", (message) => kernel.call(message));
    await page.evaluate(async (tree) => {
      const { widget, fakeModel } = window.__widget;
      const model = fakeModel({ _tree: tree });
      window.sent = [];
      let queue = Promise.resolve();
      model.send = (message) => {
        sent.push(message);
        queue = queue.then(async () =>
          model.set("_tree", await window.updateWords(message)),
        );
      };
      window.views = [];
      for (let i = 0; i < 2; i++) {
        const el = document.body.appendChild(document.createElement("div"));
        const dispose = await widget.render({ el, model });
        views.push({ el, dispose });
      }
    }, tree);
    await page.locator("textarea").first().fill("One two");
    await expect(page.locator("output")).toHaveText(["2 words", "2 words"]);
    await expect(page.locator("textarea").first()).toHaveValue("One two");
    await page.evaluate(() => {
      views[0].dispose();
      views[0].el.dispatchEvent(
        new CustomEvent("spaday:handler", { detail: sent[0].detail }),
      );
    });
    await page.locator("textarea").fill("three");
    await expect(page.locator("output")).toHaveText("1 word");
    expect(
      await page.evaluate(() => sent.map(({ detail }) => detail.value)),
    ).toEqual(["One two", "three"]);
    await page.evaluate(() => views[1].dispose());
    await expect(page.locator("textarea")).toHaveCount(0);
  } finally {
    kernel.close();
  }
});
