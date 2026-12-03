import { expect, test, type Page } from "@playwright/test";

const projectId = "chief-loop-sample";
const podKeys = ["land_legal", "market_product", "cost_schedule", "feasibility_cashflow", "pf_credit", "public_policy"];
const material = {
  itemId: "source_documents_missing", category: "intake", description: "사업 원본을 확인해 주세요.",
  purpose: "분석의 원본 출처 확인", severity: "blocking", requiredFor: ["all_pods"],
  acceptableSources: ["사업계획서"], action: "provide_material",
};
const receipt = (index: number) => (index + 1).toString(16).padStart(64, "0");

function result(revision: string, index: number, status = "stable", canContinue = false) {
  return {
    schemaVersion: "realytics-chief-pod-preflight-v1", projectId, workflowTrack: "development",
    inputRevision: revision, analysisOnly: true,
    receiptId: receipt(index), resumeState: { checkpoint: index, privateValue: "synthetic-private-review" },
    pods: podKeys.map((podKey) => ({
      podKey, status: "checked", executionStatus: status === "retry_needed" && podKey === "land_legal" ? "failed" : "completed",
      checks: [], agentExecutions: [],
    })),
    publicLookups: status === "retry_needed"
      ? [{ key: "parcels", label: "필지 조회", status: "failed", message: "공공 조회 연결을 완료하지 못했습니다." }] : [],
    materialRequests: status === "stable" ? [] : [material],
    reviewLoop: {
      status, stopReason: canContinue ? "time_budget" : status === "limit_reached" ? "execution_limit" : status === "retry_needed" ? "agent_error" : "fixed_point",
      rounds: 1, executedCount: 1, reusedCount: 5, canContinue,
      pendingPodKeys: status === "limit_reached" ? ["pf_credit"] : [], agents: [],
    },
  };
}

async function mockLoop(page: Page, response: (index: number, revision: string) => { status?: number; body?: unknown }) {
  const state = {
    revision: "1".repeat(64),
    user: "analyst-a",
    tenant: "tenant-a",
    canAnalyze: true,
    bodies: [] as Array<Record<string, unknown>>,
    formalRuns: 0,
  };
  await page.route("**/api/backend/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/auth/me")) return route.fulfill({ json: {
      authenticated: true, user: { userId: state.user, tenantId: state.tenant, role: state.canAnalyze ? "analyst" : "viewer" },
      permissions: ["project:read", ...(state.canAnalyze ? ["project:analyze"] : [])],
    } });
    if (path.endsWith("/workspace/context")) return route.fulfill({ json: {
      projectId, projectMemory: { projectName: "합성 반복 검토" },
      pageData: { landLedger: { parcels: [], summary: { parcelCount: 0, pnuCount: 0 } } },
    } });
    if (path.endsWith("/chief-orchestration/plan")) return route.fulfill({ json: {
      schemaVersion: "realytics-chief-deal-orchestration-v1", projectId, preflightInputRevision: state.revision,
      agentPods: [], podRuns: podKeys.map((podKey) => ({ podKey, status: "planned", progressPercent: 0 })),
      sharedDealStateGraph: { missingInputRegister: [] },
      taskGraph: { workflowTrack: "development", recommendedRunOrder: podKeys },
    } });
    if (path.endsWith("/chief-orchestration/approval-readiness")) return route.fulfill({ json: {
      schemaVersion: "realytics-deal-state-approval-readiness-v1", projectId, readable: true, assessmentStatus: "unassessed",
    } });
    if (path.endsWith("/chief-orchestration/preflight")) {
      const index = state.bodies.length;
      state.bodies.push(route.request().postDataJSON() as Record<string, unknown>);
      const next = response(index, state.revision);
      return route.fulfill({ status: next.status ?? 200, json: next.body ?? result(state.revision, index) });
    }
    if (path.endsWith("/chief-orchestration/run-all-pods")) state.formalRuns += 1;
    return route.fulfill({ json: {} });
  });
  await page.goto("/project/" + projectId + "/chief-orchestration?track=development", { waitUntil: "domcontentloaded" });
  return state;
}

