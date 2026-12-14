const PYODIDE_VERSION = "314.0.4";
const params = new URL(self.location.href).searchParams;
const wheelOverride = params.get("wheel");

async function resolveWheel() {
  if (wheelOverride) return wheelOverride;
  try {
    const indexUrl = new URL("../../pypi/all.json", self.location.href);
    const response = await fetch(indexUrl);
    if (!response.ok)
      throw new Error(`wheel index returned ${response.status}`);
    const index = await response.json();
    const files = Object.values(index.spaday.releases).flat();
    const wheel = files.find((file) => file.filename.endsWith(".whl"));
    if (!wheel) throw new Error("wheel index contains no spaday wheel");
    return new URL(`../../pypi/${wheel.filename}`, self.location.href).href;
  } catch {
    return "spaday";
  }
}

const ready = (async () => {
  self.postMessage({ type: "status", message: "Loading Pyodide…" });
  const { loadPyodide } = await import(
    `https://cdn.jsdelivr.net/pyodide/v${PYODIDE_VERSION}/full/pyodide.mjs`
  );
  const pyodide = await loadPyodide();
  self.postMessage({ type: "status", message: "Installing spaday…" });
  await pyodide.loadPackage("micropip");
  const wheel = await resolveWheel();
  pyodide.globals.set("wheel", wheel);
  pyodide.globals.set(
    "transports_wheel",
    params.get("transports-wheel") || "transports>=0.12.3,<0.13",
  );
  await pyodide.runPythonAsync(`
import micropip
await micropip.install([wheel, transports_wheel])

from spaday.examples.pyodide import app
`);
  self.postMessage({ type: "status", message: "Starting Python app…" });
  return pyodide;
})();

// Keep the Python globals and patch order consistent across awaits and restarts.
let queue = Promise.resolve();
let connection;
async function handle(message) {
  if (message.type === "start") connection = message.connection;
  const pyodide = await ready;
  if (message.type === "start") {
    self.postMessage({
      ...JSON.parse(pyodide.runPython("app.start_json()")),
      connection,
    });
    return;
  }
  pyodide.globals.set("intent_json", JSON.stringify(message));
  const patch = await pyodide.runPythonAsync(
    "await app.dispatch_json_async(intent_json) if hasattr(app, 'dispatch_json_async') else app.dispatch_json(intent_json)",
  );
  self.postMessage({ ...JSON.parse(patch), connection });
}

self.addEventListener("message", (event) => {
  queue = queue
    .then(() => handle(event.data))
    .catch((error) => {
      self.postMessage({ type: "error", message: String(error), connection });
    });
});
