// A tiny reactive store: named state fields with subscribers — the client-side half of the reactive
// engine. The runtime binds component props to fields (a node's `bindings`, authored via `Component.bind`
// in Python); setting a field notifies every bound prop, and a two-way-bound control writes its field
// back on change. The same store can later be backed by a transports model or the anywidget model so UI
// state and app/server state mirror.

export type Field = string; // a field name, or a dotted path into nested state (e.g. "address.street")

/** Internal keyed-collection changes consumed by structural subscribers. */
export type CollectionKey = string | number;
export type CollectionPathSegment = string | number;
export type CollectionDelta<Item = unknown> =
  | { kind: "reset"; items: readonly Item[]; revision?: number }
  | { kind: "insert"; key: CollectionKey; index: number; item: Item }
  | {
      kind: "update";
      key: CollectionKey;
      path: readonly CollectionPathSegment[];
      value: unknown;
    }
  | { kind: "move"; key: CollectionKey; index: number }
  | { kind: "reorder"; keys: readonly CollectionKey[] }
  | { kind: "remove"; key: CollectionKey };

export interface RangeChange {
  from: number;
  to: number;
  insert: string | readonly unknown[];
}

export interface StoreChange {
  ranges: readonly RangeChange[];
  unit?: "utf16";
}

type Subscriber = (
  value: unknown,
  changed: Field,
  change?: StoreChange,
) => void;
type CollectionSubscriber = (delta: CollectionDelta) => void;
interface CollectionSubscription {
  key: string;
  subscriber: CollectionSubscriber;
}
type SubscriberIndex = {
  field?: Field;
  children: Map<string, SubscriberIndex>;
};

const isObj = (v: unknown): v is Record<string, unknown> =>
  v != null && typeof v === "object" && !Array.isArray(v);

const MISSING = Symbol("missing");

// Walk object keys and canonical array indexes; MISSING when any segment is absent.
function readParts(value: unknown, parts: readonly string[]): unknown {
  let current = value;
  for (const part of parts) {
    if (Array.isArray(current)) {
      const index = Number(part);
      if (
        !Number.isSafeInteger(index) ||
        String(index) !== part ||
        index < 0 ||
        index >= current.length
      )
        return MISSING;
      current = current[index];
    } else if (isObj(current) && part in current) {
      current = current[part];
    } else {
      return MISSING;
    }
  }
  return current;
}

function readPath(value: unknown, path: string): unknown {
  if (!path) return value;
  const found = readParts(value, path.split("."));
  return found === MISSING ? undefined : found;
}

export interface ValueReference {
  get(): unknown;
  set(value: unknown): void;
}

/** A reactive lexical item scope. Named lookup chooses the nearest matching current/ancestor scope. */
export class Scope {
  private subscribers = new Set<() => void>();

  constructor(
    private value: unknown,
    readonly name?: string,
    readonly parent?: Scope,
    readonly source?: {
      get(): unknown;
      set(path: string, value: unknown): void;
    },
  ) {}

  get(path = ""): unknown {
    return readPath(this.value, path);
  }

  resolve(name: string): Scope | undefined {
    for (let scope: Scope | undefined = this; scope; scope = scope.parent) {
      if (scope.name === name) return scope;
    }
    return undefined;
  }

  set(value: unknown): void {
    if (Object.is(this.value, value)) return;
    this.value = value;
    for (const subscriber of [...this.subscribers]) subscriber();
  }

  subscribe(subscriber: () => void): () => void {
    this.subscribers.add(subscriber);
    return () => this.subscribers.delete(subscriber);
  }
}

/** Resolve direct references only; derived expressions never become write targets. */
export function valueReference(
  expr: unknown,
  store?: Store,
  scope?: Scope,
): ValueReference | undefined {
  if (!expr || typeof expr !== "object") return undefined;
  const e = expr as { expr: string; name: string; path: string };
  if (e.expr === "field" && store)
    return {
      get: () => store.get(e.name),
      set: (value) => store.set(e.name, value),
    };
  const target =
    e.expr === "item"
      ? scope
      : e.expr === "scope"
        ? scope?.resolve(e.name)
        : undefined;
  if (!target?.source) return undefined;
  return {
    get: () => readPath(target.source!.get(), e.path),
    set: (value) => target.source!.set(e.path, value),
  };
}

