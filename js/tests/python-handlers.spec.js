import { spawn } from "node:child_process";
import { readFile, writeFile } from "node:fs/promises";
import { test as base, expect } from "@playwright/test";

const test = base.extend({
  watchStyles: false,
  pilot: async ({ browser, watchStyles }, use, testInfo) => {
    const styleFile = testInfo.outputPath("styles.py");
    if (watchStyles)
      await writeFile(
        styleFile,
        await readFile("../spaday/examples/python_handlers/styles.py"),
      );
    const server = spawn(
      process.env.SPADAY_TEST_PYTHON ?? "python",
      [
        "-u",
        "-c",
        `
import json, os, socket, uvicorn
from spaday.examples.python_handlers.app import create_app
from spaday.examples.python_handlers import shared, styles
from spaday.examples.word_count import editor, mount as counter
from spaday.python_handlers.starlette import browser_routes
from spaday import element
from spaday.bootstrap import bootstrap
from spaday.python_handlers import Mount, Shared
from starlette.responses import HTMLResponse
from starlette.routing import Route

if path := os.getenv("TEST_STYLES"):
    styles.__file__ = path
app = create_app(watch_styles=bool(path))

async def notes(request):
    def rename(title, suffix="!", *items, prefix="optional", **extra):
        return title
    mount = Mount()
    title = mount("input", name="title").draft().on("change", rename)
    editor = title if "single" in request.query_params else element("article",
        element("input", name="prefix", type="hidden", value=""),
        title,
        element("output").bind("textContent", "note.title"),
        element("aside").bind("textContent", "noteStatus.message"),
        element("small").bind("textContent", "noteStatus.issues.0.code"),
    )
    if "inert" in request.query_params:
        editor.prop("inert", True)
    mount.resource(editor, key="note", source="published", commands="/edit/")
    root = mount.page(editor)
    return HTMLResponse(bootstrap(page=root, tree="inline", layout="installed", **mount.runtime(),
        store={"published": {"title": "Original", "revision": 3}}))

async def single(request):
    mount = Mount(browser=shared)
    shows = Shared({"order": shared.Show()}, owner=lambda user: user, write=lambda user: True)
    order = shows.bind(mount, "order")
    root = mount.page(mount("button", "+").on("click", order.add_ticket))
    return HTMLResponse(bootstrap(page=root, tree="inline", layout="installed",
        store={"board": {}, "generation": None}, **mount.runtime(elements=("delayed-widget",))))

app.routes.append(Route("/single", single))
app.routes.append(Route("/notes", notes))
app.routes.append(Route("/words", editor))
app.routes.extend(browser_routes(counter))
sock = socket.socket()
sock.bind(("127.0.0.1", 0))
print(json.dumps([f"http://127.0.0.1:{sock.getsockname()[1]}", {tenant if write else "Viewer": token for token, (tenant, write) in app.state.accounts.items()}]))
uvicorn.Server(uvicorn.Config(app, log_level="error")).run(sockets=[sock])
`,
      ],
      {
        cwd: "..",
        stdio: ["ignore", "pipe", "inherit"],
        env: { ...process.env, TEST_STYLES: watchStyles ? styleFile : "" },
      },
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
          await expect(page.locator("#matinee .legend b").first()).toHaveText(
            "0",
          );
          if (python)
            await expect(page.locator("#runtime")).toHaveText(
              "Browser Python ready",
              { timeout: 45000 },
            );
          return page;
        };
      }
      await use({ login, session, origin, styleFile });
      expect(errors).toEqual([]);
    } finally {
      await Promise.all(contexts.map((c) => c.close()));
      server.kill();
    }
  },
});

const total = (page, n) =>
  expect(page.locator("#matinee .legend b").nth(1)).toHaveText(String(n));
const status = (page) => page.locator("#matinee [role=status]");
const addTicket = (page) =>
  page.locator('#matinee [aria-label="Add one ticket"]').click();
const tickets = (page) => page.locator("#matinee [name=tickets]");
const guest = (page) => page.locator("#matinee [name=guest]");
const book = (page) => page.locator("#matinee form button").click();

// Firefox's fill() runs its own compositionstart/compositionend cycle.
// Keep this composition open until the test explicitly ends or interrupts it.
async function startComposition(field) {
  await field.focus();
  await field.dispatchEvent("compositionstart");
  await field.evaluate((input) => {
    input.value = "x";
    input.dispatchEvent(
      new InputEvent("input", {
        bubbles: true,
        isComposing: true,
        data: "x",
        inputType: "insertCompositionText",
      }),
    );
  });
}

