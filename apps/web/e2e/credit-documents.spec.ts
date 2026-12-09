import { expect, test, type Page } from "@playwright/test";

const projectId = "term-sheet-stage";
const reportId = "saved-report";
const reportRunId = "report-pf";
const priorRunId = "prior-pf";

async function openCreditDocuments(page: Page, bound: boolean) {
  const exports: { runId?: string; stage: string | null }[] = [];
  const report = { report_id: reportId, run_id: bound ? reportRunId : null, status: "draft", version: 1 };
  await page.route("**/api/backend/**", async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    let body: unknown = {};
    if (path.endsWith("/auth/me")) {
      body = {
        authenticated: true, user: { userId: "reviewer", role: "admin", status: "active", tenantId: "demo" },
        session: { userId: "reviewer", tenantId: "demo" }, permissions: ["project:read", "report:export"],
      };
    } else if (path.endsWith("/workspace/context")) {
      body = { projectId, projectMemory: { projectName: "거래조건 검토" }, pageData: {} };
    } else if (path.endsWith("/orchestrations")) {
      body = [
        { run_id: "newest-other", workflow: "archive", status: "completed" },
        { run_id: "pending-pf", workflow: "pf-review", status: "running" },
        { run_id: "newest-pf", workflow: "pf-review", status: "completed" },
        { run_id: priorRunId, workflow: "pf-review", status: "completed_with_warnings" },
        { run_id: reportRunId, workflow: "pf-review", status: "completed" },
      ];
    } else if (path.endsWith("/term-sheet/export")) {
      exports.push({ runId: path.split("/").at(-4), stage: url.searchParams.get("stage") });
      return route.fulfill({
        headers: { "Content-Disposition": "attachment; filename=bridge-draft.pdf" },
        contentType: "application/pdf",
        body: "%PDF-1.4",
      });
    } else if (path.endsWith("/credit-documents")) {
      const runId = path.split("/").at(-2);
      if (runId !== reportRunId && runId !== priorRunId) {
        return route.fulfill({ status: 404, json: {} });
      }
      const marker = runId === reportRunId ? "선택한 보고서" : "최근 자료";
      const bridge = { stage: "bridge", markdown: `# ${marker} 브릿지 초안` };
      const main = { stage: "main_pf", markdown: `# ${marker} 본PF 초안` };
      body = {
        termSheet: runId === priorRunId ? bridge : main,
        termSheetStages: runId === priorRunId ? { bridge } : { bridge, main_pf: main },
        icMemo: { markdown: "# 여신심사보고서 초안" },
      };
    } else if (path.includes("/orchestrations/")) {
      body = { run_id: path.split("/").at(-1), workflow: "pf-review", status: "completed", artifacts: {} };
    } else if (path.endsWith("/reports")) {
      body = [report];
    } else if (path.endsWith("/reports/" + reportId)) {
      body = { ...report, report: {} };
    }
    return route.fulfill({ json: body });
  });
  await page.goto(`/project/${projectId}/report?reportId=${reportId}`, { waitUntil: "domcontentloaded" });
  const panel = page.locator("section", { has: page.getByText("여신 문서 (Term Sheet · IC Memo)", { exact: true }) });
  await panel.getByRole("button", { name: "거래조건서" }).click({ timeout: 60_000 });
  return { panel, exports };
}

test("report-bound Term Sheet previews and downloads the same stage from the selected PF review", async ({ page }) => {
  test.setTimeout(90_000);
  const { panel, exports } = await openCreditDocuments(page, true);
  await expect(panel.getByRole("heading", { name: "선택한 보고서 본PF 초안" })).toBeVisible();
  await panel.getByRole("button", { name: "브릿지론" }).click();
  await expect(panel.getByRole("heading", { name: "선택한 보고서 브릿지 초안" })).toBeVisible();
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    panel.getByRole("button", { name: "PDF", exact: true }).click(),
  ]);
  expect(download.suggestedFilename()).toBe("bridge-draft.pdf");
  expect(exports).toEqual([{ runId: reportRunId, stage: "bridge" }]);
});

test("archived review selection skips missing runs and disables absent stage downloads", async ({ page }) => {
  test.setTimeout(90_000);
  const { panel } = await openCreditDocuments(page, false);
  await expect(panel.getByRole("heading", { name: "최근 자료 브릿지 초안" })).toBeVisible();
  await panel.getByRole("button", { name: "본PF" }).click();
  await expect(panel.getByText("이 심사 실행에 본PF 거래조건서 초안이 없습니다.")).toBeVisible();
  await expect(panel.getByRole("button", { name: "PDF", exact: true })).toBeDisabled();
});
