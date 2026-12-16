import { expect, test } from "@playwright/test";

const wheel = process.env.SPADAY_PYODIDE_WHEEL;

test("Python worker sends intents and incremental DOM patches", async ({
  page,
}) => {
  test.skip(!wheel, "set SPADAY_PYODIDE_WHEEL to test the browser wheel");
  test.setTimeout(180_000);

  const url = new URL("/examples/pyodide.html", "http://127.0.0.1:3000");
  url.searchParams.set("wheel", wheel);
  if (process.env.TRANSPORTS_PYODIDE_WHEEL)
    url.searchParams.set(
      "transports-wheel",
      process.env.TRANSPORTS_PYODIDE_WHEEL,
    );
  await page.goto(url.toString());

  try {
    await expect(page.locator("html")).toHaveAttribute("data-ready", "true", {
      timeout: 150_000,
    });
  } catch (error) {
    throw new Error(
      `${error}\nWorker status: ${await page.locator("#status").textContent()}\n${await page.locator("#error").textContent()}`,
    );
  }
  await expect(page.locator("#count")).toHaveText("0");

  await page.locator("#increment").evaluate((button) => {
    button.dataset.identity = "preserved";
  });
  await page.locator("#increment").click();

  await expect(page.locator("#count")).toHaveText("1");
  await expect(page.locator("#increment")).toHaveAttribute(
    "data-identity",
    "preserved",
  );
});

test("reconnecting during a click keeps Python state and drops the old patch", async ({
  page,
}) => {
  test.skip(!wheel, "set SPADAY_PYODIDE_WHEEL to test the browser wheel");
  test.setTimeout(180_000);
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.goto("/tests/runtime.html");
  await page.waitForFunction(() => window.__spaday);
  const url = new URL("/examples/pyodide-worker.js", page.url());
  url.searchParams.set("wheel", wheel);
  if (process.env.TRANSPORTS_PYODIDE_WHEEL)
    url.searchParams.set(
      "transports-wheel",
      process.env.TRANSPORTS_PYODIDE_WHEEL,
    );
  const count = await page.evaluate(async (url) => {
    const { connectWorker } = window.__spaday;
    const worker = new Worker(url, { type: "module" });
    const container = document.body.appendChild(document.createElement("div"));
    try {
      const first = connectWorker(container, worker);
      await first.ready;
      container.querySelector("#increment").click();
      first.dispose();
      const second = connectWorker(container, worker);
      await second.ready;
      const count = container.querySelector("#count").textContent;
      second.dispose();
      return count;
    } finally {
      worker.terminate();
    }
  }, url.href);
  expect(count).toBe("1");
  expect(errors).toEqual([]);
});
