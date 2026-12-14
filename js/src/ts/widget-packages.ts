import { parse } from "es-module-lexer/minimal/js";
import { rollup } from "@rollup/browser";
import * as css from "css-tree";
import type { AnyModel } from "./widget-transport";

interface PackageSpec {
  id: string;
  name: string;
  assets: [string, string][];
  imports: [string, string][];
  provides: [string, string][];
  tags: string[];
  runtime?: string;
}
interface AssetFile {
  path: string;
  offset: number;
  length: number;
  type: string;
}
type Sources = Map<string, { data: Uint8Array; type: string }>;

interface Registry {
  queue: Promise<void>;
  packages: Map<string, { id: string; loaded: Promise<void> }>;
  libraries: Map<string, string>;
  imports: Map<string, string>;
  urls: Map<string, string>;
  sources: Sources;
  importVersions: Map<string, string | undefined>;
  runtime?: { version: string; widget: unknown; exports: object };
  nativeMaps?: boolean;
  linking: Promise<void>;
  importModule(
    specifier: unknown,
    parent: string,
    options?: ImportCallOptions,
  ): Promise<unknown>;
  resolve(specifier: unknown, parent: string): string;
}
const key = Symbol.for("spaday.notebook.packages");
const globals = globalThis as typeof globalThis & { [key: symbol]: Registry };
const registry = (globals[key] ??= {
  queue: Promise.resolve(),
  packages: new Map(),
  libraries: new Map(),
  imports: new Map(),
  urls: new Map(),
  sources: new Map(),
  importVersions: new Map(),
  linking: Promise.resolve(),
  async importModule(value, parent, options) {
    let url = String(value);
    if (![...this.urls.values()].includes(url)) {
      const target = resolvePath(url, parent, this.imports);
      if (!this.urls.has(target))
        await linkAssets([target], this.sources, this.imports);
      url = this.urls.get(target)!;
    }
    return import(/* @vite-ignore */ url, options);
  },
  resolve(value, parent) {
    const specifier = String(value);
    if ([...this.urls.values()].includes(specifier)) return specifier;
    const target = resolvePath(specifier, parent, this.imports);
    return assets(this.sources, this.imports).resolve(target);
  },
});
const base = (spec: PackageSpec) =>
  `https://spaday.invalid/notebook/${spec.id}/`;
const helper = 'globalThis[Symbol.for("spaday.notebook.packages")]';
const RUNTIME = "@1kbgz/spaday";
const RUNTIME_URL = "https://spaday.invalid/notebook/runtime.js";
const JS = "text/javascript";

function resolvePath(
  specifier: string,
  parent: string,
  imports: Map<string, string>,
): string {
  if (
    specifier.startsWith(".") ||
    specifier.startsWith("/") ||
    /^[a-z][a-z0-9+.-]*:/i.test(specifier)
  )
    return new URL(specifier, parent).href;
  for (const [name, target] of [...imports].sort(
    (a, b) => b[0].length - a[0].length,
  )) {
    if (specifier === name) return target;
    if (name.endsWith("/") && specifier.startsWith(name))
      return target + specifier.slice(name.length);
  }
  throw new Error(`Notebook package has no import mapping for ${specifier}`);
}

function appendImportMap(imports: Record<string, string>): void {
  const script = document.createElement("script");
  script.type = "importmap";
  script.textContent = JSON.stringify({ imports });
  document.head.appendChild(script);
}

/** Chromium and WebKit accept import maps added after modules load; Firefox rejects them. */
async function probeImportMaps(): Promise<boolean> {
  const name = `spaday-probe-${crypto.randomUUID()}`;
  const url = URL.createObjectURL(new Blob(["export default 1"], { type: JS }));
  try {
    appendImportMap({ [name]: url });
    await import(/* @vite-ignore */ name);
    return true;
  } catch {
    return false;
  } finally {
    URL.revokeObjectURL(url);
  }
}

