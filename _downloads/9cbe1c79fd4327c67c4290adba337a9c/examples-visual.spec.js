import { expect, test } from "@playwright/test";
import { spawn } from "node:child_process";
import fs from "node:fs";
import net from "node:net";
import path from "node:path";
import { fileURLToPath } from "node:url";

const REPO = fileURLToPath(new URL("../..", import.meta.url));
const EXAMPLES_DIR = path.join(REPO, "spaday", "examples");
// shared-deployment.spec.js starts the broker and two workers for this example.
const SPECIALIZED_EXAMPLES = new Set(["pyodide.py", "shared_deployment.py"]);
const EXAMPLES = [
  { name: "__main__", selector: "spa-app" },
  { name: "cluster", selector: "lightweight-chart" },
  { name: "collaborative_data", selector: "#row-a" },
  { name: "collection_editor", selector: "#table-work-a" },
  { name: "data_dashboard", selector: "spa-app" },
  { name: "devices", selector: "article" },
  { name: "embed", path: "/spaday/", selector: "spa-app" },
  { name: "export_jobs", selector: "h1" },
  { name: "file_upload", selector: "input[type=file]" },
  { name: "form", selector: "wa-input" },
  { name: "fragment", selector: "#spaday-root wa-button" },
  { name: "gateway", selector: "perspective-panel" },
  { name: "keyed_records", selector: "spa-each .record" },
  { name: "playback", selector: "spa-main" },
  { name: "reactive", selector: "spa-main" },
  { name: "ssr", selector: "spa-app" },
  { name: "tabbed_form", selector: "wa-tab-group" },
  { name: "webawesome_content", selector: "wa-card" },
  { name: "webawesome_feedback", selector: "wa-callout" },
  { name: "webawesome_forms", selector: "wa-input" },
  { name: "webawesome_navigation", selector: "wa-page" },
  { name: "webawesome_observers", selector: "spa-app" },
  { name: "widget", selector: "section" },
  { name: "windowed_collection", selector: "spa-each spa-row" },
];

function freePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.on("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const { port } = server.address();
      server.close(() => resolve(port));
    });
  });
}

