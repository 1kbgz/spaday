import { bindings, matching, type Snapshot, type View } from "./python";

type Control = HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement;
type TextField = HTMLInputElement | HTMLTextAreaElement;
interface Draft {
  dirty: boolean;
  revision?: number;
  preview?: AbortController;
}

/** Keep uncommitted text separate from the published revision and unrelated private fields. */
export function drafts(
  root: HTMLElement,
  view: View,
  key: string,
  revision: () => number | undefined,
  displayed: () => Snapshot,
  changed: () => void,
) {
  const { signal, store } = view;
  const fields = new Map<string, Control>();
  const versions = new Map<Control, number>();
  const drafts = new Map<TextField, Draft>();
  let composing: EventTarget | null = null;
  for (const field of matching<Control>(
    root,
    "input[name], textarea[name], select[name]",
  )) {
    if (field.closest("[data-python-resource]") !== root) continue;
    if (fields.has(field.name))
      throw Error("Duplicate resource field: " + field.name);
    fields.set(field.name, field);
    versions.set(field, 0);
    field.addEventListener(
      "input",
      () => versions.set(field, versions.get(field)! + 1),
      { signal },
    );
  }

  function cancel(field: TextField, draft: Draft) {
    draft.preview?.abort();
    draft.preview = undefined;
    const target = bindings(field).input?.into;
    if (target) store.set(target, "");
  }
  function invalidate() {
    for (const [field, draft] of drafts) cancel(field, draft);
  }
  function preview(field: TextField) {
    const binding = bindings(field).input;
    const dispatch = view.dispatch();
    const draft = drafts.get(field);
    if (!draft || !binding?.into || !dispatch || composing) return;
    cancel(field, draft);
    const task = (draft.preview = new AbortController());
    const report = (text: unknown) => {
      if (!task.signal.aborted) store.set(binding.into!, text);
    };
    try {
      const result = dispatch(
        binding.callback,
        key,
        undefined,
        displayed(),
        { value: field.value },
        task.signal,
      );
      Promise.resolve(result).then(report, () => report("Preview unavailable"));
    } catch {
      report("Preview unavailable");
    }
  }
  function editing() {
    return [...drafts].some(
      ([field, draft]) => draft.dirty || document.activeElement === field,
    );
  }
  function refresh() {
    store.set(key + ".editing", editing());
  }
  function restore(field: TextField) {
    field.value = String(displayed()[field.name] ?? "");
  }
  for (const field of fields.values()) {
    if (
      field.dataset.pythonDraft === undefined ||
      field instanceof HTMLSelectElement
    )
      continue;
    const draft: Draft = { dirty: false };
    drafts.set(field, draft);
    field.addEventListener(
      "input",
      () => {
        if (!draft.dirty) draft.revision = revision();
        draft.dirty = true;
        refresh();
      },
      { capture: true, signal },
    );
    field.addEventListener(
      "blur",
      () => {
        // Retyping the same value fires input and blur without a change event.
        if (composing || document.activeElement === field) return;
        if (draft.dirty) {
          draft.dirty = false;
          cancel(field, draft);
          if (field.value !== String(displayed()[field.name])) changed();
          restore(field);
        }
        refresh();
      },
      { signal },
    );
    field.addEventListener("focus", refresh, { signal });
    if (field.dataset.pythonDraft === "select") {
      field.addEventListener("focus", () => field.select(), { signal });
      field.addEventListener(
        "mousedown",
        (event) => {
          if ((event as MouseEvent).button === 0 && !draft.dirty) {
            event.preventDefault();
            field.focus();
            field.select();
          }
        },
        { signal },
      );
    }
    if (field instanceof HTMLInputElement)
      field.addEventListener(
        "keydown",
        (event) => {
          if (event.key === "Enter" && !event.isComposing && !composing)
            field.blur();
        },
        { signal },
      );
  }
  signal.addEventListener(
    "abort",
    () => {
      for (const draft of drafts.values()) draft.preview?.abort();
    },
    { once: true },
  );
  root.addEventListener(
    "compositionstart",
    (event) => {
      composing = event.target;
      invalidate();
    },
    { signal },
  );
  root.addEventListener(
    "compositionend",
    (event) => {
      if (event.target !== composing) return;
      composing = null;
      const field = event.target as TextField;
      const draft = drafts.get(field);
      // Browsers differ on which side of compositionend the last input fires.
      if (draft)
        setTimeout(() => {
          if (signal.aborted || !draft.dirty || composing) return;
          if (document.activeElement !== field)
            field.dispatchEvent(new Event("change", { bubbles: true }));
          else if (!draft.preview) preview(field);
        }, 0);
    },
    { signal },
  );

  // If the browser blurs without a final compositionend, discard incomplete
  // input. A later deliberate action may use the restored value.
  root.addEventListener(
    "focusout",
    (event) => {
      const field = event.target as TextField;
      if (field !== composing) return;
      setTimeout(() => {
        if (
          signal.aborted ||
          field !== composing ||
          document.activeElement === field
        )
          return;
        composing = null;
        const draft = drafts.get(field);
        if (!draft?.dirty) return;
        draft.dirty = false;
        restore(field);
        refresh();
        changed();
      }, 0);
    },
    { signal },
  );

  // A blur can restore a rejected field between the pointer press and click.
  for (const form of matching(root, "form[data-python]")) {
    if (form.closest("[data-python-resource]") !== root) continue;
    const params = bindings(form).submit?.params;
    if (!params) continue;
    let press: Map<Control, string> | undefined;
    form.addEventListener(
      "pointerdown",
      (event) => {
        press = undefined;
        if (!(event.target as Element).closest("button, input[type=submit]"))
          return;
        press = new Map();
        for (const name of params) {
          const field = fields.get(name);
          if (field) press.set(field, field.value);
        }
      },
      { signal },
    );
    form.addEventListener(
      "pointercancel",
      () => {
        press = undefined;
      },
      { signal },
    );
    form.addEventListener(
      "click",
      (event) => {
        if ((event as MouseEvent).detail && press) {
          for (const [field, value] of press) {
            if (field.value === value) continue;
            event.preventDefault();
            changed();
            field.focus();
            break;
          }
        }
        press = undefined;
      },
      { signal },
    );
  }

  return {
    fields,
    editing,
    invalidate,
    preview,
    get composing() {
      return composing;
    },
    render() {
      for (const [field, draft] of drafts) if (!draft.dirty) restore(field);
    },
    acknowledge(
      base: number,
      state: Snapshot & { revision: number },
      args: Record<string, string>,
      matched: boolean,
    ) {
      for (const [field, draft] of drafts) {
        if (!draft.dirty) continue;
        // A server-only edit can finish while the user types again. Advance
        // that draft only over our own edit, never over a peer's revision.
        const expected = args[field.name] ?? displayed()[field.name];
        if (
          matched ||
          (draft.revision === base &&
            state.revision === base + 1 &&
            String(state[field.name]) === String(expected))
        )
          draft.revision = state.revision;
      }
    },
    commit(el: Element, pending: boolean) {
      const field = el as TextField;
      const draft = drafts.get(field);
      if (!draft) return true;
      const stale = draft.dirty && !pending && draft.revision !== revision();
      draft.dirty = false;
      cancel(field, draft);
      if (stale) {
        restore(field);
        changed();
        return false;
      }
      return true;
    },
    capture(params: string[], submit: boolean, optional: string[] = []) {
      const args: Record<string, string> = {};
      for (const name of params) {
        const field = fields.get(name);
        if (!field && optional.includes(name)) continue;
        if (!field) throw Error("Missing resource field: " + name);
        args[name] = field.value;
      }
      if (submit) {
        for (const [field, draft] of drafts) {
          if (!draft.dirty || !(field.name in args)) continue;
          field.blur();
          if (draft.dirty || field.value !== args[field.name]) return;
        }
      }
      return args;
    },
    clearIfUnchanged(names: string[]) {
      const captured = names.map((name) => {
        const field = fields.get(name);
        if (!field) throw Error("Missing resource field: " + name);
        return { field, version: versions.get(field) };
      });
      return () => {
        for (const { field, version } of captured)
          if (version === versions.get(field)) field.value = "";
      };
    },
  };
}