async function hold(page, handler) {
  const pattern = "**/command/matinee." + handler;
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

test("box office styles stay inside the mount at desktop and mobile widths", async ({
  pilot,
}) => {
  const page = await (await pilot.session("North"))("/server");
  await page.evaluate(() => {
    const host = document.createElement("form");
    host.id = "host";
    host.append(document.createElement("button"));
    document.body.append(host);
  });
  const host = page.locator("#host");
  const form = page.locator("#matinee form");
  const submit = form.locator("button");
  await expect(page.locator(".box-office")).toHaveCSS(
    "box-sizing",
    "border-box",
  );
  await expect(submit).toHaveCSS("background-color", "rgb(82, 70, 191)");
  await expect(host.locator("button")).not.toHaveCSS(
    "background-color",
    "rgb(82, 70, 191)",
  );
  await expect(host).toHaveCSS("display", "block");
  await expect(form).toHaveCSS("display", "flex");
  await expect(form).toHaveCSS("flex-wrap", "nowrap");
  await page.setViewportSize({ width: 390, height: 900 });
  await expect(form).toHaveCSS("flex-wrap", "wrap");
  await expect(host).toHaveCSS("flex-wrap", "nowrap");
  await page
    .locator(".box-office")
    .evaluate((root) => root.style.setProperty("--spa-accent", "tomato"));
  await expect(submit).toHaveCSS("background-color", "rgb(255, 99, 71)");
  await expect(host.locator("button")).not.toHaveCSS(
    "background-color",
    "rgb(255, 99, 71)",
  );
});

test.describe("development styles", () => {
  test.use({ watchStyles: true });

  for (const path of ["/server", "/"]) {
    test(`style edits preserve a pending booking and the next draft at ${path}`, async ({
      pilot,
    }) => {
      test.skip(
        path === "/" && !process.env.SPADAY_PYSCRIPT,
        "Requires the public PyScript runtime",
      );
      test.setTimeout(90000);
      const page = await (await pilot.session("North", path === "/"))(path);
      const original = await readFile(pilot.styleFile, "utf8");
      const button = page.locator("#matinee form button");
      await addTicket(page);
      await total(page, 1);
      await guest(page).fill("Sam");
      const pending = await hold(page, "book");
      let bookings = 0;
      page.on("request", (request) => {
        if (request.url().endsWith("/command/matinee.book")) bookings++;
      });
      await book(page);
      await pending.request;
      try {
        await guest(page).fill("Next guest");
        await page.evaluate(() => {
          window.draftInput = document.activeElement;
        });
        for (const [hex, color] of [
          ["#123456", "rgb(18, 52, 86)"],
          ["#654321", "rgb(101, 67, 33)"],
        ]) {
          await writeFile(pilot.styleFile, original.replace("#5246bf", hex));
          await expect(button).toHaveCSS("background-color", color);
        }
        expect(
          await page.evaluate(
            () =>
              document.activeElement === window.draftInput &&
              sockets.length === 1,
          ),
        ).toBe(true);
      } finally {
        pending.release();
      }
      await expect(status(page)).toHaveText("Booked 1 ticket for Sam · $12.");
      await expect(guest(page)).toHaveValue("Next guest");
      expect(bookings).toBe(1);
      const stale = page.waitForResponse(
        (r) => r.url().endsWith("/_spaday/styles") && r.status() === 403,
      );
      await pilot.login(page.context(), "South");
      await stale;
    });
  }
});

test("a server-only title editor uses its own fields and endpoint without PyScript", async ({
  pilot,
  page,
}) => {
  const requests = [];
  page.on("request", (req) => requests.push(req.url()));
  await page.route("**/edit/note.rename", (route) => {
    const { args, revision } = route.request().postDataJSON();
    expect(Object.keys(args)).toEqual(["title", "prefix"]);
    expect(args.prefix).toBe("");
    const ok = args.title !== "";
    return route.fulfill({
      status: ok ? 200 : 422,
      json: ok
        ? { state: { title: args.title, revision: revision + 1 } }
        : {
            state: { title: "Original", revision },
            issues: [
              {
                path: ["title", 0],
                code: "required",
                message: "Title required",
              },
            ],
          },
    });
  });
  await page.goto(pilot.origin + "/notes");
  const title = page.getByRole("textbox");
  await expect(title).toHaveValue("Original");
  await title.fill("");
  await title.blur();
  await expect(page.locator("aside")).toHaveText("Title required");
  await expect(page.locator("small")).toHaveText("required");
  await expect(title).toHaveValue("Original");
  await expect(title).toHaveAttribute("aria-invalid", "true");
  await title.fill("Revised");
  await title.blur();
  await expect(page.locator("output")).toHaveText("Revised");
  await expect(title).not.toHaveAttribute("aria-invalid");
  await expect(page.locator("small")).toHaveText("");
  expect(
    requests.filter((url) => /pyscript|spaday_browser|bridge\.js/.test(url)),
  ).toEqual([]);
});

test("a single input can be the page and resource root", async ({
  pilot,
  page,
}) => {
  await page.route("**/edit/note.rename", (route) => {
    const { args, revision } = route.request().postDataJSON();
    expect(args).toEqual({ title: "Revised" });
    return route.fulfill({
      json: { state: { title: "REVISED", revision: revision + 1 } },
    });
  });
  await page.goto(pilot.origin + "/notes?single");
  const input = page.getByRole("textbox");
  await expect(input).toHaveValue("Original");
  await input.fill("Revised");
  await input.blur();
  await expect(input).toHaveValue("REVISED");
});

test("a server acknowledgement preserves text typed while the first edit was pending", async ({
  pilot,
}) => {
  const page = await (await pilot.session("North"))("/server");
  const field = tickets(page);
  const pending = await hold(page, "set_tickets");
  await field.fill("2");
  await field.blur();
  await pending.request;
  await field.fill("4");
  pending.release();
  await total(page, 2);
  await expect(field).toHaveValue("4");
  await field.blur();
  await total(page, 4);
  await expect(status(page)).toHaveText("");
});

test("recovery deduplicates shared commands and stays locked until the last receipt", async ({
  pilot,
}) => {
  const page = await (await pilot.session("North"))("/server");
  await page.evaluate(async () => {
    const tree = await (await fetch("/server/tree.json")).json();
    const { root, store, dispose } = view;
    const form = root.querySelector("#matinee form");
    const event = JSON.parse(form.dataset.python);
    const generation = store.get("generation");
    for (const key of ["booking", "other"])
      sessionStorage.setItem(key + "." + generation + ".matinee", key);
    dispose();
    const { mount } = await import("/js/cdn/index.js");
    const next = mount(document.body, tree, store);
    const group = next.querySelector("#matinee");
    for (const storage of ["booking", "other"]) {
      const duplicate = document.createElement("button");
      event.submit.outcome.storage = storage;
      duplicate.dataset.python = JSON.stringify(event);
      group.append(duplicate);
    }
    window.checks = [];
    const original = window.fetch;
    window.fetch = async (url, init) => {
      if (url !== "/outcome/matinee") return original(url, init);
      checks.push(init.headers["X-Booking-ID"]);
      if (checks.at(-1) === "other")
        await new Promise((resolve) => {
          window.releaseReceipt = resolve;
        });
      return original(url, init);
    };
    document.dispatchEvent(
      new CustomEvent("spaday:ready", { detail: { root: next, store } }),
    );
  });
  await page.waitForFunction(() => window.releaseReceipt !== undefined);
  await expect(page.locator("#matinee")).toHaveJSProperty("inert", true);
  expect(await page.evaluate(() => checks)).toEqual(["booking", "other"]);
  await page.evaluate(() => releaseReceipt());
  await expect(page.locator("#matinee")).toHaveJSProperty("inert", false);
});

test("blocked receipt storage leaves a visible explanation and no sale", async ({
  pilot,
  page,
}) => {
  await pilot.login(page.context(), "North");
  await page.addInitScript(() => {
    Object.defineProperty(window, "sessionStorage", {
      get() {
        throw new DOMException("blocked", "SecurityError");
      },
    });
  });
  await page.route("https://pyscript.net/**", (route) => route.abort());
  await page.goto(pilot.origin + "/server");
  await expect(status(page)).toContainText("Session storage unavailable");
  await expect(page.locator("#matinee")).toHaveJSProperty("inert", true);
  await page.locator("summary").click();
  await page.locator("#native").click();
  await expect(page.locator(".practice output").first()).toHaveText("1");
});

test("an interrupted composition does not freeze the next edit", async ({
  pilot,
}) => {
  const page = await (await pilot.session("North"))("/server");
  const field = tickets(page);
  await startComposition(field);
  await field.blur();
  await expect(field).toHaveValue("0");
  await addTicket(page);
  await total(page, 1);
});

test("a PyScript startup failure leaves server and native controls usable", async ({
  pilot,
}) => {
  const page = await (await pilot.session("North"))("/server");
  await expect(page.locator("#runtime")).toContainText(
    "Could not load PyScript",
  );
  await addTicket(page);
  await total(page, 1);
  await page.locator("summary").click();
  await page.locator("#native").click();
  await expect(page.locator(".practice output").first()).toHaveText("1");
  await expect(page.locator("#local")).toHaveJSProperty("inert", true);
  await page.goto(pilot.origin + "/");
  await expect(tickets(page)).toHaveJSProperty("inert", true);
});

test("a stalled PyScript startup does not block rendering or repeat on remount", async ({
  pilot,
  page,
}) => {
  let release;
  const gate = new Promise((resolve) => {
    release = resolve;
  });
  let loads = 0;
  await page.route("https://pyscript.net/**", async (route) => {
    loads++;
    await gate;
    await route.fulfill({ contentType: "text/javascript", body: "" });
  });
  await pilot.login(page.context(), "North");
  await page.addInitScript(() => {
    document.addEventListener("spaday:ready", (event) => {
      window.view = event.detail;
    });
  });
  try {
    await page.goto(pilot.origin + "/server", { waitUntil: "commit" });
    await expect(page.locator("#runtime")).toHaveText(
      "Starting browser Python…",
    );
    await expect.poll(() => loads).toBe(1);
    await addTicket(page);
    await total(page, 1);
    await page.evaluate(async () => {
      const { mount, Store } = await import("/js/cdn/index.js");
      const tree = await (await fetch("/server/tree.json")).json();
      window.oldStore = view.store;
      const store = new Store({ generation: oldStore.get("generation") });
      view.dispose();
      const root = mount(document.body, tree, store);
      document.dispatchEvent(
        new CustomEvent("spaday:ready", { detail: { root, store } }),
      );
    });
    await expect(page.locator("#local")).toHaveJSProperty("inert", true);
  } finally {
    release();
  }
  await page.evaluate(async () => {
    const { register } = await import("/js/cdn/python.js");
    register(() => ({ state: { tickets: 1 } }));
  });
  await expect(page.locator("#runtime")).toHaveText("Browser Python ready");
  await expect(page.locator("#local")).toHaveJSProperty("inert", false);
  expect(await page.evaluate(() => oldStore.get("python.status"))).toBe(
    "Starting browser Python…",
  );
  expect(loads).toBe(1);
});

test("a startup timeout explains stalled dependencies and allows late registration", async ({
  pilot,
  page,
}) => {
  await page.clock.install();
  await page.route("https://pyscript.net/**", (route) =>
    route.fulfill({
      contentType: "text/javascript",
      body: 'dispatchEvent(new CustomEvent("py:progress", {detail:"Loading files"}));',
    }),
  );
  await page.goto(pilot.origin + "/words");
  const status = page.getByRole("status").filter({ hasText: "Python" });
  await expect(status).toContainText("Loading browser Python files");
  await page.clock.fastForward(31000);
  await expect(status).toContainText("Check the Python file routes");
  await expect(page.locator("textarea")).toHaveJSProperty("inert", true);
  await page.evaluate(async () => {
    const { register } = await import("/js/cdn/python.js");
    register(() => {});
  });
  await expect(page.locator("textarea")).toHaveJSProperty("inert", false);
  await expect(status).toHaveCount(0);
});

test("a shared snapshot preserves an inert resource", async ({
  pilot,
  page,
}) => {
  await page.goto(pilot.origin + "/notes?inert");
  await expect(page.locator("output")).toHaveText("Original");
  await expect(page.locator("article")).toHaveJSProperty("inert", true);
});

for (const first of ["snapshot", "python"]) {
  test(`PyScript startup waits for the page root and both dependencies with ${first} first`, async ({
    pilot,
    page,
  }) => {
    await page.route("https://pyscript.net/**", (route) => route.abort());
    await page.addInitScript(() => {
      document.addEventListener("spaday:mounted", (event) => {
        window.mounted = event.detail;
      });
      document.addEventListener("spaday:ready", (event) => {
        window.view = event.detail;
      });
    });
    await page.goto(pilot.origin + "/single", { waitUntil: "commit" });
    await page.waitForFunction(() => !!window.mounted);
    const button = page.locator("button");
    await expect(button).toHaveJSProperty("inert", true);
    await page.evaluate(() =>
      customElements.define("delayed-widget", class extends HTMLElement {}),
    );
    await page.waitForFunction(() => !!window.view);
    await expect(button).toHaveJSProperty("inert", true);
    const publish = () =>
      page.evaluate(() =>
        view.store.set("board.order", { revision: 0, sold: 0, tickets: 0 }),
      );
    const register = () =>
      page.evaluate(async () => {
        const { register } = await import("/js/cdn/python.js");
        register(() => {});
      });
    const [start, finish] =
      first === "snapshot" ? [publish, register] : [register, publish];
    await start();
    await expect(button).toHaveJSProperty("inert", true);
    await finish();
    await expect(button).toHaveJSProperty("inert", false);
  });
}

test("a failed browser handler cannot enqueue a command or leak its exception", async ({
  pilot,
}) => {
  const page = await (await pilot.session("North"))();
  const commands = [];
  page.on("request", (req) => {
    if (req.url().includes("/command/")) commands.push(req.url());
  });
  await page.evaluate(async () => {
    const { register } = await import("/js/cdn/python.js");
    register(() => {
      throw Error("private details");
    });
  });
  await addTicket(page);
  await expect(status(page)).toHaveText("Browser edit failed.");
  await total(page, 0);
  expect(commands).toEqual([]);
});

test("an old preview cannot replace a newer hint or write after disposal", async ({
  pilot,
}) => {
  const page = await (await pilot.session("North"))("/server");
  await page.evaluate(async () => {
    const { register } = await import("/js/cdn/python.js");
    window.pending = [];
    register(
      (name, key, event, state, args, signal) =>
        new Promise((resolve) => pending.push({ resolve, signal })),
    );
  });
  const field = tickets(page);
  await field.fill("1");
  await field.fill("2");
  await page.evaluate(() => {
    pending[1].resolve("new");
    pending[0].resolve("stale");
  });
  await expect(page.locator("#matinee .hint")).toHaveText("new");
  await field.fill("3");
  const signals = await page.evaluate(async () => {
    const { store, dispose } = view;
    dispose();
    pending[2].resolve("stale");
    await Promise.resolve();
    return [
      pending[0].signal.aborted,
      pending[2].signal.aborted,
      store.get("matineeHint"),
    ];
  });
  expect(signals).toEqual([true, true, ""]);
});

test("read-only subscriptions, reconnect and session changes", async ({
  pilot,
}) => {
  const north = await pilot.session("North");
  const host = await north("/server");
  const peer = await north();
  const south = await (await pilot.session("South"))("/server");
  const viewer = await (await pilot.session("Viewer"))("/server");
  await expect(viewer.locator("#shared")).toHaveJSProperty("inert", true);
  await expect(
    peer.locator('#matinee [aria-label="Add one ticket"]'),
  ).toHaveJSProperty("inert", true);
  await peer.locator("summary").click();
  await peer.locator("#native").click();
  await expect(peer.locator(".practice output").first()).toHaveText("1");
  await addTicket(host);
  for (const page of [host, peer, viewer]) await total(page, 1);
  await total(south, 0);
  const previous = await peer.evaluate(() => {
    sockets.at(-1).close();
    return sockets.length;
  });
  await peer.waitForFunction(
    (n) => sockets.length > n && view.store.get("board.connected"),
    previous,
  );
  await addTicket(host);
  await total(peer, 2);
  await pilot.login(host.context(), "South");
  for (const page of [host, peer])
    await expect(page.locator("#expired")).toBeVisible();
  await expect(host.locator("#expired")).toHaveCSS("color", "rgb(32, 35, 57)");
  await total(south, 0);
  await host.reload();
  await expect(host.locator("#identity")).toHaveText(
    "South Theatre · Box office",
  );
  await addTicket(host);
  await total(south, 1);
  await total(viewer, 2);
  await pilot.login(host.context(), "Viewer");
  await expect(host.locator("#expired")).toBeVisible();
});

test("Book waits for a prior edit and sends only declared arguments", async ({
  pilot,
}) => {
  const page = await (await pilot.session("North"))("/server");
  await addTicket(page);
  await expect(status(page)).toHaveText("");
  await book(page);
  await expect(status(page)).toHaveText(
    "Enter the guest’s name or use the sample name.",
  );
  await guest(page).fill("Alex");
  await guest(page).evaluate((input) => {
    const extra = document.createElement("input");
    extra.name = "tenant";
    input.form.append(extra);
  });
  const pending = await hold(page, "set_tickets");
  const submitted = page.waitForRequest("**/command/matinee.book");
  await tickets(page).fill("2");
  await tickets(page).blur();
  await pending.request;
  await book(page);
  await guest(page).fill("new draft");
  pending.release();
  expect((await submitted).postDataJSON()).toEqual({
    args: { guest: "Alex", tickets: "2" },
    revision: 2,
  });
  await expect(status(page)).toHaveText("Booked 2 tickets for Alex · $24.");
  await expect(guest(page)).toHaveValue("new draft");
});

test("a double click submits one booking and keeps the receipt", async ({
  pilot,
}) => {
  const page = await (await pilot.session("North"))("/server");
  await addTicket(page);
  await total(page, 1);
  await guest(page).fill("Sam");
  const pending = await hold(page, "book");
  await page.locator("#matinee form button").dblclick();
  await pending.request;
  pending.release();
  await expect(status(page)).toHaveText("Booked 1 ticket for Sam · $12.");
});

for (const action of ["book", "reset"]) {
  test(`a pending ${action} protects the order and its confirmation`, async ({
    pilot,
  }) => {
    const page = await (await pilot.session("North"))("/server");
    await addTicket(page);
    await total(page, 1);
    await guest(page).fill("Alex");
    const pending = await hold(page, action);
    const matinee = page.locator("#matinee");
    if (action === "book") await book(page);
    else await matinee.locator(".reset").click();
    await pending.request;
    await expect(tickets(page)).toBeDisabled();
    await expect(matinee.locator(".reset")).toBeDisabled();
    const plus = matinee.locator(".stepper button").last();
    await expect(plus).toBeDisabled();
    await plus.evaluate((button) => button.click());
    await guest(page).fill("Next guest");
    await page.locator("#evening .stepper button").last().click();
    await expect(page.locator("#evening [name=tickets]")).toHaveValue("1");
    pending.release();
    await expect(status(page)).toContainText(
      action === "book" ? "Booked 1 ticket" : "Matinee reset",
    );
    await expect(guest(page)).toHaveValue("Next guest");
    await expect(plus).toBeEnabled();
    await total(page, 0);
  });
}

test("a rejection during a booking click cannot sell the restored order", async ({
  pilot,
}) => {
  const page = await (await pilot.session("North"))("/server");
  await addTicket(page);
  await total(page, 1);
  await guest(page).fill("Alex");
  await tickets(page).fill("7");
  await page.locator("#matinee form button").hover();
  await page.mouse.down();
  await expect(status(page)).toContainText("Restored 1 ticket");
  await page.mouse.up();
  await expect(status(page)).toContainText("Restored 1 ticket");
  await expect(tickets(page)).toHaveValue("1");
  await expect(guest(page)).toHaveValue("Alex");
  await book(page);
  await expect(status(page)).toHaveText("Booked 1 ticket for Alex · $12.");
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
      window.bookSignal = opts.signal;
      return Promise.resolve({
        ok: true,
        json: () =>
          new Promise((resolve) => {
            window.complete = () =>
              resolve({ message: "stale", state: { revision: 0, tickets: 0 } });
          }),
      });
    };
  });
  await book(page);
  await page.waitForFunction(() => window.complete !== undefined);
  await page.evaluate(async () => {
    const { mount } = await import("/js/cdn/index.js");
    const { root: old, store, dispose } = view;
    dispose();
    if (!window.bookSignal.aborted) throw Error("book still in flight");
    const root = mount(document.body, tree, store);
    document.dispatchEvent(
      new CustomEvent("spaday:ready", { detail: { root, store } }),
    );
    complete();
    await new Promise((resolve) => setTimeout(resolve, 0));
    if (old.querySelector("[role=status]").textContent === "stale")
      throw Error("updated disposed view");
  });
  await expect(status(page)).toContainText("No sale was recorded");
});

