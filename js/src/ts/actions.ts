// The browser-side half of the action DSL. The interpreter logic — dispatch on each action and
// evaluate its expressions — lives in the Rust core (compiled into the `js` wasm crate); this module
// is the thin DOM host it calls back into. So behavior authored in Python runs client-side with no
// round-trip and no `eval`, and Python and the browser share one model.
//
// Requires the wasm to be initialized first (see `init` from the package entry).

import { interpret as wasmInterpret } from "../../dist/pkg/spaday";
import { getHandler } from "./handlers";
import { hasAttributeValue, whenUsable } from "./pending";
import { manageRequest, waitForRequest, type RequestOptions } from "./requests";
import { refreshRoots, setProp } from "./runtime";
import type { Scope, Store } from "./signals";
import { assertReady } from "./wasm-ready";

/** The context an action runs in: the DOM event, the listener's element, and the mounted signal store
 *  (when the tree was mounted with one) — so an action's `field` expr can read reactive state. */
export interface ActionContext {
  event: Event;
  currentTarget: Element;
  store?: Store;
  scope?: Scope;
  signal?: AbortSignal;
}

/** Run one action (the core's plain DSL wire form) against the DOM in the given event context. */
export function interpret(action: unknown, ctx: ActionContext): void {
  assertReady(); // clear error if an action fires before the wasm core is initialized
  wasmInterpret(JSON.stringify(action), host(ctx));
}

function readProp(el: Element, name: string): unknown {
  if (name in el) return (el as unknown as Record<string, unknown>)[name];
  return el.hasAttribute(name) ? el.getAttribute(name) : null;
}

function readEventValue(event: Event, element: EventTarget | null): unknown {
  if (element instanceof HTMLInputElement)
    return element.type === "checkbox" || element.type === "radio"
      ? element.checked
      : element.value;
  const target = element as Record<string, unknown> | null;
  if (target && typeof target.checked === "boolean") return target.checked;
  if (target && "value" in target) return target.value;
  return (event as CustomEvent).detail;
}

function pinEvent(
  event: Event,
  currentTarget: EventTarget | null,
  target: EventTarget | null,
): Event {
  return new Proxy(event, {
    get(source, key) {
      if (key === "currentTarget") return currentTarget;
      if (key === "target") return target;
      const value = Reflect.get(source, key, source);
      return typeof value === "function" ? value.bind(source) : value;
    },
  });
}

const callTails = new WeakMap<Element, Promise<void>>();