test("collection progress shows matched parcels and remaining private evidence", async ({ page }) => {
  await mockLoop(page, (index, revision) => ({ body: { ...result(revision, index), publicLookups: [
    { key: "land_use_planning", label: "용도지역·토지이용계획", status: "deferred", checkedCount: 2, requestedCount: 3,
      message: "남은 필지의 공개 조회를 이어서 확인합니다." },
    { key: "market", label: "국토교통부 실거래가", status: "empty", message: "조회 기간의 거래를 확인하지 못했습니다." },
  ] } }));
  await page.getByRole("button", { name: "사전 검토 실행", exact: true }).click();
  await page.getByText(/사전 검토 결과 · 6개 영역/).click();
  await expect(page.getByText("용도지역·토지이용계획 · 2/3필지 · 남은 필지의 공개 조회를 이어서 확인합니다.")).toBeVisible();
  await expect(page.getByText("국토교통부 실거래가 · 조회 기간의 거래를 확인하지 못했습니다.")).toBeVisible();
  await expect(page.getByText("공개 근거는 이번 분석에서만 사용합니다. 공사 견적·대출 약정·최종 승인 자료는 원본 확인이 필요합니다.")).toBeVisible();
});

test("automatically recovered evidence, Pod retry and user document review stay distinct", async ({ page }) => {
  const workbook = {
    status: "replayed", sourceBasis: "captured_workbook_cash_flow", analysisOnly: true, reportEligible: false,
    periodKind: "calendar_monthly", calendarStart: "2025-03", periodCount: 185,
    businessDeclaredTotals: { total_revenue: 235_000_000_000, total_cost: 196_000_000_000 },
    operatingReceiptsKrw: 240_637_734_065, operatingPaymentsKrw: 216_932_077_902,
    peakUnfinancedOperatingRequirementKrw: 96_126_379_942, peakPeriod: "2025-12",
    sourceDocument: { originalFileName: "상봉 일반분양 사업수지.xlsx", originalFileHash: "d".repeat(64) },
    requestHash: "e".repeat(64), resultHash: "f".repeat(64),
  };
  const publicRequest = {
    ...material, itemId: "regulation_data_missing", description: "용도지역 공개 근거를 이어서 확인합니다.",
    requiredFor: ["land_legal"], nextActor: "pod", lookupStatus: "failed",
  };
  const userRequest = {
    ...material, itemId: "pf_structure_missing", description: "대출조건이 기록된 원본을 대조해 주세요.",
    requiredFor: ["pf_credit"], nextActor: "user", action: "review_document",
    sourceLocators: [{ documentName: "대출 조건.xlsx", sheetName: "약정", cellRange: "B7:D12" }],
  };
  const state = await mockLoop(page, (index, revision) => {
    const base = result(revision, index, "retry_needed");
    return { body: {
      ...base,
      pods: base.pods.map((pod) => ({
        ...pod,
        ...(["feasibility_cashflow", "pf_credit"].includes(pod.podKey) ? { sourceCashFlowReview: workbook } : {}),
        ...(pod.podKey === "feasibility_cashflow" ? { marketPriceBenchmarkReview: {
          schemaVersion: "realytics-preflight-market-price-benchmark-v1", sourceAgent: "MarketProductDepthAgent",
          status: "available", analysisOnly: true, reportEligible: false, asOfDate: "2026-11-01",
          subjects: [{
            productType: "apartment", productName: "공동주택 84", areaBasis: "exclusive", areaSqm: 84,
            baseDate: "2026-11-01", referencePrices: [
              { kind: "transactions", count: 2, medianPerPy: 31_235_500, sourceLocators: [{ archiveId: "a".repeat(64), pageNumber: 3 }] },
            ],
          }],
        } } : {}),
        ...(pod.podKey === "pf_credit" ? { sourceCashFlowFundingReview: {
          status: "review_required", comparisonBasis: "captured_workbook_plan_limit_vs_peak_before_all_financing",
          analysisOnly: true, reportEligible: false, sourceResultHash: index === 0 ? workbook.resultHash : "0".repeat(64),
          workbookPlannedPfLimitKrw: 80_000_000_000, peakLessWorkbookPlannedPfLimitKrw: 16_126_379_942,
          scheduledPfDrawKrw: 76_000_000_000, scheduledPrincipalRepaymentKrw: 76_000_000_000,
          scheduledEquityContributionKrw: 20_000_000_000,
          unconfirmedItems: ["실제 대출 한도·금리·수수료·만기·상환순위"],
        } } : {}),
      })),
      materialRequests: index === 0 ? [publicRequest, userRequest] : [{ ...publicRequest, nextActor: "user" }, userRequest],
      reviewLoop: {
        ...base.reviewLoop,
        stopReason: "public_lookup_error", canRunAvailablePods: true, canRetryFailed: index === 0,
      },
      publicLookups: [
        { key: "market", status: "checked", label: "국토교통부 실거래가", message: "유형별 거래를 확인했습니다.",
          comparisonBasis: "registered_workbook", comparisonScope: "district", previewOnly: true, checkedCount: 1, requestedCount: 2,
          segmentResults: [{ assetType: "apartment", status: "checked", resultCount: 3 },
            { assetType: "commercial", status: "empty", resultCount: 0 }] },
        { key: "land_use_planning", status: "failed", label: "용도지역·토지이용계획", message: "공개자료 조회가 지연됐습니다." },
      ],
      handoffs: [
        { handoffType: "preflight_agent_result", status: "accepted",
          payload: { analysisOnly: true, fromPod: "feasibility_cashflow", toPod: "pf_credit" } },
        { handoffType: "pod_preflight_evidence", status: "accepted",
          payload: { analysisOnly: true, fromPod: "land_legal", toPod: "pf_credit" } },
      ],
    } };
  });
  await page.getByRole("button", { name: "사전 검토 실행", exact: true }).click();
  const outcome = page.getByRole("region", { name: "자동 검토 결과", exact: true });
  const cashflow = outcome.getByRole("region", { name: "원본 사업수지 현금흐름", exact: true });
  await expect(cashflow).toHaveCount(1);
  await expect(cashflow).toContainText("상봉 일반분양 사업수지.xlsx · 기준월 2025-03 · 185개월");
  await expect(cashflow).toContainText("235,000,000,000원");
  await expect(cashflow).toContainText("240,637,734,065원");
  await expect(cashflow).toContainText("96,126,379,942원");
  await expect(cashflow).toContainText("부족 시점 2025-12");
  await expect(cashflow).toContainText("사전 분석용");
  const funding = outcome.getByRole("region", { name: "원본 PF 계획 대조", exact: true });
  await expect(funding).toContainText("80,000,000,000원");
  await expect(funding).toContainText("16,126,379,942원");
  await expect(funding.getByRole("list", { name: "정식 심사에서 확인할 조달 조건" })).toContainText("실제 대출 한도·금리·수수료·만기·상환순위");
  await expect(cashflow.getByRole("link", { name: "원본 문서 검토" }))
    .toHaveAttribute("href", "/project/" + projectId + "/documents/review?track=development");
  const price = outcome.getByRole("region", { name: "사업성 검토에 전달된 시장 가격 근거" });
  await expect(price).toContainText("공동주택 84 · 전용 84㎡");
  await expect(price).toContainText("신고 실거래가 · 2건 · 평당 31,235,500원");
  await expect(price.getByRole("link", { name: "근거 3쪽" })).toHaveAttribute("href",
    "/project/" + projectId + "/documents/review?track=development&archiveId=" + "a".repeat(64));
  await expect(outcome.getByText("보관 Excel의 상품 유형 기준 · 시군구·유형별 참고 조회")).toBeVisible();
  await expect(outcome.getByText("국토교통부 실거래가 · 1/2개 유형 · 유형별 거래를 확인했습니다.", { exact: true })).toBeVisible();
  await expect(outcome.getByText("아파트 · 조회 확인 3건", { exact: true })).toBeVisible();
  await expect(outcome.getByText("상업·업무시설 · 조회 결과 없음", { exact: true })).toBeVisible();
  await outcome.getByText("검토 영역 간 결과 전달 1건", { exact: true }).click();
  await expect(outcome.getByText("사업성·현금흐름 → PF·금융구조 · 검토에 전달")).toBeVisible();
  await expect(outcome.getByRole("region", { name: "Pod가 이어서 확인할 항목" })).toContainText(publicRequest.description);
  const next = page.getByRole("region", { name: "다음 할 일", exact: true });
  await expect(next.getByText(publicRequest.description)).toHaveCount(0);
  await next.getByText("검토할 항목 1건", { exact: true }).click();
  await expect(next.getByText(userRequest.description, { exact: true })).toBeVisible();
  await expect(next.getByText("대출 조건.xlsx · 약정 · B7:D12", { exact: true })).toBeVisible();
  await next.getByRole("button", { name: "실패한 공개자료 조회 다시 시도", exact: true }).click();
  await expect(next.getByRole("heading", { name: "필지와 토지 근거 확인" })).toBeVisible();
  await expect(funding).toHaveCount(0);
  await expect(next.getByRole("button", { name: "실패한 공개자료 조회 다시 시도", exact: true })).toHaveCount(0);
  expect(state.bodies[1]).toMatchObject({ workflowTrack: "development", retryFailed: true, previousReview: { receiptId: receipt(0) } });
  expect(state.formalRuns).toBe(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
});

test("failed preparation does not enable analysis and explicit retry restarts the failed request", async ({ page }) => {
  const state = await mockLoop(page, (index) => index === 0 ? { status: 503, body: { detail: "unavailable" } } : {});
  await page.getByRole("button", { name: "사전 검토 실행", exact: true }).click();
  await expect(page.getByRole("heading", { name: "자동 확인을 완료하지 못했습니다" })).toBeVisible();
  await expect(page.getByRole("button", { name: /분석 시작|분석 다시 실행/ })).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "심사 자료 올리기" })).toHaveCount(0);
  expect(state.formalRuns).toBe(0);
  await page.getByRole("button", { name: "사전 검토 다시 실행", exact: true }).click();
  await expect(page.getByRole("button", { name: "분석 시작", exact: true })).toBeVisible();
  expect(state.bodies).toEqual([{ workflowTrack: "development" }, { workflowTrack: "development" }]);
});