test("disposing a remount while checking a receipt leaves its status untouched", async ({
  pilot,
}) => {
  const page = await (await pilot.session("North"))("/server");
  await page.evaluate(() => {
    sessionStorage.setItem(
      "booking." + view.store.get("generation") + ".matinee",
      "unresolved",
    );
  });
  let release;
  const gate = new Promise((resolve) => {
    release = resolve;
  });
  await page.route("**/outcome/matinee", async (route) => {
    await gate;
    await route.abort();
  });
  const pending = page.waitForRequest("**/outcome/matinee");
  await page.reload();
  await pending;
  await page.evaluate(() => {
    window.oldStatus = document.querySelector("#matinee [role=status]");
    view.dispose();
  });
  release();
  await page.evaluate(
    () => new Promise((resolve) => requestAnimationFrame(() => resolve())),
  );
  expect(await page.evaluate(() => oldStatus.textContent)).toBe("");
});

test("a lost response recovers the receipt after reload without resending the sale", async ({
  pilot,
}) => {
  const page = await (await pilot.session("North"))("/server");
  await addTicket(page);
  await total(page, 1);
  await guest(page).fill("Alex");
  let attempts = 0;
  await page.route("**/command/matinee.book", async (route) => {
    attempts++;
    const response = await route.fetch();
    expect(response.ok()).toBeTruthy();
    await route.abort();
  });
  await page.route("**/outcome/matinee", (route) => route.abort(), {
    times: 1,
  });
  await book(page);
  await expect(status(page)).toContainText("Reconnect and reload");
  await expect(page.locator("#matinee")).toHaveJSProperty("inert", true);
  await page.reload();
  await expect(status(page)).toHaveText("Booked 1 ticket for Alex · $12.");
  await expect(page.locator("#matinee .seats .sold")).toHaveCount(1);
  expect(attempts).toBe(1);
});

