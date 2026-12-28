import {
  bindings,
  matching,
  type Binding,
  type Edit,
  type Snapshot,
  type View,
} from "./python";
import { drafts } from "./python-drafts";

interface Resource {
  key: string;
  source?: string;
  commands?: string;
  changed?: string;
  cancelled?: string;
}
type Published = Snapshot & { revision: number };
type Outcome = NonNullable<Binding["outcome"]>;
interface Command {
  binding: Binding;
  args: Record<string, string>;
  preview?: Snapshot;
  clear: () => void;
}
interface Issue {
  path: (string | number)[];
  code: string;
  message: string;
}
interface Result {
  ok: boolean;
  message?: string;
  state?: Published;
  fields?: string[];
  issues?: Issue[];
}

function snapshot(value: unknown): value is Published {
  return (
    value !== null &&
    typeof value === "object" &&
    Number.isSafeInteger((value as Published).revision)
  );
}

function commandId() {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (value) =>
    value.toString(16).padStart(2, "0"),
  ).join("");
}

function matches(expected: Snapshot, state: Snapshot) {
  return Object.keys(expected).every(
    (key) =>
      key === "view" ||
      key === "revision" ||
      JSON.stringify(expected[key]) === JSON.stringify(state[key]),
  );
}

export function resource(root: HTMLElement, view: View, config: Resource) {
  const { store, generation, signal } = view;
  const { key, source, commands } = config;
  const queue: Command[] = [];
  let confirmed: Published | undefined;
  let displayed = store.get(key) as Snapshot;
  let unresolved = false;
  const status = (kind: string, message = "", issues: Issue[] = []) =>
    store.set(key + "Status", { kind, message, issues });
  const changed = () => {
    if (store.get(key + "Status.kind") !== "error")
      status(
        "error",
        config.changed || "The value changed. Review and try again.",
      );
  };
  const form = drafts(
    root,
    view,
    key,
    () => confirmed?.revision,
    () => displayed,
    changed,
  );
  const locked = () =>
    queue.some((item) => item.binding.concurrency === "exclusive");
  function render(state: Snapshot) {
    displayed = state;
    store.set(key, { ...state, locked: locked(), editing: form.editing() });
    form.render();
  }
  function accept(state: unknown) {
    if (!snapshot(state) || (confirmed && state.revision <= confirmed.revision))
      return;
    if (displayed && !matches(displayed, state)) form.invalidate();
    confirmed = state;
  }
  function sync() {
    if (!source) return;
    accept(store.get(source));
    if (!queue.length && confirmed && displayed !== confirmed)
      render(confirmed);
    view.setBlocked(root, !confirmed || unresolved);
  }

  const headers = (): Record<string, string> =>
    generation ? { "X-Generation": generation } : {};
  async function send(
    url: string,
    init: RequestInit,
    outcome?: Outcome,
  ): Promise<Result> {
    const response = await fetch(url, { ...init, method: "POST", signal });
    if (response.status === 403) view.expire();
    signal.throwIfAborted();
    const data = await response.json();
    signal.throwIfAborted();
    if (response.status === 409 && !data.state) view.expire();
    if (
      response.status >= 500 ||
      (outcome &&
        (!response.ok || typeof data[outcome.success] !== "boolean")) ||
      ((response.ok || data.state) && !snapshot(data.state))
    )
      throw Error("Unknown command outcome");
    const state = data.view ? { ...data.state, view: data.view } : data.state;
    return {
      ok: outcome ? data[outcome.success] : response.ok,
      message: data.message,
      state,
      fields: data.fields,
      issues: data.issues,
    };
  }
  const storageKey = (outcome: Outcome) =>
    [outcome.storage, generation, key].join(".");
  const lookup = (outcome: Outcome, id: string) =>
    send(
      outcome.url,
      { headers: { ...headers(), [outcome.header]: id } },
      outcome,
    );
  function block(message: string) {
    unresolved = true;
    view.setBlocked(root, true);
    status("error", message);
  }
  const storageError =
    "Session storage unavailable. Enable it and reload to check outstanding changes.";
  function forget(outcome: Outcome) {
    try {
      sessionStorage.removeItem(storageKey(outcome));
    } catch {
      block(storageError);
      return false;
    }
    return true;
  }
  async function recover() {
    // Resolve each distinct receipt once. Keep the resource locked until every
    // lookup succeeds, including when several controls share a command.
    const outcomes = new Map<string, Outcome>();
    for (const el of matching(root, "[data-python]")) {
      if (el.closest("[data-python-resource]") !== root) continue;
      for (const { outcome } of Object.values(bindings(el))) {
        if (outcome) outcomes.set(storageKey(outcome), outcome);
      }
    }
    for (const [storage, outcome] of outcomes) {
      let id;
      try {
        id = sessionStorage.getItem(storage);
      } catch {
        block(storageError);
        return;
      }
      if (!id) continue;
      unresolved = true;
      try {
        const result = await lookup(outcome, id);
        if (signal.aborted) return;
        accept(result.state);
        if (!forget(outcome)) return;
        status(result.ok ? "success" : "error", result.message);
      } catch {
        if (!signal.aborted) block(outcome.unknown);
        return;
      }
    }
    if (unresolved) {
      unresolved = false;
      sync();
    }
  }
  void recover();
  sync();
  if (source)
    signal.addEventListener("abort", store.subscribe(source, sync), {
      once: true,
    });

  async function execute(
    command: Command,
    revision: number,
  ): Promise<Result | undefined> {
    const { binding, args } = command;
    const { outcome } = binding;
    const requestHeaders: Record<string, string> = {
      ...headers(),
      "Content-Type": "application/json",
    };
    const id = outcome && commandId();
    if (outcome && id) {
      try {
        sessionStorage.setItem(storageKey(outcome), id);
      } catch {
        block(storageError);
        return;
      }
      requestHeaders[outcome.header] = id;
    }
    try {
      return await send(commands + encodeURIComponent(binding.name), {
        headers: requestHeaders,
        body: JSON.stringify({ args, revision }),
      });
    } catch {
      if (signal.aborted) return;
      if (outcome && id) {
        try {
          return await lookup(outcome, id);
        } catch {
          if (!signal.aborted) block(outcome.unknown);
          return;
        }
      }
      return {
        ok: false,
        message: "Could not confirm the change. Review before retrying.",
      };
    }
  }

  // Only send the head. Each later command depends on that exact acknowledged revision.
  async function drain() {
    let revision = confirmed!.revision;
    while (queue.length && !signal.aborted) {
      const command = queue[0];
      const result = await execute(command, revision);
      if (!result || signal.aborted) return;
      if (command.binding.outcome && !forget(command.binding.outcome)) return;
      accept(result.state);
      queue.shift();
      const same =
        result.ok && command.preview && matches(command.preview, result.state!);
      if (result.ok && !queue.length && (same || !command.preview)) {
        form.acknowledge(revision, result.state!, command.args, !!same);
      }
      if (result.ok && queue.length && command.preview && !same) {
        result.ok = false;
        result.message = "Another tab changed the value. Review and try again.";
      }
      if (!result.ok) {
        const skipped = queue.length;
        queue.length = 0;
        render(confirmed!);
        for (const name of result.fields ?? [])
          form.fields.get(name)?.setAttribute("aria-invalid", "true");
        for (const { path } of result.issues ?? []) {
          if (!path.length) continue;
          const field =
            form.fields.get(path.join(".")) ?? form.fields.get(String(path[0]));
          field?.setAttribute("aria-invalid", "true");
        }
        const suffix = skipped
          ? " " + (config.cancelled || "Later changes were cancelled.")
          : "";
        const reason =
          result.message || result.issues?.[0]?.message || "Change rejected.";
        status("error", reason + suffix, result.issues);
        return;
      }
      command.clear();
      revision = result.state!.revision;
      if (!queue.length) {
        render(confirmed!);
        status("success", result.message);
      }
    }
  }

  return (event: Event, el: Element, binding: Binding) => {
    if (binding.concurrency === "latest") {
      if (!(event as InputEvent).isComposing)
        form.preview(el as HTMLInputElement);
      return;
    }
    if (binding.params === null) {
      const failed = () => {
        if (!signal.aborted) status("error", "Browser handler failed.");
      };
      try {
        const result = view.dispatch()?.(
          binding.callback,
          key,
          event,
          displayed,
          {},
          signal,
        );
        Promise.resolve(result).catch(failed);
      } catch {
        failed();
      }
      return;
    }
    if (form.composing || locked() || unresolved || (source && !confirmed))
      return;
    if (!form.commit(el, !!queue.length)) return;
    const args = form.capture(
      binding.params,
      event.type === "submit",
      binding.optional,
    );
    if (!args || locked()) return;
    for (const field of form.fields.values())
      field.removeAttribute("aria-invalid");
    let preview: Snapshot | undefined;
    if (binding.run === "browser") {
      let result: Edit | undefined;
      try {
        result = view.dispatch()!(
          binding.callback,
          key,
          undefined,
          displayed,
          args,
          signal,
        ) as Edit;
        if (!result?.state || typeof result.state !== "object") throw Error();
      } catch {
        render(displayed);
        el.setAttribute("aria-invalid", "true");
        status("error", result?.error || "Browser edit failed.");
        return;
      }
      preview = result.state;
      render(preview);
      if (!source) return;
    }
    queue.push({
      binding,
      args,
      preview,
      clear: form.clearIfUnchanged(binding.clear),
    });
    if (locked()) store.set(key + ".locked", true);
    status("pending", "Updating…");
    if (queue.length === 1) void drain();
  };
}