/** Immutably set a path within `obj`, cloning each level so every parent gets a fresh identity. */
function setPath(
  obj: Record<string, unknown>,
  parts: string[],
  value: unknown,
): Record<string, unknown> {
  const [head, ...rest] = parts;
  const clone = { ...obj };
  clone[head] = rest.length
    ? setPath(isObj(clone[head]) ? clone[head] : {}, rest, value)
    : value;
  return clone;
}

export class Store {
  private values: Map<Field, unknown>;
  private subscribers: Map<Field, Set<Subscriber>> = new Map();
  private collectionSubscribers: Map<Field, Set<CollectionSubscription>> =
    new Map();
  private subscriberIndex: SubscriberIndex = { children: new Map() };
  private notifying = new Map<Field, object>();

  constructor(initial: Record<Field, unknown> = {}) {
    this.values = new Map(Object.entries(initial));
  }

  /** Read a field; a dotted `field` walks into nested objects and array indexes (undefined if the path breaks). */
  get(field: Field): unknown {
    const [head, ...rest] = field.split(".");
    const found = readParts(this.values.get(head), rest);
    return found === MISSING ? undefined : found;
  }

  has(field: Field): boolean {
    const [head, ...rest] = field.split(".");
    return (
      this.values.has(head) &&
      readParts(this.values.get(head), rest) !== MISSING
    );
  }

  private index(field: Field): void {
    let node = this.subscriberIndex;
    for (const part of field.split(".")) {
      let child = node.children.get(part);
      if (!child) {
        child = { children: new Map() };
        node.children.set(part, child);
      }
      node = child;
    }
    node.field = field;
  }

  private unindex(field: Field): void {
    const chain: Array<[SubscriberIndex, string, SubscriberIndex]> = [];
    let node = this.subscriberIndex;
    for (const part of field.split(".")) {
      const child = node.children.get(part);
      if (!child) return;
      chain.push([node, part, child]);
      node = child;
    }
    delete node.field;
    for (let i = chain.length - 1; i >= 0; i -= 1) {
      const [parent, part, child] = chain[i];
      if (child.field || child.children.size) break;
      parent.children.delete(part);
    }
  }

  private related(field: Field): Field[] {
    const related: Field[] = [];
    let node = this.subscriberIndex;
    for (const part of field.split(".")) {
      const child = node.children.get(part);
      if (!child) return related;
      node = child;
      if (node.field) related.push(node.field);
    }
    const descendants = [...node.children.values()];
    while (descendants.length) {
      const child = descendants.pop()!;
      if (child.field) related.push(child.field);
      descendants.push(...child.children.values());
    }
    return related;
  }

  private hasSubscribers(field: Field): boolean {
    return this.subscribers.has(field) || this.collectionSubscribers.has(field);
  }

