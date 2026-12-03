import { expect, test } from "@playwright/test";

test("a located comparable draft is only written after review and stays identical on retry", async ({ page }) => {
  const projectId = "market-draft-qa";
  const archiveId = "a".repeat(64);
  const writes: unknown[] = [];

  await page.route("**/api/backend/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith("/auth/me")) {
      return route.fulfill({ json: {
        authenticated: true,
        user: { userId: "analyst", tenantId: "tenant", role: "analyst", status: "active" },
        permissions: ["project:read", "project:write"],
      } });
    }
    if (path.endsWith("/workspace/context")) return route.fulfill({ json: { projectId, projectMemory: { projectName: "시장성" }, pageData: {} } });
    if (path.endsWith("/source-documents")) {
      return route.fulfill({ json: [{ archiveId, originalFileName: "비교사례 원본.xlsx" }] });
    }
    if (path.endsWith("/projects/" + projectId) && request.method() === "PUT") {
      writes.push(request.postDataJSON());
      return route.fulfill(writes.length === 1 ? { status: 503 } : { json: {} });
    }
    if (path.endsWith("/orchestrations") || path.endsWith("/snapshots")) return route.fulfill({ json: [] });
    return route.fulfill({ json: {} });
  });

  await page.goto("/project/" + projectId + "/orchestration?track=development", { waitUntil: "domcontentloaded" });
  const draft = page.locator("#market-comparable-entry");
  await draft.getByText("비교사례 근거 추가").click();
  await draft.getByLabel("보관 원본").selectOption(archiveId);
  await draft.getByLabel("비교사례 이름").fill("인근 단지 84형");
  await draft.getByLabel("Excel 시트").fill("공급금액");
  await draft.getByLabel("가격 셀").fill("K12");
  await draft.getByLabel("가격 유형").selectOption("official_presale_offer");
  await draft.getByLabel("상품 유형").selectOption("apartment");
  await draft.getByLabel("평당가의 면적 기준").selectOption("supply");
  await draft.getByLabel("기준 면적(㎡)").fill("112.5");
  await draft.getByLabel("평당가(원)").fill("33000000");
  await draft.getByLabel("가격 기준일").fill("2026-11-01");
  await draft.getByLabel("사업지에서 직선거리(m)").fill("510");
  await draft.getByLabel("부가세(선택)").selectOption("included");
  await draft.getByLabel("포함 품목(선택)").fill("발코니 확장");
  await draft.getByRole("button", { name: "후보 확인" }).click();

  await expect(draft.getByText(/공급금액 K12/)).toBeVisible();
  expect(writes).toEqual([]);
  await draft.getByRole("button", { name: "비교 후보 저장" }).click();
  await expect(draft.getByRole("alert")).toContainText("같은 내용을 다시 저장");
  await draft.getByRole("button", { name: "비교 후보 저장" }).click();
  await expect(draft.getByRole("status")).toContainText("비교사례 후보를 저장했습니다");
  expect(writes).toHaveLength(2);
  expect(writes[0]).toEqual(writes[1]);
  const patch = writes[1] as { market: { comparableDrafts: Record<string, unknown> } };
  const [key] = Object.keys(patch.market.comparableDrafts);
  if (!key) throw new Error("Expected one persisted market draft");
  expect(key).toMatch(/^market-draft:/);
  expect(patch.market.comparableDrafts[key]).toEqual({
    name: "인근 단지 84형", sourceName: "비교사례 원본.xlsx",
    sourceDocument: { archiveId }, sourceLocator: { sheetName: "공급금액", cellReference: "K12" },
    priceType: "official_presale_offer", comparableCategory: "presale", productType: "apartment",
    areaBasis: "supply", areaSqm: 112.5, pricePerPy: 33_000_000, baseDate: "2026-11-01",
    distanceM: 510, priceIncludesVat: true, includedItems: ["발코니 확장"],
  });
});
