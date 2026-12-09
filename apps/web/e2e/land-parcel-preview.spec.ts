import { expect, test, type Page } from "@playwright/test";

test("land preview continues, retries unresolved parcels and saves only the selected current batch", async ({ page }) => {
  const projectId = "parcel-review-sample";
  const revision = "a".repeat(64);
  const pnu = (i: number) => `11110101001000${i}0000`;
  const previewBodies: unknown[] = [];
  let releaseSecondBatch: () => void = () => {};
  const secondBatch = new Promise<void>((resolve) => { releaseSecondBatch = resolve; });
  const saveBodies: unknown[] = [];
  const mapBodies: unknown[] = [];
  const row = (parcelIndex: number, status: "confirmed" | "ambiguous" = "confirmed") => ({
    parcelIndex,
    address: `합성동 ${parcelIndex}`,
    status,
    pnu: status === "confirmed" ? pnu(parcelIndex) : null,
    landUseStatus: status === "confirmed" ? "confirmed" : "not_queried",
    zoning: status === "confirmed" ? "제2종일반주거지역" : null,
    landUseSourceLocator: status === "confirmed" ? { sourceName: "VWorld 토지이용계획" } : null,
  });
  await page.route("**/api/backend/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/auth/me")) {
      return route.fulfill({ json: {
        authenticated: true,
        user: { userId: "review-user", tenantId: "review-tenant", role: "analyst", status: "active" },
        permissions: ["project:read", "project:analyze", "project:write"],
      } });
    }
    if (path.endsWith("/workspace/context")) {
      return route.fulfill({ json: {
        projectId,
        projectMemory: { projectName: "합성 필지 미리보기" },
        pageData: {
          landLedger: {
            summary: { parcelCount: 6, pnuCount: 1 },
            parcels: Array.from({ length: 6 }, (_, index) => ({
              sequence: index + 1, addressFragment: `합성동 ${index + 1}`,
              ...(index === 0 ? { pnu: pnu(1), normalizedLotNumber: "1", pnuResolution: { lotVerification: "verified" } } : {}),
            })),
          },
        },
      } });
    }
    if (path.endsWith("/legal-pod/preview")) {
      const body = route.request().postDataJSON() as { parcelOffset?: number; parcelIndexes?: number[] };
      previewBodies.push(body);
      const last = body.parcelOffset === 5;
      if (last) await secondBatch;
      const retry = Boolean(body.parcelIndexes);
      return route.fulfill({ json: {
        previewOnly: true,
        previewHash: (last ? "c" : retry ? "d" : "b").repeat(64),
        legalReview: {},
        recruitmentReadiness: {
          status: "evidence_unconfirmed",
          message: "착공·모집 일정을 확인할 근거가 남아 있습니다.",
          route: "ordinary_concurrent",
          useClassification: "housing",
          evidence: {
            startReportAccepted: {
              label: "착공신고필증 또는 착공신고 수리 통지",
              value: "2026-10-01",
              status: "confirmed",
              sources: [{ candidateId: "start-report", locator: { sourceDocumentId: "f".repeat(64), pageNumber: 2 } }],
            },
            startConfirmed: { label: "승인권자의 착공 확인", value: null, status: "unconfirmed", sources: [] },
          },
          legalReferences: [{ title: "주택법 제16조", url: "https://www.law.go.kr/LSW/lsLinkCommonInfo.do?lsJoLnkSeq=1034005181" }],
        },
        parcelBatch: {
          parcelRevision: revision,
          totalParcels: 6,
          nextOffset: last || retry ? null : 5,
          rows: last ? [row(6)] : retry ? [row(2)] : [row(1), row(2, "ambiguous"), row(3), row(4), row(5)],
          jurisdictions: [{ jurisdictionCode: "11110", jurisdictionName: "합성구", zoning: "제2종일반주거지역", parcelIndexes: last ? [6] : retry ? [2] : [1, 3, 4, 5] }],
        },
      } });
    }
    if (path.endsWith("/legal-pod/preview-map")) {
      const body = route.request().postDataJSON() as { pnu: string };
      mapBodies.push(body);
      return route.fulfill({ json: {
        parcelGeoJson: { type: "FeatureCollection", features: [] },
        parcelBoundary: { status: "provider_unavailable", pnu: body.pnu, provider: "VWorld" },
      } });
    }
    if (path.endsWith("/legal-pod/preview-summary") && route.request().method() === "POST") {
      saveBodies.push(route.request().postDataJSON());
      return route.fulfill({ json: { recordId: "saved-preview-batch", summary: { parcels: [{ parcelIndex: 2, parcelLabel: "합성동 2", pnu: pnu(2) }] } } });
    }
    return route.fulfill({ json: {} });
  });

  await page.goto(`/project/${projectId}/land?track=development`, { waitUntil: "domcontentloaded" });
  await page.getByRole("button", { name: "토지·인허가 미리보기", exact: true }).click();
  const preview = page.getByRole("heading", { name: "필지별 조회 진행" }).locator("..").locator("..");
  await expect(preview.getByRole("status")).toContainText("검토 범위 6필지 중 5필지 상태 확인");
  await expect(preview.getByRole("status")).toContainText("후보 확인 1필지");
  const recruitment = page.locator("details").filter({ has: page.locator("summary", { hasText: "착공·입주자모집 근거" }) });
  await recruitment.locator("summary").click();
  await expect(recruitment.getByText("2026-10-01", { exact: true })).toBeVisible();
  await expect(recruitment.getByText("승인권자의 착공 확인", { exact: true }).locator("..")).toContainText("미확인");
  await expect(recruitment.getByRole("link", { name: "원본 2쪽" })).toHaveAttribute(
    "href", `/project/${projectId}/documents/review?track=development&archiveId=${"f".repeat(64)}`,
  );
  await expect(preview.getByRole("link", { name: "지도에서 보기" })).toHaveAttribute("href", `/project/${projectId}/map?track=development&pnu=${pnu(1)}`);
  await expect(preview.getByRole("button", { name: "지도 미리보기" })).toHaveCount(3);
  await expect(preview.getByText(/출처 VWorld 토지이용계획/)).toHaveCount(4);
  await preview.getByText("이 묶음의 관할·용도지역 근거").click();
  await expect(preview.getByText(/합성구 · 제2종일반주거지역/)).toBeVisible();
  expect(saveBodies).toHaveLength(0);

  await expect(preview.getByRole("button", { name: "필지 조회 중지" })).toBeVisible();
  releaseSecondBatch();
  await expect(preview.getByRole("status")).toContainText("검토 범위 6필지 중 6필지 상태 확인");
  await expect(preview.getByRole("button", { name: "다음 필지 확인" })).toHaveCount(0);
  await preview.getByRole("listitem").filter({ hasText: "합성동 6" }).getByRole("button", { name: "지도 미리보기" }).click();
  const map = preview.getByRole("region", { name: "필지 지도 미리보기" });
  await expect(map).toContainText("앱에서 공식 지적도 서비스에 연결하지 못했습니다.");
  await expect(map.getByRole("link", { name: "토지이음 도면 열람" })).toHaveAttribute(
    "href", `https://www.eum.go.kr/web/mp/mpMapDet.jsp?pnu=${pnu(6)}&sId=selectaddr`,
  );
  expect(mapBodies.length).toBeGreaterThan(0);
  for (const body of mapBodies) expect(body).toEqual({ parcelIndex: 6, parcelRevision: revision, pnu: pnu(6) });
  expect(saveBodies).toHaveLength(0);
  await map.getByRole("button", { name: "지도 닫기" }).click();
  await preview.getByLabel("검토한 필지 묶음").selectOption("0");
  await preview.getByRole("button", { name: "확인이 필요한 필지 다시 조회 (1)" }).click();
  await expect(preview.getByRole("status")).toContainText("PNU 확인 6필지");
  expect(previewBodies).toEqual([{}, { parcelOffset: 5, parcelRevision: revision }, { parcelIndexes: [2], parcelRevision: revision }]);
  expect(saveBodies).toHaveLength(0);

  await page.getByText("보관할 필지 선택", { exact: true }).click();
  await page.getByRole("checkbox", { name: "합성동 2", exact: true }).check();
  await page.getByRole("button", { name: "선택 항목만 저장" }).click();
  await expect(page.getByText("저장한 예비 검토 1")).toBeVisible();
  expect(saveBodies).toEqual([{
    sections: ["parcels"], parcelIndexes: [2], expectedPreviewHash: "d".repeat(64),
    parcelRevision: revision, reviewedParcelIndexes: [2],
  }]);

  await page.reload({ waitUntil: "domcontentloaded" });
  await expect(page.getByRole("button", { name: "토지·인허가 미리보기", exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { name: "필지별 조회 진행" })).toHaveCount(0);
});

