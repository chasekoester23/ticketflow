// Mission 03, on a mocked API with fictional data: a new company's first screen, and
// setting up from a pasted spreadsheet list.
import { expect, test } from "@playwright/test";
import { json, mockWorkspace } from "./f_helpers.mjs";

const STEPS = (done = []) => [
  ["company", "Name your company", "/account"], ["project", "Create your first project", "/projects"],
  ["supplier", "Add your suppliers", "/pricing"], ["catalog", "Enter your rates", "/pricing"],
  ["upload", "Upload your first scans", "/upload"], ["approve", "Approve your first ticket", "/upload"],
  ["team", "Invite your team", "/team"], ["invoice", "Compare your first invoice", "/invoices/documents"],
].map(([key, title, href]) => ({ key, title, detail: `About ${title.toLowerCase()}.`, href, done: done.includes(key) }));

const NOTHING_YET = { period: "week", date_from: null, date_to: null, by_period: [], by_project: [],
  material: { tickets: 0, tons: "0.000", cost: "0.00", unpriced: 0, waiting: 0, undated: { tickets: 0, tons: "0.000", cost: "0.00", unpriced: 0 }, by_material: [], by_supplier: [] },
  trucking: { shifts: 0, hours: "0.00", cost: "0.00", loads: 0, by_hauler: [], billing_methods: [] },
  costs: { material: "0.00", trucking: "0.00", total: "0.00", complete: true, unpriced: 0 }, unit_prices: [] };

const newCompany = (done) => (request, path) => {
  if (path === "/api/onboarding") return (route) => json(route, { complete: false, steps: STEPS(done), suppliers: 0, materials: 0 });
  if (path === "/api/reports/summary") return (route) => json(route, NOTHING_YET);
  return null;
};

test("a new company sees the way to its first record, not a page of zeros", async ({ page }) => {
  await mockWorkspace(page, { empty: true, extra: newCompany(["company"]) });
  await page.goto("/");
  const start = page.getByTestId("get-started");
  await expect(start).toBeVisible();
  // Three steps to a first verified record; the first undone one is the button.
  await expect(start.getByRole("listitem")).toHaveCount(3);
  await expect(start.getByRole("link", { name: "Create a project →" })).toHaveAttribute("href", "/projects?new=1");
  await expect(start.locator("[aria-current=step]")).toContainText("Create your first project");
  // The rest can wait, and says so.
  await expect(start).toContainText("When you're ready");
  await expect(start.getByRole("link", { name: "Enter your rates" })).toBeVisible();
  // No $0 cost cards or empty charts before there's anything to show.
  await expect(page.getByText("Material cost")).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "Spending over time" })).toHaveCount(0);
  // Put away, it's the ordinary dashboard, and the checklist can come back.
  await start.getByRole("button", { name: "Hide" }).click();
  await expect(page.getByText("Material cost")).toBeVisible();
  await expect(page.getByRole("button", { name: "Show the setup checklist" })).toBeVisible();
});

test("after the first upload the next step is reviewing it", async ({ page }) => {
  await mockWorkspace(page, { empty: true, extra: newCompany(["company", "project", "upload"]) });
  await page.goto("/");
  const start = page.getByTestId("get-started");
  await expect(start.locator("[aria-current=step]")).toContainText("Approve your first ticket");
  await expect(start.getByRole("link", { name: "Review and approve →" })).toHaveAttribute("href", "/review");
  await expect(start.getByText("Done", { exact: true })).toHaveCount(2);
});

test("a company with approved records gets its dashboard straight away", async ({ page }) => {
  await mockWorkspace(page);
  await page.goto("/");
  await expect(page.getByText("Material cost")).toBeVisible();
  await expect(page.getByTestId("get-started")).toHaveCount(0);
});

test("projects can be pasted from a spreadsheet: previewed first, then added", async ({ page }) => {
  const sent = [];
  await mockWorkspace(page, { extra: (request, path, method) => {
    if (path === "/api/setup/import/projects" && method === "POST") return (route) => {
      const body = JSON.parse(request.postData());
      sent.push(body);
      return json(route, { kind: "projects", adds: 2, existing: 1, repeated: 0, applied: body.apply, rows: [
        { line: 1, code: "24-115", name: "Fictional Road Job", action: "exists", existing: "24-115 · Fictional Road Job" },
        { line: 2, code: "25-201", name: "Fictional Bridge Deck", action: "add" },
        { line: 3, code: "25-202", name: "Fictional Culvert", action: "add" }] });
    };
    return null;
  } });
  await page.goto("/projects");
  await page.getByRole("button", { name: "Paste a list" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("textbox").fill("24-115\tFictional Road Job\n25-201\tFictional Bridge Deck\n25-202\tFictional Culvert");
  await dialog.getByRole("button", { name: "Preview" }).click();
  // Nothing saved yet: the preview says what each line would do.
  expect(sent).toEqual([expect.objectContaining({ apply: false })]);
  await expect(dialog.getByTestId("paste-preview")).toContainText("Already on file: 24-115 · Fictional Road Job");
  await expect(dialog.getByTestId("paste-preview").getByText("Will be added")).toHaveCount(2);
  await dialog.getByRole("button", { name: "Add 2 projects" }).click();
  await expect(dialog).toHaveCount(0);
  expect(sent.at(-1)).toEqual(expect.objectContaining({ apply: true }));
});
