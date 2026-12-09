import { createHash } from "node:crypto";
import { expect, test, type Page } from "@playwright/test";

test("reviewer inspects the stored PDF bytes, clears step-up, and downloads the same official export", async ({ page }) => {
  test.setTimeout(90_000);
  const projectId = "publication-pilot";
  const reportId = "release-report";
  const exportId = "release-pdf";
  const runId = "release-run";
  const pdf = Buffer.from("%PDF-1.7\n% Synthetic publication fixture\n%%EOF\n");
  const pdfSha256 = createHash("sha256").update(pdf).digest("hex");
  let status = "not_prepared";
  let approved = false;
  let publishCount = 0;
  let reviewCount = 0;
  let downloadCount = 0;
  const reportList = () => [
    {
      report_id: reportId, project_id: projectId, run_id: runId, status: status === "published" ? "published" : "draft",
      version: 2, created_at: "2026-12-02T01:00:00Z", title: "발행 검증",
    },
    { report_id: "manual-report", project_id: projectId, status: "draft", version: 1, title: "수동 초안" },
  ];
  const state = () => status === "not_prepared" ? { status } : {
    status, exportId, pdfSha256, pageCount: 2,
    approvalReadinessPass: status === "verified" || status === "published",
  };

  await page.route("**/api/backend/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace(/\/$/, "");
    let response: unknown = {};
    if (path.endsWith("/auth/me")) response = {
      authenticated: true,
      user: { userId: "reviewer", role: "reviewer", status: "active", tenantId: "synthetic" },
      session: { userId: "reviewer", tenantId: "synthetic" },
      permissions: ["project:read", "project:review", "report:export"],
    };
    else if (path.endsWith("/workspace/context")) response = { projectId, projectMemory: { projectName: "발행 검증" }, pageData: {} };
    else if (path.endsWith("/report-templates")) response = { templates: [] };
    else if (path.endsWith("/deal-state-records")) response = { records: [] };
    else if (path.endsWith("/cash-flow/comparison")) response = { availableRuns: [], comparisonHash: "a".repeat(64), selection: null };
    else if (path.endsWith("/orchestrations")) response = [{ run_id: runId }];
    else if (path.endsWith(`/orchestrations/${runId}`)) response = {
      run_id: runId, status: "completed_with_warnings",
      approvalStatus: approved ? "approved" : "not_requested",
      artifacts: { approvalReadinessGate: { pass: false, summary: { blockingIssueCount: 1 } } },
    };
    else if (path.endsWith("/reports")) response = reportList();
    else if (path.endsWith(`/reports/${reportId}`) || path.endsWith("/reports/manual-report")) response = {
      ...reportList()[path.endsWith("/manual-report") ? 1 : 0],
      report_markdown: "# 검증용 보고서",
      report: { title: "발행 검증", sectionOrder: [], sections: {} },
    };
    else if (path.endsWith(`/reports/${reportId}/publication-pdf`)) {
      if (request.method() === "POST") status = "reference_required";
      response = state();
    } else if (path.endsWith(`/reports/${reportId}/publication-pdf/review`)) {
      expect(request.postDataJSON()).toEqual({
        exportId, pdfSha256, reviewedAllPages: true, reason: "가독성과 결재란을 확인했습니다.",
      });
      reviewCount += 1;
      if (reviewCount === 1) {
        await route.fulfill({ status: 403, json: { detail: { error: "step_up_required", reason: "aal2_required" } } });
        return;
      }
      status = "verified";
      response = state();
    } else if (path.endsWith(`/reports/${reportId}/exports/${exportId}/download`)) {
      downloadCount += 1;
      await route.fulfill({ body: downloadCount === 1 ? Buffer.concat([pdf, Buffer.from("tampered")]) : pdf, contentType: "application/pdf" });
      return;
    } else if (path.endsWith(`/reports/${reportId}/publish`)) {
      expect(approved).toBe(true);
      expect(status).toBe("verified");
      publishCount += 1;
      status = "published";
      response = reportList()[0];
    } else if (path.includes("manual-report/publication-pdf")) {
      throw new Error("Manual drafts must stay out of the publication PDF workflow");
    }
    await route.fulfill({ json: response });
  });

  await page.goto(`/project/${projectId}/report`, { waitUntil: "domcontentloaded" });
  const panel = page.getByRole("region", { name: "발행 PDF 검증" });
  const publish = page.getByRole("button", { name: "최종 발행", exact: true });
  const review = panel.getByRole("button", { name: "PDF 검토 완료 기록" });
  const allPages = panel.getByRole("checkbox", { name: "PDF의 모든 페이지를 검토했습니다" });

  await expect(panel).toContainText("검토용 PDF 준비 전", { timeout: 60_000 });
  await expect(publish).toBeDisabled();
  await panel.getByRole("button", { name: "검토용 PDF 준비" }).click();
  await expect(panel).toContainText("PDF 기준 검토 필요");
  await expect(allPages).toBeDisabled();
  await expect(review).toBeDisabled();
  await panel.getByRole("button", { name: "검토용 PDF 다운로드" }).click();
  await expect(panel.getByRole("alert")).toContainText("다운로드한 PDF의 검증값이 일치하지 않습니다");
  await expect(allPages).toBeDisabled();
  const [candidate] = await Promise.all([
    page.waitForEvent("download"), panel.getByRole("button", { name: "검토용 PDF 다운로드" }).click(),
  ]);
  expect(candidate.suggestedFilename()).toBe("PF-심사보고서-검토용.pdf");
  await allPages.check();
  await expect(review).toBeDisabled();
  await panel.getByRole("textbox", { name: "PDF 검토 사유" }).fill("가독성과 결재란을 확인했습니다.");
  await review.click();
  await expect(panel.getByRole("link", { name: "계정 보안 설정" })).toHaveAttribute("href", "/settings");
  await expect(publish).toBeDisabled();
  await review.click();
  await expect(panel).toContainText("PDF 검증 완료");
  await expect(publish).toBeDisabled();

  await page.getByLabel("검토할 보고서 버전").selectOption("manual-report");
  await expect(panel).toHaveCount(0);
  await expect(publish).toBeDisabled();
  await page.getByLabel("검토할 보고서 버전").selectOption(reportId);
  await expect(panel).toContainText("PDF 검증 완료");
  await expect(publish).toBeDisabled();

  approved = true;
  await page.getByRole("button", { name: "보고서 상태 새로고침", exact: true }).click();
  await expect(publish).toBeEnabled();
  await publish.click();
  await expect(panel).toContainText("공식 PDF 발행 완료");
  await expect(panel).toContainText(pdfSha256);
  const [official] = await Promise.all([
    page.waitForEvent("download"), panel.getByRole("button", { name: "공식 PDF 다운로드" }).click(),
  ]);
  expect(official.suggestedFilename()).toBe("PF-심사보고서-발행본.pdf");
  expect({ reviewCount, publishCount, downloadCount }).toEqual({ reviewCount: 2, publishCount: 1, downloadCount: 3 });
});