test("manual PNU creates a temporary land ledger and saves only an explicit selection", async ({ page }) => {
  const pnu = "1111010100100010000";
  const revision = "1".repeat(64);
  const hash = "2".repeat(64);
  const previewRequests: unknown[] = [];
  const saves: unknown[] = [];

  await page.route("**/api/backend/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/auth/me")) return route.fulfill({ json: {
      authenticated: true, user: { userId: "land-user", tenantId: "land-tenant", role: "analyst" },
      permissions: ["project:read", "project:analyze", "project:write"],
    } });
    if (path.endsWith("/workspace/context")) return route.fulfill({ json: {
      projectId: "manual-land", projectMemory: { projectName: "직접 PNU 검토" },
      pageData: { landLedger: { parcels: [], summary: { parcelCount: 0, pnuCount: 0 } } },
    } });
    if (path.endsWith("/legal-pod/preview")) {
      previewRequests.push(route.request().postDataJSON());
      return route.fulfill({ json: {
        previewOnly: true, previewHash: hash, legalReview: {},
        parcelBatch: {
          source: "manual_pnu", parcelRevision: revision, totalParcels: 1, nextOffset: null,
          rows: [{ parcelIndex: 1, requestedPnu: pnu, pnu, status: "confirmed", address: "합성시 시험동 1",
            landUseStatus: "confirmed", zoning: "제2종일반주거지역" }],
          jurisdictions: [],
        },
      } });
    }
    if (path.endsWith("/legal-pod/preview-summary") && route.request().method() === "POST") {
      saves.push(route.request().postDataJSON());
      return route.fulfill({ json: { recordId: "explicit-save", summary: {} } });
    }
    return route.fulfill({ json: {} });
  });

  await page.goto("/project/manual-land/land?track=development", { waitUntil: "domcontentloaded" });
  const input = page.getByLabel("필지고유번호(PNU)");
  const submit = page.getByRole("button", { name: "입력한 PNU로 미리보기" });
  await input.fill("123");
  await submit.click();
  await expect(page.getByText("올바른 19자리 필지고유번호를 최대 5개 입력해 주세요.")).toBeVisible();
  expect(previewRequests).toEqual([]);

  await input.fill(pnu);
  await submit.click();
  await expect(page.getByText(/직접 입력한 PNU로 만든 임시 토지조서입니다/)).toBeVisible();
  await expect(page.getByRole("listitem").filter({ hasText: "합성시 시험동 1" })).toBeVisible();
  expect(previewRequests).toEqual([{ pnus: [pnu] }]);
  expect(saves).toEqual([]);

  await page.getByRole("checkbox", { name: "인허가 경로", exact: true }).check();
  await page.getByRole("button", { name: "선택 항목만 저장", exact: true }).click();
  await expect(page.getByText("저장한 예비 검토 1")).toBeVisible();
  expect(saves).toEqual([{ pnus: [pnu], parcelRevision: revision, sections: ["permit"], parcelIndexes: [], expectedPreviewHash: hash }]);
});


