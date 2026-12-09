import { expect, test, type Page } from "@playwright/test";

const projectId = "report-cashflow-basis";
const reportId = "saved-report";
const pfRunId = "saved-pf-run";
const calculationRunId = "saved-cashflow";
const workspace = `/project/${projectId}`;
const formalBasis = {
  schemaVersion: "realytics-formal-pf-cash-flow-basis-v1",
  projectId,
  tenantId: "demo",
  calculationRunId,
  sourceSnapshotId: "approved-input",
  sourceSnapshotHash: "a".repeat(64),
  inputHash: "b".repeat(64),
  resultHash: "c".repeat(64),
  effectiveInputHash: "d".repeat(64),
};

async function openReport(page: Page, kind: "formal" | "broken" | "analysis") {
  const report = {
    report_id: reportId, project_id: projectId, run_id: kind === "analysis" ? null : pfRunId,
    status: "draft", version: 1, title: "기준 계산 확인",
  };
  const statement = {
    schemaVersion: "realytics-integrated-feasibility-v1",
    calculationRunId,
    financialInputHash: formalBasis.effectiveInputHash,
    basis: "archived_plan",
    unit: "KRW",
    sections: [
      { key: "revenue", title: "수입", groups: [], total: { amountWon: 710_000_000, source: { sheetName: "사업수지", cell: "K24" } } },
      { key: "cost", title: "사업비", groups: [], total: { amountWon: 632_000_000 } },
      { key: "profit", title: "사업이익", groups: [{
        key: "tax_adjustment", label: "부가세 조정", includeInSectionTotal: false, total: { amountWon: null },
        lines: [
          { key: "vat", label: "부가세 불공제", amountWon: 3_000_000, source: { sheetName: "사업수지", cell: "K148" } },
          { key: "adjusted", label: "매출이익(세전)", amountWon: 75_000_000, source: { sheetName: "사업수지", cell: "K149" } },
        ],
      }], total: { amountWon: 78_000_000 } },
    ],
    cashFlow: { periodCount: 1, baseMonth: "2028-01", lastMonth: "2028-01", totalReceiptsWon: 500_000_000 },
  };
  const calculation = {
    financialInputHash: formalBasis.effectiveInputHash,
    calculationRunId: kind === "broken" ? "newer-cashflow" : calculationRunId,
    engineKey: "cash_flow_engine",
    resultSnapshot: {
      summary: { totalRevenue: 500_000_000, totalProjectCost: 600_000_000 },
      monthlyCashFlow: [{
        period: "2028-01",
        cashIn: { totalCashIn: 500_000_000 },
        cashOut: { totalCashOut: 600_000_000 },
      }],
    },
  };
  const requests = { exact: [] as string[], exports: [] as (string | null)[], latest: 0 };
  await page.route("**/api/backend/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    let body: unknown = {};
    if (path.endsWith("/auth/me")) {
      body = {
        authenticated: true, user: { userId: "reviewer", role: "admin", status: "active", tenantId: "demo" },
        session: { userId: "reviewer", tenantId: "demo" }, permissions: ["project:read", "report:export"],
      };
    } else if (path.endsWith("/workspace/context")) {
      body = { projectId, projectMemory: { projectName: "기준 계산 확인" }, pageData: {} };
    } else if (path.endsWith("/orchestrations")) {
      body = [{ run_id: "newer-pf-run", started_at: "2026-12-02" }, { run_id: pfRunId, started_at: "2026-12-01" }];
    } else if (path.includes("/orchestrations/")) {
      body = {
        run_id: path.split("/").at(-1),
        status: "completed",
        artifacts: {
          formalCashFlowBasisRequired: true,
          formalCashFlowBasis: kind === "broken" ? { ...formalBasis, resultHash: "e".repeat(64) } : formalBasis,
        },
      };
    } else if (path.endsWith("/reports")) {
      body = [{ ...report, run_id: "newer-pf-run", report_id: "newer-report", version: 2 }, report];
    } else if (path.endsWith("/reports/" + reportId)) {
      body = {
        ...report,
        ...(kind === "analysis" ? { integratedFeasibilityStatement: statement } : {}),
        report: kind === "analysis"
          ? { cashFlowCalculationSnapshot: calculation }
          : { formalCashFlowBasis: formalBasis, sections: { summaryCashFlow: { calculationRunId } },
              integratedFeasibilityStatement: statement },
      };
    } else if (path.endsWith("/cash-flow/comparison")) {
      body = { availableRuns: [], selection: null };
    } else if (path.includes("/calculation-runs/")) {
      requests.exact.push(path.split("/").at(-1) ?? "");
      body = calculation;
    } else if (path.endsWith("/calculation-runs")) {
      if (url.searchParams.get("engine_key") === "cash_flow_engine") requests.latest += 1;
      body = { records: [] };
    } else if (path.endsWith("/cashflow-export-eligibility")) {
      requests.exports.push(url.searchParams.get("anchorCalculationRunId"));
      body = {
        anchorCalculationRunId: calculationRunId,
        scopes: {
          editable_cashflow: { available: true },
          monthly_cashflow: { available: kind === "formal" },
          full: { available: false, missingEngineKeys: ["discount_stress"] },
        },
      };
    }
    expect(request.method()).toBe("GET");
    await route.fulfill({ json: body });
  });

  await page.goto(`${workspace}/report?reportId=${reportId}&track=pf`, { waitUntil: "domcontentloaded" });
  await expect(page.getByLabel("검토할 보고서 버전")).toHaveValue(reportId, { timeout: 60_000 });
  return requests;
}