test("known internal follow-up copy is localized without changing the preflight receipt", async ({ page }) => {
  const internalDescription = "Run Evidence Graph/source locator enrichment or attach locator-backed evidence.";
  const userDescription = "원본 문서의 페이지·표·셀 위치와 연결된 근거를 확인해 주세요.";
  const sourceSpecificDescription = "Additional source-specific check remains unresolved.";
  const requests = [
    { ...material, itemId: "cost_assumption_missing", description: internalDescription, severity: "high", requiredFor: ["cost_schedule"] },
    { ...material, itemId: "schedule_missing", description: "사업 일정은 사용자가 확인해야 합니다.", severity: "high", requiredFor: ["cost_schedule"] },
    { ...material, itemId: "source_specific_follow_up", description: sourceSpecificDescription, severity: "high", requiredFor: ["cost_schedule"] },
  ];
  const originalResumeState = { materialRequests: requests, checkpoint: 0, privateValue: "synthetic-private-review" };
  const state = await mockLoop(page, (index, revision) => ({ body: {
    ...result(revision, index, "needs_material"),
    materialRequests: requests,
    resumeState: originalResumeState,
  } }));
  await page.getByRole("button", { name: "사전 검토 실행", exact: true }).click();
  await expect(page.getByText("사전 검토 결과 · 6개 영역 · 제출·확인 항목 3건")).toBeVisible();
  const next = page.getByRole("region", { name: "다음 할 일" });
  await next.getByText("필요한 자료 2건", { exact: true }).click();
  await expect(next.getByText(userDescription, { exact: true })).toBeVisible();
  await expect(next.getByText("사업 일정은 사용자가 확인해야 합니다.", { exact: true })).toBeVisible();
  await next.getByText("필요한 자료 1건", { exact: true }).click();
  await expect(next.getByText(sourceSpecificDescription, { exact: true })).toBeVisible();
  await expect(page.getByText(internalDescription, { exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: /^공사비·일정/ }).click();
  const drawer = page.getByRole("dialog", { name: "공사비·일정" });
  await expect(drawer.getByText(userDescription, { exact: true })).toBeVisible();
  await expect(drawer.getByText(sourceSpecificDescription, { exact: true })).toBeVisible();
  await page.keyboard.press("Escape");
  state.revision = "2".repeat(64);
  await page.getByRole("button", { name: "자료 반영 확인", exact: true }).click();
  await expect.poll(() => state.bodies.length).toBe(2);
  expect(state.bodies[1]?.previousReview).toEqual({ receiptId: receipt(0), resumeState: originalResumeState });
  expect(state.formalRuns).toBe(0);
});

test("only explicit failed retry reuses the receipt and input changes recheck automatically", async ({ page }) => {
  const state = await mockLoop(page, (index, revision) => ({
    body: result(revision, index, index === 0 ? "retry_needed" : "stable"),
  }));
  await page.getByRole("button", { name: "사전 검토 실행", exact: true }).click();
  await expect(page.getByRole("button", { name: "실패한 확인 다시 시도", exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { name: "심사 자료 올리기" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: /분석 시작|분석 다시 실행/ })).toHaveCount(0);
  expect(state.bodies).toHaveLength(1);
  await page.getByRole("button", { name: "실패한 확인 다시 시도", exact: true }).click();
  await expect(page.getByRole("button", { name: "분석 시작", exact: true })).toBeVisible();
  expect(state.bodies[1]).toEqual({
    workflowTrack: "development", retryFailed: true,
    previousReview: { receiptId: receipt(0), resumeState: { checkpoint: 0, privateValue: "synthetic-private-review" } },
  });
  await page.getByRole("button", { name: "자료 반영 확인", exact: true }).click();
  await expect(page.getByRole("button", { name: "분석 시작", exact: true })).toBeVisible();
  expect(state.bodies).toHaveLength(2);
  state.revision = "2".repeat(64);
  await page.getByRole("button", { name: "자료 반영 확인", exact: true }).click();
  await expect.poll(() => state.bodies.length).toBe(3);
  await expect(page.getByRole("button", { name: "분석 시작", exact: true })).toBeVisible();
  expect(state.bodies[2]).toEqual({
    workflowTrack: "development",
    previousReview: { receiptId: receipt(1), resumeState: { checkpoint: 1, privateValue: "synthetic-private-review" } },
  });
  expect(state.formalRuns).toBe(0);
});

test("time-budget continuation is bounded and uses the latest receipt", async ({ page }) => {
  const state = await mockLoop(page, (index, revision) => ({
    body: result(revision, index, index < 3 ? "limit_reached" : "stable", index < 3),
  }));
  await page.getByRole("button", { name: "사전 검토 실행", exact: true }).click();
  await expect(page.getByRole("button", { name: "자동 확인 계속", exact: true })).toBeVisible();
  expect(state.bodies).toHaveLength(3);
  await expect(page.getByRole("heading", { name: "심사 자료 올리기" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: /분석 시작|분석 다시 실행/ })).toHaveCount(0);
  await page.getByRole("button", { name: "자동 확인 계속", exact: true }).click();
  await expect(page.getByRole("button", { name: "분석 시작", exact: true })).toBeVisible();
  expect(state.bodies).toHaveLength(4);
  expect(state.bodies[3]).toEqual({
    workflowTrack: "development",
    previousReview: { receiptId: receipt(2), resumeState: { checkpoint: 2, privateValue: "synthetic-private-review" } },
  });
});

test("a cumulative execution limit does not auto-loop or enable analysis", async ({ page }) => {
  const state = await mockLoop(page, (index, revision) => ({ body: result(revision, index, "limit_reached", false) }));
  await page.getByRole("button", { name: "사전 검토 실행", exact: true }).click();
  await expect(page.getByRole("heading", { name: "자동 확인 범위에 도달했습니다" })).toBeVisible();
  expect(state.bodies).toHaveLength(1);
  await expect(page.getByRole("button", { name: "자동 확인 계속", exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: /분석 시작|분석 다시 실행/ })).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "심사 자료 올리기" })).toHaveCount(0);
});