async function startExample(name) {
  const port = await freePort();
  const front = await freePort();
  const back = await freePort();
  const child = spawn(
    process.env.PYTHON || "python",
    ["-m", "spaday.tests.example_visual_server", name, String(port)],
    {
      cwd: REPO,
      env: {
        ...process.env,
        SPADAY_CLUSTER_FRONT: `tcp://127.0.0.1:${front}`,
        SPADAY_CLUSTER_BACK: `tcp://127.0.0.1:${back}`,
      },
    },
  );
  let output = "";
  child.stdout.on("data", (chunk) => (output += chunk));
  child.stderr.on("data", (chunk) => (output += chunk));

  const origin = `http://127.0.0.1:${port}`;
  const deadline = Date.now() + 20_000;
  while (Date.now() < deadline) {
    if (child.exitCode !== null)
      throw new Error(`${name} exited before startup:\n${output}`);
    try {
      const response = await fetch(origin);
      if (response.ok) return { origin, process: child, output: () => output };
    } catch {
      // Server is still starting.
    }
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  child.kill("SIGKILL");
  throw new Error(`${name} did not start:\n${output}`);
}

async function stopExample(server) {
  if (server.process.exitCode !== null) return;
  server.process.kill("SIGTERM");
  await Promise.race([
    new Promise((resolve) => server.process.once("exit", resolve)),
    new Promise((resolve) => setTimeout(resolve, 5_000)),
  ]);
  if (server.process.exitCode === null) server.process.kill("SIGKILL");
}

function exampleFiles() {
  return fs
    .readdirSync(EXAMPLES_DIR)
    .filter(
      (name) =>
        name.endsWith(".py") &&
        name !== "__init__.py" &&
        !SPECIALIZED_EXAMPLES.has(name),
    )
    .map((name) => name.slice(0, -3))
    .sort();
}

test.describe("example visual smoke tests", () => {
  test.describe.configure({ mode: "serial" });

  test("cover every Python example", () => {
    expect(EXAMPLES.map(({ name }) => name).sort()).toEqual(exampleFiles());
  });

  for (const example of EXAMPLES) {
    test(`${example.name} paints visible content`, async ({ page }) => {
      test.setTimeout(60_000);
      const server = await startExample(example.name);
      try {
        await page.goto(`${server.origin}${example.path || "/"}`);
        const marker = page.locator(example.selector).first();
        await expect(marker).toBeVisible({ timeout: 20_000 });
        await expect
          .poll(() => page.locator("body").innerText(), { timeout: 20_000 })
          .not.toHaveLength(0);

        const box = await marker.boundingBox();
        expect(box?.width).toBeGreaterThan(0);
        expect(box?.height).toBeGreaterThan(0);
        const screenshot = await page.screenshot({ animations: "disabled" });
        expect(screenshot.byteLength).toBeGreaterThan(1_000);

        if (example.name === "collaborative_data") {
          const other = await page.context().newPage();
          const viewer = await page.context().newPage();
          try {
            await other.goto(`${server.origin}/bob`);
            await expect(other.locator("#title input")).toHaveValue(
              "Shared board",
            );
            await page.locator("#title input").fill("Shared title");
            await page.locator("#title input").dispatchEvent("change");
            await expect(other.locator("#title input")).toHaveValue(
              "Shared title",
            );
            await page
              .locator("#row-a .row-label input")
              .fill("Edited from WebAwesome");
            await expect(other.locator("#row-a .row-label input")).toHaveValue(
              "Edited from WebAwesome",
            );
            await other.locator("#row-a .row-done").click();
            await expect(page.locator("#row-a .row-done")).toHaveJSProperty(
              "checked",
              true,
            );
            await viewer.goto(`${server.origin}/viewer`);
            await expect(viewer.locator("#row-a .row-label input")).toHaveValue(
              "Edited from WebAwesome",
            );
            await viewer.locator("#row-a .row-label input").fill("Rejected");
            await expect(viewer.locator("#row-a .row-label input")).toHaveValue(
              "Edited from WebAwesome",
            );
            await expect(viewer.locator("#rows-error")).not.toBeEmpty();
            await expect(page.locator("#rows-error")).toBeEmpty();
            await other
              .locator("#rows")
              .fill(
                JSON.stringify([{ id: "c", label: "New record", done: false }]),
              );
            await other.locator("#rows").dispatchEvent("change");
            await expect(page.locator("#row-c")).toContainText("New record");
            await expect(page.locator("#row-a")).toHaveCount(0);
          } finally {
            await other.close();
            await viewer.close();
          }
        }

        if (example.name === "ssr") {
          const colors = await marker.evaluate((element) => {
            const style = getComputedStyle(element);
            return { color: style.color, background: style.backgroundColor };
          });
          expect(colors.color).toBe("rgb(226, 232, 240)");
          expect(colors.background).toBe("rgb(15, 23, 42)");
        }

        if (example.name === "export_jobs") {
          const first = page;
          const second = await page.context().newPage();
          try {
            await second.goto(server.origin);
            const start = async (tab, label) => {
              const accepted = tab.waitForResponse(
                (r) => r.url() === server.origin + "/exports",
              );
              await tab
                .getByRole("button", { name: label, exact: true })
                .click();
              const response = await accepted;
              expect(response.status()).toBe(202);
              const { id } = await response.json();
              await expect(tab).toHaveURL(server.origin + "/?job=" + id);
            };
            const status = (tab) => tab.locator("section:visible output");
            await start(first, "Export sample");
            await expect(status(first)).toHaveText("running");
            await start(second, "Export sample");
            await expect(status(second)).toHaveText("queued");
            const advance = () =>
              first.request.post(server.origin + "/test/advance");
            await advance();
            await expect(first.locator("section:visible")).toContainText(
              "Rows exported: 1",
            );
            await first.getByRole("button", { name: "Cancel export" }).click();
            await expect(status(first)).toHaveText("cancelled");
            await second.reload();
            for (let i = 0; i < 3; i++) await advance();
            await expect(status(second)).toHaveText("succeeded");
            await expect(second.locator("section:visible pre")).toContainText(
              "clips,9",
            );
            await start(first, "Export incomplete sample");
            await advance();
            await advance();
            await expect(status(first)).toHaveText("failed");
            await expect(first.locator("section:visible pre")).toHaveText(
              "Missing quantity for pads.",
            );
            await expect(status(second)).toHaveText("succeeded");
            await start(first, "Export sample");
            await first.request.post(
              server.origin + "/test/advance?batch=fail",
            );
            await expect(status(first)).toHaveText("failed");
            await expect(first.locator("section:visible pre")).toHaveText(
              "Could not read the export data.",
            );
            await expect(
              first.getByRole("button", { name: "Cancel export" }),
            ).toBeDisabled();
            await second.goto(server.origin + "/?job=expired");
            await expect(
              second.getByText("Export unavailable. It may have expired."),
            ).toBeVisible();
          } finally {
            await second.close();
          }
        }

        if (example.name === "file_upload") {
          for (const [bytes, status, message] of [
            [
              Buffer.from([0xff]),
              422,
              "File must contain UTF-8 text. Choose another file.",
            ],
            [
              Buffer.alloc(65537),
              413,
              "File exceeds 64 KiB. Choose a smaller file.",
            ],
            [Buffer.from("one\ntwo"), 200, "Imported 2 lines."],
          ]) {
            await page.getByLabel("Text file").setInputFiles({
              name: "sample.txt",
              mimeType: "text/plain",
              buffer: bytes,
            });
            const result = page.waitForResponse(
              (res) =>
                res.url() === server.origin + "/import" &&
                res.request().method() === "POST",
            );
            await page.getByRole("button", { name: "Import" }).click();
            expect((await result).status()).toBe(status);
            await expect(page.getByRole("status")).toHaveText(message);
          }
        }

        if (example.name === "webawesome_forms") {
          const name = page.getByRole("textbox", { name: "Display name" });
          const submitted = [];
          page.on("request", (request) => {
            if (
              request.method() === "POST" &&
              request.url() === server.origin + "/api/settings"
            )
              submitted.push(request.postDataJSON());
          });
          await page.context().setOffline(true);
          await name.fill("Temporary");
          await page.getByRole("button", { name: "Reset" }).click();
          await expect(name).toHaveValue("Ada Lovelace");
          await name.fill("Grace");
          expect(submitted).toEqual([]);
          await page.context().setOffline(false);
          await page.getByRole("button", { name: "Save settings" }).click();
          await expect(page.getByText("Settings saved.")).toBeVisible();
          expect(submitted).toEqual([
            {
              name: "Grace",
              email: "ada@example.com",
              role: "engineer",
              accent: "#2563eb",
            },
          ]);
        }

        if (example.name === "windowed_collection") {
          const rows = page.locator("spa-each spa-row");
          await expect(rows).toHaveCount(16);
          let finishDelayed;
          const delayed = new Promise((resolve) => {
            finishDelayed = resolve;
          });
          await page.route("**/records", async (route) => {
            const response = await route.fetch();
            if (route.request().postDataJSON().start === 996) {
              await new Promise((resolve) => setTimeout(resolve, 300));
              await route.fulfill({ response });
              finishDelayed();
            } else await route.fulfill({ response });
          });
          const firstRequest = page.waitForRequest(
            (request) =>
              request.url().endsWith("/records") &&
              request.postDataJSON().start === 996,
          );
          await page.locator("spa-each").evaluate((el) => {
            el.scrollTop = 32000;
          });
          await firstRequest;
          await page.locator("spa-each").evaluate((el) => {
            el.scrollTop = 96000;
          });
          await expect(rows.first()).toContainText("Record 2996");
          await delayed;
          await expect(rows.first()).toContainText("Record 2996");
          await expect(rows).toHaveCount(20);
        }

        if (example.name === "cluster") {
          await page.waitForFunction(
            () => document.querySelector("lightweight-chart")?.data.length,
          );
          await page.waitForTimeout(100);
          const before = await marker.evaluate(async (element) => {
            const scale = element.chart.timeScale();
            scale.setVisibleLogicalRange({ from: 10, to: 30 });
            await new Promise((resolve) => requestAnimationFrame(resolve));
            return scale.getVisibleLogicalRange();
          });
          await page.waitForTimeout(1_200);
          const after = await marker.evaluate((element) =>
            element.chart.timeScale().getVisibleLogicalRange(),
          );
          expect(after.from).toBeCloseTo(before.from);
          expect(after.to).toBeCloseTo(before.to);
        }

        if (example.name === "keyed_records") {
          const stable = page.locator(".channel").filter({
            has: page.getByRole("heading", { name: "stable" }),
          });
          const spaday = stable
            .locator(".record")
            .filter({ hasText: "spaday" });
          const note = spaday.getByRole("textbox", { name: "Local note" });
          await note.fill("preserved across a move");
          await stable.getByRole("button", { name: "Reverse order" }).click();
          await expect(note).toHaveValue("preserved across a move");

          const transports = stable
            .locator(".record")
            .filter({ hasText: "transports" });
          await transports
            .getByRole("button", { name: "Toggle ready" })
            .click();
          await expect(
            transports.getByText("Ready", { exact: true }),
          ).toBeVisible();

          const before = await stable.locator(".record").count();
          await stable.getByRole("button", { name: "Add record" }).click();
          await expect(stable.locator(".record")).toHaveCount(before + 1);
          await stable
            .locator(".record")
            .last()
            .getByRole("button", { name: "Remove" })
            .click();
          await expect(stable.locator(".record")).toHaveCount(before);
        }
      } catch (error) {
        throw new Error(
          `${example.name} visual smoke failed:\n${server.output()}\n${error.stack}`,
        );
      } finally {
        await stopExample(server);
      }
    });
  }
});
