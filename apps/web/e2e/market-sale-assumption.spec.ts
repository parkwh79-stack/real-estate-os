import { expect, test } from "@playwright/test";

test("가정 모집일과 검토 비교사례를 저장한 월별 실행의 Excel로 연결한다", async ({ page }) => {
  const hash = "a".repeat(64);
  const runId = "market-saved";
  const projectId = "market-scenario";
  const product = { productId: "84-a", housingType: "84A", unitCount: 2, contractAreaPy: 35.5 };
  const input = { plannedRecruitmentDate: "2027-02-10", housingType: product.housingType, unitCount: 2,
    contractAreaPy: 35.5, comparableKind: "official_presale_offer", priceIncludesVat: true, includedItems: [] };
  const preview = { ...input, analysisOnly: true, status: "comparable_basis_available", marketBasisHash: hash,
    calculationBlockReason: null, calculationBlockMessage: null,
    marketObservedAsOf: "2026-12-03", unitPriceKrw: 710_000_000, grossSaleRevenueKrw: 1_420_000_000,
    comparableBasis: { count: 3, medianPerPy: 20_000_000, cases: [
      { name: "비교 단지", sourceName: "인근 모집공고.pdf", sourceLocator: { archiveId: hash, pageNumber: 3 },
        reviewRecordKey: "market-1", baseDate: "2026-11-01", pricePerPy: 20_000_000 },
    ] },
    recruitmentReadiness: { status: "evidence_unconfirmed", message: "착공·모집 일정을 확인할 근거가 남아 있습니다.",
      missingEvidence: [{ key: "route", label: "입주자모집 적용 경로" }] } };
  const saved = { ...preview, schemaVersion: "realytics-market-sale-assumption-v1", baseMonth: "2026-12",
    baselineTotalRevenueKrw: 900_000_000, scenarioTotalRevenueKrw: 1_420_000_000, changeKrw: 520_000_000,
    collections: [{ monthIndex: 2, contractKrw: 1_420_000_000, interimKrw: 0, balanceKrw: 0 }] };
  let calculateCount = 0;
  await page.route("**/api/backend/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    let json: unknown = {};
    if (path.endsWith("/auth/me")) {
      json = {
        authenticated: true, user: { userId: "analyst", role: "analyst", status: "active", tenantId: "demo" },
        session: { userId: "analyst", tenantId: "demo" }, permissions: ["project:read", "project:analyze"],
      };
    } else if (path.endsWith("/calculation-runs/" + runId)) {
      json = { calculationRunId: runId, engineKey: "cash_flow_engine", inputSnapshot: { marketSaleAssumption: saved },
        resultSnapshot: { monthlyCashFlow: [{ monthIndex: 0, endingCash: 0 }] } };
    } else if (path.endsWith("/calculation-runs")) {
      json = { records: [] };
    } else if (path.endsWith("/approved-sale-price-adoption")) {
      json = { basisRuns: [{ calculationRunId: "base", financialInputHash: hash, baseMonth: "2026-12", lastMonthIndex: 5,
        products: [product] }] };
    } else if (path.endsWith("/market-sale-assumption/preview")) {
      expect(route.request().postDataJSON()).toEqual(input);
      json = preview;
    } else if (path.endsWith("/market-sale-assumption/calculate")) {
      expect(route.request().postDataJSON()).toEqual({
        ...input, baseCalculationRunId: "base", expectedFinancialInputHash: hash, expectedMarketBasisHash: hash,
        productId: product.productId, collections: [{ monthIndex: 2, contractBps: 10_000, interimBps: 0, balanceBps: 0 }],
      });
      calculateCount += 1;
      json = { calculationRunId: runId, marketSaleAssumption: saved };
    }
    await route.fulfill({ json });
  });

  await page.goto("/project/" + projectId + "/feasibility");
  const card = page.locator("#market-sale-assumption");
  await card.locator("summary").first().click();
  await card.getByLabel("월별 기준 계산").selectOption("base");
  await card.getByRole("combobox", { name: "비교할 주택형", exact: true }).selectOption(product.productId);
  await card.getByLabel("가정 입주자모집일").fill("2027-02-10");
  await card.getByRole("button", { name: "예상 분양가 확인" }).click();
  await expect(card.getByText("세대당 710,000,000원", { exact: false })).toBeVisible();
  await card.getByText("비교사례와 근거 보기").click();
  await expect(card.getByRole("link", { name: "인근 모집공고.pdf" })).toHaveAttribute("href", "/project/" + projectId + "/documents/review?archiveId=" + hash);
  await expect(card.getByLabel("수금 월차")).toHaveValue("2");
  await card.getByLabel("계약금(%)", { exact: true }).fill("99");
  await card.getByRole("button", { name: "검토용 계산 저장" }).click();
  await expect(card.getByRole("alert")).toContainText("100%");
  expect(calculateCount).toBe(0);
  await card.getByLabel("계약금(%)", { exact: true }).fill("100");
  await card.getByRole("button", { name: "검토용 계산 저장" }).click();
  await expect(card.getByRole("link", { name: "이 시나리오의 월별 검토 Excel" })).toHaveAttribute(
    "href", "/api/projects/" + projectId + "/cashflow/export?scope=monthly_cashflow&anchorCalculationRunId=" + runId);
  expect(calculateCount).toBe(1);
});
