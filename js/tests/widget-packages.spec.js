import { test, expect } from "@playwright/test";
import { widgetKernel } from "./widget-kernel";

test("loads WebAwesome from Python comm buffers once for five offline widgets", async ({
  page,
}) => {
  const kernel = await widgetKernel(
    "../spaday/tests/widget_packages_bridge.py",
  );
  try {
    const { result } = await kernel.call({ op: "describe" });
    await page.exposeFunction("kernelMessage", (content) =>
      kernel.call({ op: "receive", content }),
    );
    await page.goto("/tests/widget.html");
    await page.waitForFunction(() => window.__widget);
    await page.context().setOffline(true);
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    const requests = [];
    page.on("request", (request) => {
      if (/^https?:/.test(request.url())) requests.push(request.url());
    });
    const count = await page.evaluate(async (description) => {
      const { widget, fakeModel } = window.__widget;
      let requests = 0;
      const displays = [];
      for (let i = 0; i < 5; i++) {
        const model = fakeModel(description);
        model.send = async (content) => {
          requests++;
          const response = await window.kernelMessage(content);
          for (const { content: reply, buffers } of response.messages)
            model._emit(
              "msg:custom",
              reply,
              buffers.map((b) =>
                Uint8Array.from(atob(b), (c) => c.charCodeAt(0)),
              ),
            );
        };
        const el = document.createElement("div");
        document.body.append(el);
        displays.push(widget.render({ model, el }));
      }
      window.displays = await Promise.all(displays);
      return requests;
    }, result);
    expect(count).toBe(1);
    await expect(page.locator("wa-input input")).toHaveCount(5);
    for (const input of await page.locator("wa-input input").all())
      await expect(input).toHaveValue("Ada");
    expect(await page.locator("link[data-spaday-package]").count()).toBe(1);
    expect(errors).toEqual([]);
    expect(requests).toEqual([]);
    await page.evaluate(() => displays.forEach((dispose) => dispose()));
  } finally {
    await kernel.call({ op: "close" });
    kernel.close();
  }
});

for (const [fixture, title] of [
  ["runtime", "a package imports the runtime a Python widget describes"],
  [
    "record-picker",
    "a widget loads the record picker stylesheet and handles its custom event",
  ],
])
  test(title, async ({ page }) => {
    const kernel = await widgetKernel(
      "../spaday/tests/widget_packages_bridge.py",
      [fixture],
    );
    try {
      const { result } = await kernel.call({ op: "describe" });
      await page.exposeFunction("kernelMessage", (content) =>
        kernel.call({ op: "receive", content }),
      );
      await page.goto("/tests/widget.html");
      await page.waitForFunction(() => window.__widget);
      await page.context().setOffline(true);
      await page.evaluate(async (description) => {
        const { widget, fakeModel } = window.__widget;
        const model = fakeModel(description);
        model.send = async (content) => {
          const response = await window.kernelMessage(content);
          for (const { content: reply, buffers } of response.messages)
            model._emit(
              "msg:custom",
              reply,
              buffers.map((b) =>
                Uint8Array.from(atob(b), (c) => c.charCodeAt(0)),
              ),
            );
        };
        const el = document.createElement("div");
        document.body.append(el);
        await widget.render({ model, el });
      }, result);
      await page.locator("button").click();
      if (fixture === "record-picker") {
        await expect(page.locator("button")).toHaveCSS(
          "border-left-color",
          "rgb(102, 51, 153)",
        );
        await expect(page.locator("output")).toHaveText("ops");
      } else await expect(page.locator("button")).toHaveText("handled");
    } finally {
      await kernel.call({ op: "close" });
      kernel.close();
    }
  });

