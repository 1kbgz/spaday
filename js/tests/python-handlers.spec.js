import { spawn } from "node:child_process";
import { test as base, expect } from "@playwright/test";

const test = base.extend({
  pilot: async ({ browser }, use) => {
    const server = spawn(
      process.env.SPADAY_TEST_PYTHON ?? "python",
      [
        "-u",
        "-c",
        `
import json, socket, uvicorn
from spaday.examples.python_handlers.app import create_app
app = create_app()
sock = socket.socket()
sock.bind(("127.0.0.1", 0))
print(json.dumps([f"http://127.0.0.1:{sock.getsockname()[1]}", {tenant if write else "Viewer": token for token, (tenant, write) in app.state.accounts.items()}]))
uvicorn.Server(uvicorn.Config(app, log_level="error")).run(sockets=[sock])
`,
      ],
      { cwd: "..", stdio: ["ignore", "pipe", "inherit"] },
    );
    const contexts = [];
    try {
      const [origin, tokens] = await new Promise((resolve, reject) => {
        server.once("error", reject);
        server.once("exit", (code) =>
          reject(new Error("Server exited with " + code)),
        );
        server.stdout.once("data", (data) => resolve(JSON.parse(data)));
      });
      await expect
        .poll(async () =>
          fetch(origin)
            .then((r) => r.status)
            .catch(() => 0),
        )
        .toBe(200);
      const errors = [];
      async function login(context, tenant) {
        await context.request.get(origin + "/login/" + tokens[tenant]);
      }
      async function session(tenant, python = false) {
        const context = await browser.newContext();
        contexts.push(context);
        await login(context, tenant);
        if (!python)
          await context.route("https://pyscript.net/**", (route) =>
            route.abort(),
          );
        await context.addInitScript(() => {
          document.addEventListener(
            "spaday:ready",
            (e) => (window.view = e.detail),
          );
          const Socket = WebSocket;
          window.sockets = [];
          window.WebSocket = class extends Socket {
            constructor(...args) {
              super(...args);
              sockets.push(this);
            }
          };
        });
        context.on("weberror", (e) => errors.push(e.error().message));
        return async (path = "/") => {
          const page = await context.newPage();
          await page.goto(origin + path);
          await expect(page.locator("#primary output")).toHaveText(/^-?\d+$/);
          if (python)
            await expect(page.locator("#runtime")).toHaveText(
              "Browser Python ready",
              { timeout: 45000 },
            );
          return page;
        };
      }
      await use({ login, session });
      expect(errors).toEqual([]);
    } finally {
      await Promise.all(contexts.map((c) => c.close()));
      server.kill();
    }
  },
});

const total = (page, n) =>
  expect(page.locator("#primary output")).toHaveText(String(n));
const status = (page) => page.locator("#primary [role=status]");
const decrement = (page) => page.locator("#primary > button").click();
const reserved = (page) => page.locator("#primary [name=reserved]");
const label = (page) => page.locator("#primary [name=label]");
const save = (page) => page.locator("#primary form button").click();

async function hold(page, handler) {
  const pattern = "**/command/primary." + handler;
  let release;
  const gate = new Promise((resolve) => (release = resolve));
  await page.route(
    pattern,
    async (route) => {
      await gate;
      await route.continue();
    },
    { times: 1 },
  );
  return { request: page.waitForRequest(pattern), release };
}

test("read-only subscriptions, reconnect and session changes", async ({
  pilot,
}) => {
  const north = await pilot.session("North");
  const host = await north("/server");
  const peer = await north();
  const south = await (await pilot.session("South"))("/server");
  const viewer = await (await pilot.session("Viewer"))("/server");
  await expect(viewer.locator("#shared")).toHaveJSProperty("inert", true);
  await expect(peer.locator("#primary > button")).toHaveJSProperty(
    "inert",
    true,
  );
  await peer.locator("#native").click();
  await expect(peer.locator("main > section output").first()).toHaveText("-1");
  await decrement(host);
  for (const page of [host, peer, viewer]) await total(page, -1);
  await total(south, 0);
  const previous = await peer.evaluate(() => {
    sockets.at(-1).close();
    return sockets.length;
  });
  await peer.waitForFunction(
    (n) => sockets.length > n && view.store.get("board.connected"),
    previous,
  );
  await decrement(host);
  await total(peer, -2);
  await pilot.login(host.context(), "South");
  for (const page of [host, peer])
    await expect(page.locator("#expired")).toBeVisible();
  await total(south, 0);
  await host.reload();
  await expect(host.locator("#identity")).toHaveText("South · Editor");
  await decrement(host);
  await total(south, -1);
  await total(viewer, -2);
  await pilot.login(host.context(), "Viewer");
  await expect(host.locator("#expired")).toBeVisible();
});

test("Save waits for a prior edit and sends only declared arguments", async ({
  pilot,
}) => {
  const page = await (await pilot.session("North"))("/server");
  await save(page);
  await expect(status(page)).toHaveText("Enter a label");
  await label(page).fill("ops");
  await label(page).evaluate((input) => {
    const extra = document.createElement("input");
    extra.name = "tenant";
    input.form.append(extra);
  });
  const pending = await hold(page, "decrement");
  const submitted = page.waitForRequest("**/command/primary.save");
  await decrement(page);
  await pending.request;
  await save(page);
  await label(page).fill("new draft");
  pending.release();
  expect((await submitted).postDataJSON()).toEqual({
    args: { label: "ops" },
    revision: 1,
  });
  await expect(status(page)).toHaveText("Saved ops at -1");
  await expect(label(page)).toHaveValue("new draft");
});

