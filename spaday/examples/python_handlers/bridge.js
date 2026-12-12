import { attachController, registerHandler } from "/js/cdn/index.js";

const views = new WeakMap();

function showView(section, view) {
  const { store, signal } = view;
  const name = section.id;
  const input = section.querySelector("[name=tickets]");
  const guest = section.querySelector("[name=guest]");
  const book = section.querySelector("form button");
  const reset = section.querySelector(".reset");
  const remove = section.querySelector(".stepper button:first-child");
  const add = section.querySelector(".stepper button:last-child");
  // Replacing the text node between mousedown and mouseup cancels the click in WebKit.
  const bookLabel = document.createTextNode("Book tickets");
  book.replaceChildren(bookLabel);
  const seats = [...section.querySelectorAll(".seats i")];
  const status = section.querySelector("[role=status]");
  const hint = section.querySelector(".hint");
  const queue = [];
  let confirmed, displayed;
  const outcomeKey = "booking." + view.generation + "." + name;
  let unresolved = sessionStorage.getItem(outcomeKey);
  let guestEdit = 0;
  let composing = false;
  let draft = false;
  let draftRevision;
  let previewTask;
  function cancelPreview() {
    previewTask?.abort();
    previewTask = undefined;
  }
  signal.addEventListener("abort", cancelPreview, { once: true });
  guest.addEventListener("input", () => guestEdit++, { signal });
  section.addEventListener(
    "compositionstart",
    () => {
      composing = true;
      cancelPreview();
    },
    { signal },
  );
  section.addEventListener(
    "compositionend",
    (event) => {
      composing = false;
      // Some browsers send the final input before compositionend, some after.
      if (event.target === input)
        setTimeout(() => {
          if (signal.aborted || !draft || composing) return;
          if (document.activeElement !== input) {
            input.dispatchEvent(new Event("change", { bubbles: true }));
          } else if (!previewTask) runPreview();
        }, 0);
    },
    { signal },
  );

  function runPreview() {
    cancelPreview();
    if (!window.dispatchPython || composing) return;
    const task = (previewTask = new AbortController());
    const binding = JSON.parse(input.dataset.python).input;
    const result = window.dispatchPython(
      binding.name,
      null,
      displayed,
      { value: input.value },
      task.signal,
    );
    const report = (text) => {
      if (!task.signal.aborted) store.set(name + "Hint", text);
    };
    Promise.resolve(result).then(report, () => report("Preview unavailable"));
  }
  input.addEventListener(
    "input",
    () => {
      if (!draft) draftRevision = confirmed?.revision;
      draft = true;
      bookLabel.data = "Book tickets";
    },
    { signal },
  );
  // Retyping the same value fires input and blur without a change event.
  input.addEventListener(
    "blur",
    () => {
      if (!draft || composing || document.activeElement === input) return;
      draft = false;
      cancelPreview();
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
      if (event.key === "Enter" && !event.isComposing && !composing) input.blur();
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
    reset.disabled = false;
    remove.disabled = tickets <= 0;
    add.disabled = remaining <= 0;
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
        !limit
          ? "Sold out. Reset this show or choose the other time."
          : document.activeElement === input
            ? ""
            : "Choose 0 to " + limit + " tickets.",
      );
    }
  }

  function accept(state) {
    if (state && (!confirmed || state.revision > confirmed.revision)) {
      if (displayed?.sold !== state.sold || displayed?.tickets !== state.tickets) {
        cancelPreview();
        if (draft) store.set(name + "Hint", "");
      }
      confirmed = state;
    }
  }

  const sync = () => {
    accept(store.get("board." + name));
    if (!queue.length && confirmed && displayed !== confirmed) render(confirmed);
    section.inert = !confirmed || !!unresolved;
  };
  sync();
  const stop = store.subscribe("board." + name, sync);
  signal.addEventListener("abort", stop, { once: true });

  async function lookup(id) {
    const response = await fetch("/outcome/" + name, {
      method: "POST",
      headers: { "X-Generation": view.generation, "X-Booking-ID": id },
      signal,
    });
    if (response.status === 403 || response.status === 409) view.expire();
    if (!response.ok) throw Error("Unknown booking outcome");
    return response.json();
  }

  function blockBooking() {
    section.inert = true;
    status.className = "error";
    status.textContent = "Booking not confirmed. Reconnect and reload to check the sale.";
  }

  if (unresolved) {
    lookup(unresolved)
      .then((result) => {
        if (signal.aborted) return;
        accept(result.state);
        sessionStorage.removeItem(outcomeKey);
        unresolved = null;
        sync();
        status.className = result.booked ? "success" : "error";
        status.textContent = result.message;
      })
      .catch(() => {
        if (!signal.aborted) blockBooking();
      });
  }

  // Only the head is sent. Later edits and bookings for this show depend on it.
  async function drain() {
    let revision = confirmed.revision;
    while (queue.length && !signal.aborted) {
      const { handler, args, preview, guestVersion } = queue[0];
      const id = handler === name + ".book" ? crypto.randomUUID() : null;
      let result, ok;
      try {
        const headers = { "Content-Type": "application/json", "X-Generation": view.generation };
        if (id) {
          sessionStorage.setItem(outcomeKey, id);
          headers["X-Booking-ID"] = id;
        }
        const response = await fetch("/command/" + handler, {
          method: "POST",
          headers,
          body: JSON.stringify({ args, revision }),
          signal,
        });
        result = await response.json();
        if (signal.aborted) return;
        if (response.status === 403 || (response.status === 409 && !result.state)) {
          view.expire();
          return;
        }
        if (response.status >= 500) throw Error("Unknown command outcome");
        ok = response.ok;
      } catch {
        if (signal.aborted) return;
        if (id) {
          try {
            result = await lookup(id);
            if (signal.aborted) return;
            ok = result.booked;
          } catch {
            if (!signal.aborted) {
              unresolved = id;
              blockBooking();
            }
            return;
          }
        } else {
          result = {
            message: "Could not confirm the change. Check the seat count before retrying.",
          };
        }
      }
      if (id) sessionStorage.removeItem(outcomeKey);
      accept(result.state);
      queue.shift();
      // A concurrent edit can change the result of a successful ticket edit.
      // A queued booking must match the preview.
      const matchesPreview =
        ok && preview && Object.keys(preview).every((key) => result.state[key] === preview[key]);
      // A second draft can start while the first preview is awaiting its own acknowledgement.
      if (draft && !queue.length && matchesPreview) draftRevision = result.state.revision;
      if (ok && queue.length && preview && !matchesPreview) {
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
      if ((id || handler === name + ".reset") && guestEdit === guestVersion) guest.value = "";
      revision = result.state.revision;
      if (!queue.length) {
        render(confirmed);
        status.className = "success";
        status.textContent = result.message || "";
      }
    }
  }

  return (binding, event, args) => {
    if (binding.concurrency === "latest") {
      if (!event.isComposing) runPreview();
      return;
    }
    if (composing || queue.some((item) => item.exclusive)) return;
    if (binding.name === name + ".book") {
      if (draft) {
        input.blur();
        if (draft) {
          status.className = "error";
          status.textContent = "Finish editing the ticket count before booking.";
          input.focus();
          return;
        }
        if (input.value !== args.tickets) return;
      }
    }
    if (event.currentTarget === input) {
      draft = false;
      cancelPreview();
      store.set(name + "Hint", "");
      if (draftRevision !== confirmed.revision && !queue.length) {
        render(confirmed);
        status.className = "error";
        status.textContent = "The order changed while you were editing. Check the ticket count.";
        return;
      }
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
    // A sale or reset replaces the order. Keep the next guest editable, but don't
    // preview more ticket edits against the order that's about to disappear.
    const exclusive = binding.concurrency === "exclusive";
    if (exclusive) {
      for (const control of [input, add, remove, book, reset]) control.disabled = true;
    }
    queue.push({
      handler: binding.name,
      guestVersion: guestEdit,
      exclusive,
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
    const view = { store, generation, signal, expire, shows: new Map() };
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
  if (!binding.name.includes(".") && binding.concurrency !== "latest") {
    window.dispatchPython(binding.name, event, store.get(section.id), {}, signal);
    return;
  }
  const args = {};
  for (const key of binding.params) {
    args[key] = element.elements
      ? section.querySelector('[name="' + key + '"]').value
      : element.value;
  }
  view.shows.get(section.id)(binding, event, args);
});