test("SPA return reuses memory while account change clears private preparation", async ({ page }) => {
  const state = await mockLoop(page, () => ({}));
  await page.getByRole("button", { name: "사전 검토 실행", exact: true }).click();
  await expect(page.getByRole("button", { name: "분석 시작", exact: true })).toBeVisible();
  await page.getByRole("button", { name: /^토지·인허가/ }).click();
  await page.getByRole("dialog", { name: "토지·인허가" }).getByRole("link", { name: "관련 화면 열기" }).click();
  await expect(page).toHaveURL(new RegExp("/project/" + projectId + "/land\\?track=development$"));
  await page.goBack();
  await expect(page.getByRole("button", { name: "분석 시작", exact: true })).toBeVisible();
  expect(state.bodies).toHaveLength(1);
  expect(await page.evaluate(() => [localStorage, sessionStorage].some((storage) =>
    Object.keys(storage).some((key) => (storage.getItem(key) ?? "").includes("synthetic-private-review")),
  ))).toBe(false);
  state.user = "analyst-b";
  state.tenant = "tenant-b";
  await page.evaluate(() => window.dispatchEvent(new CustomEvent("realytics-auth-session-changed")));
  await expect(page.getByRole("button", { name: "사전 검토 실행", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "분석 시작", exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: "사전 검토 실행", exact: true }).click();
  await expect(page.getByRole("button", { name: "분석 시작", exact: true })).toBeVisible();
  expect(state.bodies).toHaveLength(2);
  expect(state.bodies[1]).toEqual({ workflowTrack: "development" });
  state.canAnalyze = false;
  await page.evaluate(() => window.dispatchEvent(new CustomEvent("realytics-auth-session-changed")));
  await expect(page.getByText("현재 계정은 검토 결과를 조회할 수 있습니다.")).toBeVisible();
  await expect(page.getByRole("button", { name: "사전 검토 실행", exact: true })).toHaveCount(0);
  expect(state.bodies).toHaveLength(2);
});