function requestAssets(
  model: AnyModel,
  spec: PackageSpec,
): Promise<{ files: AssetFile[]; data: Uint8Array }> {
  return new Promise((resolve, reject) => {
    const request = crypto.randomUUID();
    const clean = () => {
      clearTimeout(timer);
      model.off("msg:custom", receive);
      model.off("destroy", closed);
    };
    const closed = () => {
      clean();
      reject(new Error(`Widget closed while loading ${spec.name}`));
    };
    const receive = (content: any, buffers: ArrayBufferView[] = []) => {
      if (content?.type !== "spaday:assets" || content.request !== request)
        return;
      clean();
      if (content.error) {
        reject(new Error(content.error));
        return;
      }
      const buffer = buffers[0];
      if (!buffer || !Array.isArray(content.files)) {
        reject(new Error(`Invalid notebook assets for ${spec.name}`));
        return;
      }
      resolve({
        files: content.files,
        data: new Uint8Array(
          buffer.buffer,
          buffer.byteOffset,
          buffer.byteLength,
        ),
      });
    };
    const timer = setTimeout(() => {
      clean();
      reject(new Error(`Timed out loading notebook package ${spec.name}`));
    }, 60_000);
    model.on("msg:custom", receive);
    model.on("destroy", closed);
    try {
      model.send({ type: "spaday:assets", request, package: spec.id });
    } catch (error) {
      clean();
      reject(error);
    }
  });
}

// A module may itself await import(), so linking cannot wait on the package load queue.
// Serializing graph preparation keeps concurrent imports from evaluating a module twice.
function linkAssets(
  entries: string[],
  sources: Sources,
  imports: Map<string, string>,
) {
  const job = registry.linking.then(() =>
    assets(sources, imports).link(entries),
  );
  registry.linking = job.catch(() => {});
  return job;
}

