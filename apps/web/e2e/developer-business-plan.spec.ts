import { expect, test } from "@playwright/test";

test("시행사 계획서를 계산에 연결해 저장하고 다시 열어 Word를 받는다", async ({ page }) => {
  const id = "developer-plan";
  const inputHash = "a".repeat(64);
  const resultHash = "b".repeat(64);
  const revisionHash = "c".repeat(64);
  const calculation = { calculationRunId: "cashflow-1", inputHash, resultHash, label: "검토계산 A",
    analysisOnly: true, period: { baseMonth: "2025-03", rowCount: 185 }, metrics: { totalRevenue: 100_000_000 } };
  let draft: unknown = null;
  let downloadCount = 0;
  await page.route("**/api/backend/**", async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname.endsWith("/auth/me")) {
      await route.fulfill({ json: { authenticated: true,
        user: { userId: "analyst", role: "analyst", status: "active", tenantId: "demo" },
        session: { userId: "analyst", tenantId: "demo" }, permissions: ["project:read", "project:write"] } });
    } else if (url.pathname.endsWith("/developer-business-plan/docx")) {
      expect(url.searchParams.get("revision_hash")).toBe(revisionHash);
      downloadCount += 1;
      await route.fulfill({ body: "docx-test",
        headers: { "Content-Disposition": 'attachment; filename="developer-business-plan-v1.docx"' } });
    } else if (url.pathname.endsWith("/developer-business-plan") && route.request().method() === "PUT") {
      const payload = route.request().postDataJSON();
      expect(payload.calculationBasis).toEqual({ calculationRunId: calculation.calculationRunId, inputHash, resultHash });
      expect(payload.expectedRevisionHash).toBeNull();
      draft = { title: payload.title, sections: payload.sections, calculationBasis: calculation, revision: 1, revisionHash };
      await route.fulfill({ json: draft });
    } else if (url.pathname.endsWith("/developer-business-plan")) {
      await route.fulfill({ json: { draft, defaultTitle: "시행사 검증 사업계획서", sections: { overview: "사업 개요" },
        financialFields: { totalRevenue: "총매출" }, notice: "시행사 작성 검토본입니다.",
        calculationChoices: [calculation], archiveChoices: [] } });
    } else {
      await route.fulfill({ json: { projectId: id, projectMemory: { projectName: "시행사 검증" }, pageData: {} } });
    }
  });
  await page.goto("/project/" + id + "/developer-business-plan?track=development");
  await page.getByLabel("사업 개요").fill("토지와 공정 근거 대조 완료");
  await page.getByLabel("연결할 사업수지 계산").selectOption(calculation.calculationRunId);
  await expect(page.getByText("100,000,000원")).toBeVisible();
  await page.getByRole("button", { name: "계획서 저장" }).click();
  await expect(page.getByText("사업계획서를 저장했습니다.")).toBeVisible();
  await page.reload();
  await expect(page.getByLabel("사업 개요")).toHaveValue("토지와 공정 근거 대조 완료");
  await expect(page.getByLabel("연결할 사업수지 계산")).toHaveValue(calculation.calculationRunId);
  const download = page.waitForEvent("download");
  await page.getByRole("link", { name: "Word 다운로드" }).click();
  expect((await download).suggestedFilename()).toBe("developer-business-plan-v1.docx");
  expect(downloadCount).toBe(1);
});