type AutomaticPreviewOutcome = "confirmed" | "unavailable" | "no_match";

async function automaticPreviewFixture(page: Page, projectId: string, outcomes: AutomaticPreviewOutcome[], savedAddress = false) {
  const pnu = "1126010200101070006";
  const address = "서울특별시 중랑구 상봉동 107-6";
  const previewBodies: unknown[] = [];
  const writes: string[] = [];
  let releaseFirstPreview = () => {};
  const firstPreview = new Promise<void>((resolve) => { releaseFirstPreview = resolve; });
  await page.route("**/api/backend/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path.endsWith("/auth/me")) return route.fulfill({ json: {
      authenticated: true, user: { userId: "land-user", tenantId: "land-tenant", role: "analyst", status: "active" },
      permissions: ["project:read", "project:analyze", "project:write"],
    } });
    if (path.endsWith("/workspace/context")) return route.fulfill({ json: {
      projectId, projectMemory: { projectName: "상봉동", sourceDocumentCount: savedAddress ? 0 : 7 },
      pageData: { sourceDocumentSummary: { count: savedAddress ? 0 : 7 }, landLedger: {}, land: savedAddress ? { address } : {} },
    } });
    if (path.endsWith("/legal-pod/preview")) {
      previewBodies.push(request.postDataJSON());
      if (previewBodies.length === 1) await firstPreview;
      const outcome = outcomes[previewBodies.length - 1];
      if (outcome === "unavailable") return route.fulfill({ status: 503, json: {} });
      const confirmed = outcome === "confirmed";
      return route.fulfill({ json: {
        previewOnly: true, previewHash: "a".repeat(64), legalReview: {},
        parcelBatch: {
          parcelRevision: "b".repeat(64),
          // A first-page response advertising more work must still trigger only one automatic request.
          totalParcels: confirmed ? 2 : 0, nextOffset: confirmed ? 1 : null,
          rows: confirmed ? [{
            parcelIndex: 1, parcelScope: "representative_address", address, status: "confirmed", pnu,
            pnuEvidenceScope: "address_identity", landUseStatus: "confirmed", zoning: "준주거지역",
            districtUnitPlan: "지구단위계획구역(특별계획구역7)", sourceLocators: [{ pageNumber: 2 }],
          }] : [],
        },
      } });
    }
    if (request.method() !== "GET") writes.push(path);
    return route.fulfill({ json: {} });
  });
  await page.goto(`/project/${projectId}/land?track=development`, { waitUntil: "domcontentloaded" });
  return { previewBodies, writes, releaseFirstPreview, pnu, address };
}