test("an earlier PF approval can be renewed once the saved report PDF is verified", async ({ page }) => {
  test.setTimeout(90_000);
  const projectId = "publication-approval-pilot";
  const runId = "prior-approval";
  let verified = false;
  let renewed = false;
  const run = () => ({
    run_id: runId,
    workflow: "full_pf_review",
    status: "completed_with_warnings",
    started_at: "2026-12-02T01:00:00Z",
    step_count: 27,
    steps: [],
    errors: [],
    approvalStatus: "approved",
    approval: { approved_at: "2026-12-02T02:00:00Z", approved_by: renewed ? "new-checker" : "prior-checker" },
    publicationPdfApprovalCurrent: renewed,
    artifacts: {
      reportRecord: { report_id: "saved-pf-report", title: "PF 보고서", metadata: { complete: true, section_count: 20 } },
      approvalReadinessGate: {
        pass: verified, status: verified ? "ready" : "not_ready",
        summary: { blockingIssueCount: verified ? 0 : 1, warningCount: 0, unresolvedHandoffReviewCount: 0, unresolvedRiskReviewCount: 0 },
        gates: [], blockers: [], warnings: [], requiredActions: [],
      },
      qualityCheck: verified ? {
        pass: true, missingArtifacts: [], missingReportSections: [],
        pdfVisualQA: { status: "passed", baseline_reviewed: true, pdf_sha256: "a".repeat(64), export_id: "saved-pdf" },
      } : undefined,
    },
  });
  await page.route("**/api/backend/**", async (route) => {
    const path = new URL(route.request().url()).pathname.replace(/\/$/, "");
    let response: unknown = {};
    if (path.endsWith("/auth/me")) response = {
      authenticated: true, user: { userId: "reviewer", role: "reviewer", status: "active", tenantId: "synthetic" },
      session: { userId: "reviewer", tenantId: "synthetic" }, permissions: ["project:read", "project:review", "report:export"],
    };
    else if (path.endsWith("/workspace/context")) response = { projectId, projectMemory: { projectName: "PF 승인 검증" }, pageData: {} };
    else if (path.endsWith(`/projects/${projectId}`)) response = { project: { name: "PF 승인 검증" } };
    else if (path.endsWith("/orchestrations")) response = [run()];
    else if (path.endsWith("/orchestrations/pf-review/cash-flow-bases")) response = verified ? { choices: [] } : {};
    else if (path.endsWith(`/orchestrations/${runId}`)) response = run();
    else if (path.endsWith("/market-evidence") || path.endsWith("/snapshots")) response = [];
    else if (path.endsWith(`/orchestrations/${runId}/approve`)) {
      expect(verified).toBe(true);
      renewed = true;
      response = run();
    }
    await route.fulfill({ json: response });
  });
  await page.goto(`/project/${projectId}/orchestration`, { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("link", { name: "보고서에서 발행용 PDF 검증" })).toHaveAttribute("href", `/project/${projectId}/report?reportId=saved-pf-report`, { timeout: 60_000 });
  await expect(page.getByText("기준 계산 목록을 확인하지 못했습니다.", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "현재 PDF로 다시 승인" })).toHaveCount(0);

  verified = true;
  await page.reload({ waitUntil: "domcontentloaded" });
  const renew = page.getByRole("button", { name: "현재 PDF로 다시 승인" });
  await expect(renew).toBeVisible({ timeout: 60_000 });
  await expect(page.getByRole("link", { name: "보고서에서 발행용 PDF 검증" })).toHaveCount(0);
  await renew.click();
  await expect(page.getByRole("heading", { name: "Run Approved", exact: true })).toBeVisible();
});


