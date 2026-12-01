import { expect, test, type Locator } from "@playwright/test";

test("인출 증빙을 연결하고 보류된 금융 검토안을 다시 열어 보완한다", async ({ page }) => {
  const projectId = "draw-condition-demo";
  const agreement = { archiveId: "a".repeat(64), fileName: "대출 약정.pdf" };
  const permit = { archiveId: "b".repeat(64), fileName: "인허가 조건.pdf" };
  const completion = { archiveId: "c".repeat(64), fileName: "이행 증빙.pdf" };
  const confirmation = { archiveId: "d".repeat(64), fileName: "대주 확인.pdf" };
  const documents = [agreement, permit, completion, confirmation];
  const recordById = new Map(documents.map((item) => [item.archiveId, item]));
  const originalAssumptions = {
    currency: "KRW", asOfDate: "2026-02-01", openingRepaymentCash: 0, repaymentCashMovements: [],
    tranches: [{
      trancheId: "선순위", commitment: 300_000_000, drawAvailableFrom: "2026-01-01", drawAvailableThrough: "2026-10-31",
      maturityDate: "2026-12-01", dayCount: "ACT/365F", repaymentPriority: 1, rateSchedule: [{ date: "2026-01-01", annualRate: 0.05 }],
      draws: [{ date: "2026-02-01", amount: 100_000_000, conditionsMet: true }, { date: "2026-03-01", amount: 100_000_000, conditionsMet: true }],
      scheduledPrincipal: [{ date: "2026-10-31", amount: 10_000, sourceLocator: { cell: "약정!B3" } }],
      interestPaymentDates: ["2026-04-01"], fees: [{ date: "2026-02-01", amount: 750 }],
    }],
  };
  type LocatorInput = { archiveId: string; location: string };
  type DatedInput = { date: string; source: LocatorInput };
  type ConditionInput = {
    label: string; agreement: LocatorInput; permitCondition: LocatorInput;
    fulfillment?: DatedInput; lenderConfirmation?: DatedInput;
  };
  type Selection = { bindings: { trancheId: string; drawDate: string; conditions: ConditionInput[] }[] };
  const stored: Record<string, unknown>[] = [];
  function resolved(source: LocatorInput) {
    return { ...source, fileName: recordById.get(source.archiveId)?.fileName };
  }
  await page.route("**/api/backend/**", async (route) => {
    const url = new URL(route.request().url());
    let body: unknown = {};
    if (url.pathname.endsWith("/auth/me")) {
      body = { authenticated: true, user: { userId: "analyst", role: "analyst", status: "active", tenantId: "demo" },
        session: { userId: "analyst", tenantId: "demo" }, permissions: ["project:read", "project:analyze"] };
    } else if (url.pathname.endsWith("/workspace/context")) {
      body = { projectId, projectMemory: { projectName: "인출 조건 검증" }, pageData: {} };
    } else if (url.pathname.endsWith("/collateral-review")) {
      body = { documents: [], saved: null };
    } else if (url.pathname.endsWith("/draw-condition-sources")) {
      body = { documents };
    } else if (url.pathname.endsWith("/calculation-runs")) {
      body = { records: url.searchParams.get("engine_key") === "dated_financing" ? stored : [] };
    } else if (url.pathname.endsWith("/feasibility/model-review")) {
      const { model, assumptions, reason, drawConditionReview: selection } = route.request().postDataJSON() as {
        model: string; assumptions: typeof originalAssumptions; reason: string; drawConditionReview: Selection;
      };
      expect(model).toBe("dated_financing");
      expect(assumptions).toEqual(originalAssumptions);
      expect(reason).toBe("인허가 이행일과 대주 확인 검토");
      expect(selection.bindings.map((binding) => [binding.trancheId, binding.drawDate])).toEqual([
        ["선순위", "2026-02-01"], ["선순위", "2026-03-01"],
      ]);
      const first = selection.bindings[0]!.conditions[0]!;
      expect(first.fulfillment).toEqual({ date: "2026-01-25", source: { archiveId: completion.archiveId, location: "1쪽" } });
      const approvedForAnalysis = stored.length > 0;
      expect(first.lenderConfirmation).toEqual(approvedForAnalysis
        ? { date: "2026-01-28", source: { archiveId: confirmation.archiveId, location: "확인란" } } : undefined);
      const calculationRunId = "draw-run-" + (stored.length + 1);
      const drawConditionReview = {
        bindings: selection.bindings.map((binding, index) => ({
          trancheId: binding.trancheId, drawDate: binding.drawDate, otherConditionsMet: true,
          status: index === 0 && approvedForAnalysis ? "met" : "blocked",
          conditions: binding.conditions.map((condition) => ({
            ...condition, agreement: resolved(condition.agreement), permitCondition: resolved(condition.permitCondition),
            fulfillment: condition.fulfillment && { ...condition.fulfillment, source: resolved(condition.fulfillment.source) },
            lenderConfirmation: condition.lenderConfirmation && { ...condition.lenderConfirmation, source: resolved(condition.lenderConfirmation.source) },
            status: index === 0 ? (approvedForAnalysis ? "met" : "lender_confirmation_missing") : "fulfillment_missing",
          })),
        })),
      };
      const drawn = approvedForAnalysis ? 100_000_000 : 0;
      body = { calculationRunId, asOfDate: assumptions.asOfDate, analysisOnly: true, reportEligible: false,
        summary: { totalDrawn: drawn },
        draws: [{ date: "2026-02-01", trancheId: "선순위", reason: approvedForAnalysis ? null : "conditions_not_met",
          requested: 100_000_000, drawn, undrawnRequest: 100_000_000 - drawn }],
        drawConditionReview };
      const effectiveAssumptions = structuredClone(assumptions);
      effectiveAssumptions.tranches[0]!.draws[0]!.conditionsMet = approvedForAnalysis;
      effectiveAssumptions.tranches[0]!.draws[1]!.conditionsMet = false;
      stored.unshift({ calculationRunId, inputSnapshot: { assumptions: effectiveAssumptions, reason, drawConditionSelection: selection, drawConditionReview },
        resultSnapshot: body });
    }
    await route.fulfill({ json: body });
  });

  await page.goto("/project/" + projectId + "/pf-structure");
  await page.getByRole("link", { name: "인출 조건 검토" }).click();
  await page.getByRole("button", { name: "고급 JSON 입력", exact: true }).click();
  await expect(page.getByText("고급 JSON에서 연 금리 5%는 0.05로 입력합니다.", { exact: true })).toBeVisible();
  const modelInput = page.getByRole("textbox", { name: "검토 입력 (JSON)", exact: true });
  const advanced = structuredClone(originalAssumptions);
  advanced.tranches[0]!.commitment = 290_000_000;
  await modelInput.fill(JSON.stringify(advanced));
  await page.getByRole("button", { name: "입력 양식 사용", exact: true }).click();
  await page.getByLabel("약정한도 (원)").fill("300000000");
  const selectDraw = page.getByRole("combobox", { name: "연결할 인출 일정" });
  async function attachCondition(day: string, label: string): Promise<Locator> {
    await selectDraw.selectOption({ label: "선순위 · " + day });
    await page.getByRole("button", { name: "인출 일정 연결" }).click();
    const binding = page.getByRole("group", { name: "선순위 · " + day, exact: true });
    await binding.getByRole("textbox", { name: "인출 조건 이름" }).fill(label);
    await binding.getByRole("combobox", { name: "대출 약정 문서" }).selectOption(agreement.archiveId);
    await binding.getByRole("textbox", { name: "대출 약정 위치" }).fill("제4조");
    await binding.getByRole("combobox", { name: "인허가 조건 문서" }).selectOption(permit.archiveId);
    await binding.getByRole("textbox", { name: "인허가 조건 위치" }).fill("별지 2쪽");
    return binding;
  }
  const first = await attachCondition("2026-02-01", "착공 신고 수리 확인");
  await first.getByRole("button", { name: "이행 증빙 연결" }).click();
  await first.getByLabel("이행 증빙 날짜").fill("2026-01-25");
  await first.getByRole("combobox", { name: "이행 증빙 문서" }).selectOption(completion.archiveId);
  await first.getByRole("textbox", { name: "이행 증빙 위치" }).fill("1쪽");
  await attachCondition("2026-03-01", "후속 신고 확인");
  await page.getByRole("textbox", { name: "입력 근거와 검토 사유" }).fill("인허가 이행일과 대주 확인 검토");
  await page.getByRole("button", { name: "분석안 계산·저장" }).click();

  const results = page.getByRole("region", { name: "인출 결정과 증빙" });
  await expect(results).toContainText("보류 · 인출 선행조건 미충족");
  await expect(results).toContainText("2026-03-01 · 분석 기준일 이후 · 미계산");
  await expect(results.getByText("착공 신고 수리 확인 · 대주 확인 필요")).toBeVisible();
  await results.getByText("연결한 조건과 증빙", { exact: true }).click();
  await expect(results.getByRole("link", { name: agreement.fileName })).toHaveAttribute(
    "href", "/project/" + projectId + "/documents/review?archiveId=" + agreement.archiveId,
  );

  await page.reload();
  await page.getByRole("button", { name: "저장한 검토안 보기" }).click();
  await page.getByRole("combobox", { name: "저장한 검토안" }).selectOption("draw-run-1");
  await page.getByRole("button", { name: "고급 JSON 입력", exact: true }).click();
  const editable = JSON.parse(await modelInput.inputValue()) as typeof originalAssumptions;
  expect(editable).toEqual(originalAssumptions);
  await expect(results).toContainText("보류 · 인출 선행조건 미충족");
  await expect(first.getByRole("textbox", { name: "이행 증빙 위치" })).toHaveValue("1쪽");
  await first.getByRole("button", { name: "대주 확인 연결" }).click();
  await first.getByLabel("대주 확인 날짜").fill("2026-01-28");
  await first.getByRole("combobox", { name: "대주 확인 문서" }).selectOption(confirmation.archiveId);
  await first.getByRole("textbox", { name: "대주 확인 위치" }).fill("확인란");
  await page.getByRole("button", { name: "분석안 계산·저장" }).click();
  await expect(results).toContainText("인출 반영");
  await results.getByText("연결한 조건과 증빙", { exact: true }).click();
  await expect(results).toContainText("착공 신고 수리 확인 · 인출일까지 증빙 충족");
  await expect(results.getByRole("link", { name: confirmation.fileName })).toBeVisible();
});