test("loads cyclic modules, computed imports, and relative stylesheet assets offline", async ({
  page,
}) => {
  await page.goto("/tests/widget.html");
  await page.waitForFunction(() => window.__widget);
  await page.context().setOffline(true);
  const result = await page.evaluate(async () => {
    const sources = {
      "index.js": `import { read } from './a.js'; export const initial = read(); const path = './lazy.js'; const lazy = await import(path); globalThis.packageProbe = {initial, lazy: lazy.value, asset: import.meta.resolve('./dot.svg')}; customElements.define('package-probe', class extends HTMLElement {});`,
      "a.js": `import { b } from './b.js'; export function read() { return b; } export const a = 1;`,
      "b.js": `import { a } from './a.js'; export const b = 2; export function readA() { return a; }`,
      "lazy.js": `export const value = 3;`,
      "style.css": `@import './nested/theme.css'; package-probe { --picture: url('./dot.svg'); background-image: var(--picture); }`,
      "nested/theme.css": `package-probe { display: block; width: 19px; height: 21px; }`,
      "dot.svg": `<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"/>`,
    };
    const files = [];
    const chunks = [];
    let offset = 0;
    for (const [path, source] of Object.entries(sources)) {
      const bytes = new TextEncoder().encode(source);
      chunks.push(...bytes);
      files.push({
        path,
        offset,
        length: bytes.length,
        type: path.endsWith(".js")
          ? "text/javascript"
          : path.endsWith(".css")
            ? "text/css"
            : "image/svg+xml",
      });
      offset += bytes.length;
    }
    const spec = {
      name: "probe",
      id: "probe1",
      tags: ["package-probe"],
      imports: [["probe", "a.js"]],
      provides: [],
      assets: [
        ["css", "style.css"],
        ["js", "index.js"],
      ],
    };
    const model = __widget.fakeModel({
      _tree: { tag: "package-probe" },
      _packages: [spec],
    });
    model.send = (content) =>
      queueMicrotask(() =>
        model._emit(
          "msg:custom",
          { type: "spaday:assets", request: content.request, files },
          [new Uint8Array(chunks)],
        ),
      );
    const host = document.createElement("div");
    document.body.append(host);
    await __widget.widget.render({ model, el: host });
    const laterSource = new TextEncoder().encode(
      `import {read} from 'probe'; globalThis.laterProbe = read();`,
    );
    const later = __widget.fakeModel({
      _tree: { tag: "div" },
      _packages: [
        {
          name: "later",
          id: "later1",
          tags: [],
          imports: [],
          provides: [],
          assets: [["js", "index.js"]],
        },
      ],
    });
    later.send = (content) =>
      queueMicrotask(() =>
        later._emit(
          "msg:custom",
          {
            type: "spaday:assets",
            request: content.request,
            files: [
              {
                path: "index.js",
                offset: 0,
                length: laterSource.length,
                type: "text/javascript",
              },
            ],
          },
          [laterSource],
        ),
      );
    await __widget.widget.render({
      model: later,
      el: document.createElement("div"),
    });
    const image = await fetch(packageProbe.asset);
    return {
      ...packageProbe,
      image: await image.text(),
      width: getComputedStyle(host.firstElementChild).width,
      background: getComputedStyle(host.firstElementChild).backgroundImage,
      later: laterProbe,
    };
  });
  expect(result.initial).toBe(2);
  expect(result.lazy).toBe(3);
  expect(result.image).toContain("<svg");
  expect(result.width).toBe("19px");
  expect(result.background).toMatch(/^url\("blob:/);
  expect(result.later).toBe(2);
});

test("rejects changed packages and conflicting versions before registering elements", async ({
  page,
}) => {
  await page.goto("/tests/widget.html");
  await page.waitForFunction(() => window.__widget);
  const errors = await page.evaluate(async () => {
    const load = async (name, id, version) => {
      const spec = {
        name,
        id,
        provides: [["test-library", version]],
        imports: [],
        tags: [],
        assets: [],
      };
      const model = __widget.fakeModel({
        _tree: { tag: "div" },
        _packages: [spec],
      });
      model.send = (c) =>
        queueMicrotask(() =>
          model._emit(
            "msg:custom",
            { type: "spaday:assets", request: c.request, files: [] },
            [new Uint8Array()],
          ),
        );
      try {
        await __widget.widget.render({
          model,
          el: document.createElement("div"),
        });
        return null;
      } catch (error) {
        return error.message;
      }
    };
    return [
      await load("first", "one", "1.0.0"),
      await load("first", "two", "1.0.0"),
      await load("second", "three", "2.0.0"),
    ];
  });
  expect(errors[0]).toBeNull();
  expect(errors[1]).toContain("changed after loading");
  expect(errors[2]).toContain("conflicting versions");
});

async function packageHarness(page) {
  await page.goto("/tests/widget.html");
  await page.waitForFunction(() => window.__widget);
  await page.context().setOffline(true);
  await page.evaluate(() => {
    window.packageModel = (spec, sources) => {
      const files = [];
      const chunks = [];
      for (const [path, source] of Object.entries(sources)) {
        const bytes = new TextEncoder().encode(source);
        files.push({
          path,
          offset: chunks.length,
          length: bytes.length,
          type: path.endsWith(".js")
            ? "text/javascript"
            : path.endsWith(".css")
              ? "text/css"
              : path.endsWith(".json")
                ? "application/json"
                : "image/svg+xml",
        });
        chunks.push(...bytes);
      }
      const model = __widget.fakeModel({
        _tree: { tag: "div" },
        _packages: [{ tags: [], imports: [], provides: [], ...spec }],
      });
      model.send = (content) =>
        queueMicrotask(() =>
          model._emit(
            "msg:custom",
            {
              type: "spaday:assets",
              request: content.request,
              files,
            },
            [new Uint8Array(chunks)],
          ),
        );
      return model;
    };
    window.loadPackage = (model) =>
      __widget.widget.render({ model, el: document.createElement("div") });
  });
}

test("resolves CSS asset queries and preserves SVG fragments", async ({
  page,
}) => {
  await packageHarness(page);
  const result = await page.evaluate(async () => {
    const model = packageModel(
      { name: "css-suffix", id: "css-suffix", assets: [["css", "style.css"]] },
      {
        "style.css":
          '@import "./nested.css?v=2"; .icon { filter: url("./icons.svg#glow"); background-image: url("./icons.svg?v=2"); } @font-face {font-family: test; src: url("./font.woff2?v=2")}',
        "nested.css": ".icon { color: red; }",
        "icons.svg":
          '<svg xmlns="http://www.w3.org/2000/svg"><filter id="glow"/></svg>',
        "font.woff2": "font",
      },
    );
    const dispose = await loadPackage(model);
    const link = document.querySelector(
      'link[data-spaday-package="css-suffix"]',
    );
    const css = await (await fetch(link.href)).text();
    const urls = [...css.matchAll(/url\(([^)]+)\)/g)].map((match) =>
      match[1].replaceAll('"', ""),
    );
    const bodies = await Promise.all(
      urls.map(async (url) => (await fetch(url)).text()),
    );
    dispose();
    return { css, urls, bodies };
  });
  expect(result.urls).toHaveLength(3);
  expect(result.urls[0]).toMatch(/^blob:.*#glow$/);
  expect(result.bodies[0]).toContain('<filter id="glow"');
  expect(result.bodies[1]).toContain("<svg");
  expect(result.bodies[2]).toBe("font");
  expect(result.css).not.toContain("?v=2");
});

test("prepares only reachable modules and defers optional dependencies until imported", async ({
  page,
}) => {
  await packageHarness(page);
  await page.evaluate(async () => {
    const model = packageModel(
      { name: "lazy", id: "lazy", assets: [["js", "index.js"]] },
      {
        "index.js":
          "globalThis.loadOptional = path => import(path); globalThis.metaResolve = path => import.meta.resolve(path);",
        "optional.js": 'import "missing-library";',
        "unused.css":
          '.unused { background: url("https://example.com/missing.png") }',
        "child.js":
          'import { value } from "./cycle.js"; export const answer = value; export function read() { return value; }',
        "cycle.js":
          'import { read } from "./child.js"; export const value = 42; export const check = () => read();',
      },
    );
    window.disposeLazy = await loadPackage(model);
  });
  expect(
    await page.evaluate(
      async () =>
        (await loadOptional(new URL(metaResolve("./child.js")))).answer,
    ),
  ).toBe(42);
  expect(
    await page.evaluate(() =>
      loadOptional("./optional.js").catch((error) => error.message),
    ),
  ).toContain("no import mapping for missing-library");
  // A failed optional graph must not invalidate a graph already loaded successfully.
  expect(
    await page.evaluate(async () => (await loadOptional("./child.js")).answer),
  ).toBe(42);
  await page.evaluate(() => disposeLazy());
});

test("keeps native ESM cycle semantics: live bindings, hoisting, TDZ, default, and export-star", async ({
  page,
}) => {
  await packageHarness(page);
  const result = await page.evaluate(async () => {
    // index imports a, a imports b, b imports a back: b evaluates first, before any of a runs.
    const model = packageModel(
      { name: "esm-cycle", id: "esm-cycle", assets: [["js", "index.js"]] },
      {
        "index.js": `
          import { increment } from "./a.js";
          import * as b from "./b.js";
          const before = b.counter;
          const readBack = increment();
          globalThis.cycleProbe = {
            early: b.early,
            earlyDefault: b.earlyDefault,
            property: b.property,
            tdz: b.tdz,
            before,
            readBack,
            after: b.counter,
            readAfter: b.readCounter(),
            keys: Object.keys(b),
            hasDefault: "default" in b,
          };
        `,
        "a.js": `
          import { readCounter } from "./b.js";
          export let counter = 0;
          export function increment() { counter += 1; return readCounter(); }
          export function hoisted() { return "hoisted"; }
          export default function () { return "default"; }
        `,
        "b.js": `
          import fallback, { counter, hoisted } from "./a.js";
          export * from "./a.js";
          export const early = hoisted();
          export const earlyDefault = fallback();
          export let tdz = "none";
          try { counter; } catch (error) { tdz = error.constructor.name; }
          export const property = { counter: "key" };
          export function readCounter() { return counter; }
        `,
      },
    );
    const dispose = await loadPackage(model);
    dispose();
    return cycleProbe;
  });
  expect(result).toEqual({
    early: "hoisted",
    earlyDefault: "default",
    property: { counter: "key" },
    tdz: "ReferenceError",
    before: 0,
    readBack: 1,
    after: 1,
    readAfter: 1,
    keys: [
      "counter",
      "early",
      "earlyDefault",
      "hoisted",
      "increment",
      "property",
      "readCounter",
      "tdz",
    ],
    hasDefault: false,
  });
});

test("concurrent dynamic imports share a cycle with async initialization and local bindings", async ({
  page,
}) => {
  await packageHarness(page);
  const result = await page.evaluate(async () => {
    const model = packageModel(
      { name: "async-cycle", id: "async-cycle", assets: [["js", "index.js"]] },
      {
        "index.js": `
          const [first, second] = await Promise.all([import("./a.js"), import("./a.js")]);
          globalThis.asyncCycle = [first === second, first.result, first.ns.read(), globalThis.runs];
        `,
        "a.js": `
          import { read } from "./b.js";
          export * as ns from "./b.js";
          import { base } from "./base.js";
          const { default: data } = await import("./data.json", { with: { type: "json" } });
          export const value = base + (await import("./offset.js")).offset + data.extra;
          function plusOne(read) { return read + 1; }
          export const result = plusOne(read());
          globalThis.runs = (globalThis.runs || 0) + 1;
        `,
        "base.js": "export const base = 1;",
        "data.json": '{"extra":1} ',
        "offset.js": "export const offset = 1;",
        "b.js": `
          import { value } from "./a.js";
          export function read() { return value; }
        `,
      },
    );
    const dispose = await loadPackage(model);
    dispose();
    return asyncCycle;
  });
  expect(result).toEqual([true, 4, 3, 1]);
});

test("a package bundle imports the runtime that renders its widgets", async ({
  page,
}) => {
  await packageHarness(page);
  await page.context().setOffline(false);
  await page.evaluate(async () => {
    window.secondCopy = (await import("/dist/cdn/widget.js?copy=2")).default;
  });
  await page.context().setOffline(true);
  const result = await page.evaluate(async () => {
    const tree = {
      tag: "button",
      events: { click: { kind: "js", handler: "probe" } },
    };
    const spec = {
      name: "uses-runtime",
      id: "uses-runtime",
      runtime: "1.0.0",
      assets: [["js", "index.js"]],
    };
    const sources = {
      "index.js": `
        import { evalExpr, registerHandler, Scope } from "@1kbgz/spaday";
        const lazy = await import("@1kbgz/spaday");
        const expr = { expr: "eq", a: { expr: "item", path: "table" }, b: { expr: "lit", value: "orders" } };
        globalThis.runtimeProbe = {
          clicks: 0,
          sameInstance: lazy.evalExpr === evalExpr,
          evaluated: evalExpr(expr, undefined, new Scope({ table: "orders" })),
        };
        registerHandler("probe", () => runtimeProbe.clicks++);
      `,
    };
    const click = async (widget, model) => {
      model.set("_tree", tree);
      const el = document.createElement("div");
      document.body.append(el);
      await widget.render({ model, el });
      el.querySelector("button").click();
      return runtimeProbe.clicks;
    };
    const first = __widget.widget;
    const second = secondCopy;
    const clicks = [
      await click(first, packageModel(spec, sources)),
      await click(second, packageModel(spec, sources)),
      await click(second, __widget.fakeModel({})),
    ];
    const upgraded = packageModel(
      { ...spec, name: "newer", id: "newer", runtime: "2.0.0" },
      sources,
    );
    return {
      sameInstance: runtimeProbe.sameInstance,
      evaluated: runtimeProbe.evaluated,
      separateCopies: first !== second,
      clicks,
      upgraded: await loadPackage(upgraded).catch((error) => error.message),
    };
  });
  expect(result).toEqual({
    sameInstance: true,
    evaluated: true,
    separateCopies: true,
    clicks: [1, 2, 2],
    upgraded: expect.stringContaining("reload the document"),
  });
});

for (const firstVersion of [undefined, "2.0.0"]) {
  test(`requires both import owners to declare matching versions (${firstVersion ?? "unversioned"})`, async ({
    page,
  }) => {
    await packageHarness(page);
    const result = await page.evaluate(async (firstVersion) => {
      const first = packageModel(
        {
          name: "first",
          id: "first",
          imports: [["shared", "lib.js"]],
          provides: firstVersion ? [["shared", firstVersion]] : [],
          assets: [],
        },
        {
          "lib.js": `export const version = ${JSON.stringify(firstVersion ?? "1.0.0")};`,
        },
      );
      await loadPackage(first);
      const second = packageModel(
        {
          name: "second",
          id: "second",
          imports: [["shared", "lib.js"]],
          provides: [["shared", "2.0.0"]],
          assets: [["js", "index.js"]],
        },
        {
          "lib.js": 'export const version = "2.0.0";',
          "index.js":
            'import {version} from "shared"; globalThis.selectedVersion = version;',
        },
      );
      try {
        await loadPackage(second);
        return { version: selectedVersion };
      } catch (error) {
        return { error: error.message };
      }
    }, firstVersion);
    if (firstVersion) expect(result).toEqual({ version: "2.0.0" });
    else expect(result.error).toContain("conflicting imports for shared");
  });
}

test("a side-effect-only entry shares its cycle with a named entry", async ({
  page,
}) => {
  await packageHarness(page);
  const value = await page.evaluate(async () => {
    const model = packageModel(
      {
        name: "side-effects",
        id: "side-effects",
        assets: [["js", "index.js"]],
      },
      {
        "index.js":
          'import "./b.js"; import { value } from "./a.js"; globalThis.sideEffects = [value, globalThis.count];',
        "a.js": 'import "./b.js"; export const value = 7;',
        "b.js":
          'import "./a.js"; globalThis.count = (globalThis.count || 0) + 1;',
      },
    );
    const dispose = await loadPackage(model);
    dispose();
    return globalThis.sideEffects;
  });
  expect(value).toEqual([7, 1]);
});
