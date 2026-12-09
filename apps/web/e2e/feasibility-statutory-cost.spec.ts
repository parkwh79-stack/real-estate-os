import { expect, test, type Page } from "@playwright/test";

test.setTimeout(90_000);
test.use({ actionTimeout: 12_000 });

async function verifyStatutoryCostWorkflow(page: Page, publicOnly: boolean) {
  const projectId = "statutory-demo";
  const baseRunId = "saved-cost-basis";
  const savedRunId = "statutory-review-run";
  const revisedRunId = "statutory-reconciled-run";
  const financialInputHash = "a".repeat(64);
  const document = { archiveId: "b".repeat(64), fileName: "학교용지부담금 고지서.pdf" };
  const businessEvent = { status: "actual", kind: "sale_notice_approval", eventDate: "2025-07-31",
    archiveId: document.archiveId, location: "1쪽 사업 승인일" };
  const lawBasis = {
    schemaVersion: "realytics-school-site-law-basis-v1", basisHash: "d".repeat(64),
    event: { status: "actual", kind: "sale_notice_approval", date: businessEvent.eventDate,
      sourceLocator: { ...document, location: businessEvent.location } },
    editionStatus: publicOnly ? "edition_unconfirmed" : "edition_verified", applicability: "unknown",
    edition: publicOnly ? null : { title: "학교용지 확보 등에 관한 특례법", officialVersionId: "test-edition",
      effectiveFrom: "2025-01-01", effectiveTo: null, contentHash: "sha256:" + "f".repeat(64),
      url: "https://www.law.go.kr/LSW/lsInfoP.do?lsiSeq=123", provisions: [] },
    publicReference: publicOnly ? { officialVersionId: "267343", effectiveFrom: "2025-06-21",
      url: "https://www.law.go.kr/LSW/lsInfoP.do?efYd=20250621&lsiSeq=267343",
      amendmentUrl: "https://www.law.go.kr/LSW/lsInfoP.do?efYd=20250621&lsiSeq=267343&viewCls=lsRvsDocInfoR" } : undefined,
    publicEstimateRule: publicOnly ? { source: "public_official_text", officialId: "000894",
      officialVersionId: "267343", effectiveFrom: "2025-06-21", analysisOnly: true, ratePerThousand: 4,
      requiredEvent: "sale_notice_approval",
      article: { path: "제5조의2 제2항 제1호", contentHash: "sha256:" + "a".repeat(64),
        url: "https://www.law.go.kr/LSW/lsInfoR.do?lsiSeq=267343&efYd=20250621#J5:2" },
      transition: { path: "법률 제20568호 부칙 제2조", contentHash: "sha256:" + "b".repeat(64),
        url: "https://www.law.go.kr/LSW/lsInfoR.do?lsiSeq=267343&efYd=20250621#ar11264293" },
    } : undefined,
  };
  const reviewedCost = {
    key: "school_site_charge",
    amountKrw: 25_000_000,
    amountKind: "notified",
    inclusion: "additional",
    location: "고지서 2쪽",
    reason: "고지액 확인 및 기존 원본 소계와 대사",
    paymentMonthIndex: 2,
  };
  const resultSnapshot = {
    summary: { maxMinus: 100_000_000, maxMinusMonth: 3 },
    monthlyCashFlow: [0, 1, 2].map((monthIndex) => ({ monthIndex, endingCash: 100_000_000 })),
  };
  const baseRun = { calculationRunId: baseRunId, engineKey: "cash_flow_engine", resultSnapshot };
  const anotherRun = { ...baseRun, calculationRunId: "latest-other-run" };
  const savedItem = {
    ...reviewedCost,
    label: "학교용지부담금",
    legalBasis: lawBasis,
    sourceLocator: { ...document, location: reviewedCost.location },
  };
  const savedRun = {
    calculationRunId: savedRunId,
    engineKey: "cash_flow_engine",
    resultSnapshot,
    inputSnapshot: {
      statutoryCostSelection: {
        schemaVersion: "realytics-statutory-cost-selection-v1",
        baseCalculationRunId: baseRunId,
        additionalCostKrw: reviewedCost.amountKrw,
        items: [savedItem],
      },
    },
  };
  const partialReceipt = { archiveId: document.archiveId, location: "납부 증빙 3쪽", paidOn: "2025-08-16", amountKrw: 7_000_000 };
  const revisedCost = { ...reviewedCost, amountKrw: 30_000_000, paymentMonthIndex: 1 };
  const revisedRun = {
    ...savedRun,
    calculationRunId: revisedRunId,
    inputSnapshot: { statutoryCostSelection: {
      ...savedRun.inputSnapshot.statutoryCostSelection,
      previousReviewCalculationRunId: savedRunId,
      additionalCostKrw: revisedCost.amountKrw,
      items: [{ ...savedItem, ...revisedCost, previousAdoption: savedItem,
        amountRecords: {
          notified: { amountKrw: revisedCost.amountKrw, paymentMonthIndex: 1, sourceLocator: savedItem.sourceLocator },
          paid: { amountKrw: partialReceipt.amountKrw, paidOn: partialReceipt.paidOn, paymentMonthIndex: null,
            sourceLocator: { ...document, location: partialReceipt.location } },
        } }],
    } },
  };
  const submissions: unknown[] = [];
  let exactReopens = 0;
  let listShowsSavedRun = false;
  await page.route("**/api/backend/**", async (route) => {
    const url = new URL(route.request().url());
    let body: unknown = {};
    if (url.pathname.endsWith("/auth/me")) {
      body = {
        authenticated: true,
        user: { userId: "analyst", role: "analyst", status: "active", tenantId: "demo" },
        session: { userId: "analyst", tenantId: "demo" },
        permissions: ["project:read", "project:analyze"],
      };
    } else if (url.pathname.endsWith("/workspace/context")) {
      body = { projectId, projectMemory: { projectName: "법정 비용 검증" }, pageData: {} };
    } else if (url.pathname.endsWith("/calculation-runs/" + revisedRunId)) {
      body = revisedRun;
    } else if (url.pathname.endsWith("/calculation-runs/" + savedRunId)) {
      exactReopens += 1;
      body = savedRun;
    } else if (url.pathname.endsWith("/cashflow-export-eligibility")) {
      body = { anchorCalculationRunId: url.searchParams.get("anchorCalculationRunId"), scopes: {
        full: { available: true }, monthly_cashflow: { available: true }, editable_cashflow: { available: true },
      } };
    } else if (url.pathname.endsWith("/calculation-runs")) {
      body = { records: url.searchParams.get("engine_key") === "cash_flow_engine"
        ? [...(submissions.length > 1 ? [revisedRun] : []), ...(listShowsSavedRun ? [savedRun] : []), anotherRun, baseRun]
        : [] };
    } else if (url.pathname.endsWith("/statutory-cost-review")) {
      body = {
        items: [{
          key: reviewedCost.key,
          label: "학교용지부담금",
          status: "unknown",
          amountKrw: null,
          missingInputs: ["부과 대상 분양가격"],
          evidence: [],
        }, {
          key: "building_artwork",
          label: "건축물 미술작품 설치·출연",
          status: "unknown",
          amountKrw: null,
          missingInputs: ["관할 기준 건축비"],
          evidence: [],
        }],
        basisRuns: [{
          calculationRunId: anotherRun.calculationRunId,
          financialInputHash: "c".repeat(64),
          createdAt: "2026-11-18T02:00:00Z",
          totalProjectCost: 350_000_000,
          lastMonthIndex: 2,
        }, {
          calculationRunId: baseRunId,
          financialInputHash,
          createdAt: "2026-11-18T01:00:00Z",
          totalProjectCost: 300_000_000,
          lastMonthIndex: 2,
        }],
        documents: [document],
      };
    } else if (url.pathname.endsWith("/statutory-cost-review/school-site-law-basis")) {
      expect(route.request().postDataJSON()).toEqual(businessEvent);
      body = lawBasis;
    } else if (url.pathname.endsWith("/statutory-cost-review/calculate")) {
      submissions.push(route.request().postDataJSON());
      body = { calculationRunId: submissions.length === 1 ? savedRunId : revisedRunId };
    }
    await route.fulfill({ json: body });
  });

  await page.goto(`/project/${projectId}/feasibility`);
  const header = page.locator("summary").filter({ hasText: /^법정 비용 검토/ });
  await header.click();
  const schoolArticle = page.locator("article").filter({ has: page.getByRole("heading", { name: "학교용지부담금" }) });
  await expect(schoolArticle).toContainText("산정액 미확인");
  const basis = page.getByLabel("기준 현금흐름");
  await expect(basis).toHaveValue(anotherRun.calculationRunId);
  await basis.selectOption(baseRunId);
  await page.getByRole("checkbox", { name: "학교용지부담금 채택 검토" }).check();
  await page.getByLabel("학교용지부담금 금액(원)").fill(String(reviewedCost.amountKrw));
  await page.getByRole("combobox", { name: /^금액 구분/ }).selectOption(reviewedCost.amountKind);
  await page.getByLabel("기준 사업비 반영").selectOption(reviewedCost.inclusion);
  await page.getByLabel(/납부 월차/).fill(String(reviewedCost.paymentMonthIndex));
  await page.getByRole("combobox", { name: /^근거 문서/ }).selectOption(document.archiveId);
  await page.getByLabel("문서 위치").fill(reviewedCost.location);
  await page.getByLabel("포함 여부를 확인한 근거").fill(reviewedCost.reason);
  await page.getByLabel("사건일 상태").selectOption("actual");
  await page.getByLabel("검토 기준 사건").selectOption(businessEvent.kind);
  await page.getByLabel("사업 사건일", { exact: true }).fill(businessEvent.eventDate);
  await page.getByLabel("사건 증빙 문서").selectOption(document.archiveId);
  await page.getByLabel("사건 증빙 위치").fill(businessEvent.location);
  await expect(page.getByRole("button", { name: "법정 비용 반영·계산 저장" })).toBeDisabled();
  await page.getByRole("button", { name: "사건일 법령 판본 조회" }).click();
  if (lawBasis.publicReference) {
    await expect(page.getByText(/해당 날짜의 공식 판본 미확인/)).toBeVisible();
    await expect(page.getByRole("link", { name: "원문 보기", exact: true })).toHaveAttribute("href", lawBasis.publicReference.url);
    await expect(page.getByText("공개 시행본에서 추정 산식 확인 · 4/1,000")).toBeVisible();
    await expect(page.getByRole("link", { name: "법률 제20568호 부칙 제2조", exact: true }))
      .toHaveAttribute("href", lawBasis.publicEstimateRule!.transition.url);
  } else {
    await expect(page.getByText(/해당 날짜의 공식 판본 확인/)).toBeVisible();
  }
  await page.getByRole("button", { name: "법정 비용 반영·계산 저장" }).click();

  await expect(header).toContainText("이 실행에 1건 반영");
  expect(exactReopens).toBeGreaterThan(0);
  expect(submissions).toEqual([{
    baseCalculationRunId: baseRunId,
    expectedFinancialInputHash: financialInputHash,
    schoolSiteEvent: { ...businessEvent, expectedBasisHash: lawBasis.basisHash },
    items: [{ ...reviewedCost, archiveId: document.archiveId }],
  }]);

  listShowsSavedRun = true;
  await page.reload();
  await header.click();
  await expect(page.getByText("이 실행의 법정 비용 · 추가 25,000,000원")).toBeVisible();
  await expect(page.getByText(/학교용지부담금 · 25,000,000원 · 고지액 · M2 추가/)).toContainText(document.fileName);
  await expect(basis).toHaveValue(baseRunId);
  await expect(page.getByRole("combobox", { name: /^근거 문서/ })).toHaveValue(document.archiveId);
  await expect(page.getByLabel(/납부 월차/)).toHaveValue("2");
  await expect(page.getByLabel("사업 사건일", { exact: true })).toHaveValue(businessEvent.eventDate);
  if (lawBasis.publicReference) {
    await expect(page.getByRole("link", { name: "개정문·부칙 보기" }).first()).toHaveAttribute("href", lawBasis.publicReference.amendmentUrl);
  } else {
    await expect(page.getByText(/판본 test-edition/).first()).toBeVisible();
  }

  if (!publicOnly) {
    await page.getByLabel("학교용지부담금 금액(원)").fill(String(revisedCost.amountKrw));
    await page.getByLabel(/납부 월차/).fill(String(revisedCost.paymentMonthIndex));
    await page.getByRole("checkbox", { name: "학교용지부담금 실납부 증빙 기록" }).check();
    await page.getByLabel("영수증 금액(원)").fill(String(partialReceipt.amountKrw));
    await page.getByLabel("실제 납부일", { exact: true }).fill(partialReceipt.paidOn);
    await page.getByLabel("납부 증빙 문서").selectOption(partialReceipt.archiveId);
    await page.getByLabel("납부 증빙 위치").fill(partialReceipt.location);
    await page.getByRole("button", { name: "법정 비용 반영·계산 저장" }).click();
    await expect(page.getByText(/채택액 차이 \+5,000,000원/)).toBeVisible();
    expect(submissions[1]).toEqual({
      baseCalculationRunId: baseRunId, expectedFinancialInputHash: financialInputHash,
      previousReviewCalculationRunId: savedRunId,
      schoolSiteEvent: { ...businessEvent, expectedBasisHash: lawBasis.basisHash },
      items: [{ ...revisedCost, archiveId: document.archiveId, paymentEvidence: partialReceipt }],
    });
    await expect(page.getByText(/실납부액 · 7,000,000원 · 실제 납부일 2025-08-16/)).toBeVisible();
    await page.getByRole("button", { name: /^직전 검토안 열기/ }).click();
    await expect(page.getByText("이 실행의 법정 비용 · 추가 25,000,000원")).toBeVisible();
    await page.getByRole("button", { name: "최신 검토안 열기" }).click();
    await expect(page.getByText("이 실행의 법정 비용 · 추가 30,000,000원")).toBeVisible();
  }

  await page.goto(`/project/${projectId}/cashflow`);
  await expect(page.getByRole("link", { name: "전체 PF 계산서 Excel" })).toHaveAttribute(
    "href", `/api/projects/${projectId}/cashflow/export?anchorCalculationRunId=${publicOnly ? savedRunId : revisedRunId}`,
  );
}

