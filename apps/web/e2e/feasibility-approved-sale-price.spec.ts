import { expect, test } from "@playwright/test";

test("승인 주택형의 수금을 저장하고 고지기한 부담금을 같은 월별 계획에 연결한다", async ({ page }) => {
  const hash = "a".repeat(64);
  const archive = { archiveId: "b".repeat(64), fileName: "모집공고와 검토 원본.pdf" };
  const product = { productId: "program-product-1", housingType: "84A", unitCount: 2, contractAreaPy: 35.5, baselineRevenueKrw: 900_000_000 };
  const months = [{ monthIndex: 0, contractKrw: 100_000_000, interimKrw: 0, balanceKrw: 0 },
    { monthIndex: 2, contractKrw: 0, interimKrw: 500_000_000, balanceKrw: 400_000_000 }];
  const daySource = { archiveId: archive.archiveId, location: "4쪽" };
  const basis = { calculationRunId: "program-base", financialInputHash: hash, lastMonthIndex: 4,
    baseMonth: "2026-12", products: [product] };
  const saleSelection = {
    schemaVersion: "realytics-approved-sale-price-selection-v1", analysisOnly: true,
    baseCalculationRunId: basis.calculationRunId, baseFinancialInputHash: hash, baseMonth: basis.baseMonth,
    baselineTotalRevenueKrw: 900_000_000, approvedScenarioTotalRevenueKrw: 1_000_000_000, changeKrw: 100_000_000,
    products: [{ ...product, approvedUnitPriceKrw: 500_000_000, approvedRevenueKrw: 1_000_000_000,
      priceSourceLocator: { ...archive, location: "2쪽" }, collectionSourceLocator: { ...archive, location: "4쪽" },
      collections: months }],
  };
  const sourceLocator = { ...archive, location: "9쪽" };
  const noticeDates = { issuedOn: "2026-12-10", dueOn: "2027-02-25" };
  const feeItem = {
    key: "school_site_charge", label: "학교용지부담금", amountKrw: 20_000_000, amountKind: "notified",
    inclusion: "additional", paymentMonthIndex: 2, reason: "기존 비용 장부에 항목 없음", sourceLocator, noticeDates,
    noticeCashFlowTiming: { calendarBaseMonth: "2026-12", paymentMonthIndex: 2 },
    amountRecords: { notified: { amountKrw: 20_000_000, paymentMonthIndex: 2, sourceLocator, noticeDates } },
  };
  const makeRun = (calculationRunId: string, inputSnapshot: Record<string, unknown> = {}) => ({
    calculationRunId, engineKey: "cash_flow_engine", inputSnapshot,
    resultSnapshot: { summary: { maxMinus: 30_000_000 }, monthlyCashFlow: [{ monthIndex: 0, endingCash: 0 }] },
  });
  const baseline = makeRun("program-base");
  const adopted = makeRun("adopted-sales", { approvedSalePriceSelection: saleSelection });
  const withFee = makeRun("adopted-with-fee", { approvedSalePriceSelection: saleSelection,
    statutoryCostSelection: { schemaVersion: "realytics-statutory-cost-selection-v1", baseCalculationRunId: "adopted-sales",
      baseFinancialInputHash: "c".repeat(64), additionalCostKrw: 20_000_000, items: [feeItem] } });
  let savedSales = false;
  let savedFee = false;
  let successfulPreviews = 0;

  await page.route("**/api/backend/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    let body: unknown = {};
    let status = 200;
    if (path.endsWith("/auth/me")) {
      body = {
        authenticated: true, user: { userId: "analyst", role: "analyst", status: "active", tenantId: "demo" },
        session: { userId: "analyst", tenantId: "demo" }, permissions: ["project:read", "project:analyze"],
      };
    } else if (path.endsWith("/calculation-runs/" + withFee.calculationRunId)) body = withFee;
    else if (path.endsWith("/calculation-runs/" + adopted.calculationRunId)) body = adopted;
    else if (path.endsWith("/calculation-runs")) {
      body = { records: new URL(route.request().url()).searchParams.get("engine_key") === "cash_flow_engine"
        ? [savedFee ? withFee : savedSales ? adopted : baseline] : [] };
    } else if (path.endsWith("/approved-sale-price-adoption")) {
      body = { basisRuns: [basis], documents: [archive], basisUnavailableReason: null };
    } else if (path.includes("/approved-sale-price-adoption/")) {
      const submitted = route.request().postDataJSON();
      if (submitted.products[0].unitCount === 3) {
        status = 409;
        body = { detail: "공고의 주택형·세대수·계약면적이 선택한 기준 계산과 일치하지 않습니다." };
      } else {
        expect(submitted).toEqual({ baseCalculationRunId: basis.calculationRunId, expectedFinancialInputHash: hash,
          confirmedApprovedEvidence: true, products: [{ productId: product.productId, housingType: product.housingType,
            unitCount: product.unitCount, contractAreaPy: product.contractAreaPy, approvedUnitPriceKrw: 500_000_000,
            priceEvidence: { ...daySource, location: "2쪽" }, collectionEvidence: daySource, collections: months }] });
        if (path.endsWith("/calculate")) {
          expect(successfulPreviews).toBe(1);
          savedSales = true;
        } else successfulPreviews++;
        body = { approvedSalePriceSelection: saleSelection, ...(savedSales ? { calculationRunId: adopted.calculationRunId } : {}) };
      }
    } else if (path.endsWith("/statutory-cost-review")) {
      body = { documents: [archive],
        items: [{ key: "school_site_charge", label: "학교용지부담금", amountKrw: null, status: "unknown", missingInputs: [], evidence: [] }],
        basisRuns: savedSales ? [{ calculationRunId: adopted.calculationRunId, financialInputHash: "c".repeat(64),
          lastMonthIndex: 4, calendarBaseMonth: "2026-12", totalProjectCost: 800_000_000 }] : [] };
    } else if (path.endsWith("/statutory-cost-review/calculate")) {
      expect(route.request().postDataJSON()).toEqual({
        baseCalculationRunId: adopted.calculationRunId, expectedFinancialInputHash: "c".repeat(64),
        items: [{ key: feeItem.key, amountKrw: feeItem.amountKrw, amountKind: feeItem.amountKind, inclusion: feeItem.inclusion,
          archiveId: archive.archiveId, location: "9쪽", reason: feeItem.reason, paymentMonthIndex: null, noticeDates }],
      });
      savedFee = true;
      body = { calculationRunId: withFee.calculationRunId };
    }
    await route.fulfill({ status, json: body });
  });

  await page.goto("/project/approved-price-demo/feasibility");
  await page.locator("#approved-sale-price summary").click();
  await page.getByLabel("공고 주택형").fill(product.housingType);
  const units = page.getByLabel("공고 분양 세대수");
  await units.fill("3");
  await page.getByLabel("공고 계약면적 (평)").fill("35.5");
  await page.getByLabel("승인 분양가 (세대당 원)").fill("500000000");
  await page.getByRole("combobox", { name: "승인 분양가 원본", exact: true }).selectOption(archive.archiveId);
  await page.getByLabel("승인 분양가 위치").fill("2쪽");
  await page.getByRole("combobox", { name: "수금계획 원본", exact: true }).selectOption(archive.archiveId);
  await page.getByLabel("수금계획 위치").fill("4쪽");
  await page.getByLabel(/수금 월차/).fill("0");
  await page.getByLabel("계약금 (원)").fill("100000000");
  await page.getByRole("button", { name: "수금 월차 추가" }).click();
  await page.getByLabel(/수금 월차/).nth(1).fill("2");
  await page.getByLabel("중도금 (원)").nth(1).fill("500000000");
  await page.getByLabel("잔금 (원)").nth(1).fill("400000000");
  await page.getByRole("checkbox", { name: /보관한 승인·공고 원본/ }).check();
  await page.getByRole("button", { name: "분양가·수금계획 대사" }).click();
  await expect(page.getByText(/공고의 주택형·세대수·계약면적이/)).toBeVisible();
  await expect(page.getByRole("button", { name: "분양가·수금계획 반영·저장" })).toBeDisabled();
  await units.fill("2");
  await page.getByRole("button", { name: "분양가·수금계획 대사" }).click();
  await expect(page.getByText(/전체 사업 매출/)).toContainText("1,000,000,000원");
  await page.getByRole("button", { name: "분양가·수금계획 반영·저장" }).click();
  await expect(page.locator("#approved-sale-price summary")).toContainText("선택한 실행에 반영");

  await page.locator("summary").filter({ hasText: /^법정 비용 검토/ }).click();
  await page.getByRole("checkbox", { name: "학교용지부담금 채택 검토" }).check();
  await page.getByLabel("학교용지부담금 금액(원)").fill("20000000");
  await page.getByRole("combobox", { name: "금액 구분", exact: true }).selectOption("notified");
  await page.getByRole("combobox", { name: "기준 사업비 반영", exact: true }).selectOption("additional");
  await page.getByRole("combobox", { name: "근거 문서", exact: true }).selectOption(archive.archiveId);
  await page.getByLabel("문서 위치", { exact: true }).fill("9쪽");
  await page.getByLabel("포함 여부를 확인한 근거").fill(feeItem.reason);
  await page.getByRole("checkbox", { name: "고지서의 발행일·납부기한 연결" }).check();
  await page.getByLabel("고지 발행일").fill(noticeDates.issuedOn);
  await page.getByLabel("고지 납부기한").fill(noticeDates.dueOn);
  await expect(page.getByLabel(/납부 월차/)).toHaveCount(0);
  await page.getByRole("button", { name: "법정 비용 반영·계산 저장" }).click();
  await expect(page.getByText(/학교용지부담금 · 20,000,000원 · 고지액 · M2 추가/)).toBeVisible();
  await expect(page.locator("#approved-sale-price summary")).toContainText("선택한 실행에 반영");
  expect(savedFee).toBe(true);
});
