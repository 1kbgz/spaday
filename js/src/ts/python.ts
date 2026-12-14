// This module is only imported by pages opting into Python handlers.
import { attachController, registerHandler, Store } from "./index.js";
import { resource } from "./python-edits";

interface Outcome {
  url: string;
  header: string;
  storage: string;
  success: string;
  unknown: string;
}

export interface Binding {
  name: string;
  callback: string;
  run: "browser" | "server";
  prevent: boolean;
  params: string[] | null;
  optional?: string[];
  into?: string;
  concurrency: "queue" | "exclusive" | "latest";
  clear: string[];
  outcome?: Outcome;
}

export type Snapshot = Record<string, unknown>;
export type Edit = { state: Snapshot; error?: string };
type Dispatch = ((
  name: string,
  key: string,
  event: Event | undefined,
  state: Snapshot,
  args: Record<string, string>,
  signal: AbortSignal,
) => Edit | Promise<string> | string | void) & { destroy?: () => void };

export interface View {
  store: Store;
  signal: AbortSignal;
  generation?: string;
  expire: () => void;
  dispatch: () => Dispatch | undefined;
  setBlocked: (el: HTMLElement, value: boolean) => void;
}

let dispatch: Dispatch | undefined;
let status = "Starting browser Python…";
const listeners = new Set<() => void>();
const startup = new AbortController();

function report(message: string) {
  status = message;
  for (const update of listeners) update();
}

/** PyScript imports this exact module. The interpreter owns one registry for the page. */
export function register(callback: Dispatch) {
  startup.abort();
  if (dispatch !== callback) dispatch?.destroy?.();
  dispatch = callback;
  report("Browser Python ready");
}

function fail(message: string) {
  if (startup.signal.aborted) return;
  startup.abort();
  report(message);
}

/** Only fixed messages cross into the store. Tracebacks belong in the console. */
export function startupFailed(dependency: boolean) {
  fail(
    dependency
      ? "Browser Python import failed. Check packages= and the public module, then reload."
      : "Browser Python could not start its handlers. Check the console and reload.",
  );
}

function start(script: HTMLScriptElement) {
  const { signal } = startup;
  let stalled =
    "Browser Python is taking longer than expected. Check PyScript access and reload.";
  const timer = setTimeout(() => fail(stalled), 30000);
  signal.addEventListener("abort", () => clearTimeout(timer), { once: true });
  // PyScript reports progress but does not reject its ready promise on a failed download.
  window.addEventListener(
    "py:progress",
    (event) => {
      switch ((event as CustomEvent).detail) {
        case "Loading files":
          report("Loading browser Python files…");
          stalled =
            "Browser Python files are taking too long. Check the Python file routes and reload.";
          break;
        case "Loaded files":
          report("Loading browser Python dependencies…");
          stalled =
            "Browser Python dependencies are taking too long. Check packages= and network access, then reload.";
          break;
      }
    },
    { signal },
  );
  // An explicit entry may schedule its own registration after its script finishes.
  if (!script.hasAttribute("src"))
    script.addEventListener("py:done", () => startupFailed(false), { signal });
  // Do not hold up the bootstrap or server actions while a remote module loads.
  const core = "https://pyscript.net/releases/2026.7.2/core.js";
  void import(core).catch(() =>
    fail("Could not load PyScript. Check network access and reload."),
  );
}

const script = document.querySelector<HTMLScriptElement>(
  "script[type=py][data-spaday-python]",
);
if (script) start(script);

window.addEventListener("pagehide", (event) => {
  if (!event.persisted) {
    startup.abort();
    dispatch?.destroy?.();
    dispatch = undefined;
  }
});

const routes = new WeakMap<
  Element,
  (event: Event, el: Element, binding: Binding) => void
>();
// A single control can also be the page or the resource boundary.
export function matching<T extends HTMLElement = HTMLElement>(
  root: HTMLElement,
  selector: string,
) {
  const matches = [...root.querySelectorAll<T>(selector)];
  if (root.matches(selector)) matches.unshift(root as T);
  return matches;
}

