import { expect, test, type Page } from "@playwright/test";

function planningRow(assetType: string, assetTypeLabel: string, scenarioEligibility?: Record<string, unknown>) {
  return { assetType, assetTypeLabel, grossFloorAreaSqm: 15_000, exclusiveAreaSqm: 11_250,
    efficiency: 0.75, unitCount: 100, parkingSpaces: 120, salesRevenue: 20_000_000_000,
    pricePerPy: 30_000_000, assumptionBasis: "planning_benchmark", scenarioEligibility };
}

async function openPlanning(page: Page, rows: ReturnType<typeof planningRow>[]) {
  const writes: string[] = [];
  await page.route("**/api/backend/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    let body: unknown = {};
    if (path.endsWith("/auth/me")) body = { authenticated: true,
      user: { userId: "analyst", role: "analyst", status: "active", tenantId: "synthetic" },
      session: { userId: "analyst", tenantId: "synthetic" }, permissions: ["project:read", "project:analyze"] };
    else if (path.endsWith("/workspace/context")) body = { projectId: "planning-eligibility", projectMemory: { projectName: "상품기획 상태 검증" }, pageData: {} };
    else if (path.endsWith("/product-planning/compare")) {
      expect(request.method()).toBe("POST");
      expect(request.postDataJSON()).toEqual({});
      body = { schemaVersion: "realytics-product-planning-v1", rows, recommendationStatus: "blocked", topByValue: null };
    }
    if (request.method() !== "GET" && !path.endsWith("/product-planning/compare")) writes.push(path);
    await route.fulfill({ json: body });
  });
  await page.goto("/project/planning-eligibility/asset-comparison?track=pf", { waitUntil: "domcontentloaded" });
  const panel = page.getByRole("region", { name: "자산유형별 상품기획", exact: true });
  await expect(panel.getByRole("table")).toBeVisible({ timeout: 60_000 });
  return { panel, writes };
}

test("상품기획 행마다 서버의 부적합·자료부족·승인 전 상태와 보완할 기준을 보여준다", async ({ page }) => {
  const { panel, writes } = await openPlanning(page, [
    planningRow("apartment", "아파트", { eligibility: "ineligible", reportGrade: false, appliedFar: 400, legalFar: 300,
      blockingConstraintIds: ["LEGAL_FAR_EXCEEDED"], conditionIds: [] }),
    planningRow("officetel", "오피스텔", { eligibility: "not_assessable", reportGrade: false, appliedFar: 250, legalFar: 300,
      blockingConstraintIds: ["SITE_AREA_MISMATCH", "PNU_MISSING"], conditionIds: [] }),
    planningRow("commercial", "상업시설", { eligibility: "conditional", reportGrade: false, appliedFar: 250, legalFar: 300,
      blockingConstraintIds: [], conditionIds: ["CONSTRAINT_SNAPSHOT_APPROVAL_REQUIRED"] }),
  ]);
  const apartment = panel.getByRole("row").filter({ hasText: "아파트" });
  await expect(apartment).toContainText("입력 기준 부적합");
  await expect(apartment).toContainText("200억");
  const exceeds = apartment.getByText("시나리오 비교 용적률이 입력된 허용 용적률을 초과합니다. 적용 기준과 인센티브 조건, 승인 도서의 용적률 산정 면적을 대조하세요.", { exact: true });
  await expect(exceeds).not.toBeVisible();
  await apartment.locator("summary").click();
  await expect(exceeds).toBeVisible();
  await expect(apartment.getByText("시나리오 비교 용적률", { exact: true })).toBeVisible();
  await expect(apartment.getByText("400%", { exact: true })).toBeVisible();
  await expect(apartment.getByText("300%", { exact: true })).toBeVisible();
  const officetel = panel.getByRole("row").filter({ hasText: "오피스텔" });
  await expect(officetel).toContainText("자료 보완 필요");
  await officetel.locator("summary").click();
  await expect(officetel).toContainText("원대지·실대지·기부채납 범위를 대조하세요.");
  await expect(officetel).toContainText("편입 필지의 PNU를 확인하세요.");
  const commercial = panel.getByRole("row").filter({ hasText: "상업시설" });
  await expect(commercial).toContainText("승인 근거 확인 필요");
  await commercial.locator("summary").click();
  await expect(commercial).toContainText("현재 결과는 승인 전 탐색용입니다.");
  await expect(panel.getByText("규제 기준 검토 통과", { exact: true })).toHaveCount(0);
  expect(writes).toEqual([]);
});

test("상품기획 상태 누락과 추가 조건을 통과로 해석하지 않고 승인 여부를 별도로 표시한다", async ({ page }) => {
  const { panel, writes } = await openPlanning(page, [
    planningRow("apartment", "아파트"),
    planningRow("officetel", "오피스텔", { eligibility: "eligible", reportGrade: false, appliedFar: 250, legalFar: 300 }),
    planningRow("commercial", "상업시설", { eligibility: "not_assessable", reportGrade: false,
      blockingConstraintIds: ["FUTURE_SERVER_REVIEW_CODE"] }),
    planningRow("logistics", "물류센터", { eligibility: "eligible", reportGrade: true, appliedFar: 250, legalFar: 300,
      blockingConstraintIds: [], conditionIds: [] }),
  ]);
  const apartment = panel.getByRole("row").filter({ hasText: "아파트" });
  await expect(apartment).toContainText("검토 상태 미확인");
  await apartment.locator("summary").click();
  await expect(apartment).toContainText("서버의 상세 검토 사유가 없습니다.");
  const officetel = panel.getByRole("row").filter({ hasText: "오피스텔" });
  await expect(officetel).toContainText("기준 충족 · 승인 근거 확인");
  const commercial = panel.getByRole("row").filter({ hasText: "상업시설" });
  await commercial.locator("summary").click();
  await expect(commercial).toContainText("추가 규제 검토 항목이 있습니다.");
  await expect(commercial).not.toContainText("FUTURE_SERVER_REVIEW_CODE");
  const logistics = panel.getByRole("row").filter({ hasText: "물류센터" });
  await expect(logistics).toContainText("규제 기준 검토 통과");
  await logistics.locator("summary").click();
  await expect(logistics).toContainText("최종 사업승인과 보고서 발행은 해당 검토에서 확인하세요.");
  expect(writes).toEqual([]);
});