test("법정 비용을 검증 판본과 월차에 연결해 저장하고 다시 연다", async ({ page }) => {
  await verifyStatutoryCostWorkflow(page, false);
});

test("공개 시행본과 부칙을 같은 법정 비용 실행에서 다시 연다", async ({ page }) => {
  await verifyStatutoryCostWorkflow(page, true);
});

test("분양가와 학교용지부담금은 검토 계산 저장과 별도로 미리 본다", async ({ page }) => {
  const archiveId = "b".repeat(64);
  const basisHash = "d".repeat(64);
  const approval = { archiveId, fileName: "분양공고 승인서.pdf" };
  const componentRows = [
    { key: "landCost", label: "택지비 합계", amountPerUnitKrw: 300_000_000 },
    { key: "aboveGroundBasicConstructionCost", label: "지상층 기본형건축비", amountPerUnitKrw: 190_000_000 },
    { key: "belowGroundBasicConstructionCost", label: "지하층 기본형건축비", amountPerUnitKrw: 40_000_000 },
    { key: "constructionAddOns", label: "건축비 가산비", amountPerUnitKrw: 0 },
  ].map((row) => ({ ...row, source: { documentSourceId: archiveId, locator: "원가표 4쪽" } }));
  const amendmentTransition = { path: "법률 제21722호 부칙 제2조부터 제4조", contentHash: "sha256:" + "e".repeat(64),
    url: "https://www.law.go.kr/LSW/lsInfoR.do?lsiSeq=286359&efYd=20261203" };
  const basis = {
    basisHash,
    event: { status: "actual", kind: "sale_notice_approval", date: "2026-12-03", sourceLocator: { ...approval, location: "1쪽" } },
    editionStatus: "edition_verified",
    edition: { title: "학교용지 확보 등에 관한 특례법", officialVersionId: "286359", effectiveFrom: "2026-12-03", provisions: [],
      chargeEstimateRule: { amendmentTransition } },
  };
  let saved = 0;
  await page.route("**/api/backend/**", async (route) => {
    const url = new URL(route.request().url());
    let body: unknown = {};
    if (url.pathname.endsWith("/auth/me")) {
      body = {
        authenticated: true, user: { userId: "analyst", role: "analyst", status: "active", tenantId: "demo" },
        session: { userId: "analyst", tenantId: "demo" }, permissions: ["project:read", "project:analyze"],
      };
    } else if (url.pathname.endsWith("/statutory-cost-review")) {
      body = {
        items: [{ key: "school_site_charge", label: "학교용지부담금", status: "unknown", amountKrw: null, missingInputs: [], evidence: [] }],
        basisRuns: [], documents: [approval],
      };
    } else if (url.pathname.endsWith("/housing-sale-price-review/preview") && route.request().postDataJSON().costBreakdown) {
      expect(route.request().postDataJSON()).toEqual({
        housingType: "84A", unitCount: 100, researchAsOfDate: "2026-12-03",
        costBreakdown: {
          basisEvent: "recruitment_approval_application", confirmedSameScope: true,
          ...Object.fromEntries(componentRows.map(({ key, amountPerUnitKrw, source }) => [key, { amountPerUnitKrw, source }])),
        },
      });
      body = {
        status: "documents_required", proposedRevenueKrw: null, documentedUpperRevenueKrw: null,
        differencePerUnitKrw: null, differenceTotalKrw: null, source: null, requiredDocuments: [],
        costEstimate: {
          status: "calculated", analysisOnly: true, basisDate: "2026-12-03",
          estimatedPricePerUnitKrw: 530_000_000, estimatedRevenueKrw: 53_000_000_000,
          differencePerUnitKrw: null, differenceTotalKrw: null, missingLawTitles: [],
          components: componentRows.map(({ key, amountPerUnitKrw, source }) => ({ key, amountPerUnitKrw, source: { ...source, filename: approval.fileName } })),
          formulaReference: { title: "공동주택 분양가격의 산정 등에 관한 규칙", article: "제7조", officialVersionId: "288503",
            url: "https://www.law.go.kr/LSW/lsInfoP.do?lsiSeq=288503" },
        },
      };
    } else if (url.pathname.endsWith("/housing-sale-price-review/preview")) {
      expect(route.request().postDataJSON()).toEqual({
        housingType: "84A", unitCount: 100, proposedPricePerUnitKrw: 500_000_000,
        documentedUpperPricePerUnitKrw: 480_000_000, source: { documentSourceId: archiveId, locator: "2쪽" },
        researchAsOfDate: "2026-12-03",
      });
      body = {
        status: "exceeds_entered_limit", proposedRevenueKrw: 50_000_000_000,
        documentedUpperRevenueKrw: 48_000_000_000, differencePerUnitKrw: 20_000_000, differenceTotalKrw: 2_000_000_000,
        source: { documentSourceId: archiveId, filename: approval.fileName, locator: "2쪽" },
        requiredDocuments: ["대상 사업 적용 여부 확인"],
        lawResearch: {
          asOfDate: "2026-12-03",
          lookupStatus: { 주택법: "reference_found", "주택법 시행령": "published_edition" }, requiredProjectEvidence: [],
          references: [{ title: "주택법", article: "제57조", url: "https://law.go.kr/lsLinkCommonInfo.do?lsJoLnkSeq=1016146401" }],
          publicReferences: [{ title: "주택법 시행령", officialVersionId: "291993", effectiveFrom: "2026-11-24",
            url: "https://www.law.go.kr/LSW/lsInfoP.do?lsiSeq=291993" }],
        },
      };
    } else if (url.pathname.endsWith("/school-site-law-basis")) {
      body = basis;
    } else if (url.pathname.endsWith("/school-site-estimate")) {
      expect(route.request().postDataJSON()).toEqual({
        event: { status: "actual", kind: "sale_notice_approval", eventDate: "2026-12-03", archiveId, location: "1쪽" },
        expectedBasisHash: basisHash, chargeableSalePriceKrw: 48_000_000_000,
        archiveId, location: "3쪽", confirmChargeableBasis: true, confirmApplicableTransitionalRules: true,
      });
      body = {
        status: "estimated", estimatedAmountKrw: 192_000_000, chargeableSalePriceKrw: 48_000_000_000,
        ratePerThousand: 4, sourceLocator: { ...approval, location: "3쪽" }, basis, analysisOnly: true,
        message: "공동주택 검토 추정액", transitionReviewConfirmed: true,
      };
    } else if (url.pathname.endsWith("/statutory-cost-review/calculate")) {
      saved += 1;
    }
    await route.fulfill({ json: body });
  });

  await page.goto("/project/statutory-preview/feasibility");
  await page.locator("summary").filter({ hasText: /^법정 비용 검토/ }).click();
  await page.getByText("분양가상한제 검토", { exact: true }).click();
  await page.getByLabel("주택형", { exact: true }).fill("84A");
  await page.getByLabel("해당 주택형 분양 세대수").fill("100");
  await page.getByLabel("제안가 (세대당 원)").fill("500000000");
  await page.getByLabel("문서 기재 상한 (세대당 원)").fill("480000000");
  await page.getByLabel("상한 기재 문서").selectOption(archiveId);
  await page.getByLabel("상한 기재 위치").fill("2쪽");
  await page.getByLabel("법령 조회 기준일 (선택)").fill("2026-12-03");
  await page.getByRole("button", { name: "분양가 검토 미리보기" }).click();
  await expect(page.getByText(/합계 2,000,000,000원/)).toBeVisible();
  await expect(page.getByRole("link", { name: "주택법 제57조" })).toBeVisible();
  await expect(page.getByText("주택법 시행령 · 공개 시행본 확인")).toBeVisible();
  await expect(page.getByRole("link", { name: "주택법 시행령", exact: true })).toHaveAttribute("href", "https://www.law.go.kr/LSW/lsInfoP.do?lsiSeq=291993");

  await page.getByLabel("분양가 검토 방식").selectOption("components");
  await page.getByLabel("제안가 (세대당 원)").fill("");
  await page.getByRole("combobox", { name: "산정 기준 사건", exact: true }).selectOption("recruitment_approval_application");
  await page.getByLabel("산정 기준 사건일", { exact: true }).fill("2026-12-03");
  for (const row of componentRows) {
    await page.getByLabel(row.label + " (세대당 원)", { exact: true }).fill(String(row.amountPerUnitKrw));
    await page.getByRole("combobox", { name: row.label + " 원본", exact: true }).selectOption(archiveId);
    await page.getByLabel(row.label + " 위치", { exact: true }).fill(row.source.locator);
  }
  await page.getByRole("checkbox", { name: /택지비를 함께 산정하는 일반 공동주택/ }).check();
  await page.getByRole("button", { name: "분양가 검토 미리보기" }).click();
  await expect(page.getByText(/세대당 530,000,000원 · 전체 검토 분양수입 53,000,000,000원/)).toBeVisible();
  await expect(page.getByRole("link", { name: "공동주택 분양가격의 산정 등에 관한 규칙 제7조" })).toBeVisible();
  await page.getByText("비용별 금액과 보관 근거", { exact: true }).click();
  await expect(page.getByText(/건축비 가산비 · 0원/)).toBeVisible();

  await page.getByRole("checkbox", { name: "학교용지부담금 채택 검토" }).check();
  await page.getByLabel("사건일 상태").selectOption("actual");
  await page.getByLabel("검토 기준 사건").selectOption("sale_notice_approval");
  await page.getByLabel("사업 사건일", { exact: true }).fill("2026-12-03");
  await page.getByLabel("사건 증빙 문서").selectOption(archiveId);
  await page.getByLabel("사건 증빙 위치").fill("1쪽");
  await page.getByRole("button", { name: "사건일 법령 판본 조회" }).click();
  await page.getByText("학교용지부담금 추정", { exact: true }).click();
  await page.getByLabel("부과 대상 분양가격 합계 (원)").fill("48000000000");
  await page.getByLabel("금액 산출 원본").selectOption(archiveId);
  await page.getByLabel("금액 산출 위치").fill("3쪽");
  await page.getByRole("checkbox", { name: /최초 승인일과 적용례/ }).check();
  await expect(page.getByRole("button", { name: "추정액 미리보기" })).toBeDisabled();
  await page.getByRole("checkbox", { name: /제21722호 부칙 제2~4조/ }).check();
  await page.getByRole("button", { name: "추정액 미리보기" }).click();
  await expect(page.getByText("검토 추정액 192,000,000원")).toBeVisible();
  await page.getByRole("button", { name: "추정액을 검토 입력에 가져오기" }).click();
  await expect(page.getByLabel("학교용지부담금 금액(원)")).toHaveValue("192000000");
  await expect(page.getByRole("button", { name: "법정 비용 반영·계산 저장" })).toBeDisabled();
  expect(saved).toBe(0);
});