test("a late response cannot write into a disposed or replacement mount", async ({
  pilot,
}) => {
  const page = await (await pilot.session("North"))("/server");
  await page.evaluate(async () => {
    window.tree = await (await fetch("/server/tree.json")).json();
    const original = window.fetch;
    window.fetch = (url, opts) => {
      window.fetch = original;
      window.saveSignal = opts.signal;
      return Promise.resolve({
        ok: true,
        json: () =>
          new Promise((resolve) => {
            window.complete = () =>
              resolve({ message: "stale", state: { revision: 0, count: 0 } });
          }),
      });
    };
  });
  await save(page);
  await page.waitForFunction(() => window.complete !== undefined);
  await page.evaluate(async () => {
    const { mount } = await import("/js/cdn/index.js");
    const { root: old, store, dispose } = view;
    dispose();
    if (!window.saveSignal.aborted) throw Error("save still in flight");
    const root = mount(document.body, tree, store);
    document.dispatchEvent(
      new CustomEvent("spaday:ready", { detail: { root, store } }),
    );
    complete();
    await new Promise((resolve) => setTimeout(resolve, 0));
    if (old.querySelector("[role=status]").textContent === "stale")
      throw Error("updated disposed view");
  });
  await expect(status(page)).toHaveText("");
});

test.describe("main-thread Python", () => {
  test.skip(
    !process.env.SPADAY_PYSCRIPT,
    "Requires the public PyScript runtime",
  );
  test.setTimeout(90000);

  test("competing browser decrements consume the last unit only once", async ({
    pilot,
  }) => {
    const north = await pilot.session("North", true);
    const a = await north(),
      b = await north();
    await a.context().setOffline(true);
    await a.locator("#local").click();
    await expect(a.locator("main > section output").last()).toHaveText("-1");
    await a.context().setOffline(false);
    await reserved(a).fill("2");
    await reserved(a).blur();
    await expect(reserved(b)).toHaveValue("2");
    const edits = [];
    for (const page of [a, b]) {
      const edit = await hold(page, "decrement");
      edits.push(edit);
      await decrement(page);
      await edit.request;
      await total(page, -1);
    }
    edits[0].release();
    await expect(status(a)).toHaveText("");
    edits[1].release();
    await expect(status(b)).toContainText("No units left");
    for (const page of [a, b]) {
      await total(page, -1);
      await expect(page.locator("#primary strong")).toHaveText("0");
    }
  });

  test("a peer changing a preview invalidates the queued save", async ({
    pilot,
  }) => {
    const north = await pilot.session("North", true);
    const page = await north(),
      peer = await north("/server");
    const edit = await hold(page, "decrement");
    const saves = [];
    page.on("request", (r) => {
      if (r.url().endsWith("primary.save")) saves.push(r.url());
    });
    await decrement(page);
    await edit.request;
    await total(page, -1);
    await label(page).fill("visible");
    await save(page);
    await decrement(peer);
    await total(peer, -1);
    edit.release();
    await total(page, -2);
    await expect(status(page)).toContainText("Another tab");
    expect(saves).toEqual([]);
    await save(page);
    await expect(status(page)).toHaveText("Saved visible at -2");
  });

  test("rejection rolls back the dependent edits and preserves an independent draft", async ({
    pilot,
  }) => {
    const north = await pilot.session("North", true);
    const a = await north(),
      peer = await north("/server");
    const pending = await hold(a, "reserve");
    await reserved(a).fill("4");
    await reserved(a).blur();
    await pending.request;
    await expect(a.locator("#primary strong")).toHaveText("-1");
    await decrement(a);
    await total(a, -1);
    await label(a).fill("keep");
    await save(a);
    await a.locator("#secondary > button").click();
    await expect(peer.locator("#secondary output")).toHaveText("-1");
    await total(peer, 0);
    pending.release();
    await expect(status(a)).toContainText("Dependent actions cancelled: 2");
    await total(a, 0);
    await expect(reserved(a)).toHaveValue("0");
    await expect(reserved(a)).toHaveAttribute("aria-invalid", "true");
    await expect(a.locator("#primary strong")).toHaveText("3");
    await expect(label(a)).toHaveValue("keep");
    await expect(a.locator("#secondary output")).toHaveText("-1");
    await save(a);
    await expect(status(a)).toHaveText("Saved keep at 0");
  });

  test("one input handles native focus, async browser input and server change", async ({
    pilot,
  }) => {
    const page = await (await pilot.session("North", true))("/server");
    const field = reserved(page);
    const hint = page.locator("#primary small");
    await field.fill("x");
    await expect(hint).toHaveText("Enter a whole number");
    await field.fill("1");
    await field.fill("2");
    await expect(hint).toHaveText("Reserve 2 on change");
    const change = page.waitForRequest("**/command/primary.reserve");
    await field.blur();
    expect((await change).postDataJSON().args).toEqual({ reserved: "2" });
    await expect(page.locator("#primary strong")).toHaveText("1");
    await field.focus();
    await expect(hint).toHaveText("");
    await page.locator("#primary record-picker button").click();
    await expect(label(page)).toBeFocused();
    await expect(label(page)).toHaveValue("ops");
    await field.fill("1");
    await page.evaluate(() => view.dispose());
    await expect(page.locator("main")).toHaveCount(0);
  });
});
