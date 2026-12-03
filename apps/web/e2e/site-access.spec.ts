import { expect, test } from "@playwright/test";

test("사업지 시설은 요청할 때만 조회하고 미확인·0건·일부 확인을 구분한다", async ({ page }) => {
  const projectId = "site-access-sample";
  const pnu = "1126010300101070006";
  const lookups: Array<{ method: string; radius: string | null; pnu: string | null }> = [];

  await page.route("**/api/backend/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    let body: unknown = {};
    if (url.pathname.endsWith("/auth/me")) body = {
      authenticated: true, user: { userId: "analyst", role: "analyst", status: "active", tenantId: "test" },
      session: { userId: "analyst", tenantId: "test" }, permissions: ["project:read"],
    };
    else if (url.pathname.endsWith("/workspace/context")) body = {
      projectId, projectMemory: { projectName: "입지 검토" }, pageData: {},
    };
    else if (url.pathname.endsWith("/map")) body = {
      schemaVersion: "realytics-map-intelligence-v1",
      center: null,
      layers: [],
      dataLimitations: [],
      parcelGeoJson: { type: "FeatureCollection", features: [] },
    };
    else if (url.pathname.endsWith("/site-access")) {
      lookups.push({ method: request.method(), radius: url.searchParams.get("radius_m"), pnu: url.searchParams.get("focus_pnu") });
      body = {
        schemaVersion: "realytics-site-access-v1",
        projectId,
        focusPnu: pnu,
        radiusM: 1000,
        center: { lat: 37.59, lng: 127.08 },
        status: "partial",
        categories: [
          { id: "rail_station", status: "partial", count: 1, radiusM: 1000, source: { name: "카카오맵", url: "https://developers.kakao.com/docs/ko/kakaomap/rest-api" },
            examples: [{ id: "kakao:1", name: "예시역", distanceM: 245, sourceUrl: "https://place.map.kakao.com/1" }] },
          { id: "bus_stop", status: "provider_unavailable", count: null, radiusM: 500, source: { name: "국토교통부 TAGO", url: "https://www.data.go.kr/data/15096280/standard.do" }, examples: [] },
          { id: "daily_amenity", status: "available", count: 0, radiusM: 1000, source: { name: "카카오맵", url: "https://developers.kakao.com/docs/ko/kakaomap/rest-api" }, examples: [] },
        ],
      };
    }
    await route.fulfill({ json: body });
  });

  await page.goto(`/project/${projectId}/map?track=pf&pnu=${pnu}`, { waitUntil: "domcontentloaded" });
  const panel = page.getByRole("region", { name: "사업지 주변 시설", exact: true });
  await expect(panel).toBeVisible({ timeout: 60_000 });
  expect(lookups).toHaveLength(0);
  await panel.getByRole("combobox", { name: "주변 시설 검색 반경" }).selectOption("1000");
  await panel.getByRole("button", { name: "주변 시설 조회" }).click();
  const rail = panel.getByRole("article").filter({ hasText: "철도·지하철역" });
  await expect(rail).toContainText("1곳");
  await expect(rail).toContainText("일부 확인");
  await rail.locator("summary").click();
  await expect(rail.getByRole("link", { name: "예시역" })).toHaveAttribute("href", "https://place.map.kakao.com/1");
  await expect(rail).toContainText("245m");

  const bus = panel.getByRole("article").filter({ hasText: "버스 정류소" });
  await expect(bus).toContainText("미확인");
  await expect(bus).toContainText("반경 500m");
  await expect(bus).not.toContainText("0곳");
  const stores = panel.getByRole("article").filter({ hasText: "편의점·대형마트" });
  await expect(stores).toContainText("0곳");
  expect(lookups).toEqual([{ method: "GET", radius: "1000", pnu }]);
});
