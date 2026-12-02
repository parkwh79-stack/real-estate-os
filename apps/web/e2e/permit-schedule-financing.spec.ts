import { expect, test } from "@playwright/test";

test("인허가 지연에 따른 두 자금 계획을 비교하고 저장본을 다시 연다", async ({ page }) => {
  const projectId = "permit-schedule-demo";
  const permit = { archiveId: "a".repeat(64), fileName: "인허가 일정표.pdf" };
  const operatingAssumptions = {
    currency: "KRW", asOfDate: "2026-02-22", openingRepaymentCash: 0, repaymentCashMovements: [],
    tranches: [{
      trancheId: "선순위", commitment: 100_000_000, drawAvailableFrom: "2026-01-01",
      drawAvailableThrough: "2026-02-15", maturityDate: "2026-06-01", dayCount: "ACT/365F", repaymentPriority: 1,
      rateSchedule: [{ date: "2026-01-01", annualRate: 0.0505 }],
      draws: [
        { date: "2026-02-11", amount: 100_000_000, conditionsMet: true },
        { date: "2026-02-24", amount: 1_234, conditionsMet: false },
      ],
      scheduledPrincipal: [], interestPaymentDates: [], fees: [],
    }],
  };
  const acceptedDraw = { date: "2026-02-11", trancheId: "선순위", requested: 100_000_000,
    drawn: 100_000_000, undrawnRequest: 0, reason: null };
  const baselineSummary = {
    firstOperatingShortfallDate: null, peakOperatingShortfall: 0, endingOperatingCash: 10_000_000,
    totalOperatingDrawn: 100_000_000, pendingOperatingMovementCount: 0, pendingOperatingDrawCount: 1,
    totalDrawn: 100_000_000, totalInterestAccrued: 152_192, peakMaturityShortfall: null,
  };
  const reason = "인허가 지연으로 공사비와 선순위 인출일 비교";
  const stored: Record<string, unknown>[] = [];
  await page.route("**/api/backend/**", async (route) => {
    const url = new URL(route.request().url());
    let body: unknown = {};
    if (url.pathname.endsWith("/auth/me")) {
      body = { authenticated: true, user: { userId: "analyst", role: "analyst", status: "active", tenantId: "demo" },
        session: { userId: "analyst", tenantId: "demo" }, permissions: ["project:read", "project:analyze"] };
    } else if (url.pathname.endsWith("/workspace/context")) {
      body = { projectId, projectMemory: { projectName: "인허가 일정 비교 검증" }, pageData: {} };
    } else if (url.pathname.endsWith("/draw-condition-sources")) {
      body = { documents: [permit] };
    } else if (url.pathname.endsWith("/calculation-runs")) {
      body = { records: url.searchParams.get("engine_key") === "dated_financing" ? stored : [] };
    } else if (url.pathname.endsWith("/feasibility/model-review")) {
      const submitted = route.request().postDataJSON();
      expect(submitted.model).toBe("dated_financing");
      expect(submitted.assumptions).toEqual(operatingAssumptions);
      expect(submitted.reason).toBe(reason);
      const selection = submitted.permitScheduleReview;
      expect(selection).toEqual({
        baselinePermitDate: "2026-02-10", revisedPermitDate: "2026-02-20",
        permitSource: { archiveId: permit.archiveId, location: "2쪽 예정일" },
        openingOperatingCash: 40_000_000,
        operatingCashMovements: [
          { movementId: expect.any(String), kind: "other_payment", label: "고정 지급", date: "2026-02-12",
            amount: 100_000_000, shiftWithPermit: false },
          { movementId: expect.any(String), kind: "construction_payment", label: "착공 공사비", date: "2026-02-13",
            amount: 30_000_000, shiftWithPermit: true, source: { archiveId: permit.archiveId, location: "3쪽 공정표" } },
        ],
        operatingDraws: [
          { trancheId: "선순위", drawDate: "2026-02-11", shiftWithPermit: true },
          { trancheId: "선순위", drawDate: "2026-02-24", shiftWithPermit: false },
        ],
      });
      const calculationRunId = "permit-schedule-run-1";
      body = { calculationRunId, asOfDate: "2026-02-22", summary: baselineSummary, draws: [acceptedDraw],
        analysisOnly: true, reportEligible: false,
        permitScheduleReview: {
          baselinePermitDate: selection.baselinePermitDate, revisedPermitDate: selection.revisedPermitDate,
          delayDays: 10, asOfDate: "2026-02-22", permitSource: { ...permit, location: "2쪽 예정일" },
          movedPayments: [{ movementId: selection.operatingCashMovements[1].movementId, label: "착공 공사비",
            amount: 30_000_000, baselineDate: "2026-02-13", revisedDate: "2026-02-23", source: { ...permit, location: "3쪽 공정표" } }],
          movedDraws: [{ trancheId: "선순위", requested: 100_000_000, baselineDate: "2026-02-11", revisedDate: "2026-02-21" }],
          baseline: { summary: baselineSummary, draws: [acceptedDraw], operatingLedger: [] },
          revised: { summary: { firstOperatingShortfallDate: "2026-02-12", peakOperatingShortfall: 60_000_000,
            endingOperatingCash: -60_000_000, totalOperatingDrawn: 0, pendingOperatingMovementCount: 1,
            pendingOperatingDrawCount: 1, totalDrawn: 0, totalInterestAccrued: 0, peakMaturityShortfall: null },
          draws: [{ ...acceptedDraw, date: "2026-02-21", drawn: 0, undrawnRequest: 100_000_000, reason: "outside_draw_window" }],
          operatingLedger: [{ date: "2026-02-12", openingCash: 40_000_000, receipts: 0, operatingDrawn: 0,
            constructionPayments: 0, otherPayments: 100_000_000, closingCash: -60_000_000, shortfall: 60_000_000 }] },
        } };
      stored.push({ calculationRunId, inputSnapshot: { assumptions: operatingAssumptions, reason, permitScheduleSelection: selection },
        resultSnapshot: body });
    }
    await route.fulfill({ json: body });
  });

  await page.goto("/project/" + projectId + "/feasibility#dated-financing-review");
  const form = page.getByRole("region", { name: "날짜별 금융 입력 양식" });
  await form.getByLabel("분석 기준일").fill("2026-02-22");
  await form.getByLabel("기초 상환계정 잔액 (원)").fill("0");
  await form.getByRole("button", { name: "대출 추가", exact: true }).click();
  const loan = form.getByRole("group", { name: "대출 1", exact: true });
  await loan.getByLabel("대출 이름").fill("선순위");
  await loan.getByLabel("약정한도 (원)").fill("100000000");
  await loan.getByLabel("상환순위 (1부터)").fill("1");
  await loan.getByLabel("인출 가능 시작일").fill("2026-01-01");
  await loan.getByLabel("인출 가능 종료일").fill("2026-02-15");
  await loan.getByLabel("만기일").fill("2026-06-01");
  await loan.getByLabel("이자 일수 기준").selectOption("ACT/365F");
  await loan.getByLabel("금리 적용일").fill("2026-01-01");
  await loan.getByLabel("연 금리 (%)").fill("5.05");
  await loan.getByRole("button", { name: "인출 일정 추가", exact: true }).click();
  const firstDraw = loan.getByRole("group", { name: "인출 일정 1", exact: true });
  await firstDraw.getByLabel("인출 예정일").fill("2026-02-11");
  await firstDraw.getByLabel("인출 요청액 (원)").fill("100000000");
  const conditions = firstDraw.getByRole("checkbox", { name: "검토 가정에서 다른 인출 선행조건 충족" });
  await expect(conditions).not.toBeChecked();
  await conditions.check();
  await loan.getByRole("button", { name: "인출 일정 추가", exact: true }).click();
  const fixedDraw = loan.getByRole("group", { name: "인출 일정 2", exact: true });
  await fixedDraw.getByLabel("인출 예정일").fill("2026-02-24");
  await fixedDraw.getByLabel("인출 요청액 (원)").fill("1234");
  await page.getByRole("button", { name: "인허가 일정 비교 추가" }).click();
  const input = page.getByRole("region", { name: "인허가 일정 비교 입력" });
  await input.getByLabel("기준 인허가일").fill("2026-02-10");
  await input.getByLabel("변경 인허가일").fill("2026-02-20");
  await input.getByRole("textbox", { name: "기초 운영자금 (원)" }).fill("40,000,000");
  await input.getByRole("button", { name: "인허가 일정 근거 연결" }).click();
  await input.getByRole("combobox", { name: "인허가 일정 근거 문서" }).selectOption(permit.archiveId);
  await input.getByRole("textbox", { name: "인허가 일정 근거 위치" }).fill("2쪽 예정일");
  await input.getByRole("button", { name: "운영계정 거래 추가" }).click();
  const fixed = input.getByRole("group", { name: "운영계정 거래 1" });
  await fixed.getByRole("combobox", { name: "거래 종류" }).selectOption("other_payment");
  await fixed.getByRole("textbox", { name: "거래 이름" }).fill("고정 지급");
  await fixed.getByLabel("기준 거래일").fill("2026-02-12");
  await fixed.getByRole("textbox", { name: "거래 금액 (원)" }).fill("100000000");
  await input.getByRole("button", { name: "운영계정 거래 추가" }).click();
  const construction = input.getByRole("group", { name: "운영계정 거래 2" });
  await construction.getByRole("textbox", { name: "거래 이름" }).fill("착공 공사비");
  await construction.getByLabel("기준 거래일").fill("2026-02-13");
  await construction.getByRole("textbox", { name: "거래 금액 (원)" }).fill("30000000");
  await construction.getByRole("checkbox", { name: "인허가일 변경에 따라 지급일 이동" }).check();
  await construction.getByRole("button", { name: "거래 근거 연결" }).click();
  await construction.getByRole("combobox", { name: "거래 근거 문서" }).selectOption(permit.archiveId);
  await construction.getByRole("textbox", { name: "거래 근거 위치" }).fill("3쪽 공정표");
  await input.getByRole("combobox", { name: "운영계정 인출 일정" }).selectOption({ label: "선순위 · 2026-02-11" });
  await input.getByRole("button", { name: "운영계정 인출 추가" }).click();
  const shifted = input.getByRole("group", { name: "운영계정 인출 선순위 · 2026-02-11", exact: true });
  await shifted.getByRole("checkbox", { name: "인허가일 변경에 따라 인출일 이동" }).check();
  await input.getByRole("combobox", { name: "운영계정 인출 일정" }).selectOption({ label: "선순위 · 2026-02-24" });
  await input.getByRole("button", { name: "운영계정 인출 추가" }).click();
  await page.getByRole("textbox", { name: "입력 근거와 검토 사유" }).fill(reason);
  await page.getByRole("button", { name: "분석안 계산·저장" }).click();

  const results = page.getByRole("region", { name: "인허가 일정 비교 결과" });
  const firstShortfall = results.getByRole("row", { name: /첫 운영자금 부족일/ });
  await expect(firstShortfall).toContainText("기간 내 부족 없음");
  await expect(firstShortfall).toContainText("2026-02-12");
  await expect(results.getByRole("row", { name: /최대 운영자금 부족액/ })).toContainText("60,000,000원");
  await expect(results).toContainText("보류 · 약정 인출 기간 밖");
  await expect(results).toContainText("2026-02-13 → 2026-02-23 · 분석 기준일 이후 · 미계산");
  const pending = results.getByRole("region", { name: "분석 기준일 이후 고정 인출" });
  await expect(pending).toContainText("2026-02-24");
  await expect(pending).toContainText("요청 1,234원");
  await expect(pending).toContainText("기준안·변경안 모두 미계산");
  await fixedDraw.getByLabel("인출 요청액 (원)").fill("5678");
  await expect(pending).toContainText("요청 1,234원");
  await expect(pending).not.toContainText("5,678원");
  await expect(results.getByRole("link", { name: permit.fileName }).first()).toHaveAttribute(
    "href", "/project/" + projectId + "/documents/review?archiveId=" + permit.archiveId,
  );
  await results.getByText("변경안 날짜별 운영계정", { exact: true }).click();
  await expect(results.getByRole("table", { name: "변경안 날짜별 운영계정" })).toContainText("-60,000,000원");

  await page.reload();
  await page.getByRole("button", { name: "저장한 검토안 보기" }).click();
  await page.getByRole("combobox", { name: "저장한 검토안" }).selectOption("permit-schedule-run-1");
  await expect(firstShortfall).toContainText("2026-02-12");
  await expect(loan.getByLabel("연 금리 (%)")).toHaveValue("5.05");
  await expect(firstDraw.getByLabel("인출 예정일")).toHaveValue("2026-02-11");
  await expect(fixedDraw.getByLabel("인출 요청액 (원)")).toHaveValue("1234");
  await expect(pending).toContainText("요청 1,234원");
  await expect(conditions).toBeChecked();
  await expect(input.getByLabel("변경 인허가일")).toHaveValue("2026-02-20");
  await expect(construction.getByRole("checkbox", { name: "인허가일 변경에 따라 지급일 이동" })).toBeChecked();
  await expect(shifted.getByRole("checkbox", { name: "인허가일 변경에 따라 인출일 이동" })).toBeChecked();
});