test("saved report reconciles the linked month's cash flow and eligible Excel with the exact run", async ({ page }) => {
  test.setTimeout(90_000);
  const requests = await openReport(page, "formal");
  const basis = page.getByRole("region", { name: "보고서의 현금흐름 기준" });
  await expect(basis.getByRole("link", { name: "월별 검토 Excel" })).toHaveAttribute("href",
    `/api/projects/${projectId}/cashflow/export?anchorCalculationRunId=${calculationRunId}&scope=monthly_cashflow`);
  await expect(basis).toContainText("할인 스트레스");
  const statement = page.getByRole("region", { name: "통합 사업수지", exact: true });
  await expect(statement.getByRole("region", { name: "수입 소계" })).toContainText("710,000,000원");
  await expect(statement.getByRole("region", { name: "수입 소계" })).toContainText("사업수지!K24");
  await expect(statement.getByRole("region", { name: "사업이익 소계" })).toContainText("매출이익(세전) · 원본 참고, 총계 제외");
  await expect(statement.getByRole("region", { name: "사업이익 소계" })).toContainText("사업수지!K149");
  await expect(statement.getByRole("region", { name: "통합 사업수지의 저장 현금흐름" })).toContainText("500,000,000원");
  await expect(basis.getByRole("link", { name: "전체 PF 계산서 Excel" })).toHaveCount(0);
  await basis.getByRole("link", { name: "보고서 기준 계산 열기" }).click();
  await expect(page.getByRole("link", { name: "최신 현금흐름 열기" })).toHaveAttribute("href", `${workspace}/cashflow?track=pf`);
  await expect(page.getByRole("cell", { name: "2028-01", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Cash Flow 재실행" })).toHaveCount(0);
  expect(requests.exact).toContain(calculationRunId);
  expect(requests.latest).toBe(0);
  expect(new Set(requests.exports)).toEqual(new Set([calculationRunId]));
});

test("unmatched report bindings and saved-run responses do not offer a replacement Excel", async ({ page }) => {
  test.setTimeout(90_000);
  const requests = await openReport(page, "broken");
  const basis = page.getByRole("region", { name: "보고서의 현금흐름 기준" });
  await expect(basis.getByRole("status")).toContainText("공통으로 저장된 기준 계산을 확인할 수 없습니다.");
  await expect(basis.getByRole("link")).toHaveCount(0);
  await expect(page.getByRole("region", { name: "통합 사업수지", exact: true })).toHaveCount(0);
  await expect(page.getByRole("status").filter({ hasText: "보고서와 통합 사업수지에 연결된 계산 기록을 확인할 수 없습니다." })).toBeVisible();
  await page.goto(`${workspace}/cashflow?calculationRunId=${calculationRunId}`, { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("alert").filter({ hasText: "요청한 현금흐름 실행과 응답이 일치하지 않습니다." })).toBeVisible();
  await expect(page.getByRole("link", { name: "편집용 사업수지 Excel" })).toHaveCount(0);
  expect(new Set(requests.exact)).toEqual(new Set([calculationRunId]));
  expect(requests.exports).toEqual([]);
  expect(requests.latest).toBe(0);
});

test("a snapshot report can download its own editable workbook as a review draft", async ({ page }) => {
  test.setTimeout(90_000);
  const requests = await openReport(page, "analysis");
  const basis = page.getByRole("region", { name: "보고서의 현금흐름 기준" });
  await expect(basis).toContainText("분석 초안");
  const statement = page.getByRole("region", { name: "통합 사업수지", exact: true });
  await expect(statement).toContainText("보고서와 연결된 저장 계산의 참고표입니다.");
  await expect(statement.getByRole("region", { name: "수입 소계" })).toContainText("710,000,000원");
  await expect(basis.getByRole("link", { name: "편집용 사업수지 Excel" })).toHaveAttribute("href",
    `/api/projects/${projectId}/cashflow/export?anchorCalculationRunId=${calculationRunId}&scope=editable_cashflow`);
  await expect(basis.getByRole("link", { name: "월별 검토 Excel" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "최종 발행", exact: true })).toBeDisabled();
  expect(new Set(requests.exports)).toEqual(new Set([calculationRunId]));
});

test("a saved PF report runs the shared Pod review and opens the real material action", async ({ page }) => {
  await openReport(page, "analysis");
  const posts: unknown[] = [];
  await page.route(`**/api/backend/projects/${projectId}/chief-orchestration/preflight`, async (route) => {
    posts.push(route.request().postDataJSON());
    await route.fulfill({ json: {
      schemaVersion: "realytics-chief-pod-preflight-v1", projectId, workflowTrack: "pf",
      inputRevision: "c".repeat(64), analysisOnly: true, receiptId: "d".repeat(64), resumeState: {},
      pods: [{ podKey: "pf_credit", status: "partial", executionStatus: "completed", checks: [] }],
      materialRequests: [{ itemId: "pf-terms", category: "finance", severity: "high", podKeys: ["pf_credit"],
        nextActor: "user", description: "본PF 약정서의 만기와 상환 조항을 확인하세요.", acceptableSources: ["대출 약정서"] }],
      publicLookups: [], handoffs: [{ payload: { fromPod: "feasibility_cashflow", toPod: "pf_credit" } }],
      reviewLoop: { status: "needs_material", stopReason: "user_material_required", rounds: 1, executedCount: 1,
        reusedCount: 0, pendingPodKeys: [], canContinue: false },
    } });
  });
  const review = page.getByRole("region", { name: "다음 할 일" });
  await review.getByRole("button", { name: "Pod 보완자료 확인" }).click();
  await expect(review.getByRole("status")).toContainText("인계 1건");
  await expect(review.getByText("본PF 약정서의 만기와 상환 조항을 확인하세요.", { exact: true })).toBeVisible();
  await expect(review.getByRole("link", { name: "새 초안의 계산 선택" })).toHaveAttribute("href", "#pf-calculation-basis");
  await expect(page.getByLabel("검토할 보고서 버전")).toHaveValue(reportId);
  expect(posts).toEqual([{ workflowTrack: "pf" }]);
});
