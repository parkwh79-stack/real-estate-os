import { expect, test } from "@playwright/test";

test("PF 구조에서 원본의 담보 필지를 대사하고 최신 검토를 다시 연다", async ({ page }) => {
  const projectId = "collateral-scope-review";
  const pnu = "1111010100100010000";
  const unlistedPnu = "1111010100100020000";
  const lender = { archiveId: "a".repeat(64), fileName: "대주 담보목록.pdf" };
  const appraisal = { archiveId: "b".repeat(64), fileName: "감정평가서.pdf" };
  const input = {
    lender: { archiveId: lender.archiveId, location: "3쪽", pnus: [pnu, unlistedPnu] },
    appraisal: { archiveId: appraisal.archiveId, location: "7쪽", pnus: [pnu], valuationDate: "2026-11-01",
      amountKrw: 1_200_000_000 },
  };
  const preview = {
    reviewHash: "a".repeat(64), previousReviewHash: null, status: "needs_review",
    lender: { ...input.lender, fileName: lender.fileName },
    appraisal: { ...input.appraisal, fileName: appraisal.fileName },
    rows: [
      { pnu, ledgerStatus: "included", inLender: true, inAppraisal: true },
      { pnu: unlistedPnu, ledgerStatus: "unlisted", inLender: true, inAppraisal: false },
    ],
    analysisOnly: true, reportEligible: false,
  };
  const saved = { ...preview, reviewedAt: "2026-11-30T06:00:00Z" };
  let saveRequests = 0;
  let didSave = false;
  let isCurrent = true;
  let didRunPf = false;

  await page.route("**/api/backend/**", async (route) => {
    const request = route.request();
    const { pathname } = new URL(request.url());
    if (pathname.endsWith("/auth/me")) {
      await route.fulfill({ json: { authenticated: true,
        user: { userId: "analyst", role: "analyst", status: "active", tenantId: "demo" },
        session: { userId: "analyst", tenantId: "demo" }, permissions: ["project:read", "project:write", "project:analyze"] } });
    } else if (pathname.endsWith("/workspace/context")) {
      const artifactKey = "pf-collateral-run";
      const pageData = didRunPf ? {
        latestPfCreditArtifact: { artifactKey },
        chiefArtifacts: [{ artifactKey, podKey: "pf_credit", result: {
          pfStructure: {}, riskRegister: {}, creditReviewDecision: {}, covenantEod: null,
          collateralReview: { reviewHash: saved.reviewHash, status: saved.status, valuationDate: saved.appraisal.valuationDate,
            matchedParcelCount: 1, analysisOnly: true, reportEligible: false },
        } }],
      } : {};
      await route.fulfill({ json: { projectId, projectMemory: { projectName: "담보 범위 검증" }, pageData } });
    } else if (pathname.endsWith("/chief-orchestration/run-pod")) {
      expect(didSave).toBe(true);
      expect(request.postDataJSON()).toEqual({ podKey: "pf_credit" });
      didRunPf = true;
      await route.fulfill({ json: {} });
    } else if (pathname.endsWith("/collateral-review/preview")) {
      expect(request.postDataJSON()).toEqual(input);
      await route.fulfill({ json: preview });
    } else if (pathname.endsWith("/collateral-review") && request.method() === "PUT") {
      expect(request.postDataJSON()).toEqual({ ...input, expectedReviewHash: preview.reviewHash, previousReviewHash: null });
      saveRequests += 1;
      if (saveRequests === 1) {
        await route.fulfill({ status: 409, json: { detail: "자료가 변경되었습니다." } });
      } else {
        didSave = true;
        await route.fulfill({ json: saved });
      }
    } else if (pathname.endsWith("/collateral-review")) {
      await route.fulfill({ json: { documents: [lender, appraisal], saved: didSave ? saved : null, isCurrent: didSave ? isCurrent : null } });
    } else {
      await route.fulfill({ json: {} });
    }
  });

  await page.goto("/project/" + projectId + "/pf-structure");
  await page.getByText("담보 대사 입력", { exact: true }).click();
  await page.getByLabel("대주 담보목록 원본", { exact: true }).selectOption(lender.archiveId);
  const origin = page.getByRole("link", { name: "대주 담보목록 열기 (새 탭)" });
  await expect(origin).toHaveAttribute("href", "/project/" + projectId + "/documents/review?archiveId=" + lender.archiveId);
  await expect(origin).toHaveAttribute("target", "_blank");
  await page.getByLabel("대주 담보목록 원본 위치").fill(input.lender.location);
  await page.getByLabel("대주 담보목록 PNU").fill(input.lender.pnus.join("\n"));
  await page.getByLabel("감정평가서 원본", { exact: true }).selectOption(appraisal.archiveId);
  await page.getByLabel("감정평가서 원본 위치").fill(input.appraisal.location);
  await page.getByLabel("감정평가서 PNU").fill(pnu);
  await page.getByLabel("평가 기준일").fill(input.appraisal.valuationDate);
  await page.getByLabel("평가서 기재 금액 (원, 선택)").fill("1,200,000,000");
  await page.getByRole("button", { name: "필지 대사 미리보기" }).click();

  const result = page.getByRole("region", { name: "담보 대사 미리보기" });
  await expect(result.getByRole("row", { name: new RegExp(unlistedPnu) })).toContainText("원장에 없음");
  await expect(result.getByRole("row", { name: new RegExp(unlistedPnu) })).toContainText("누락");
  expect(saveRequests).toBe(0);

  await page.getByLabel("감정평가서 원본 위치").fill("8쪽");
  await expect(page.getByRole("button", { name: "담보 검토 저장" })).toHaveCount(0);
  await page.getByLabel("감정평가서 원본 위치").fill(input.appraisal.location);

  await page.getByRole("button", { name: "필지 대사 미리보기" }).click();
  await page.getByRole("button", { name: "담보 검토 저장" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "자료가 변경되어 저장되지 않았습니다" })).toBeVisible();
  await expect(page.getByRole("button", { name: "담보 검토 저장" })).toHaveCount(0);
  await page.getByRole("button", { name: "필지 대사 미리보기" }).click();
  await page.getByRole("button", { name: "담보 검토 저장" }).click();
  await expect(page.getByRole("region", { name: "저장된 담보 검토" })).toBeVisible();
  await expect(page.getByText("이 근거를 반영하려면 PF-Credit Pod를 다시 실행하세요.")).toBeVisible();
  await page.getByRole("button", { name: "PF-Credit Pod 실행" }).click();
  await expect(page.getByText("선택한 PF-Credit 실행에 담보 검토가 연결되었습니다.")).toBeVisible();

  isCurrent = false;
  await page.reload();
  const reloaded = page.getByRole("region", { name: "저장된 담보 검토" });
  await expect(reloaded).toContainText("다시 대사 필요");
  await expect(page.getByText("선택한 PF-Credit 실행에 담보 검토가 연결되었습니다.")).toHaveCount(0);
  await expect(reloaded).toContainText("1,200,000,000원");
  await expect(reloaded.getByRole("link", { name: appraisal.fileName })).toHaveAttribute(
    "href", "/project/" + projectId + "/documents/review?archiveId=" + appraisal.archiveId,
  );
});