test("the publication links keep the linked versions when a newer run and report exist", async ({ page }) => {
  test.setTimeout(90_000);
  const projectId = "publication-exact-selection";
  const [oldRun, newRun] = ["linked-run", "newer-run"];
  const [oldReport, newReport] = ["linked-report", "newer-report"];
  const reportPath = "/project/" + projectId + "/report";
  const runPath = "/project/" + projectId + "/orchestration";
  const reportUrl = reportPath + "?reportId=" + oldReport + "&track=pf";
  const runUrl = runPath + "?runId=" + oldRun + "&track=pf";
  const openedReports: string[] = [];
  let verified = false;
  const metadata = [
    { project_id: projectId, run_id: newRun, report_id: newReport, status: "draft", version: 2 },
    { project_id: projectId, run_id: oldRun, report_id: oldReport, status: "draft", version: 1 },
  ];

  function run(runId: string) {
    const older = runId === oldRun;
    return {
      run_id: runId, status: "completed_with_warnings", workflow: "PF review " + runId,
      started_at: older ? "2026-12-01T01:00:00Z" : "2026-12-02T01:00:00Z",
      step_count: 27, steps: [], errors: [], approvalStatus: "not_requested",
      artifacts: {
        reportRecord: { report_id: older ? oldReport : newReport, metadata: { complete: true, section_count: 20 } },
        approvalReadinessGate: {
          pass: false, status: "not_ready",
          summary: { blockingIssueCount: 1, warningCount: 0, unresolvedHandoffReviewCount: 0, unresolvedRiskReviewCount: 0 },
          gates: [], blockers: [], warnings: [], requiredActions: [],
        },
      },
    };
  }

  await page.route("**/api/backend/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    let body: unknown = {};
    if (path.endsWith("/auth/me")) body = {
      authenticated: true,
      user: { userId: "reviewer", role: "reviewer", status: "active", tenantId: "synthetic" },
      session: { userId: "reviewer", tenantId: "synthetic" },
      permissions: ["project:read", "project:review", "report:export"],
    };
    else if (path.endsWith("/workspace/context")) body = { projectId, projectMemory: { projectName: "발행 검증" }, pageData: {} };
    else if (path.endsWith("/report-templates")) body = { templates: [] };
    else if (path.endsWith("/deal-state-records")) body = { records: [] };
    else if (path.endsWith("/cash-flow/comparison")) body = { availableRuns: [], comparisonHash: "a".repeat(64), selection: null };
    else if (path.endsWith("/orchestrations")) body = [run(newRun), run(oldRun)];
    else if (path.endsWith("/orchestrations/pf-review/cash-flow-bases")) {
      await route.fulfill({ status: 503, json: { detail: { error: "calculation_run_authority_unavailable" } } });
      return;
    }
    else if (path.endsWith("/orchestrations/" + oldRun)) body = run(oldRun);
    else if (path.endsWith("/orchestrations/" + newRun)) body = run(newRun);
    else if (path.endsWith("/reports")) body = metadata;
    else if (path.endsWith("/reports/" + oldReport + "/publication-pdf")) {
      body = { status: verified ? "verified" : "reference_required", exportId: "linked-pdf", pdfSha256: "a".repeat(64), pageCount: 1 };
    } else if (path.includes("/reports/")) {
      const reportId = path.split("/").at(-1);
      openedReports.push(reportId ?? "");
      body = { ...metadata.find((row) => row.report_id === reportId), report: { title: reportId, sectionOrder: [], sections: {} } };
    } else if (path.endsWith("/market-evidence") || path.endsWith("/snapshots")) body = [];
    expect(request.method()).toBe("GET");
    await route.fulfill({ json: body });
  });

  await page.goto(runUrl, { waitUntil: "domcontentloaded" });
  const linkedRunHeading = page.getByRole("heading", { name: oldRun, exact: true });
  await expect(linkedRunHeading).toBeVisible({ timeout: 60_000 });
  await expect(page.locator("#formal-pf-cash-flow-status")).toContainText("기준 계산 목록");
  const pdf = page.getByRole("link", { name: "보고서에서 발행용 PDF 검증" });
  await expect(pdf).toHaveAttribute("href", reportUrl);
  await pdf.click();
  const version = page.getByLabel("검토할 보고서 버전");
  await expect(version).toHaveValue(oldReport, { timeout: 60_000 });
  verified = true;
  await page.getByRole("button", { name: "PDF 상태 새로고침" }).click();
  const approval = page.getByRole("link", { name: "PF 심사 승인 열기" });
  await expect(approval).toHaveAttribute("href", runUrl);
  await approval.click();
  await expect(linkedRunHeading).toBeVisible({ timeout: 60_000 });
  await page.getByRole("button", { name: "Refresh", exact: true }).click();
  await expect(linkedRunHeading).toBeVisible();

  await page.goto(reportPath + "?reportId=unavailable", { waitUntil: "domcontentloaded" });
  await expect(page.getByText(/지정된 보고서를 열 수 없습니다/)).toBeVisible({ timeout: 60_000 });
  await expect(version).toHaveValue("");
  await expect(page.getByRole("button", { name: "최종 발행", exact: true })).toBeDisabled();
  await page.getByRole("button", { name: "보고서 상태 새로고침" }).click();
  await expect(page.getByText(/지정된 보고서를 열 수 없습니다/)).toBeVisible();
  await expect(version).toHaveValue("");
  await version.selectOption(oldReport);
  await expect(version).toHaveValue(oldReport);

  await page.goto(runPath + "?runId=unavailable", { waitUntil: "domcontentloaded" });
  await expect(page.getByText(/지정된 PF 심사 실행을 열 수 없습니다/)).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText(/Select a run from the left/)).toBeVisible();
  await page.getByRole("button", { name: "Refresh", exact: true }).click();
  await expect(page.getByText(/지정된 PF 심사 실행을 열 수 없습니다/)).toBeVisible();
  expect(openedReports).not.toContain(newReport);
  expect(openedReports).not.toContain("unavailable");
});

