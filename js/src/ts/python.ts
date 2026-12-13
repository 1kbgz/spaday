// This module is only imported by pages opting into Python handlers.
import { attachController, registerHandler, type Store } from "./index.js";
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
}

let dispatch: Dispatch | undefined;
const listeners = new Set<() => void>();

/** PyScript imports this exact module. The interpreter owns one registry for the page. */
export function register(callback: Dispatch) {
  dispatch?.destroy?.();
  dispatch = callback;
  for (const ready of listeners) ready();
}
window.addEventListener("pagehide", (event) => {
  if (!event.persisted) {
    dispatch?.destroy?.();
    dispatch = undefined;
  }
});

const routes = new WeakMap<
  Element,
  (event: Event, el: Element, binding: Binding) => void
>();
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
  store: Store;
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

function setup({ root, store, dispose }: Page, controller: AbortController) {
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
  const view = { store, generation, signal, expire, dispatch: () => dispatch };
  const keys = new Set<string>();
  for (const el of root.querySelectorAll<HTMLElement>(
    "[data-python-resource]",
  )) {
    const config = JSON.parse(el.dataset.pythonResource!);
    if (keys.has(config.key))
      throw Error("Duplicate Python resource: " + config.key);
    keys.add(config.key);
    routes.set(el, resource(el, view, config));
    signal.addEventListener("abort", () => routes.delete(el), { once: true });
  }
  const controls = [...root.querySelectorAll<HTMLElement>("[data-python]")];
  for (const el of controls) {
    if (!el.closest("[data-python-resource]"))
      throw Error("Python handlers require a resource");
  }
  const needsBrowser = controls.some((el) =>
    Object.values(bindings(el)).some((b) => b.run === "browser"),
  );
  if (needsBrowser) {
    const ready = () => {
      store.set(
        "python.status",
        dispatch ? "Browser Python ready" : "Starting browser Python…",
      );
      for (const el of controls) {
        if (Object.values(bindings(el)).every((b) => b.run === "browser"))
          el.inert = !dispatch;
      }
    };
    listeners.add(ready);
    ready();
    const timer = setTimeout(() => {
      if (!dispatch)
        store.set(
          "python.status",
          "Python unavailable. Check PyScript access and reload.",
        );
    }, 30000);
    signal.addEventListener(
      "abort",
      () => {
        listeners.delete(ready);
        clearTimeout(timer);
      },
      { once: true },
    );
  }
}

document.addEventListener("spaday:ready", (event) => {
  const page = (event as CustomEvent<Page>).detail;
  if (page.root?.hasAttribute("data-python-mount")) {
    attachController(page.root, mount, () => mount(page));
  }
});
