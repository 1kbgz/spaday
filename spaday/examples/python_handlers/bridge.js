import { attachController, registerHandler } from "/js/cdn/index.js";

const views = new WeakMap();

function counterView(section, view) {
  const { store, signal } = view;
  const name = section.id;
  const input = section.querySelector("[name=reserved]");
  const status = section.querySelector("[role=status]");
  const queue = [];
  let confirmed, displayed;
  let draft = false;
  input.addEventListener(
    "input",
    () => {
      draft = true;
    },
    { signal },
  );

  function render(state) {
    displayed = state;
    store.set(name, { ...state, availability: state.available ? "Open" : "Full" });
    if (!draft) input.value = state.reserved;
  }

  function accept(state) {
    if (state && (!confirmed || state.revision >= confirmed.revision)) confirmed = state;
  }

  const sync = () => {
    accept(store.get("board." + name));
    if (!queue.length && confirmed) render(confirmed);
    section.inert = !confirmed;
  };
  sync();
  const stop = store.subscribe("board." + name, sync);
  signal.addEventListener("abort", stop, { once: true });

  // Only the head is sent. Later edits and saves on this counter depend on it.
  async function drain() {
    let revision = confirmed.revision;
    while (queue.length && !signal.aborted) {
      const { handler, args, preview } = queue[0];
      let result, ok;
      try {
        const response = await fetch("/command/" + handler, {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Generation": view.generation },
          body: JSON.stringify({ args, revision }),
          signal,
        });
        result = await response.json();
        if (signal.aborted) return;
        if (response.status === 403 || (response.status === 409 && !result.state)) {
          view.expire();
          return;
        }
        ok = response.ok;
      } catch {
        if (signal.aborted) return;
        result = { message: "Could not confirm the change. Check the counter before retrying." };
      }
      accept(result.state);
      queue.shift();
      // A concurrent edit can change the result of a successful decrement.
      // A queued Save must never commit a different value than its preview.
      if (
        ok &&
        queue.length &&
        preview &&
        Object.keys(preview).some((key) => result.state[key] !== preview[key])
      ) {
        ok = false;
        result.message = "Another tab changed the counter. Review it before continuing.";
      }
      if (!ok) {
        const skipped = queue.length;
        queue.length = 0;
        render(confirmed);
        for (const field of result.fields ?? []) {
          section.querySelector('[name="' + field + '"]')?.setAttribute("aria-invalid", "true");
        }
        status.textContent =
          result.message + (skipped ? " Dependent actions cancelled: " + skipped : "");
        return;
      }
      revision = result.state.revision;
      if (!queue.length) {
        render(confirmed);
        status.textContent = result.message || "";
      }
    }
  }

  return (binding, event, args) => {
    if (event.currentTarget === input) {
      draft = false;
      view.pending.delete(input);
      store.set(name + "Hint", "");
    }
    for (const el of section.querySelectorAll("[aria-invalid]")) el.removeAttribute("aria-invalid");
    if (binding.run === "browser") {
      try {
        render(window.dispatchPython(binding.name, event, displayed, args));
      } catch (error) {
        render(displayed);
        input.setAttribute("aria-invalid", "true");
        status.textContent = error.message.split("\n").filter(Boolean).at(-1);
        return;
      }
    }
    queue.push({
      handler: binding.name,
      args,
      preview: binding.run === "browser" ? displayed : null,
    });
    status.textContent = "Working…";
    if (queue.length === 1) drain();
  };
}

document.addEventListener("spaday:ready", ({ detail: { root, store, dispose } }) => {
  attachController(root, "python", () => {
    const controller = new AbortController();
    const { signal } = controller;
    const generation = store.get("generation");
    const identity = root.querySelector("#identity");
    const shared = root.querySelector("#shared");
    identity.textContent =
      store.get("tenant") + (store.get("write") ? " · Editor" : " · Read only");
    shared.inert = !store.get("write");

    const expire = () => {
      if (signal.aborted) return;
      const message = document.createElement("p");
      message.id = "expired";
      message.textContent = "Session changed. Reload to open the current session.";
      root.before(message);
      dispose();
    };
    const check = async () => {
      try {
        const response = await fetch("/identity", { signal });
        if ((await response.json()).generation !== generation) expire();
      } catch {
        // A network outage alone does not mean the session changed.
      }
    };
    window.addEventListener("focus", check, { signal });
    const stop = store.subscribe("board.connected", check);
    const view = { store, generation, signal, expire, counters: new Map(), pending: new WeakMap() };
    views.set(root, view);
    for (const section of shared.querySelectorAll("section")) {
      view.counters.set(section.id, counterView(section, view));
    }
    const status = root.querySelector("#runtime");
    const ready = () => {
      status.textContent = window.dispatchPython
        ? "Browser Python ready"
        : "Starting browser Python…";
      for (const el of root.querySelectorAll("[data-python]")) {
        const bindings = Object.values(JSON.parse(el.dataset.python));
        if (bindings.every((b) => b.run === "browser")) el.inert = !window.dispatchPython;
      }
    };
    window.addEventListener("python-ready", ready, { signal });
    ready();
    check();
    const timeout = setTimeout(() => {
      if (!window.dispatchPython)
        status.textContent = "Python unavailable. Check PyScript access and reload.";
    }, 30000);
    return () => {
      controller.abort();
      stop();
      clearTimeout(timeout);
      views.delete(root);
    };
  });
});

registerHandler("python", (event, element) => {
  const binding = JSON.parse(element.dataset.python)[event.type];
  if (binding.prevent) event.preventDefault();
  const view = views.get(element.closest("main"));
  if (!view || element.closest("[inert]")) return;
  const { store, signal } = view;
  if (binding.run === "browser" && !window.dispatchPython) return;
  if (binding.name.startsWith("local.")) {
    const state = { count: store.get("local"), reserved: 0 };
    store.set("local", window.dispatchPython(binding.name, event, state, {}).count);
    return;
  }
  const section = element.closest("section");
  if (!binding.name.includes(".")) {
    const result = window.dispatchPython(binding.name, event, null, {}, signal);
    if (result?.then) {
      view.pending.set(element, result);
      const report = (text) => {
        if (!signal.aborted && view.pending.get(element) === result)
          store.set(section.id + "Hint", text);
      };
      Promise.resolve(result).then(report, () => report("Preview unavailable"));
    }
    return;
  }
  const args = {};
  for (const key of binding.params) {
    args[key] = element.elements ? element.elements.namedItem(key).value : element.value;
  }
  view.counters.get(section.id)(binding, event, args);
});