export function bindings(el: Element): Record<string, Binding> {
  return JSON.parse(el.getAttribute("data-python") ?? "{}");
}

registerHandler("spaday.python", (event, element) => {
  const binding = bindings(element)[event.type];
  if (!binding) return;
  if (binding.prevent) event.preventDefault();
  const owner = element.closest("[data-python-resource]");
  if (!owner || element.closest("[inert]")) return;
  if (binding.run === "browser" && !dispatch) return;
  routes.get(owner)?.(event, element, binding);
});

interface Page {
  root: HTMLElement;
  store?: Store;
  dispose?: () => void;
}
function mount(page: Page) {
  const controller = new AbortController();
  try {
    setup(page, controller);
  } catch (error) {
    controller.abort();
    throw error;
  }
  return () => controller.abort();
}

function setup(
  { root, store = new Store(), dispose }: Page,
  controller: AbortController,
) {
  const options = JSON.parse(root.dataset.pythonMount!);
  const { signal } = controller;
  const generation = store.get("generation") as string | undefined;
  const expire = () => {
    if (signal.aborted) return;
    const message = document.createElement("p");
    message.id = "expired";
    message.textContent =
      "Session changed. Reload to open the current session.";
    root.before(message);
    controller.abort();
    if (dispose) dispose();
    else root.inert = true;
  };
  const check = async () => {
    try {
      const response = await fetch(options.identity, {
        signal,
        cache: "no-store",
      });
      if ((await response.json()).generation !== generation) expire();
    } catch {
      // An outage alone doesn't imply that the session changed.
    }
  };
  if (options.identity) {
    window.addEventListener("focus", check, { signal });
    window.addEventListener(
      "pageshow",
      (event) => {
        if (event.persisted) void check();
      },
      { signal },
    );
    if (options.connected)
      signal.addEventListener(
        "abort",
        store.subscribe(options.connected, check),
        { once: true },
      );
    void check();
  }
  const pending = new Set<HTMLElement>();
  let needsBrowser = false;
  for (const el of matching(root, "[data-python]")) {
    if (!el.closest("[data-python-resource]"))
      throw Error("Python handlers require a resource");
    const handlers = Object.values(bindings(el));
    if (!handlers.some((b) => b.run === "browser")) continue;
    needsBrowser = true;
    if (
      !dispatch &&
      !el.inert &&
      !el.hasAttribute("data-python-mixed") &&
      handlers.every((b) => b.run === "browser") &&
      !el.querySelector(
        "[data-python], button, input, textarea, select, a[href]",
      )
    )
      pending.add(el);
  }

  // A single control can be waiting for both browser Python and a shared snapshot.
  const blocked = new Set<HTMLElement>();
  const setBlocked = (el: HTMLElement, value: boolean) => {
    if (value) {
      if (!el.inert || pending.has(el)) blocked.add(el);
      el.inert = true;
    } else if (blocked.delete(el)) {
      el.inert = pending.has(el);
    }
  };
  const view = {
    store,
    generation,
    signal,
    expire,
    dispatch: () => dispatch,
    setBlocked,
  };
  const keys = new Set<string>();
  for (const el of matching(root, "[data-python-resource]")) {
    const config = JSON.parse(el.dataset.pythonResource!);
    if (keys.has(config.key))
      throw Error("Duplicate Python resource: " + config.key);
    keys.add(config.key);
    routes.set(el, resource(el, view, config));
    signal.addEventListener("abort", () => routes.delete(el), { once: true });
  }
  if (!needsBrowser) return;
  for (const el of pending) el.inert = true;
  const update = () => {
    if (dispatch) {
      for (const el of pending) el.inert = blocked.has(el);
      pending.clear();
      listeners.delete(update);
    }
    store.set("python.status", status);
  };
  if (!dispatch) {
    listeners.add(update);
    signal.addEventListener("abort", () => listeners.delete(update), {
      once: true,
    });
  }
  update();
}

document.addEventListener("spaday:ready", (event) => {
  const page = (event as CustomEvent<Page>).detail;
  if (page.root?.hasAttribute("data-python-mount")) {
    attachController(page.root, mount, () => mount(page));
  }
});