async function mockReportRecovery(page: Page) {
  const projectId = "publication-recovery";
  const reportId = "pinned-report";
  const runId = "pinned-run";
  const state = {
    empty: false,
    listUnavailable: false,
    latestUnavailable: false,
    boundMode: "available" as "available" | "unavailable" | "mismatched",
    gatePass: true,
    pdfStatus: "verified",
    pdfReads: 0,
    writes: [] as string[],
  };
  const metadata = () => [
    { report_id: reportId, project_id: projectId, run_id: runId, status: "draft", version: 2, created_at: "2026-12-02T01:00:00Z" },
    { report_id: "manual-report", project_id: projectId, status: "draft", version: 1 },
  ];
  const run = (id: string) => ({
    run_id: id, status: "completed_with_warnings", approvalStatus: "approved",
    artifacts: { approvalReadinessGate: {
      pass: state.gatePass,
      blockers: state.gatePass ? [] : [{ code: "LAND_ACQUISITION_READY", message: "토지 매매계약서의 매매대금 근거가 필요합니다." }],
      requiredActions: state.gatePass ? [] : ["원본 계약서의 페이지를 확인한 뒤 토지 매입 근거를 보완하세요."],
    } },
  });
  await page.route("**/api/backend/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace(/\/$/, "");
    if (request.method() !== "GET") state.writes.push(path);
    let body: unknown = {};
    if (path.endsWith("/auth/me")) body = {
      authenticated: true,
      user: { userId: "reviewer", role: "reviewer", status: "active", tenantId: "synthetic" },
      session: { userId: "reviewer", tenantId: "synthetic" },
      permissions: ["project:read", "project:review", "report:export"],
    };
    else if (path.endsWith("/workspace/context")) body = { projectId, projectMemory: { projectName: "보고서 재개 검증" }, pageData: {} };
    else if (path.endsWith("/report-templates")) body = { templates: [] };
    else if (path.endsWith("/deal-state-records")) body = { records: [] };
    else if (path.endsWith("/cash-flow/comparison")) body = { availableRuns: [], comparisonHash: "a".repeat(64), selection: null };
    else if (path.endsWith("/orchestrations")) {
      if (state.listUnavailable) return void await route.fulfill({ status: 503, json: { detail: "심사 이력 조회 실패" } });
      body = state.empty ? [] : [
        { run_id: "newer-run", started_at: "2026-12-03T01:00:00Z" },
        { run_id: runId, started_at: "2026-12-02T01:00:00Z" },
      ];
    } else if (path.endsWith("/orchestrations/newer-run")) {
      if (state.latestUnavailable) return void await route.fulfill({ status: 503, json: { detail: "최신 실행 상세 조회 실패" } });
      body = run("newer-run");
    } else if (path.endsWith("/orchestrations/" + runId)) {
      if (state.boundMode === "unavailable") return void await route.fulfill({ status: 503, json: { detail: "결합 실행 상세 조회 실패" } });
      body = run(state.boundMode === "mismatched" ? "newer-run" : runId);
    } else if (path.endsWith("/reports")) body = state.empty ? [] : metadata();
    else if (path.endsWith("/reports/" + reportId + "/publication-pdf")) {
      state.pdfReads += 1;
      body = { status: state.pdfStatus, exportId: "pinned-pdf", pdfSha256: "a".repeat(64), approvalReadinessPass: state.gatePass };
    } else if (path.endsWith("/reports/" + reportId) || path.endsWith("/reports/manual-report")) {
      const manual = path.endsWith("/manual-report");
      body = {
        ...metadata()[manual ? 1 : 0],
        report_markdown: manual ? "# 수동 생성 보고서 본문" : "# 선택한 PF 보고서 원문",
        report: { title: "저장 보고서", sectionOrder: [], sections: {} },
      };
    }
    await route.fulfill({ json: body });
  });
  return { projectId, reportId, runId, state };
}

