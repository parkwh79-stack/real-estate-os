import { expect, test, type Page } from "@playwright/test";

test.setTimeout(90_000);

async function fixture(page: Page, failure = 0, additional = false, permit = false) {
  const posts: unknown[] = [];
  let hasReport = false;
  const run = { calculationRunId: "saved-cash-flow-original", label: "검토한 기준 계산", inputHash: "a".repeat(64),
    resultHash: "b".repeat(64), period: { baseMonth: "2026-01", lastMonthIndex: 2 }, policyMode: "reviewed_monthly_v1" };
  const metadata = { report_id: "frozen-pf", version: 1, title: "현금흐름 연결 PF 초안", status: "draft",
    created_at: "2026-10-15T01:00:00Z", metadata: { report_eligible: false } };
  const snapshot = { calculationRunId: run.calculationRunId, createdAt: "2026-10-14T00:00:00Z",
    inputSnapshot: { sourceMetadata: { reviewReason: "합성 검토 가정" } },
    resultSnapshot: {
      summary: { totalRevenue: 1000, totalProjectCost: 600.5, endingCash: 400 },
      periodBasis: { schemaVersion: "cash-flow-period-basis-v1", kind: "calendar_monthly", calendarStart: "2026-01" },
      monthlyCashFlow: [
        { period: "2026-01", cashIn: { totalCashIn: 123 }, cashOut: { totalCashOut: 600.5 }, cumulativeCashFlowBeforePfDraw: -477.5 },
        { period: "2026-02", cashIn: { totalCashIn: 877 }, cashOut: { totalCashOut: 0 }, cumulativeCashFlowBeforePfDraw: 399.5 },
      ],
    } };
  const financingBasis = { schemaVersion: "report-financing-inputs-v1", sectionRunIds: {
    fundingStructure: run.calculationRunId, useOfFunds: run.calculationRunId, financialTerms: null } };
  const timingBasis = { schemaVersion: "report-timing-inputs-v1", sectionRunIds: {
    projectSchedule: run.calculationRunId, salesPaymentSchedule: run.calculationRunId, financialStructureDiagram: run.calculationRunId } };
  const detail = { ...metadata, report_markdown: "# 저장 당시 원본 표시 · 600.5원",
    report_display_markdown: "# 저장된 현금흐름 · 1,000원\n자금사용 총사업비 예산: 601\n금융조건: 미확인 — PF 계산 미선택\n사업 일정: 2020-05-01\n분양수금: 분석용 결과 — 추정 포함",
    report: { cashFlowCalculationSnapshot: snapshot, financingBasis, timingBasis,
    sections: {
      summaryCashFlow: { summary: snapshot.resultSnapshot.summary },
      fundingStructure: { "단위": "KRW", "조달 입력": [{ "항목": "자기자본", "금액": 601 }] },
      salesPaymentSchedule: { "계산 기록": run.calculationRunId, "상태": "분석용 결과 — 추정 포함",
        "저장된 수금 결과": [{ contract: 123, interim: 0, balance: 0 }, { contract: 0, interim: 677, balance: 200 }] },
    } } };
  const calculationSnapshots = { feasibility: { calculationRunId: "saved-feasibility-original",
    inputSnapshot: { total_revenue: 2800.5 }, resultSnapshot: { total_revenue: 2800.5 } } };
  const reconciliation = { schemaVersion: "report-input-reconciliation-v1", summary: "입력 차이 1개 · 추가 확인 1개",
    limitation: "저장 입력의 대조이며 전체 정합성 승인은 아닙니다.", rows: [{ key: "total_revenue", label: "총매출 입력",
      status: "different", missingCount: 1, values: [
        { slot: "feasibility", label: "사업성 요약", calculationRunId: "saved-feasibility-original", value: 2800.5,
          unit: "KRW", currency: "KRW", unitSource: "engine_contract_krw", status: "present" },
        { slot: "pf", label: "PF 지표", calculationRunId: "saved-pf", value: -1234.5,
          unit: "KRW", currency: "KRW", unitSource: "captured", status: "present" },
        { slot: "returns", label: "수익률", calculationRunId: "missing-input", value: null,
          unit: "KRW", currency: "KRW", unitSource: "captured", status: "missing" },
      ] }], sameFamilyChecks: [{ label: "상환순서 / 회수", status: "different", leftRunId: "waterfall", rightRunId: "recovery" }] };
  const additionalDetail = { ...metadata, report_markdown: "# 저장된 사업성 · 2800.5원", report_display_markdown: "# 저장된 사업성 · 2,801원",
    report: { calculationSnapshots, calculationReconciliation: reconciliation,
    financingBasis: { schemaVersion: "report-financing-inputs-v1", sectionRunIds: { fundingStructure: null, useOfFunds: null, financialTerms: null } },
    timingBasis: { schemaVersion: "report-timing-inputs-v1", sectionRunIds: { projectSchedule: null, salesPaymentSchedule: null, financialStructureDiagram: null } } } };
  const permitRunId = "saved-permit-comparison";
  const permitSummary = {
    firstOperatingShortfallDate: null, peakOperatingShortfall: 0, endingOperatingCash: 1_000,
    totalOperatingDrawn: 20_000, totalDrawn: 20_000, totalInterestAccrued: 320,
    peakMaturityShortfall: null, pendingOperatingMovementCount: 0, pendingOperatingDrawCount: 1,
  };
  const permitDetail = { ...metadata, report_display_markdown: "# 인허가 지연과 자금 부족 비교",
    report: { calculationSnapshots: { permit_schedule: { calculationRunId: permitRunId, inputSnapshot: {
      assumptions: { tranches: [{ trancheId: "선순위", draws: [{ date: "2024-03-12", amount: 1_234 }] }] },
      permitScheduleSelection: { operatingDraws: [{ trancheId: "선순위", drawDate: "2024-03-12", shiftWithPermit: false }] },
    }, resultSnapshot: {
      permitScheduleReview: { baselinePermitDate: "2024-02-28", revisedPermitDate: "2024-03-04", delayDays: 5,
        asOfDate: "2024-03-10", movedPayments: [], movedDraws: [],
        baseline: { summary: permitSummary, operatingLedger: [], draws: [] },
        revised: { summary: { ...permitSummary, firstOperatingShortfallDate: "2024-03-01", peakOperatingShortfall: 34_000 },
          operatingLedger: [], draws: [] },
      },
    } } } } };
  const activeDetail = permit ? permitDetail : additional ? additionalDetail : detail;
  await page.route("**/api/backend/**", async (route) => {
    const path = new URL(route.request().url()).pathname.replace(/\/$/, "");
    let body: unknown = {};
    if (path.endsWith("/auth/me")) body = { authenticated: true,
      user: { userId: "reviewer", role: "admin", status: "active", tenantId: "synthetic" },
      session: { userId: "reviewer", tenantId: "synthetic" }, permissions: ["project:read", "report:export"] };
    else if (path.endsWith("/workspace/context")) body = { projectId: "basis", projectMemory: { projectName: "합성 검토" }, pageData: {} };
    else if (path.endsWith("/report-templates")) body = { templates: [] };
    else if (path.endsWith("/orchestrations")) body = [];
    else if (path.endsWith("/deal-state-records")) body = { records: [] };
    else if (path.endsWith("/cash-flow/comparison")) body = { availableRuns: [run], selection: null, comparisonHash: "c".repeat(64), comparison: null };
    else if (path.endsWith("/reports/calculation-bases")) body = { records: [
      ...(permit && new URL(route.request().url()).searchParams.get("permit_run_id") === permitRunId
        ? [{ slot: "permit_schedule", calculationRunId: permitRunId, eligible: true,
          reviewReason: "기존 인허가 일정 검토", inputHash: "a".repeat(64), resultHash: "e".repeat(64) }] : []),
      { slot: "feasibility", calculationRunId: "saved-feasibility-original", createdAt: "2026-10-14", eligible: true,
        inputHash: "d".repeat(64), resultHash: "e".repeat(64) },
      { slot: "pf", calculationRunId: "legacy-pf", eligible: false, issue: "실행 입력 미보관" },
    ] };
    else if (path.endsWith("/reports/generate")) {
      posts.push(route.request().postDataJSON());
      if (failure) return route.fulfill({ status: failure, json: { detail: "계산 기록을 다시 확인해 주세요." } });
      hasReport = true; body = activeDetail;
    } else if (path.endsWith("/exports")) {
      if (permit) {
        expect(path.endsWith("/reports/frozen-pf/exports")).toBe(true);
        expect(route.request().postDataJSON()).toEqual({ format: "xlsx" });
      }
      body = { export_id: permit ? "xlsx-export" : "json-export" };
    }
    else if (path.endsWith("/download")) {
      if (permit) {
        expect(path.endsWith("/reports/frozen-pf/exports/xlsx-export/download")).toBe(true);
        return route.fulfill({ status: 200, body: "검증용 Excel 응답",
          contentType: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" });
      }
      body = { report: activeDetail.report };
    }
    else if (path.endsWith("/reports/frozen-pf")) body = activeDetail;
    else if (path.endsWith("/reports")) body = hasReport ? [metadata] : [];
    else if (path.endsWith("/projects/basis")) body = { project: { name: "현재 수정된 프로젝트" }, feasibility_input: { total_revenue: 99999 } };
    await route.fulfill({ status: 200, json: body });
  });
  await page.goto(permit ? `/project/basis/report?permitRunId=${permitRunId}#pf-calculation-basis` : "/project/basis/report",
    { waitUntil: "domcontentloaded" });
  const panel = page.getByRole("region", { name: "저장된 비교와 검토 초안", exact: true });
  const selector = panel.getByLabel("보고서에 넣을 현금흐름 계산");
  await expect(selector).toBeEnabled({ timeout: 60_000 });
  return { panel, selector, posts, snapshot, calculationSnapshots };
}

test("linked permit run is selected and the saved report supplies its Excel", async ({ page }) => {
  const { panel, posts } = await fixture(page, 0, false, true);
  await panel.getByRole("button", { name: "사업성·PF·시나리오 계산 불러오기", exact: true }).click();
  await expect(panel.getByLabel("보고서에 넣을 인허가 지연 비교")).toHaveValue("saved-permit-comparison");
  await panel.getByRole("button", { name: "선택 계산으로 PF 초안 생성" }).click();
  const comparison = panel.getByRole("region", { name: "인허가 일정 비교 결과" });
  await expect(comparison).toContainText("34,000원");
  await expect(comparison).toContainText("2024-03-01");
  const fixed = comparison.getByRole("region", { name: "분석 기준일 이후 고정 인출" });
  await expect(fixed).toContainText("2024-03-12");
  await expect(fixed).toContainText("요청 1,234원");
  await expect(fixed).toContainText("기준안·변경안 모두 미계산");
  expect(posts).toEqual([{ calculationBases: { permit_schedule: { calculationRunId: "saved-permit-comparison",
    inputHash: "a".repeat(64), resultHash: "e".repeat(64) } } }]);
  await page.reload({ waitUntil: "domcontentloaded" });
  await expect(comparison).toContainText("34,000원");
  await expect(fixed).toContainText("요청 1,234원");
  const pending = page.waitForEvent("download");
  await panel.getByRole("button", { name: "인허가 지연 비교 Excel 다운로드" }).click();
  expect((await pending).suggestedFilename()).toBe("pf-calculation-review.xlsx");
});

test("additional calculation alone is selected, saved, reopened and downloaded with its own input", async ({ page }) => {
  const { panel, posts, calculationSnapshots } = await fixture(page, 0, true);
  await panel.getByRole("button", { name: "사업성·PF·시나리오 계산 불러오기", exact: true }).click();
  const selector = panel.getByLabel("보고서에 넣을 사업성 요약", { exact: true });
  await expect(panel.getByLabel("보고서에 넣을 PF 지표", { exact: true }).locator('option[value="legacy-pf"]')).toHaveJSProperty("disabled", true);
  await selector.selectOption("saved-feasibility-original");
  await panel.getByRole("button", { name: "선택 계산으로 PF 초안 생성", exact: true }).click();
  const saved = page.locator('[aria-label="PF 초안에 고정된 추가 계산"]');
  await expect(saved).toContainText("saved-feasibility-original");
  expect(posts).toEqual([{ calculationBases: { feasibility: { calculationRunId: "saved-feasibility-original",
    inputHash: "d".repeat(64), resultHash: "e".repeat(64) } } }]);
  await selector.selectOption("");
  await expect(saved).toContainText("saved-feasibility-original");
  await page.reload({ waitUntil: "domcontentloaded" });
  await expect(saved).toContainText("미선택 항목은 미확인");
  const reconciliationPanel = page.getByRole("region", { name: "저장 보고서의 입력 대사", exact: true });
  await expect(reconciliationPanel).toContainText("2,801 원");
  await expect(reconciliationPanel).toContainText("-1,235 원");
  await expect(reconciliationPanel).not.toContainText(".5");
  await expect(reconciliationPanel).toContainText("미기록");
  await expect(reconciliationPanel).not.toContainText("99,999");
  await expect(reconciliationPanel).toContainText("상환순서 / 회수");
  const funding = page.getByRole("region", { name: "저장 보고서의 자금·금융조건 기준", exact: true });
  await expect(funding.getByText("금융조건: 미확인 — 해당 계산 미선택", { exact: true })).toBeVisible();
  await expect(funding.getByText("자금조달: 미확인 — 해당 계산 미선택", { exact: true })).toBeVisible();
  await expect(page.getByRole("region", { name: "저장 보고서의 일정·수금·구조 기준", exact: true })).toContainText("미확인 — 현금흐름 계산 미선택");
  await page.getByText("Markdown 원문 보기", { exact: true }).click();
  await expect(page.locator("pre")).toContainText("2,801원");
  await expect(page.locator("pre")).not.toContainText("2800.5");
  const waiting = page.waitForEvent("download");
  await saved.getByRole("button", { name: "입력·결과 JSON 다운로드" }).click();
  const stream = await (await waiting).createReadStream();
  const chunks: Buffer[] = [];
  for await (const chunk of stream!) chunks.push(Buffer.from(chunk));
  expect(JSON.parse(Buffer.concat(chunks).toString()).report.calculationSnapshots).toEqual(calculationSnapshots);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
});

test("additional calculation conflict preserves all choices for retry", async ({ page }) => {
  const { panel, selector: cf, posts } = await fixture(page, 409, true);
  await cf.selectOption("saved-cash-flow-original");
  await panel.getByRole("button", { name: "사업성·PF·시나리오 계산 불러오기", exact: true }).click();
  const selector = panel.getByLabel("보고서에 넣을 사업성 요약", { exact: true });
  await selector.selectOption("saved-feasibility-original");
  await panel.getByRole("button", { name: "선택 계산으로 PF 초안 생성", exact: true }).click();
  await expect(panel.getByRole("alert")).toBeVisible();
  await expect(selector).toHaveValue("saved-feasibility-original");
  await expect(cf).toHaveValue("saved-cash-flow-original");
  expect(posts).toHaveLength(1);
  expect(posts[0]).toHaveProperty("cashFlowBasis");
  expect(posts[0]).toHaveProperty("calculationBases");
});

test("selected calculation is sent as references, saved, reopened and downloaded consistently", async ({ page }) => {
  const { panel, selector, posts, snapshot } = await fixture(page);
  const create = panel.getByRole("button", { name: "선택 계산으로 PF 초안 생성", exact: true });
  await expect(create).toBeDisabled();
  await selector.selectOption("saved-cash-flow-original");
  await create.click();
  const saved = page.locator('[aria-label="PF 초안에 고정된 현금흐름"]');
  await expect(saved).toContainText("saved-cash-flow-original");
  await expect(saved).toContainText("1,000원");
  await expect(saved).not.toContainText("99,999");
  expect(posts).toEqual([{ cashFlowBasis: { calculationRunId: "saved-cash-flow-original", inputHash: "a".repeat(64), resultHash: "b".repeat(64) } }]);
  await page.reload({ waitUntil: "domcontentloaded" });
  await expect(saved).toContainText("1,000원");
  await expect(saved).toContainText("요약 현금흐름표·자금조달·자금사용 절의 기준");
  const preview = page.getByRole("region", { name: "보고서 미리보기", exact: true });
  await expect(preview).toContainText("검토 초안");
  await expect(preview).toContainText("saved-cash-flow-original");
  await expect(preview).toContainText("1,000원");
  await expect(preview).not.toContainText("99,999");
  await expect(preview.getByRole("figure", { name: "현금흐름 추이" })).toBeVisible();
  await expect(preview.locator("pre")).toBeHidden();
  await preview.getByText("현금흐름 표", { exact: false }).click();
  const cashTable = preview.getByRole("table", { name: "기간별 현금흐름" });
  await expect(cashTable.getByRole("row", { name: /2026-01/ })).toContainText("601원");
  await preview.getByText("자금조달 구조", { exact: true }).click();
  await expect(preview.getByRole("table", { name: "조달 입력" }).getByRole("row", { name: /자기자본/ })).toContainText("601원");
  await preview.getByText("분양대금 납입 일정", { exact: false }).click();
  const collections = preview.getByRole("table", { name: "기간별 저장 분양 수금" });
  await expect(collections.getByRole("columnheader", { name: "중도금" })).toBeVisible();
  await expect(collections.getByRole("row", { name: /2026-02/ })).toContainText("677원");
  await preview.getByText("Markdown 원문 보기", { exact: true }).click();
  await expect(preview.locator("pre")).toBeVisible();
  const funding = page.getByRole("region", { name: "저장 보고서의 자금·금융조건 기준", exact: true });
  await expect(funding.getByText("자금조달: saved-cash-flow-original", { exact: true })).toBeVisible();
  await expect(funding.getByText("자금사용: saved-cash-flow-original", { exact: true })).toBeVisible();
  await expect(funding).toContainText("금융조건: 미확인");
  await expect(page.locator("pre")).toContainText("자금사용 총사업비 예산: 601");
  await expect(page.locator("pre")).not.toContainText("600.5");
  const timing = page.getByRole("region", { name: "저장 보고서의 일정·수금·구조 기준", exact: true });
  await expect(timing.getByText("사업 일정: saved-cash-flow-original", { exact: true })).toBeVisible();
  await expect(timing.getByText("분양수금: saved-cash-flow-original", { exact: true })).toBeVisible();
  await expect(page.locator("pre")).toContainText("2020-05-01");
  const waiting = page.waitForEvent("download");
  await saved.getByRole("button", { name: "입력·결과 JSON 다운로드" }).click();
  const download = await waiting;
  const stream = await download.createReadStream();
  const chunks: Buffer[] = [];
  for await (const chunk of stream!) chunks.push(Buffer.from(chunk));
  expect(JSON.parse(Buffer.concat(chunks).toString()).report.cashFlowCalculationSnapshot).toEqual(snapshot);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
});

for (const status of [403, 409, 503]) {
  test(`creation failure ${status} preserves the selected calculation`, async ({ page }) => {
    const { panel, selector, posts } = await fixture(page, status);
    await selector.selectOption("saved-cash-flow-original");
    await panel.getByRole("button", { name: "선택 계산으로 PF 초안 생성", exact: true }).click();
    await expect(panel.getByRole("alert")).toBeVisible();
    await expect(selector).toHaveValue("saved-cash-flow-original");
    await expect(panel.getByRole("button", { name: "선택 계산으로 PF 초안 생성", exact: true })).toBeEnabled();
    expect(posts).toHaveLength(1);
    await expect(page.locator('[aria-label="PF 초안에 고정된 현금흐름"]')).toHaveCount(0);
  });
}

test("duplicate creation is blocked and a response after navigation is ignored", async ({ page }) => {
  const { panel, selector, posts } = await fixture(page);
  let release!: () => void;
  const pending = new Promise<void>((resolve) => { release = resolve; });
  await page.route("**/reports/generate", async (route) => {
    await pending;
    try { await route.fallback(); } catch { /* navigation aborted this request */ }
  });
  await selector.selectOption("saved-cash-flow-original");
  const create = panel.getByRole("button", { name: "선택 계산으로 PF 초안 생성", exact: true });
  await create.click();
  await expect(create).toBeDisabled();
  await expect(selector).toBeDisabled();
  await page.goto("/project/other/report", { waitUntil: "domcontentloaded" });
  release();
  await expect(page).toHaveURL(/\/project\/other\/report/);
  await expect(page.locator('[aria-label="PF 초안에 고정된 현금흐름"]')).toHaveCount(0);
  expect(posts.length).toBeLessThanOrEqual(1);
});

test("PF funding draft is bound to the report's cash flow, reopened and downloaded", async ({ page }) => {
  const { panel, selector, snapshot } = await fixture(page);
  const singleDraw = { status: "covered_through_maturity", drawMonth: "2026-01", principalWon: 500, minimumCashWon: 0,
    drawCount: 1, totalFinancingCostWon: 20, firstShortfallMonth: "2026-01", minimumProjectedCashWon: 0, firstUncoveredMonth: null,
    endingOutstandingPrincipalWon: 0, maturityShortfallWon: 0,
    monthly: [{ month: "2026-01", monthIndex: 9, sourceCell: "S240", baseClosingCashWon: -500,
      drawWon: 500, interestWon: 0, feeWon: 0, principalRepaidWon: 0, projectedClosingCashWon: 0 }] };
  const paymentPlan = {
    calculationRunId: "sizing-saved-9",
    inputSnapshot: { parentCalculationRunId: snapshot.calculationRunId, stage: "main_pf", basisMode: "supplemental" },
    resultSnapshot: {
      sizing: singleDraw,
      comparison: { cashBasis: "saved_available_operating_cash", reserve: { requiredReserveWon: 0 },
        singleDraw, stagedDraw: { ...singleDraw, principalWon: 490, drawCount: 2, totalFinancingCostWon: 10 } },
      costUses: { categoryTotalsWon: { essential: 1000, unclassified: 100 },
        items: [{ category: "essential", label: "토지비", grossPaymentsWon: 1000 }] },
      baseline: { recordedPlanMinCashWon: -500, archivedPfDrawWon: 0 },
      termSheet: { title: "본PF 추가 대출 거래조건서 초안",
        rows: [{ label: "추가 대출 필요액", value: "500원" }],
        notes: ["분석용 초안입니다."], pendingClauses: ["인출 선행조건 확인"] },
    },
  };
  let created = false;
  await page.route("**/api/backend/projects/basis/pf-liquidity-sizing**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.pathname.endsWith("/sizing-saved-9/report")) {
      expect(request.postDataJSON()).toEqual({ sourceReportId: "frozen-pf" });
      return route.fulfill({ json: { report_id: "frozen-pf" } });
    }
    if (request.method() === "POST") {
      expect(request.postDataJSON()).toEqual({ anchorCalculationRunId: snapshot.calculationRunId, stage: "main_pf",
        basisMode: "supplemental", minimumCashWon: 0, annualInterestRatePct: null, upfrontFeeRatePct: null,
        availableFromMonth: null, maturityMonth: "2026-02", compareDrawStrategies: true,
        useSourceTerms: true, reservePercentOfEssentialCost: null, scheduledPrincipalWon: null });
      created = true;
      return route.fulfill({ json: paymentPlan });
    }
    if (url.pathname.endsWith("/download")) {
      expect(url.pathname.endsWith("/sizing-saved-9/download")).toBe(true);
      expect(url.searchParams.get("format")).toBe("xlsx");
      return route.fulfill({ body: "formula-review-workbook",
        contentType: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" });
    }
    expect(url.searchParams.get("anchor_calculation_run_id")).toBe(snapshot.calculationRunId);
    return route.fulfill({ json: { records: created ? [{ calculationRunId: paymentPlan.calculationRunId,
      stage: "main_pf", drawMonth: "2026-01", principalWon: 500 }] : [] } });
  });
  await page.route("**/api/backend/projects/basis/calculation-runs/sizing-saved-9", (route) => route.fulfill({ json: paymentPlan }));

  await selector.selectOption(snapshot.calculationRunId);
  await panel.getByRole("button", { name: "선택 계산으로 PF 초안 생성" }).click();
  const section = page.locator("details").filter({ has: page.getByText("PF 실행월·필요액 산정과 Term Sheet 초안", { exact: true }) }).first();
  await section.locator(":scope > summary").click();
  await section.getByLabel("가정 만기월").fill("2026-02");
  await section.getByRole("button", { name: "계산하고 분석 초안 저장" }).click();
  await expect(section.getByRole("heading", { name: paymentPlan.resultSnapshot.termSheet.title })).toBeVisible();
  await expect(section.getByText("조달안 적용 후 최저잔액 · M9 · 2026-01", { exact: true })).toBeVisible();
  await expect(section.getByRole("link", { name: "저장한 PF 보고서 열기" })).toBeVisible();
  await expect(section.getByRole("region", { name: "일시·분할 인출 비교" })).toContainText("490원");
  await section.getByText("필수 사업비와 분류 근거", { exact: true }).click();
  await expect(section.getByText("필수 사업비 · 토지비 · 1,000원", { exact: true })).toBeVisible();
  await page.reload({ waitUntil: "domcontentloaded" });
  await section.locator(":scope > summary").click();
  await section.getByLabel("저장 초안 다시 열기").selectOption(paymentPlan.calculationRunId);
  await section.getByText("거래조건서 미리보기", { exact: true }).click();
  await expect(section.getByText("추가 대출 필요액", { exact: true })).toBeVisible();
  const download = page.waitForEvent("download");
  await section.getByRole("button", { name: "월별 수식 Excel" }).click();
  expect((await download).suggestedFilename()).toBe("본PF 조달 검토 초안.xlsx");
});
