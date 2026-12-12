import { attachController, registerHandler } from "/js/cdn/index.js";

const views = new WeakMap();

function showView(section, view) {
  const { store, signal } = view;
  const name = section.id;
  const input = section.querySelector("[name=tickets]");
  const guest = section.querySelector("[name=guest]");
  const book = section.querySelector("form button");
  // Replacing the text node between mousedown and mouseup cancels the click in WebKit.
  const bookLabel = document.createTextNode("Book tickets");
  book.replaceChildren(bookLabel);
  const seats = [...section.querySelectorAll(".seats i")];
  const status = section.querySelector("[role=status]");
  const hint = section.querySelector(".hint");
  const queue = [];
  let confirmed, displayed;
  let draft = false;
  input.addEventListener(
    "input",
    () => {
      draft = true;
      bookLabel.data = "Book tickets";
    },
    { signal },
  );
  // Retyping the same value fires input and blur without a change event.
  input.addEventListener(
    "blur",
    () => {
      if (!draft || document.activeElement === input) return;
      draft = false;
      view.pending.delete(input);
      if (input.value !== String(displayed.tickets)) {
        status.className = "error";
        status.textContent = "The order changed while you were editing. Check the ticket count.";
      }
      render(displayed);
    },
    { signal },
  );
  // Reject only the click that changed the count on blur. A later click can book the restored count.
  let press;
  book.addEventListener(
    "pointerdown",
    () => {
      press = { count: input.value, message: status.textContent };
    },
    { signal },
  );
  book.addEventListener(
    "pointercancel",
    () => {
      press = undefined;
    },
    { signal },
  );
  book.addEventListener(
    "click",
    (event) => {
      if (event.detail && press && press.count !== input.value) {
        event.preventDefault();
        if (status.className !== "error" || status.textContent === press.message) {
          status.className = "error";
          status.textContent = "The order changed. Check the ticket count before booking.";
        }
        input.focus();
      }
      press = undefined;
    },
    { signal },
  );
  // WebKit's default mouse action can collapse the selection before the first keystroke.
  input.addEventListener("focus", () => input.select(), { signal });
  input.addEventListener(
    "mousedown",
    (event) => {
      if (event.button === 0 && !draft) {
        event.preventDefault();
        input.focus();
        input.select();
      }
    },
    { signal },
  );
  input.addEventListener(
    "keydown",
    (event) => {
      if (event.key === "Enter") input.blur();
    },
    { signal },
  );
  section.querySelector("record-picker button").textContent = "Use sample name";

  function render(state) {
    displayed = state;
    const { sold, tickets, total, remaining } = state;
    const limit = seats.length - sold;
    store.set(name, { ...state, remaining: Math.max(0, remaining), price: "$" + total });
    seats.forEach((seat, index) => {
      seat.className = index < sold ? "sold" : index < sold + tickets ? "selected" : "";
    });
    input.disabled = limit === 0;
    section.querySelector(".stepper button:first-child").disabled = tickets <= 0;
    section.querySelector(".stepper button:last-child").disabled = remaining <= 0;
    book.disabled = limit === 0;
    hint.classList.toggle("full", limit === 0);
    if (!draft) {
      input.value = tickets;
      bookLabel.data =
        tickets > 0 && remaining >= 0
          ? "Book " + tickets + (tickets === 1 ? " ticket" : " tickets")
          : "Book tickets";
      store.set(
        name + "Hint",
        limit
          ? "Choose 0 to " + limit + " tickets."
          : "Sold out. Reset this show or choose the other time.",
      );
    }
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

  // Only the head is sent. Later edits and bookings for this show depend on it.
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
        result = { message: "Could not confirm the change. Check the seat count before retrying." };
      }
      accept(result.state);
      queue.shift();
      // A concurrent edit can change the result of a successful ticket edit.
      // A queued booking must match the preview.
      if (
        ok &&
        queue.length &&
        preview &&
        Object.keys(preview).some((key) => result.state[key] !== preview[key])
      ) {
        ok = false;
        result.message = "Another tab changed your order. Check the ticket count before booking.";
      }
      if (!ok) {
        const skipped = queue.length;
        queue.length = 0;
        render(confirmed);
        for (const field of result.fields ?? []) {
          section.querySelector('[name="' + field + '"]')?.setAttribute("aria-invalid", "true");
        }
        status.className = "error";
        status.textContent =
          result.message + (skipped ? " Later changes to this show were cancelled." : "");
        return;
      }
      if (handler === name + ".book" && guest.value === args.guest) guest.value = "";
      if (handler === name + ".reset") guest.value = "";
      revision = result.state.revision;
      if (!queue.length) {
        render(confirmed);
        status.className = "success";
        status.textContent = result.message || "";
      }
    }
  }

  return (binding, event, args) => {
    if (binding.name === name + ".book" && queue.some((item) => item.handler === binding.name))
      return;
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
        status.className = "error";
        status.textContent = error.message
          .split("\n")
          .filter(Boolean)
          .at(-1)
          .replace(/^ValueError: /, "");
        return;
      }
    }
    queue.push({
      handler: binding.name,
      args,
      preview: binding.run === "browser" ? displayed : null,
    });
    status.className = "";
    status.textContent = "Updating…";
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
      store.get("tenant") + " Theatre" + (store.get("write") ? " · Box office" : " · Read only");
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
    const connection = root.querySelector("#connection");
    const online = () => {
      connection.textContent = store.get("board.connected") ? "Live updates on" : "Reconnecting…";
      check();
    };
    const stop = store.subscribe("board.connected", online);
    const view = { store, generation, signal, expire, shows: new Map(), pending: new WeakMap() };
    views.set(root, view);
    for (const section of shared.querySelectorAll("section")) {
      view.shows.set(section.id, showView(section, view));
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
    online();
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
    const state = { tickets: store.get("local"), sold: 0 };
    store.set("local", window.dispatchPython(binding.name, event, state, {}).tickets);
    return;
  }
  const section = element.closest("section");
  if (!binding.name.includes(".")) {
    const result = window.dispatchPython(binding.name, event, store.get(section.id), {}, signal);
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
  view.shows.get(section.id)(binding, event, args);
});