  private write(
    field: Field,
    value: unknown,
    deltas?: readonly CollectionDelta[],
    change?: StoreChange,
  ): void {
    const parts = field.split(".");
    let parent = this.values.get(parts[0]);
    for (let i = 1; i < parts.length; i += 1) {
      if (Array.isArray(parent)) {
        throw new TypeError(
          `Cannot write through array '${parts.slice(0, i).join(".")}'; use a keyed item binding or replace the array`,
        );
      }
      parent = isObj(parent) ? parent[parts[i]] : undefined;
    }
    if (Object.is(this.get(field), value)) return;
    const related = this.related(field);
    const before = new Map(related.map((key) => [key, this.get(key)]));
    if (parts.length === 1) {
      this.values.set(field, value);
    } else {
      const head = parts[0];
      const root = isObj(this.values.get(head)) ? this.values.get(head) : {};
      this.values.set(
        head,
        setPath(root as Record<string, unknown>, parts.slice(1), value),
      );
    }
    // A subscriber can synchronously write again. Claim all affected paths before
    // notifying parents, so an older notification cannot overwrite a newer value.
    const token = {};
    const notifications = related
      .map((key) => ({
        key,
        now: this.get(key),
        interrupted: this.notifying.has(key),
        subscribers: [...(this.subscribers.get(key) ?? [])],
        collectionSubscribers: [...(this.collectionSubscribers.get(key) ?? [])],
      }))
      .filter(({ key, now }) => !Object.is(before.get(key), now));
    for (const { key } of notifications) this.notifying.set(key, token);
    let failed = false;
    let failure: unknown;
    const notify = (callback: () => void) => {
      try {
        callback();
      } catch (error) {
        // Finish delivery before propagating a callback error. DOM event dispatch
        // can swallow a nested throw, leaving callers unable to retry the update.
        if (!failed) failure = error;
        failed = true;
      }
    };
    try {
      for (const {
        key,
        now,
        interrupted,
        subscribers,
        collectionSubscribers,
      } of notifications) {
        const current = () => this.notifying.get(key) === token;
        if (!current()) continue;
        for (const cb of subscribers) {
          if (!current()) break;
          if (this.subscribers.get(key)?.has(cb))
            notify(() => cb(now, field, interrupted ? undefined : change));
        }
        // Some consumers missed the interrupted write. Its successor must use a
        // complete snapshot, not ranges/deltas based on that intermediate state.
        const changes =
          key === field && deltas && !interrupted
            ? deltas
            : [
                {
                  kind: "reset",
                  items: Array.isArray(now) ? now : [],
                } as const,
              ];
        for (const delta of changes) {
          for (const subscription of collectionSubscribers) {
            if (!current()) break;
            if (this.collectionSubscribers.get(key)?.has(subscription))
              notify(() => subscription.subscriber(delta));
          }
          if (!current()) break;
        }
        if (current()) this.notifying.delete(key);
      }
    } finally {
      for (const { key } of notifications) {
        if (this.notifying.get(key) === token) this.notifying.delete(key);
      }
    }
    if (failed) throw failure;
  }

  /**
   * Set a field and notify subscribers; a no-op if unchanged. A dotted `field` sets a nested leaf,
   * rebuilding its parents immutably, and notifies the leaf plus its ancestors (whose identity changed)
   * and any subscribed descendant whose value changed.
   * Paths through arrays throw; use a keyed item binding or replace the array instead.
   */
  set(field: Field, value: unknown, change?: StoreChange): void {
    this.write(field, value, undefined, change);
  }

  /**
   * Store an already-updated collection and publish its granular changes to structural subscribers.
   * Ordinary field subscribers still receive the final collection once.
   */
  setCollection<Item>(
    field: Field,
    items: readonly Item[],
    deltas: readonly CollectionDelta<Item>[],
  ): void {
    this.write(
      field,
      items,
      deltas.length ? deltas : [{ kind: "reset", items }],
    );
  }

  /** Subscribe to a field; the callback also receives the path that caused the update. */
  subscribe(field: Field, cb: Subscriber): () => void {
    let subs = this.subscribers.get(field);
    if (!subs) {
      this.subscribers.set(field, (subs = new Set()));
      this.index(field);
    }
    subs.add(cb);
    return () => {
      subs!.delete(cb);
      if (!subs!.size && this.subscribers.get(field) === subs) {
        this.subscribers.delete(field);
        if (!this.hasSubscribers(field)) this.unindex(field);
      }
    };
  }

  /** Return the shared item key for a field's structural subscribers, if they agree on one. */
  collectionKey(field: Field): string | undefined {
    const subscriptions = this.collectionSubscribers.get(field);
    if (!subscriptions?.size) return undefined;
    let key: string | undefined;
    for (const subscription of subscriptions) {
      if (key !== undefined && key !== subscription.key) return undefined;
      key = subscription.key;
    }
    return key;
  }