// The DOM primitives the wasm interpreter calls back into (mirrors the `Host` extern in the js crate).
function host(ctx: ActionContext) {
  const { currentTarget: firedOn, target: firedAt } = ctx.event;
  const connected = ctx.currentTarget.isConnected;
  let pinned: Event | undefined;
  let frozen: { value: unknown } | undefined;
  return {
    cancelled: () =>
      !!ctx.signal?.aborted || (connected && !ctx.currentTarget.isConnected),
    reserveCall: (el: Element) => {
      const targetConnected = el.isConnected;
      const wait = callTails.get(el);
      if (wait) frozen ??= { value: readEventValue(ctx.event, firedAt) };
      let ready = !wait;
      if (wait)
        void wait.then(() => {
          ready = true;
        });
      let finish!: () => void;
      const tail = new Promise<void>((resolve) => {
        finish = resolve;
      });
      callTails.set(el, tail);
      return {
        wait,
        get usable() {
          return !targetConnected || el.isConnected;
        },
        release: () => {
          // A cancelled call must not let later calls overtake an earlier reservation.
          const done = () => {
            if (callTails.get(el) === tail) callTails.delete(el);
            finish();
          };
          if (ready) done();
          else void wait!.then(done);
        },
      };
    },
    whenDefined: (el: Element, prop?: string) => {
      if (
        prop !== undefined &&
        (prop in el || hasAttributeValue(el, prop)) &&
        !customElements.get(el.localName)
      )
        return undefined;
      const wait = whenUsable(el, ctx.signal);
      if (wait) frozen ??= { value: readEventValue(ctx.event, firedAt) };
      return wait;
    },
    currentTarget: () => ctx.currentTarget,
    queryId: (id: string) =>
      (ctx.currentTarget.getRootNode() as ParentNode).querySelector(
        "#" + CSS.escape(id),
      ),
    getProp: (el: Element, name: string) => readProp(el, name),
    setProp: (el: Element, name: string, value: unknown) =>
      setProp(el, name, value),
    eventValue: () =>
      frozen ? frozen.value : readEventValue(ctx.event, ctx.event.target),
    // the raw DOM event object, for `event-prop` (pointer position, modifiers)
    eventRaw: () =>
      ctx.event.currentTarget === firedOn
        ? ctx.event
        : (pinned ??= pinEvent(ctx.event, firedOn, firedAt)),
    // `call` expression / `invoke` action: call a component method by name — no eval, the
    // method must exist on the element. A returned promise is marked handled (fire-and-forget
    // for the action path; an expression needing a value should call a synchronous method).
    callMethod: (el: Element, name: string, args: unknown[]) => {
      const method = (el as unknown as Record<string, unknown>)[name];
      if (typeof method !== "function") {
        console.error(`spaday: <${el.localName}> has no method ${name}()`);
        return undefined;
      }
      const result = method.apply(el, args);
      if (result && typeof (result as Promise<unknown>).catch === "function") {
        (result as Promise<unknown>).catch((error) =>
          console.error(`spaday: ${name}() rejected`, error),
        );
      }
      return result;
    },
    // `refresh` action: re-fetch the mounted tree (or an explicit url) and diff it in place
    refreshTree: (url?: string) => refreshRoots(url ?? undefined, ctx.signal),
    // `set-storage` action: strings verbatim, other values JSON-encoded
    setStorage: (key: string, value: unknown) =>
      window.localStorage.setItem(
        key,
        typeof value === "string" ? value : JSON.stringify(value),
      ),
    // `download` action: offer the value as a file (no server round-trip)
    download: (filename: unknown, value: unknown, contentType?: string) => {
      const text =
        typeof value === "string" ? value : JSON.stringify(value, null, 2);
      const blob = new Blob([text], {
        type: contentType || "application/json",
      });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = String(filename);
      anchor.click();
      URL.revokeObjectURL(url);
    },
    copyToClipboard: async (value: unknown, result?: string) => {
      let outcome: { ok: boolean; error: string | null };
      try {
        await navigator.clipboard.writeText(
          typeof value === "string" ? value : JSON.stringify(value),
        );
        outcome = { ok: true, error: null };
      } catch (error) {
        outcome = { ok: false, error: String(error) };
      }
      if (ctx.signal?.aborted) return false;
      if (result) ctx.store?.set(result, outcome);
      return true;
    },
    // the closest ancestor of the event target matching a selector, for `event-closest`
    eventClosest: (selector: string) =>
      ((ctx.event.target ?? firedAt) as Element | null)?.closest?.(selector) ??
      null,
    // a reactive state field from the mounted signal store (undefined if the tree has no store)
    getField: (name: string) => ctx.store?.get(name),
    getItem: (path: string) => ctx.scope?.get(path),
    getScope: (name: string, path: string) =>
      ctx.scope?.resolve(name)?.get(path),
    // write a reactive state field (SetField/ToggleField) — a no-op if the tree has no store
    setField: (name: string, value: unknown) => ctx.store?.set(name, value),
    emit: (event: string, detail: unknown, composed: boolean) =>
      ctx.currentTarget.dispatchEvent(
        new CustomEvent(event, { detail, bubbles: true, composed }),
      ),
    // SendPatch is surfaced as a bubbling intent the app routes to its wire (e.g. a transports edit).
    sendPatch: (model: string, field: string, value: unknown) =>
      ctx.currentTarget.dispatchEvent(
        new CustomEvent("spaday:patch", {
          detail: { model, field, value },
          bubbles: true,
        }),
      ),
    // CallEndpoint: the one intentional server round-trip. With a result field, the response is
    // written to the store as {status, ok, body} on completion (so the outcome can drive reactive
    // UI, e.g. show a 422 validation error); without one the response is not stored.
    callEndpoint: (
      method: string,
      url: unknown,
      body: unknown,
      result?: string,
      options?: RequestOptions,
    ) => {
      // returns the settled round-trip so the interpreter can await it: a `seq` continues
      // only after the response landed (and `result`, when set, is already written)
      const managed = options
        ? manageRequest(ctx.currentTarget, ctx.store, options, ctx.signal)
        : undefined;
      let request: Promise<Response>;
      try {
        const target = String(url);
        const init: RequestInit = {
          signal: managed?.signal ?? ctx.signal,
          method,
          headers:
            body === undefined
              ? undefined
              : { "content-type": "application/json" },
          body: body === undefined ? undefined : JSON.stringify(body),
        };
        request =
          options?.debounce_ms && managed
            ? waitForRequest(options.debounce_ms, managed.signal).then(() => {
                managed.signal.throwIfAborted();
                return fetch(target, init);
              })
            : fetch(target, init);
      } catch (error) {
        if (!managed) throw error;
        request = Promise.reject(error);
      }
      const store = ctx.store;
      return request
        .then(async (r) => {
          const text = await r.text();
          let parsed: unknown;
          try {
            parsed = JSON.parse(text); // a JSON response arrives as data …
          } catch {
            parsed = text; // … anything else as raw text
          }
          return { status: r.status, ok: r.ok, body: parsed };
        })
        .catch((err) => ({ status: 0, ok: false, body: String(err) })) // network failure
        .then((outcome) => {
          if (managed?.signal.aborted || ctx.signal?.aborted) return false;
          if (result && store) store.set(result, outcome);
          managed?.finish();
          return !managed?.signal.aborted && !ctx.signal?.aborted;
        })
        .finally(() => managed?.finish());
    },
    // NamedJs escape hatch: invoke a pre-registered handler by name (no eval).
    callNamed: (handler: string) =>
      getHandler(handler)?.(ctx.event, ctx.currentTarget),
  };
}
