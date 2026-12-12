import { attachController, registerHandler } from "/js/cdn/index.js";

const views = new WeakMap();

document.addEventListener("spaday:ready", ({ detail: { root, store } }) => {
  attachController(root, "python", () => {
    const controller = new AbortController();
    const { signal } = controller;
    views.set(root, { store, signal, writer: crypto.randomUUID() });
    const identity = root.querySelector("#identity");
    const shared = root.querySelector("#shared");
    shared.inert = true;
    fetch("/identity", { signal })
      .then((response) => response.json())
      .then(({ tenant, write }) => {
        if (signal.aborted) return;
        identity.textContent = tenant
          ? tenant + (write ? " · Editor" : " · Read only")
          : "Open a login link from the server terminal.";
        shared.inert = !write;
      })
      .catch(() => {
        if (!signal.aborted) identity.textContent = "Could not verify session. Reload to retry.";
      });
    const status = root.querySelector("#runtime");
    const ready = () => {
      status.textContent = window.dispatchPython
        ? "Browser Python ready"
        : "Starting browser Python…";
      for (const el of root.querySelectorAll('[data-run="browser"]')) {
        el.inert = !window.dispatchPython;
      }
    };
    window.addEventListener("python-ready", ready, { signal });
    ready();
    const timeout = setTimeout(() => {
      if (!window.dispatchPython)
        status.textContent = "Python unavailable. Check PyScript access and reload.";
    }, 30000);

    const subscriptions = ["primary", "secondary"].map((name) => {
      const path = "board." + name;
      const update = () => {
        const parts = store.get(path);
        root.querySelector("#" + name + " > button").disabled = !parts;
        store.set(name, parts ? Object.values(parts).reduce((a, b) => a + b, 0) : "…");
      };
      update();
      return store.subscribe(path, update);
    });
    return () => {
      controller.abort();
      clearTimeout(timeout);
      subscriptions.forEach((stop) => stop());
      views.delete(root);
    };
  });
});

registerHandler("python", (event, element) => {
  const form = event.type === "submit" ? event.currentTarget : null;
  if (form) event.preventDefault();
  const view = views.get(element.closest("main"));
  if (!view || element.closest("[inert]")) return;
  const { run, handler } = element.dataset;
  if (run === "browser") {
    window.dispatchPython(handler, event, view.store, view.writer);
    return;
  }
  const args = form ? { label: form.elements.label.value } : {};
  const button = form ? event.submitter || form.querySelector("button") : element;
  send(handler, args, button, view.signal);
});

async function send(handler, args, button, signal) {
  if (button.disabled) return;
  const status = button.closest("section").querySelector("[role=status]");
  button.disabled = true;
  status.textContent = "Working…";
  try {
    const response = await fetch("/command/" + handler, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(args),
      signal,
    });
    const message = await response.json();
    if (!signal.aborted) status.textContent = message;
  } catch {
    if (!signal.aborted) status.textContent = "Request failed. Try again.";
  } finally {
    if (!signal.aborted) button.disabled = false;
  }
}