  /** Subscribe to keyed structural changes; ordinary `set` calls arrive as a reset. */
  subscribeCollection<Item>(
    field: Field,
    key: string,
    cb: (delta: CollectionDelta<Item>) => void,
  ): () => void {
    const subscriber = cb as CollectionSubscriber;
    const subscription = { key, subscriber };
    let subs = this.collectionSubscribers.get(field);
    if (!subs) {
      this.collectionSubscribers.set(field, (subs = new Set()));
      this.index(field);
    }
    subs.add(subscription);
    return () => {
      subs!.delete(subscription);
      if (!subs!.size && this.collectionSubscribers.get(field) === subs) {
        this.collectionSubscribers.delete(field);
        if (!this.hasSubscribers(field)) this.unindex(field);
      }
    };
  }
}

// A field-expression: serializable data the runtime evaluates against the store to drive a *computed*
// binding (a prop derived from state fields). It shares the action DSL's `{expr: kind, ...}` shape plus
// a `field` reference; only the store-relevant forms are evaluated here.
export function evalExpr(expr: unknown, store?: Store, scope?: Scope): unknown {
  if (!expr || typeof expr !== "object") return expr;
  const e = expr as Record<string, unknown>;
  switch (e.expr) {
    case "lit":
      return e.value;
    case "field":
      return store?.get(e.name as string);
    case "item":
      return scope?.get(e.path as string);
    case "scope":
      return scope?.resolve(e.name as string)?.get(e.path as string);
    case "not":
      return !evalExpr(e.of, store, scope);
    case "add": {
      const a = evalExpr(e.a, store, scope);
      const b = evalExpr(e.b, store, scope);
      if (
        typeof a !== "number" ||
        typeof b !== "number" ||
        Math.abs(a) > Number.MAX_SAFE_INTEGER ||
        Math.abs(b) > Number.MAX_SAFE_INTEGER
      )
        return null;
      const sum = a + b;
      if (sum === 0) return 0;
      return Math.abs(sum) <= Number.MAX_SAFE_INTEGER ? sum : null;
    }
    case "eq":
      return Object.is(
        evalExpr(e.a, store, scope),
        evalExpr(e.b, store, scope),
      );
    case "all":
      return (e.of as unknown[]).every((x) => !!evalExpr(x, store, scope));
    case "any":
      return (e.of as unknown[]).some((x) => !!evalExpr(x, store, scope));
    case "cond":
      return evalExpr(e.test, store, scope)
        ? evalExpr(e.then, store, scope)
        : evalExpr(e["else"], store, scope);
    case "obj": {
      const out: Record<string, unknown> = {};
      for (const [k, v] of Object.entries(e.fields as Record<string, unknown>))
        out[k] = evalExpr(v, store, scope);
      return out;
    }
    case "arr":
      return (e.of as unknown[]).map((x) => evalExpr(x, store, scope));
    case "concat":
      return (e.parts as unknown[])
        .map((part) => String(evalExpr(part, store, scope)))
        .join("");
    default:
      return undefined;
  }
}

/** The set of state fields a field-expression reads — the reactive dependencies of a computed binding. */
export function exprFields(
  expr: unknown,
  out: Set<string> = new Set(),
): Set<string> {
  if (!expr || typeof expr !== "object") return out;
  const e = expr as Record<string, unknown>;
  if (e.expr === "field" && typeof e.name === "string") out.add(e.name);
  for (const [key, value] of Object.entries(e)) {
    if (key === "value") continue; // a `lit` payload is data, not a sub-expression
    if (Array.isArray(value)) value.forEach((v) => exprFields(v, out));
    else if (value && typeof value === "object") exprFields(value, out);
  }
  return out;
}

/** The reactive item scopes an expression reads. Missing named scopes have no dependency. */
export function exprScopes(
  expr: unknown,
  scope?: Scope,
  out: Set<Scope> = new Set(),
): Set<Scope> {
  if (!expr || typeof expr !== "object") return out;
  const e = expr as Record<string, unknown>;
  if (e.expr === "item" && scope) out.add(scope);
  if (e.expr === "scope" && scope && typeof e.name === "string") {
    const named = scope.resolve(e.name);
    if (named) out.add(named);
  }
  for (const [key, value] of Object.entries(e)) {
    if (key === "value") continue;
    if (Array.isArray(value))
      value.forEach((nested) => exprScopes(nested, scope, out));
    else if (value && typeof value === "object") exprScopes(value, scope, out);
  }
  return out;
}
