import { expect, test } from "@playwright/test";

for (const pagePath of ["pf-structure", "risk"] as const) {
  test(`${pagePath}에서 저장 계산과 선행 Pod 미실행을 구분한다`, async ({ page }) => {
    const projectId = "pf-readiness";
    const dependencies = [
      { podKey: "land_legal", status: "completed", artifactKey: "land-result" },
      { podKey: "market_product", status: "not_run" },
      { podKey: "feasibility_cashflow", status: "not_run" },
    ];
    const cashFlowReference = {
      calculationRunId: "calc:cash_flow_engine:source-replay",
      calendarStart: "2025-03",
      periodCount: 185,
      analysisOnly: true,
    };
    let runRequests = 0;

    await page.route("**/api/backend/**", async (route) => {
      const request = route.request();
      const { pathname, searchParams } = new URL(request.url());
      if (pathname.endsWith("/auth/me")) {
        await route.fulfill({ json: { authenticated: true,
          user: { userId: "analyst", role: "analyst", status: "active", tenantId: "demo" },
          session: { userId: "analyst", tenantId: "demo" }, permissions: ["project:read", "project:analyze"] } });
      } else if (pathname.endsWith("/workspace/context")) {
        if (searchParams.get("page") === "pf") expect(searchParams.get("track")).toBe("pf");
        await route.fulfill({ json: { projectId, workflowTrack: "pf", projectMemory: { projectName: "PF 검토" },
          pageData: { pfCreditReadiness: { dependencies, missingInputs: [], cashFlowReference } } } });
      } else if (pathname.endsWith("/chief-orchestration/run-pod")) {
        expect(request.postDataJSON()).toEqual({ podKey: "pf_credit", workflowTrack: "pf" });
        runRequests += 1;
        await route.fulfill({ status: 409, json: { detail: {
          error: "pod_dependencies_incomplete", message: "PF 금융구조를 검토하려면 선행 검토를 완료해 주세요.",
          podKey: "pf_credit", dependencies, missingInputs: [
            { itemId: "market", domain: "시장성", description: "분양가 비교 근거가 필요합니다.", acceptableSources: ["입주자 모집공고"] },
          ],
        } } });
      } else if (pathname.endsWith("/deal-state-records")) {
        await route.fulfill({ json: { records: [] } });
      } else {
        await route.fulfill({ json: {} });
      }
    });

    await page.goto(`/project/${projectId}/${pagePath}?track=pf`);
    const readiness = page.getByRole("region", { name: "PF 검토 연결 상태" });
    await expect(readiness).toContainText("분석용 · 2025-03 · 185개월");
    await expect(readiness.getByRole("listitem").filter({ hasText: "토지·인허가 검토" })).toContainText("실행 완료");
    await expect(readiness.getByRole("listitem").filter({ hasText: "사업성·현금흐름 검토" })).toContainText("실행 전");
    await expect(readiness.getByRole("link", { name: "AI 딜룸에서 선행 검토 열기" })).toHaveAttribute(
      "href", `/project/${projectId}/chief-orchestration?track=pf`,
    );

    await page.getByRole("button", { name: "PF-Credit Pod 실행" }).click();
    await expect(readiness.getByRole("alert")).toContainText("선행 검토를 완료해 주세요");
    await expect(readiness).toContainText("분양가 비교 근거가 필요합니다.");
    await expect(readiness).toContainText("입주자 모집공고");
    await expect(readiness).toContainText("분석용 · 2025-03 · 185개월");
    expect(runRequests).toBe(1);
    if (pagePath === "pf-structure") {
      await expect(page.getByText("대출 구분 수").locator("..")).toContainText("미확인");
      await expect(page.getByText("PF 검토 결과", { exact: true }).locator("..")).toContainText("저장 전");
    }
  });
}