test("requestSubmit confirms the typed quantity and never books an unseen server increment", async ({
  pilot,
}) => {
  const page = await (await pilot.session("North"))("/server");
  await guest(page).fill("Alex");
  await tickets(page).fill("2");
  await page.locator("#matinee form").evaluate((form) => form.requestSubmit());
  await expect(status(page)).toHaveText("Booked 2 tickets for Alex · $24.");
  await addTicket(page);
  await total(page, 1);
  await guest(page).fill("Sam");
  const pending = await hold(page, "add_ticket");
  await addTicket(page);
  await pending.request;
  await guest(page).press("Enter");
  pending.release();
  await expect(status(page)).toContainText("order changed");
  await expect(tickets(page)).toHaveValue("2");
  await expect(guest(page)).toHaveValue("Sam");
  await expect(page.locator("#matinee .seats .sold")).toHaveCount(2);
});

test.describe("main-thread Python", () => {
  test.skip(
    !process.env.SPADAY_PYSCRIPT,
    "Requires the public PyScript runtime",
  );
  test.setTimeout(90000);

  test("a missing dependency reports a startup error without rendering a traceback", async ({
    pilot,
    page,
  }) => {
    await page.route("**/words.py", (route) =>
      route.fulfill({ body: "import missing_word_dependency\n" }),
    );
    await page.goto(pilot.origin + "/words");
    await expect(page.locator("section p")).toContainText("Check packages=", {
      timeout: 45000,
    });
    await expect(page.locator("textarea")).toHaveJSProperty("inert", true);
    await expect(page.locator("body")).not.toContainText("Traceback");
    await expect(page.locator("body")).not.toContainText(
      "missing_word_dependency",
    );
  });

  test("a warm remount reuses Python offline without a second handler", async ({
    pilot,
  }) => {
    const page = await (await pilot.session("North", true))();
    await page.evaluate(async () => {
      window.tree = await (await fetch("/tree.json")).json();
    });
    await page.context().setOffline(true);
    await page.evaluate(async () => {
      const { mount, Store } = await import("/js/cdn/index.js");
      const store = new Store({ local: view.store.get("local"), write: true });
      view.dispose();
      const root = mount(document.body, tree, store);
      document.dispatchEvent(
        new CustomEvent("spaday:ready", { detail: { root, store } }),
      );
    });
    await expect(page.locator("#runtime")).toHaveText("Browser Python ready");
    await page.locator("summary").click();
    await page.locator("#local").click();
    await expect(page.locator(".practice output").last()).toHaveText("1");
  });

  test("a browser-only word counter handles live events offline", async ({
    pilot,
    page,
  }) => {
    await page.goto(pilot.origin + "/words");
    const text = page.getByRole("textbox");
    await text.fill("Hello", { timeout: 30000 });
    await expect(page.locator("output")).toHaveText("1 word · 5 characters");
    await page.context().setOffline(true);
    await text.fill("three little words");
    await expect(page.locator("output")).toHaveText("3 words · 18 characters");
    await page.getByRole("button", { name: "Select all" }).click();
    await expect(text).toBeFocused();
    expect(
      await text.evaluate((el) => [el.selectionStart, el.selectionEnd]),
    ).toEqual([0, 18]);
    await text.press("Backspace");
    await expect(page.locator("output")).toHaveText("0 words · 0 characters");
  });

  test("acknowledging the visible preview keeps the next draft valid", async ({
    pilot,
  }) => {
    const page = await (await pilot.session("North", true))();
    const pending = await hold(page, "set_tickets");
    await tickets(page).fill("2");
    await tickets(page).press("Tab");
    await pending.request;
    await tickets(page).fill("4");
    pending.release();
    await expect(status(page)).toHaveText("");
    await tickets(page).press("Tab");
    await total(page, 4);
    await expect(status(page)).toHaveText("");
  });

  test("a new sample name survives a pending booking even when it matches the original", async ({
    pilot,
  }) => {
    const page = await (await pilot.session("North", true))();
    await addTicket(page);
    await total(page, 1);
    await guest(page).fill("Sam Lee");
    const pending = await hold(page, "book");
    await book(page);
    await pending.request;
    await page.locator("#matinee record-picker button").click();
    pending.release();
    await expect(status(page)).toContainText("Booked 1 ticket");
    await expect(guest(page)).toHaveValue("Sam Lee");
  });

  test("composition defers preview and submit until the final input", async ({
    pilot,
  }) => {
    const page = await (await pilot.session("North", true))();
    const field = tickets(page);
    await guest(page).fill("Alex");
    await startComposition(field);
    await page
      .locator("#matinee form")
      .evaluate((form) => form.requestSubmit());
    await expect(status(page)).toHaveText("");
    await expect(page.locator("#matinee .hint")).toHaveText("");
    await field.selectText();
    await field.press("2");
    await field.dispatchEvent("compositionend");
    await expect(page.locator("#matinee .hint")).toContainText(
      "2 tickets for $24",
    );
    await field.press("Tab");
    await guest(page).press("Enter");
    await expect(status(page)).toHaveText("Booked 2 tickets for Alex · $24.");
  });

  test("the box office explains the limit before blur and can reopen a sold-out show", async ({
    pilot,
  }) => {
    const north = await pilot.session("North", true);
    const page = await north();
    const matinee = page.locator("#matinee");
    const field = tickets(page);
    await field.click();
    await field.press("2");
    await field.press("Tab");
    await expect(field).toHaveValue("2");
    await expect(matinee.locator("output")).toHaveText("$24");
    await expect(matinee.locator(".seats .selected")).toHaveCount(2);
    await guest(page).fill("Alex");
    await field.fill("x");
    await book(page);
    await expect(status(page)).toHaveText("Enter a whole number of tickets.");
    await expect(field).toHaveValue("2");
    await expect(guest(page)).toHaveValue("Alex");
    await expect(matinee.locator(".seats .sold")).toHaveCount(0);
    await book(page);
    await expect(status(page)).toHaveText("Booked 2 tickets for Alex · $24.");
    await expect(matinee.locator(".seats .sold")).toHaveCount(2);
    await expect(field).toHaveValue("0");
    await field.fill("5");
    await expect(matinee.locator(".hint")).toContainText(
      "only 4 seats are left",
    );
    await field.press("Enter");
    await expect(status(page)).toContainText("Restored 0 tickets");
    await expect(field).toHaveValue("0");
    await field.fill("4");
    await field.press("Enter");
    await guest(page).fill("Sam");
    await book(page);
    await expect(status(page)).toHaveText("Booked 4 tickets for Sam · $48.");
    await expect(field).toBeDisabled();
    await expect(matinee.locator(".hint")).toContainText("Sold out");
    await matinee.getByRole("button", { name: "Reset show" }).click();
    await expect(field).toBeEnabled();
    await expect(matinee.locator(".seats .sold")).toHaveCount(0);
    await expect(matinee.locator(".legend b")).toHaveText(["0", "0", "6"]);
  });

  for (const path of ["/", "/server"]) {
    test(`a reviewed rollback can be booked on the first click at ${path}`, async ({
      pilot,
    }) => {
      const page = await (await pilot.session("North", true))(path);
      const field = tickets(page);
      await field.fill("4");
      await field.press("Tab");
      await guest(page).fill("Sam");
      await book(page);
      await expect(status(page)).toHaveText("Booked 4 tickets for Sam · $48.");

      await guest(page).fill("Alex");
      await field.fill("2");
      await field.press("Tab");
      await total(page, 2);
      await field.fill("4");
      await field.press("Tab");
      await expect(status(page)).toContainText("only 2 seats are left");
      await expect(field).toHaveValue("2");
      await expect(page.locator("#matinee output")).toHaveText("$24");
      await expect(page.locator("#matinee form button")).toHaveText(
        "Book 2 tickets",
      );
      await book(page);
      await expect(status(page)).toHaveText("Booked 2 tickets for Alex · $24.");
    });

    test(`retyping a count does not hide later edits at ${path}`, async ({
      pilot,
    }) => {
      const north = await pilot.session("North", true);
      const page = await north(path);
      const field = tickets(page);
      await field.fill("2");
      await field.press("Tab");
      await total(page, 2);
      await field.click();
      await field.press("2");
      await field.press("Tab");
      await addTicket(page);
      await addTicket(page);
      await total(page, 4);
      await expect(field).toHaveValue("4");
      await expect(page.locator("#matinee output")).toHaveText("$48");

      const peer = await north("/server");
      await field.click();
      await field.press("4");
      await addTicket(peer);
      await total(page, 5);
      await expect(field).toHaveValue("4");
      await field.press("Tab");
      await expect(field).toHaveValue("5");
      await expect(status(page)).toContainText("order changed");

      await guest(page).fill("Alex");
      await field.fill("3");
      await field.dispatchEvent("blur");
      await expect(field).toHaveValue("3");
      await book(page);
      await expect(status(page)).toHaveText("Booked 3 tickets for Alex · $36.");
    });
  }

  test("two tabs can add the last seat only once", async ({ pilot }) => {
    const north = await pilot.session("North", true);
    const a = await north(),
      b = await north();
    await a.context().setOffline(true);
    await a.locator("summary").click();
    await a.locator("#local").click();
    await expect(a.locator(".practice output").last()).toHaveText("1");
    await a.context().setOffline(false);
    await tickets(a).fill("5");
    await tickets(a).blur();
    await expect(tickets(b)).toHaveValue("5");
    const edits = [];
    for (const page of [a, b]) {
      const edit = await hold(page, "add_ticket");
      edits.push(edit);
      await addTicket(page);
      await edit.request;
      await total(page, 6);
    }
    edits[0].release();
    await expect(status(a)).toHaveText("");
    edits[1].release();
    await expect(status(b)).toContainText("You asked for 7");
    for (const page of [a, b]) {
      await total(page, 6);
      await expect(page.locator("#matinee .legend b").last()).toHaveText("0");
    }
  });

  test("a peer changing a preview invalidates the queued booking", async ({
    pilot,
  }) => {
    const north = await pilot.session("North", true);
    const page = await north(),
      peer = await north("/server");
    const edit = await hold(page, "add_ticket");
    const books = [];
    page.on("request", (r) => {
      if (r.url().endsWith("matinee.book")) books.push(r.url());
    });
    await addTicket(page);
    await edit.request;
    await total(page, 1);
    await guest(page).fill("visible");
    await book(page);
    await addTicket(peer);
    await total(peer, 1);
    edit.release();
    await total(page, 2);
    await expect(status(page)).toContainText("Another tab");
    expect(books).toEqual([]);
    await book(page);
    await expect(status(page)).toHaveText(
      "Booked 2 tickets for visible · $24.",
    );
  });

  test("rejection rolls back the dependent edits and preserves an independent draft", async ({
    pilot,
  }) => {
    const north = await pilot.session("North", true);
    const a = await north(),
      peer = await north("/server");
    const pending = await hold(a, "set_tickets");
    await tickets(a).fill("7");
    await tickets(a).blur();
    await pending.request;
    await expect(tickets(a)).toHaveValue("7");
    await a.getByRole("button", { name: "Remove one ticket" }).first().click();
    await total(a, 6);
    await guest(a).fill("keep");
    await book(a);
    await a.locator('#evening [aria-label="Add one ticket"]').click();
    await expect(peer.locator("#evening .legend b").nth(1)).toHaveText("1");
    await total(peer, 0);
    pending.release();
    await expect(status(a)).toContainText(
      "Later changes to this show were cancelled",
    );
    await total(a, 0);
    await expect(tickets(a)).toHaveValue("0");
    await expect(tickets(a)).toHaveAttribute("aria-invalid", "true");
    await expect(a.locator("#matinee .legend b").last()).toHaveText("6");
    await expect(guest(a)).toHaveValue("keep");
    await expect(a.locator("#evening .legend b").nth(1)).toHaveText("1");
    await addTicket(a);
    await book(a);
    await expect(status(a)).toHaveText("Booked 1 ticket for keep · $12.");
  });

  test("one input handles native focus, async browser input and server change", async ({
    pilot,
  }) => {
    const page = await (await pilot.session("North", true))("/server");
    const field = tickets(page);
    const hint = page.locator("#matinee .hint");
    await field.fill("x");
    await expect(hint).toHaveText("Enter a whole number of tickets.");
    await field.fill("1");
    await field.fill("2");
    await expect(hint).toHaveText(
      "2 tickets for $24. Press Enter or leave the field to update.",
    );
    const change = page.waitForRequest("**/command/matinee.set_tickets");
    await field.blur();
    expect((await change).postDataJSON().args).toEqual({ tickets: "2" });
    await expect(page.locator("#matinee .legend b").last()).toHaveText("4");
    await field.focus();
    await expect(hint).toHaveText("");
    await page.locator("#matinee record-picker button").click();
    await expect(guest(page)).toBeFocused();
    await expect(guest(page)).toHaveValue("Sam Lee");
    await field.fill("1");
    await page.evaluate(() => view.dispose());
    await expect(page.locator("main")).toHaveCount(0);
  });
});