function assets(sources: Sources, imports: Map<string, string>) {
  const urls = new Map<string, string>();
  const lookup = (url: string) => urls.get(url) ?? registry.urls.get(url);
  const native = registry.nativeMaps === true;
  const mapped: Record<string, string> = {};
  const visiting = new Set<string>();
  const created: string[] = [];
  const decoder = new TextDecoder();
  const blob = (data: string | Uint8Array, type: string) => {
    const objectUrl = URL.createObjectURL(
      new Blob(
        [typeof data === "string" ? data : new Uint8Array(data).buffer],
        { type },
      ),
    );
    created.push(objectUrl);
    return objectUrl;
  };
  const file = (url: string) => {
    const path = new URL(url);
    path.search = "";
    path.hash = "";
    const found = sources.get(path.href);
    if (!found) throw new Error(`Notebook package is missing ${url}`);
    return found;
  };
  const isJs = (url: string) => file(url).type === JS;
  function rewrite(
    source: string,
    url: string,
    link: (target: string) => string,
  ) {
    const edits: [number, number, string][] = [];
    for (const entry of parse(source)[0]) {
      if (entry.d === -2)
        edits.push([
          entry.s,
          entry.e,
          `({url:${JSON.stringify(url)},resolve:s=>${helper}.resolve(s,${JSON.stringify(url)})})`,
        ]);
      else if (entry.d >= 0)
        edits.push([
          entry.ss,
          entry.d,
          `((s,o)=>${helper}.importModule(s,${JSON.stringify(url)},o))`,
        ]);
      else
        edits.push([
          entry.s - 1,
          entry.e + 1,
          JSON.stringify(link(resolvePath(entry.n!, url, imports))),
        ]);
    }
    for (const [start, end, replacement] of edits.sort((a, b) => b[0] - a[0]))
      source = source.slice(0, start) + replacement + source.slice(end);
    return source;
  }

  // Blob URLs cannot refer to one another until their contents are final.
  // Bundle just the cycle. Each original module gets a facade with live exports.
  async function cycle(members: string[]) {
    const modules = new Set(members);
    const build = await rollup({
      input: members,
      treeshake: false,
      preserveEntrySignatures: "strict",
      onwarn(warning, warn) {
        if (warning.code !== "CIRCULAR_DEPENDENCY") warn(warning);
      },
      plugins: [
        {
          name: "spaday",
          resolveId(id) {
            return modules.has(id) ? id : { id: asset(id), external: true };
          },
          load(id) {
            return rewrite(
              decoder.decode(file(id).data),
              id,
              (target) => target,
            );
          },
        },
      ],
    });
    try {
      const { output } = await build.generate({
        format: "es",
        manualChunks: () => "cycle",
      });
      // One entry can contain the entire cycle, with other entries re-exporting it.
      const chunks = new Map(
        output
          .filter((c) => c.type === "chunk")
          .map((c) => ["./" + c.fileName, c.code]),
      );
      const emitted = new Map<string, string>();
      function emit(name: string): string {
        const existing = emitted.get(name);
        if (existing) return existing;
        let code = chunks.get(name)!;
        for (const entry of [...parse(code)[0]].reverse()) {
          if (entry.n && chunks.has(entry.n))
            code = code.slice(0, entry.s) + emit(entry.n) + code.slice(entry.e);
        }
        const result = blob(code, JS);
        emitted.set(name, result);
        return result;
      }
      for (const chunk of output)
        if (chunk.type === "chunk" && chunk.facadeModuleId)
          urls.set(chunk.facadeModuleId, emit("./" + chunk.fileName));
    } finally {
      await build.close();
    }
  }

  // Visit dependencies before their importers, grouping cycles with Tarjan's algorithm.
  const index = new Map<string, number>();
  const low = new Map<string, number>();
  const pending: string[] = [];
  const onStack = new Set<string>();
  let counter = 0;
  const strong = async (url: string): Promise<void> => {
    index.set(url, counter);
    low.set(url, counter++);
    pending.push(url);
    onStack.add(url);
    const source = decoder.decode(file(url).data);
    let self = false;
    for (const entry of parse(source)[0]) {
      if (entry.d !== -1) continue;
      const target = resolvePath(entry.n!, url, imports);
      if (target === url) self = true;
      if (lookup(target) || !isJs(target)) continue;
      if (!index.has(target)) {
        await strong(target);
        low.set(url, Math.min(low.get(url)!, low.get(target)!));
      } else if (onStack.has(target))
        low.set(url, Math.min(low.get(url)!, index.get(target)!));
    }
    if (low.get(url) !== index.get(url)) return;
    const members = new Set<string>();
    let member: string;
    do {
      member = pending.pop()!;
      onStack.delete(member);
      members.add(member);
    } while (member !== url);
    if (members.size === 1 && !self)
      urls.set(url, blob(rewrite(source, url, asset), JS) + new URL(url).hash);
    else await cycle([...members].reverse());
  };
  const asset = (url: string): string => {
    const existing = lookup(url);
    if (existing) return existing;
    const source = file(url);
    if (visiting.has(url)) {
      if (source.type === JS && native) return url;
      throw new Error(`Circular import in notebook package: ${url}`);
    }
    visiting.add(url);
    let result: string;
    if (source.type === "text/css") {
      const tree = css.parse(decoder.decode(source.data), {
        parseCustomProperty: true,
      });
      const resolveCss = (value: string) =>
        value.startsWith("data:") || value.startsWith("#")
          ? value
          : asset(new URL(value, url).href);
      css.walk(tree, (node) => {
        if (node.type === "Url") node.value = resolveCss(node.value);
        if (
          node.type === "Atrule" &&
          node.name === "import" &&
          node.prelude?.type === "AtrulePrelude"
        ) {
          const first = node.prelude.children.first;
          if (first?.type === "String") first.value = resolveCss(first.value);
        }
      });
      result = blob(css.generate(tree), source.type);
    } else if (source.type === JS) {
      const code = rewrite(decoder.decode(source.data), url, (target) => {
        const resolved = asset(target);
        return native && isJs(target) ? target : resolved;
      });
      result = blob(code, JS);
    } else result = blob(source.data, source.type);
    result += new URL(url).hash;
    visiting.delete(url);
    if (native && source.type === JS) mapped[url] = result;
    urls.set(url, result);
    return result;
  };
  function publish() {
    if (Object.keys(mapped).length) appendImportMap(mapped);
    for (const [url, value] of urls) registry.urls.set(url, value);
  }
  function discard(error: unknown): never {
    for (const objectUrl of created) URL.revokeObjectURL(objectUrl);
    throw error;
  }
  return {
    resolve(url: string) {
      try {
        // import.meta.resolve is synchronous. Leave JS linking to import() when
        // the browser cannot install a map for a previously unseen cycle.
        if (!native && isJs(url)) return url;
        const result = asset(url);
        publish();
        return result;
      } catch (error) {
        return discard(error);
      }
    },
    async link(entries: string[]) {
      try {
        for (const url of entries) {
          if (lookup(url)) continue;
          if (!native && isJs(url)) await strong(url);
          else asset(url);
        }
        publish();
      } catch (error) {
        discard(error);
      }
    },
  };
}

