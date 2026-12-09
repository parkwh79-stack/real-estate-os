import { expect, test } from "@playwright/test";

test("사업수지 화면에서 운영 부족과 Excel 차이를 확인하고 금융 검토안을 다시 연다", async ({ page }) => {
  let stored: Record<string, unknown> | undefined;
  await page.route("**/api/backend/**", async (route) => {
    const url = new URL(route.request().url());
    let body: Record<string, unknown> = {};
    if (url.pathname.endsWith("/auth/me")) {
      body = { authenticated: true, user: { userId: "analyst", role: "analyst", status: "active", tenantId: "demo" },
        session: { userId: "analyst", tenantId: "demo" }, permissions: ["project:read", "project:analyze"] };
    } else if (url.pathname.endsWith("/workspace/context")) {
      body = { projectId: "model-demo", projectMemory: { projectName: "사업수지 모형 검증" }, pageData: {} };
    } else if (url.pathname.endsWith("/calculation-runs")) {
      const model = url.searchParams.get("engine_key");
      body = { records: model === "cash_flow_engine" ? [{
        calculationRunId: "baseline-run", engineKey: model,
        resultSnapshot: { summary: { maxMinus: 0, maxMinusMonth: 1, peakOperatingShortfall: 100_000_000,
          firstOperatingShortfallPeriodIndex: 0, endingUnfundedOperatingObligations: 90_000_000 },
        monthlyCashFlow: [{ period: "M0", endingCash: 200_000_000 }] },
      }] : model === "dated_financing" && stored ? [stored] : [] };
    } else if (url.pathname.endsWith("/workbook-reconciliation")) {
      body = { status: "differences", sourceDocument: { archiveId: "a".repeat(64), originalFileName: "대사 예시.xlsx" },
        rows: [{ key: "total_cost", label: "총사업비", workbookValue: 100, workingValue: 120, differenceWon: 20,
          sourceCell: "수지!A1", sourceUnit: "원", unit: "KRW", status: "different", nextAction: "변경 사유를 확인하세요." }],
        periodComparison: { message: "기간 대응 확인이 필요합니다." },
        collectionBasisReview: {
          status: "group_reconciled", baseMonth: "2025-03", lastMonth: "2040-07", periodCount: 185,
          operatingReceiptsKrw: 100_000_000, housingCollectionsByTypeAvailable: false,
          groups: [
            { key: "private_housing", label: "민간 공동주택", sourceCell: "현금흐름!123행", amountKrw: 100_000_000,
              firstReceiptMonth: "2025-03", lastReceiptMonth: "2025-03",
              monthlyReceipts: [{ month: "2025-03", amountKrw: 100_000_000, sourceCell: "현금흐름!J123" }] },
          ],
          housingTypes: [{ key: "housing_84", label: "84㎡", unitCount: 10, declaredPlanRevenueKrw: 120_000_000, sourceCell: "개요!H25" }],
          nextAction: "승인 분양가를 반영하려면 주택형별 월 수금 자료를 확인하세요.",
        },
        capturedCostReconciliation: { items: [{
          key: "school_site_charge", label: "학교용지부담금", status: "scheduled", rows: [{
            sourceRow: 187, sourceLabel: "학교용지부담금", sourceLocator: { sheetName: "현금흐름", cell: "G187" },
            declaredTotalKrw: 10_000_000, scheduledPaymentKrw: 10_000_000, scheduledRefundKrw: 0,
            transactions: [{ calendarMonth: "2026-03", kind: "scheduled_payment", amountKrw: 10_000_000,
              sourceLocator: { sheetName: "현금흐름", cell: "V187" } }],
          }],
        }] } };
    } else if (url.pathname.endsWith("/feasibility/model-review/baseline-run/diagnosis")) {
      expect(route.request().method()).toBe("POST");
      body = { schemaVersion: "realytics-ai-feasibility-model-review-v1", calculationRunId: "baseline-run",
        financialInputHash: "f".repeat(64), mode: "deterministic",
        aiStatus: url.searchParams.get("use_local_ai") === "true" ? "local_unavailable" : "not_requested",
        analysisOnly: true, reportEligible: false, basis: { periodCount: 185, baseMonth: "2025-03" },
        summary: { totalReceiptsWon: 100_000_000, totalPaymentsWon: 50_000_000, peakFundingNeedWon: 10_000_000 },
        findings: [{ id: "test-source", severity: "review", title: "입금 시점 확인", detail: "원본 수금 계획을 확인하세요.",
          action: "수금 시트를 검토하세요.", evidence: [{ label: "첫 계약금", value: 1_000_000, unit: "KRW",
            sourceLocator: { sheetName: "현금흐름", cell: "J13" } }] }],
        nextModels: [{ id: "monthly_basis", title: "기준월·현금흐름", description: "원본으로 이동" }] };
    } else if (url.pathname.endsWith("/cashflow-export-eligibility")) {
      body = { anchorCalculationRunId: "baseline-run",
        scopes: { full: { available: false }, monthly_cashflow: { available: false }, editable_cashflow: { available: true } } };
    } else if (url.pathname.endsWith("/feasibility/model-review")) {
      const inputSnapshot = route.request().postDataJSON() as Record<string, unknown>;
      expect(inputSnapshot.model).toBe("dated_financing");
      expect(inputSnapshot.reason).toBe("만기 상환 검토");
      body = { calculationRunId: "financial-run", analysisOnly: true, summary: { totalDrawn: 100_000_000,
        totalInterestAccrued: 5_000_000, peakMaturityShortfall: 15_000_000, endingRepaymentCash: 0 },
      maturities: [{ date: "2027-01-01", trancheId: "선순위", totalDue: 105_000_000,
        availableBeforePayment: 90_000_000, totalPaid: 90_000_000, shortfall: 15_000_000 }] };
      stored = { calculationRunId: "financial-run", engineKey: "dated_financing", inputSnapshot, resultSnapshot: body };
    }
    await route.fulfill({ json: body });
  });
  await page.goto("/project/model-demo/feasibility");
  await expect(page.getByRole("region", { name: "운영 가용현금 부족" })).toContainText("최대 100,000,000원");
  const diagnosis = page.getByRole("region", { name: "사업수지 모델 검토" });
  await diagnosis.getByRole("button", { name: "저장 계산 검토" }).click();
  await expect(diagnosis).toContainText("185개 기간 · 분석용");
  await expect(diagnosis).toContainText("입금 시점 확인");
  await diagnosis.getByText("검토 근거 보기", { exact: true }).click();
  await expect(diagnosis.getByText("첫 계약금 · 1,000,000원 · 현금흐름!J13", { exact: true })).toBeVisible();
  await diagnosis.getByRole("button", { name: "로컬 AI로 보완 순서 검토" }).click();
  await expect(diagnosis).toContainText("사용 가능한 로컬 AI 설정이 없어 규칙 기반 검토 결과를 표시합니다.");
  await diagnosis.getByRole("link", { name: "기준월·현금흐름" }).click();
  await expect(page.getByText("Excel과 검토 입력 대사", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "최신 입력 대사" }).click();
  await expect(page.getByRole("row", { name: /총사업비/ })).toContainText("수지!A1");
  await expect(page.getByRole("row", { name: /총사업비/ })).toContainText("20원");
  const receipts = page.getByRole("region", { name: "원본 월별 수금 대사" });
  await expect(receipts).toContainText("2025-03 ~ 2040-07 · 185개월");
  await expect(receipts).toContainText("수입 항목별 대사 확인");
  await expect(receipts).toContainText("주택형별 월 수금 자료를 확인하세요.");
  await expect(page.getByRole("link", { name: "대사 예시.xlsx" })).toHaveAttribute(
    "href", "/project/model-demo/documents/review?archiveId=" + "a".repeat(64),
  );
  await expect(receipts.getByText("현금흐름!J123", { exact: true })).toBeHidden();
  await receipts.getByText("월별 수금 1개월", { exact: true }).click();
  await expect(receipts.getByText("현금흐름!J123", { exact: true })).toBeVisible();
  await receipts.getByText("주택형별 원본 사업계획 금액", { exact: true }).click();
  await expect(receipts).toContainText("120,000,000원");
  await expect.poll(() => receipts.evaluate((panel) => panel.scrollWidth <= panel.clientWidth)).toBe(true);
  const costs = page.getByRole("region", { name: "원본 부담금·법정 비용" });
  await expect(costs).toContainText("학교용지부담금");
  await expect(costs).toContainText("원본 계획 지출 확인");
  await costs.getByText("계획 지급 10,000,000원", { exact: true }).click();
  await expect(costs.getByText("현금흐름!V187", { exact: true })).toBeVisible();
  await page.getByText("날짜별 금융과 임대·회수 검토", { exact: true }).click();
  await page.getByRole("button", { name: "합성 예시 입력" }).click();
  await page.getByRole("textbox", { name: "입력 근거와 검토 사유" }).fill("만기 상환 검토");
  await page.getByRole("button", { name: "분석안 계산·저장" }).click();
  await expect(page.getByRole("region", { name: "저장된 분석 결과" })).toContainText("15,000,000원");
  await page.reload();
  await page.getByText("날짜별 금융과 임대·회수 검토", { exact: true }).click();
  await page.getByRole("button", { name: "저장한 검토안 보기" }).click();
  await page.getByRole("combobox", { name: "저장한 검토안" }).selectOption("financial-run");
  await expect(page.getByRole("textbox", { name: "입력 근거와 검토 사유" })).toHaveValue("만기 상환 검토");
  await expect(page.getByRole("region", { name: "저장된 분석 결과" })).toContainText("2027-01-01");
});