test("a new report workspace offers source preflight and a first PF review without generating a draft", async ({ page }) => {
  const { projectId, state } = await mockReportRecovery(page);
  state.empty = true;
  await page.goto(`/project/${projectId}/report?track=pf`, { waitUntil: "domcontentloaded" });
  await expect(page.getByText("저장된 보고서가 없습니다.", { exact: true })).toBeVisible({ timeout: 60_000 });
  await expect(page.getByRole("link", { name: "자료 사전 검토 열기", exact: true })).toHaveAttribute("href", `/project/${projectId}/chief-orchestration?track=pf`);
  await expect(page.getByRole("link", { name: "첫 PF 심사 시작", exact: true })).toHaveAttribute("href", `/project/${projectId}/orchestration?track=pf`);
  await expect(page.getByRole("button", { name: "최종 발행", exact: true })).toBeDisabled();
  expect(state.writes).toEqual([]);
});

test("an unavailable latest run preserves the selected report and exposes its own source blockers before PDF review", async ({ page }) => {
  const { projectId, reportId, runId, state } = await mockReportRecovery(page);
  state.latestUnavailable = true;
  state.gatePass = false;
  state.pdfStatus = "not_prepared";
  await page.goto(`/project/${projectId}/report?reportId=${reportId}&track=pf`, { waitUntil: "domcontentloaded" });
  await expect(page.getByLabel("검토할 보고서 버전")).toHaveValue(reportId, { timeout: 60_000 });
  const preview = page.getByRole("region", { name: "보고서 미리보기", exact: true });
  await expect(preview.getByRole("heading", { name: "선택한 PF 보고서 원문", exact: true })).toBeVisible();
  await expect(preview.locator("pre")).toHaveCount(0);
  await expect(page.getByText(/최신 PF 심사 상세를 불러오지 못했습니다/)).toBeVisible();
  await expect(page.getByRole("list", { name: "결합된 PF 심사 보완 항목" })).toContainText("토지 매매계약서의 매매대금 근거가 필요합니다.");
  await expect(page.getByRole("list", { name: "결합된 PF 심사 보완 항목" })).toContainText("원본 계약서의 페이지");
  await expect(page.getByRole("link", { name: "PF 심사 승인 열기", exact: true })).toHaveAttribute("href", `/project/${projectId}/orchestration?runId=${runId}&track=pf`);
  await expect(page.getByRole("region", { name: "발행 PDF 검증" })).toContainText("검토용 PDF 준비 전");
  await expect(page.getByRole("button", { name: "최종 발행", exact: true })).toBeDisabled();
  state.gatePass = true;
  state.pdfStatus = "verified";
  await page.getByRole("button", { name: "PDF 상태 새로고침", exact: true }).click();
  await expect(page.getByRole("region", { name: "발행 PDF 검증" })).toContainText("PDF 검증 완료");
  await expect(page.getByRole("list", { name: "결합된 PF 심사 보완 항목" })).toHaveCount(0);
  expect(state.writes).toEqual([]);
});