async function load(model: AnyModel, specs: PackageSpec[]): Promise<void> {
  const fresh = specs.filter((spec) => {
    const existing = registry.packages.get(spec.name);
    if (existing && existing.id !== spec.id)
      throw new Error(
        `Notebook package ${spec.name} changed after loading; reload the document to use its new assets`,
      );
    return !existing;
  });
  const libraries = new Map(registry.libraries);
  const imports = new Map(registry.imports);
  const importVersions = new Map(registry.importVersions);
  for (const spec of fresh) {
    for (const [library, version] of spec.provides) {
      if (libraries.has(library) && libraries.get(library) !== version)
        throw new Error(
          `Notebook packages provide conflicting versions of ${library}: ${libraries.get(library)} and ${version}`,
        );
      libraries.set(library, version);
    }
    for (const [name, path] of spec.imports) {
      const target = new URL(path, base(spec)).href;
      const library = name.startsWith("@")
        ? name.split("/").slice(0, 2).join("/")
        : name.split("/")[0];
      const version = spec.provides.find(
        ([provided]) => provided === library,
      )?.[1];
      if (imports.has(name) && imports.get(name) !== target) {
        if (version === undefined || importVersions.get(name) !== version)
          throw new Error(
            `Notebook packages provide conflicting imports for ${name}`,
          );
      } else {
        imports.set(name, target);
        importVersions.set(name, version);
      }
    }
    const collision = spec.tags.find((tag) => customElements.get(tag));
    if (collision)
      throw new Error(
        `Notebook package ${spec.name} conflicts with an existing ${collision} element; reload without the other copy`,
      );
  }
  const sources = new Map(registry.sources);
  for (const spec of fresh) {
    const { files, data } = await requestAssets(model, spec);
    for (const file of files)
      sources.set(new URL(file.path, base(spec)).href, {
        data: data.slice(file.offset, file.offset + file.length),
        type: file.type,
      });
  }
  if (registry.runtime && fresh.some((spec) => spec.runtime !== undefined)) {
    const names = Object.keys(registry.runtime.exports).join(", ");
    imports.set(RUNTIME, RUNTIME_URL);
    sources.set(RUNTIME_URL, {
      data: new TextEncoder().encode(
        `export const { ${names} } = ${helper}.runtime.exports;`,
      ),
      type: JS,
    });
  }
  registry.nativeMaps ??= await probeImportMaps();
  await linkAssets(
    fresh.flatMap((spec) =>
      spec.assets.map(([, path]) => new URL(path, base(spec)).href),
    ),
    sources,
    imports,
  );
  registry.sources = sources;
  registry.imports = imports;
  registry.importVersions = importVersions;
  registry.libraries = libraries;
  const urls = registry.urls;
  for (const spec of fresh) {
    const loaded = (async () => {
      for (const [kind, path] of spec.assets) {
        const url = urls.get(new URL(path, base(spec)).href)!;
        if (kind === "js") await import(/* @vite-ignore */ url);
        else {
          const link = document.createElement("link");
          link.rel = "stylesheet";
          link.dataset.spadayPackage = spec.id;
          link.href = url;
          await new Promise<void>((resolve, reject) => {
            link.onload = () => resolve();
            link.onerror = () => {
              link.remove();
              reject(new Error(`Could not load notebook stylesheet ${path}`));
            };
            document.head.appendChild(link);
          });
        }
      }
    })();
    registry.packages.set(spec.name, { id: spec.id, loaded });
    await loaded;
  }
  await Promise.all(
    specs.map((spec) => registry.packages.get(spec.name)!.loaded),
  );
}

/**
 * The widget that renders `model`. A package bundle loads once per document and imports one copy of
 * the runtime, so every widget selecting such a package renders with that copy: the first to ask
 * publishes its own, and the rest get it back. Any other widget gets itself.
 */
export function runtimeHost<W>(model: AnyModel, widget: W, exports: object): W {
  const specs = (model.get("_packages") ?? []) as PackageSpec[];
  const version = specs.find((spec) => spec.runtime !== undefined)?.runtime;
  if (version === undefined) return widget;
  const host = (registry.runtime ??= { version, widget, exports });
  if (host.version !== version)
    throw new Error(
      `Notebook packages imported the spaday ${host.version} runtime, which is now ${version}; reload the document`,
    );
  return host.widget as W;
}

/** Load selected packages once per document before any component properties are assigned. */
export function loadWidgetPackages(model: AnyModel): Promise<void> {
  const specs = (model.get("_packages") ?? []) as PackageSpec[];
  if (!specs.length) return Promise.resolve();
  const loaded = registry.queue.then(() => load(model, specs));
  registry.queue = loaded.catch(() => {});
  return loaded;
}