test("an empty ledger with archived documents shows the read-only representative preview first", async ({ page }) => {
  const { previewBodies, writes, releaseFirstPreview, pnu, address } = await automaticPreviewFixture(page, "archived-im", ["confirmed"]);
  await expect(page.getByRole("status").filter({ hasText: "필지와 공공 토지이용 정보를 확인하는 중입니다." })).toBeVisible();
  const upload = page.getByRole("link", { name: "토지조서 추가" });
  await upload.focus();
  releaseFirstPreview();

  const row = page.getByRole("listitem").filter({ hasText: `대표 필지 · ${address}` });
  await expect(row).toBeInViewport();
  await expect(row).toContainText(pnu);
  await expect(row).toContainText("준주거지역");
  await expect(row).toContainText("특별계획구역7");
  await expect(row).toContainText("사업에 적용할 조건은 결정 고시·시행지침에서 확인합니다.");
  await expect(row).toContainText("보관 자료 2쪽에서 주소 확인");
  await expect(row.getByRole("link", { name: "토지이음 공식 열람" })).toHaveAttribute("href", new RegExp(`pnu=${pnu}$`));
  await expect(upload).toBeFocused();
  await expect(page.getByRole("region", { name: "다음 조치" })).toContainText("원장에 저장된 필지");
  await expect(page.getByRole("region", { name: "다음 조치" })).toContainText("등록 자료 없음");
  await expect(page.getByLabel("필지고유번호(PNU)")).toBeHidden();
  await expect(page.getByRole("button", { name: /다음 필지 확인/ })).toBeVisible();
  expect(previewBodies).toEqual([{}]);
  expect(writes).toEqual([]);
});

test("a saved address with no documents offers an explicit retry and a manual option", async ({ page }) => {
  const { previewBodies, writes, releaseFirstPreview } = await automaticPreviewFixture(page, "address-only", ["unavailable", "no_match"], true);
  await expect(page.getByRole("status").filter({ hasText: "필지와 공공 토지이용 정보를 확인하는 중입니다." })).toBeVisible();
  releaseFirstPreview();
  await expect(page.getByText("토지·인허가 검토 실패 (503)", { exact: true })).toBeVisible();
  const retry = page.getByRole("button", { name: "필지 미리보기 다시 조회" });
  await expect(retry).toBeEnabled();
  expect(previewBodies).toEqual([{}]);

  await retry.click();
  await expect(page.getByRole("status").filter({ hasText: "보관 자료와 사업 주소에서 일치하는 필지를 찾지 못했습니다." })).toBeVisible();
  await page.getByText("PNU로 필지·인허가 확인", { exact: true }).click();
  await expect(page.getByLabel("필지고유번호(PNU)")).toBeVisible();
  expect(previewBodies).toEqual([{}, {}]);
  expect(writes).toEqual([]);
});