for (const boundMode of ["unavailable", "mismatched"] as const) {
  test(`a ${boundMode} bound run cannot inherit another run or previous PDF authority on refresh or selection`, async ({ page }) => {
    const { projectId, reportId, runId, state } = await mockReportRecovery(page);
    await page.goto(`/project/${projectId}/report?reportId=${reportId}&track=pf`, { waitUntil: "domcontentloaded" });
    const versions = page.getByLabel("검토할 보고서 버전");
    const publish = page.getByRole("button", { name: "최종 발행", exact: true });
    const panel = page.getByRole("region", { name: "발행 PDF 검증" });
    await expect(publish).toBeEnabled({ timeout: 60_000 });
    const pdfReads = state.pdfReads;
    state.boundMode = boundMode;
    await page.getByRole("button", { name: "보고서 상태 새로고침", exact: true }).click();
    await expect(versions).toHaveValue(reportId);
    await expect(page.getByRole("status")).toContainText("결합된 PF 심사 상세를 확인하지 못했습니다.");
    const preview = page.getByRole("region", { name: "보고서 미리보기", exact: true });
    const pinnedBody = preview.getByRole("heading", { name: "선택한 PF 보고서 원문", exact: true });
    await expect(pinnedBody).toBeVisible();
    await expect(panel).toHaveCount(0);
    await expect(publish).toBeDisabled();
    await expect(page.getByRole("link", { name: "PF 심사 승인 열기", exact: true })).toHaveAttribute("href", `/project/${projectId}/orchestration?runId=${runId}&track=pf`);
    expect(state.pdfReads).toBe(pdfReads);
    await versions.selectOption("manual-report");
    await expect(versions).toHaveValue("manual-report");
    await expect(preview.getByRole("heading", { name: "수동 생성 보고서 본문", exact: true })).toBeVisible();
    await expect(pinnedBody).toHaveCount(0);
    await versions.selectOption(reportId);
    await expect(versions).toHaveValue(reportId);
    await expect(pinnedBody).toBeVisible();
    await expect(page.getByRole("status")).toContainText("결합된 PF 심사 상세를 확인하지 못했습니다.");
    await expect(panel).toHaveCount(0);
    await expect(publish).toBeDisabled();
    expect(state.pdfReads).toBe(pdfReads);
    expect(state.writes).toEqual([]);
  });
}

test("a failed mandatory PF run listing is unavailable rather than a confirmed first-review state", async ({ page }) => {
  const { projectId, state } = await mockReportRecovery(page);
  state.listUnavailable = true;
  await page.goto(`/project/${projectId}/report?track=pf`, { waitUntil: "domcontentloaded" });
  await expect(page.getByText("저장 보고서 목록을 확인하지 못했습니다.", { exact: true })).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("실행된 PF Review가 없습니다.", { exact: true })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "첫 PF 심사 시작", exact: true })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "PF 심사 실행·승인 열기", exact: true })).toHaveAttribute("href", `/project/${projectId}/orchestration?track=pf`);
  await expect(page.getByRole("button", { name: "최종 발행", exact: true })).toBeDisabled();
  expect(state.writes).toEqual([]);
});
