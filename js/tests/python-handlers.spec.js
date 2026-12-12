import { spawn } from "node:child_process";
import { test, expect } from "@playwright/test";

test.skip(!process.env.SPADAY_PYSCRIPT, "Requires the public PyScript runtime");

test("Python handlers keep their placement and synchronize independent writers", async ({
  browser,
}) => {
  test.setTimeout(120000);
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
print(json.dumps([f"http://127.0.0.1:{sock.getsockname()[1]}", {tenant if write else "Viewer": token for token, (tenant, write) in app.state.sessions.items()}]))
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
    async function session(tenant) {
      const context = await browser.newContext();
      contexts.push(context);
      await context.request.get(origin + "/login/" + tokens[tenant]);
      await context.addInitScript(() => {
        document.addEventListener(
          "spaday:ready",
          (e) => (window.view = e.detail),
        );
        window.addEventListener(
          "python-ready",
          () => (window.pythonReady = performance.now()),
        );
        const Socket = WebSocket;
        window.sockets = [];
        window.held = [];
        window.WebSocket = class extends Socket {
          constructor(...args) {
            super(...args);
            sockets.push(this);
          }
          send(frame) {
            if (window.hold) held.push(() => super.send(frame));
            else super.send(frame);
          }
        };
      });
      context.on("weberror", (e) => errors.push(e.error().message));
      return context;
    }
    const north = await session("North");
    const south = await session("South");
    const a = await north.newPage(),
      b = await north.newPage(),
      host = await north.newPage(),
      other = await south.newPage();
    const pages = [a, b, host, other];
    const total = (page, value) =>
      expect(page.locator("#primary output")).toHaveText(String(value));
    await Promise.all(
      pages.map(async (page) => {
        await page.goto(origin + (page === host ? "/server" : "/"));
        await page.waitForFunction(() => window.pythonReady, null, {
          timeout: 60000,
        });
        await total(page, 0);
      }),
    );
    console.log("Cold ready (ms):", await a.evaluate(() => pythonReady));

    // Measure a rendered change at the next pair of animation frames, excluding Playwright overhead.
    async function measure(page, selector) {
      return page.locator(selector).evaluate(
        (button) =>
          new Promise((resolve) => {
            const output = button.previousElementSibling;
            const start = performance.now();
            const observer = new MutationObserver(() => {
              observer.disconnect();
              requestAnimationFrame(() =>
                requestAnimationFrame(() => resolve(performance.now() - start)),
              );
            });
            observer.observe(output, {
              childList: true,
              characterData: true,
              subtree: true,
            });
            button.click();
          }),
      );
    }
    await north.setOffline(true);
    console.log(
      "Offline native / Python (ms):",
      await measure(a, "#native"),
      await measure(a, "#local"),
    );
    await expect(a.locator("main > section output")).toHaveText(["-1", "-1"]);
    await north.setOffline(false);
    for (const page of [a, b]) {
      await page.evaluate(() => (window.hold = true));
      await page.locator("#primary > button").click();
      await total(page, -1);
      await page.waitForFunction(() => held.length > 0);
    }
    await total(host, 0);
    const start = performance.now();
    await Promise.all(
      [a, b].map((page) =>
        page.evaluate(() => {
          window.hold = false;
          held.splice(0).forEach((send) => send());
        }),
      ),
    );
    await Promise.all(
      [a, b, host].map((page) =>
        page.waitForFunction(
          () => document.querySelector("#primary output").textContent === "-2",
          null,
          { timeout: 5000 },
        ),
      ),
    );
    console.log("Release to convergence (ms):", performance.now() - start);
    const previous = await a.evaluate(() => {
      sockets.at(-1).close();
      return sockets.length;
    });
    await a.waitForFunction(
      (count) =>
        sockets.length > count &&
        sockets.at(-1).readyState === WebSocket.OPEN &&
        view.store.get("board.connected"),
      previous,
    );
    const decrement = host.waitForResponse("**/command/primary.decrement");
    console.log(
      "Server Python (ms):",
      await measure(host, "#primary > button"),
    );
    expect((await decrement).ok()).toBe(true);
    for (const page of [a, b, host]) {
      await total(page, -3);
      await expect(page.locator("#secondary output")).toHaveText("0");
    }
    await total(other, 0);
    const viewer = await (await session("Viewer")).newPage();
    await viewer.route("https://pyscript.net/**", (route) => route.abort());
    await viewer.goto(origin + "/server");
    await total(viewer, -3);
    await expect(viewer.locator("#identity")).toHaveText("North · Read only");
    await expect(viewer.locator("#shared")).toHaveJSProperty("inert", true);
    await b.locator("#secondary > button").click();
    await expect(a.locator("#secondary output")).toHaveText("-1");
    await total(a, -3);

    await host.locator("#primary record-picker button").click();
    await expect(host.locator("#primary input")).toBeFocused();
    await expect(host.locator("#primary input")).toHaveValue("ops");
    const status = a.locator("#primary [role=status]");
    const save = a.locator("#primary form button");
    await save.click();
    await expect(status).toHaveText("Enter a label");
    await a.locator("#primary record-picker button").click();
    const request = a.waitForRequest("**/command/primary.save");
    await save.click();
    expect((await request).postDataJSON()).toEqual({ label: "ops" });
    await a.locator("#primary input").fill("changed");
    await expect(status).toHaveText("Saved ops at -3");
    expect(a.url()).toBe(origin + "/");

    // Deliver a late response even if the signal has been aborted.
    await a.evaluate(async () => {
      window.replacement = await (await fetch("/tree.json")).json();
      const realFetch = window.fetch;
      window.fetch = (url, options) => {
        window.fetch = realFetch;
        window.saveSignal = options.signal;
        return new Promise(
          (resolve) =>
            (window.complete = () => resolve(Response.json("stale"))),
        );
      };
    });
    await save.click();
    await expect(status).toHaveText("Working…");
    await a.evaluate(async () => {
      const { mount, Store } = await import("/js/cdn/index.js");
      const old = view.root;
      const tree = window.replacement;
      view.dispose();
      if (!window.saveSignal.aborted) throw Error("save still in flight");
      const store = new Store();
      const root = mount(document.body, tree, store);
      document.dispatchEvent(
        new CustomEvent("spaday:ready", { detail: { root, store } }),
      );
      complete();
      await new Promise(requestAnimationFrame);
      if (old.querySelector("[role=status]").textContent === "stale")
        throw Error("updated disposed view");
    });
    await expect(status).toHaveText("");
    // Unavailable browser Python leaves native actions and explicitly remote callbacks usable.
    const blocked = await south.newPage();
    await blocked.route("https://pyscript.net/**", (route) => route.abort());
    await blocked.goto(origin + "/");
    await total(blocked, 0);
    await expect(blocked.locator("#primary > button")).toHaveJSProperty(
      "inert",
      true,
    );
    await blocked.locator("#native").click();
    await expect(blocked.locator("main > section output").first()).toHaveText(
      "-1",
    );
    await blocked.locator("#primary input").fill("offline");
    await blocked.locator("#primary form button").click();
    await expect(blocked.locator("#primary [role=status]")).toHaveText(
      "Saved offline at 0",
    );
    expect(errors).toEqual([]);
  } finally {
    await Promise.all(contexts.map((c) => c.close()));
    server.kill();
  }
});
