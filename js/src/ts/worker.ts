import { applyPatch, mount, Node, unmount } from "./runtime";

interface SnapshotMessage {
  type: "snapshot";
  tree: Node;
}

interface PatchMessage {
  type: "patch";
  patch: Parameters<typeof applyPatch>[1];
}

interface ErrorMessage {
  type: "error";
  message: string;
}

type WorkerMessage = (SnapshotMessage | PatchMessage | ErrorMessage) & {
  connection?: number;
};
let nextConnection = 0;

function reportError(container: Element, error: unknown) {
  container.dispatchEvent(
    new CustomEvent("spaday:error", { bubbles: true, detail: { error } }),
  );
}

/** Both kernel comms and workers receive a JSON snapshot, never a live event. */
export function forwardCallbacks(
  container: Element,
  send: (message: object) => void,
) {
  const forward = (event: Event) => {
    event.stopPropagation();
    try {
      const detail = (event as CustomEvent).detail;
      if (typeof detail?.id !== "string")
        throw new TypeError("Missing Python callback ID");
      const json = JSON.stringify(detail, function (key, value) {
        // A missing event path maps to None. Never drop nested data.
        if (this === detail && key === "value" && value === undefined)
          return null;
        if (
          value === null ||
          typeof value === "string" ||
          typeof value === "boolean" ||
          Number.isFinite(value) ||
          Array.isArray(value)
        )
          return value;
        if (typeof value === "object") {
          const prototype = Object.getPrototypeOf(value);
          if (prototype === null || prototype === Object.prototype)
            return value;
        }
        throw new TypeError("Capture JSON data for a Python callback");
      });
      send({ type: event.type, detail: JSON.parse(json) });
    } catch (error) {
      reportError(container, error);
    }
  };
  container.addEventListener("spaday:handler", forward);
  return () => container.removeEventListener("spaday:handler", forward);
}

export interface WorkerLink {
  /** Resolves after the worker's initial Python-authored tree has mounted. */
  ready: Promise<void>;
  /** Stop forwarding intents, detach the worker listener, and remove the mounted root. */
  dispose(): void;
}

/**
 * Mount a Python worker tree and forward Python callbacks and declarative `SendPatch` intents.
 * Python computes component-tree patches; the browser applies them to the existing DOM.
 */
export function connectWorker(container: Element, worker: Worker): WorkerLink {
  const connection = ++nextConnection;
  let root: Element | undefined;
  let resolveReady!: () => void;
  let rejectReady!: (error: Error) => void;
  const ready = new Promise<void>((resolve, reject) => {
    resolveReady = resolve;
    rejectReady = reject;
  });

  const failed = (error: Error) => {
    if (root) reportError(container, error);
    else {
      detach();
      rejectReady(error);
    }
  };
  const receive = (event: MessageEvent<WorkerMessage>) => {
    const message = event.data;
    if (message.connection !== undefined && message.connection !== connection)
      return;
    if (message.type === "snapshot") {
      if (root) unmount(root);
      root = mount(container, message.tree);
      resolveReady();
    } else if (message.type === "patch") {
      if (!root)
        return failed(new Error("worker sent a patch before its snapshot"));
      root = applyPatch(root, message.patch);
    } else if (message.type === "error") {
      failed(new Error(message.message));
    }
  };
  const fail = (event: ErrorEvent) => failed(new Error(event.message));
  const forward = (event: Event) => {
    worker.postMessage({
      type: event.type,
      detail: (event as CustomEvent).detail,
    });
  };

  worker.addEventListener("message", receive);
  worker.addEventListener("error", fail);
  container.addEventListener("spaday:patch", forward);
  const stopCallbacks = forwardCallbacks(container, (message) =>
    worker.postMessage(message),
  );
  function detach() {
    worker.removeEventListener("message", receive);
    worker.removeEventListener("error", fail);
    container.removeEventListener("spaday:patch", forward);
    stopCallbacks();
  }
  worker.postMessage({ type: "start", connection });

  return {
    ready,
    dispose() {
      detach();
      if (root) unmount(root);
      root = undefined;
      rejectReady(new DOMException("Worker link disposed", "AbortError"));
    },
  };
}
