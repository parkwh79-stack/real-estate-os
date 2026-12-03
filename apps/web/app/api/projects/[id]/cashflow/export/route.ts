import { NextResponse } from "next/server";
import ExcelJS from "exceljs";
import { createHash } from "node:crypto";
import { fetchAuthenticatedBackend } from "../../../../../../lib/authenticated-backend-fetch";
import { SCHOOL_EDITION_LABELS, SCHOOL_EVENT_LABELS, type SchoolSiteLawBasis } from "../../../../../../lib/school-site-law-basis";
import type { SavedApprovedSalePriceSelection } from "../../../../../../lib/approved-sale-price-selection";
import { STATUTORY_AMOUNT_KIND, STATUTORY_COST_INCLUSION, type SavedStatutoryCostSelection,
  type StatutoryAmountKind } from "../../../../../../lib/statutory-cost-review";
import type { ProgramAreaBasis } from "../../../../../../lib/program-area-basis";
import {
  PROGRAM_REVENUE_COLLECTION_LABEL, programPriceSourceLabel, type ProgramRevenueBasis,
} from "../../../../../../lib/program-revenue-basis";
import { trancheAmounts, amountInEok } from "../../../../../../lib/tranche-display";

export const runtime = "nodejs";

// CalculationRun snapshots are validated by the backend and remain open JSON at this proxy boundary.
// eslint-disable-next-line @typescript-eslint/no-explicit-any
type AnyRecord = Record<string, any>;

function money(value: unknown): number {
  const number = Number(value ?? 0);
  return Number.isFinite(number) ? number : 0;
}

function setHeader(row: ExcelJS.Row) {
  row.font = { bold: true, color: { argb: "FFFFFFFF" } };
  row.fill = { type: "pattern", pattern: "solid", fgColor: { argb: "FF172554" } };
  row.alignment = { horizontal: "center", vertical: "middle", wrapText: true };
}

function addTitle(sheet: ExcelJS.Worksheet, title: string, subtitle: string) {
  sheet.mergeCells("A1:H1");
  sheet.getCell("A1").value = title;
  sheet.getCell("A1").font = { bold: true, size: 16, color: { argb: "FF0F172A" } };
  sheet.getCell("A2").value = subtitle;
  sheet.getCell("A2").font = { italic: true, color: { argb: "FF475569" } };
  sheet.columns = Array.from({ length: 8 }, (_, index) => ({ width: index === 0 ? 18 : 20 }));
}

class BackendExportError extends Error {
  constructor(readonly status: number, readonly code = "backend_unavailable") {
    super(`Backend calculation authority returned ${status}.`);
  }
}

const CASHFLOW_EXPORT_ENGINE_KEYS = [
  "cash_flow_engine",
  "waterfall",
  "tranche_recovery",
  "unsold_ltv",
  "discount_stress",
] as const;

type CashflowExportPackage = {
  exportPurpose: "draft" | "approved";
  anchorCalculationRunId: string;
  runs: Record<(typeof CASHFLOW_EXPORT_ENGINE_KEYS)[number], AnyRecord>;
  calculationRunIds: Record<(typeof CASHFLOW_EXPORT_ENGINE_KEYS)[number], string>;
};

async function loadExportPackage(
  projectId: string,
  purpose: "draft" | "approved",
  anchorCalculationRunId: string | null,
): Promise<CashflowExportPackage> {
  const query = new URLSearchParams({ purpose });
  if (anchorCalculationRunId !== null) query.set("anchorCalculationRunId", anchorCalculationRunId);
  const response = await fetchAuthenticatedBackend(
    `/projects/${encodeURIComponent(projectId)}/cashflow-export-package?${query}`,
  );
  if (!response.ok) {
    const payload = await response.json().catch(() => null) as {
      error?: unknown;
      detail?: { error?: unknown } | unknown;
    } | null;
    const detailError = payload?.detail
      && typeof payload.detail === "object"
      && "error" in payload.detail
      ? payload.detail.error
      : null;
    const code = [payload?.error, detailError].find(
      (value): value is string => typeof value === "string",
    ) ?? "backend_unavailable";
    throw new BackendExportError(response.status, code);
  }
  const body = await response.json().catch(() => null) as {
    schemaVersion?: unknown;
    projectId?: unknown;
    anchorCalculationRunId?: unknown;
    reportEligible?: unknown;
    exportPurpose?: unknown;
    downloadEligible?: unknown;
    engineKeys?: unknown;
    runs?: unknown;
    missingEngineKeys?: unknown;
    ineligibleEngineKeys?: unknown;
  } | null;
  const runs = body?.runs;
  const engineKeys = body?.engineKeys;
  if (
    body?.schemaVersion !== "realytics-cashflow-export-package-v1"
    || body.projectId !== projectId
    || body.exportPurpose !== purpose
    || body.downloadEligible !== true
    || body.reportEligible !== (purpose === "approved")
    || typeof body.anchorCalculationRunId !== "string"
    || !body.anchorCalculationRunId
    || !Array.isArray(engineKeys)
    || engineKeys.length !== CASHFLOW_EXPORT_ENGINE_KEYS.length
    || !CASHFLOW_EXPORT_ENGINE_KEYS.every(
      (engineKey, index) => engineKeys[index] === engineKey,
    )
    || !runs
    || typeof runs !== "object"
    || Array.isArray(runs)
    || !Array.isArray(body.missingEngineKeys)
    || body.missingEngineKeys.length !== 0
    || !Array.isArray(body.ineligibleEngineKeys)
    || body.ineligibleEngineKeys.length !== 0
    || !CASHFLOW_EXPORT_ENGINE_KEYS.every((engineKey) => {
      const record = (runs as Record<string, unknown>)[engineKey];
      return Boolean(
        record
        && typeof record === "object"
        && !Array.isArray(record)
        && typeof (record as AnyRecord).calculationRunId === "string"
        && (record as AnyRecord).calculationRunId,
      );
    })
  ) {
    throw new BackendExportError(502, "invalid_export_package");
  }
  const typedRuns = runs as CashflowExportPackage["runs"];
  if (
    typedRuns.cash_flow_engine.calculationRunId !== body.anchorCalculationRunId
    || (anchorCalculationRunId !== null && body.anchorCalculationRunId !== anchorCalculationRunId)
  ) {
    throw new BackendExportError(502, "invalid_export_package_lineage");
  }
  const anchorInput = typedRuns.cash_flow_engine.inputSnapshot;
  if (purpose === "approved" && (anchorInput?.statutoryCostSelection != null || anchorInput?.approvedSalePriceSelection != null)) {
    throw new BackendExportError(502, "invalid_export_package");
  }
  const calculationRunIds = Object.fromEntries(
    CASHFLOW_EXPORT_ENGINE_KEYS.map((engineKey) => [
      engineKey,
      String(typedRuns[engineKey].calculationRunId),
    ]),
  ) as CashflowExportPackage["calculationRunIds"];
  return {
    exportPurpose: purpose,
    anchorCalculationRunId: body.anchorCalculationRunId,
    runs: typedRuns,
    calculationRunIds,
  };
}

async function recordExportCompletion(
  projectId: string,
  exportPackage: CashflowExportPackage,
  artifact: Uint8Array,
  fileName: string,
): Promise<void> {
  const artifactSha256 = createHash("sha256").update(artifact).digest("hex");
  const response = await fetchAuthenticatedBackend(
    `/projects/${encodeURIComponent(projectId)}/cashflow-export-completions`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        exportPurpose: exportPackage.exportPurpose,
        anchorCalculationRunId: exportPackage.anchorCalculationRunId,
        calculationRunIds: exportPackage.calculationRunIds,
        artifactSha256,
        fileName,
        sizeBytes: artifact.byteLength,
        mediaType: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
      }),
    },
  );
  if (!response.ok) {
    const payload = await response.json().catch(() => null) as {
      error?: unknown;
      detail?: { error?: unknown } | unknown;
    } | null;
    const detailError = payload?.detail
      && typeof payload.detail === "object"
      && "error" in payload.detail
      ? payload.detail.error
      : null;
    const code = [payload?.error, detailError].find(
      (value): value is string => typeof value === "string",
    ) ?? "export_completion_failed";
    throw new BackendExportError(response.status, code);
  }
  const completion = await response.json().catch(() => null) as {
    schemaVersion?: unknown;
    artifactSha256?: unknown;
  } | null;
  if (
    completion?.schemaVersion !== "realytics-cashflow-export-completion-v1"
    || completion.artifactSha256 !== artifactSha256
  ) {
    throw new BackendExportError(502, "invalid_export_completion");
  }
}

function exportErrorResponse(error: unknown): NextResponse {
  const status = error instanceof BackendExportError ? error.status : 502;
  const code = error instanceof BackendExportError
    ? error.code
    : "backend_unavailable";
  return NextResponse.json(
    {
      error: status === 401
        ? "login_required"
        : status === 403
          ? "forbidden"
          : status === 404
            ? "project_not_found"
            : code,
    },
    {
      status,
      headers: { "Cache-Control": "private, no-cache, no-store, must-revalidate" },
    },
  );
}

export async function GET(request: Request, context: { params: Promise<{ id: string }> }) {
  const { id } = await context.params;
  const query = new URL(request.url).searchParams;
  const purpose = query.get("purpose") ?? "draft";
  if (purpose !== "draft" && purpose !== "approved") return exportErrorResponse(new BackendExportError(400, "invalid_export_purpose"));
  const rawAnchorId = query.get("anchorCalculationRunId");
  const anchorCalculationRunId = rawAnchorId?.trim() ?? null;
  if (rawAnchorId !== null && (!anchorCalculationRunId || rawAnchorId.length > 200)) {
    return exportErrorResponse(new BackendExportError(400, "invalid_export_anchor"));
  }

  let exportPackage: CashflowExportPackage;
  try {
    exportPackage = await loadExportPackage(id, purpose, anchorCalculationRunId);
  } catch (error) {
    return exportErrorResponse(error);
  }
  const { runs } = exportPackage;
  const cash = runs.cash_flow_engine?.resultSnapshot ?? {};
  const input = runs.cash_flow_engine?.inputSnapshot ?? {};
  const workbook = new ExcelJS.Workbook();
  workbook.creator = "REALYTICS Platform9";
  workbook.calcProperties.fullCalcOnLoad = true;

  const summary = workbook.addWorksheet("00_계산근거");
  addTitle(summary, "REALYTICS 프로젝트별 Cash Flow 계산서", `프로젝트 ${id}의 저장된 CalculationRun을 기준으로 생성`);
  summary.addRow(["항목", "값", "근거"]);
  setHeader(summary.getRow(3));
  summary.addRows([
    ["프로젝트 ID", id, "API project context"],
    ["Cash Flow CalculationRun", runs.cash_flow_engine?.calculationRunId ?? "-", "calculation_runs.cash_flow_engine"],
    ["Waterfall CalculationRun", runs.waterfall?.calculationRunId ?? "-", "calculation_runs.waterfall"],
    ["Tranche Recovery CalculationRun", runs.tranche_recovery?.calculationRunId ?? "-", "calculation_runs.tranche_recovery"],
    ["Unsold LTV CalculationRun", runs.unsold_ltv?.calculationRunId ?? "-", "calculation_runs.unsold_ltv"],
    ["Discount Stress CalculationRun", runs.discount_stress?.calculationRunId ?? "-", "calculation_runs.discount_stress"],
    ["Anchor CalculationRun", exportPackage.anchorCalculationRunId, "cashflow-export-package.anchorCalculationRunId"],
    ["Excel 입력 스냅샷", JSON.stringify(input.productMix?.map((item: AnyRecord) => item.collectionSourceLocator).filter(Boolean) ?? []), "cash_flow_engine.inputSnapshot"],
    ["원본 위치", JSON.stringify(runs.cash_flow_engine?.sourceLocator ?? {}), "calculation run sourceLocator"],
  ]);
  summary.getColumn(2).alignment = { wrapText: true };

  const cashSheet = workbook.addWorksheet("01_월별현금흐름");
  addTitle(cashSheet, "월별 Cash Flow", "입력값은 선택된 CalculationRun 결과, 순현금흐름과 누적현금흐름은 Excel 수식으로 재계산");
  cashSheet.addRow(["기간", "Cash-In", "Cash-Out", "Net CF", "누적 CF", "Max Minus 여부"]);
  setHeader(cashSheet.getRow(3));
  const monthly = Array.isArray(cash.monthlyCashFlow) ? cash.monthlyCashFlow : [];
  monthly.forEach((row: AnyRecord, index: number) => {
    const excelRow = index + 4;
    const cashIn = money(row.cashIn?.totalCashIn ?? row.cash_in ?? 0) / 1e8;
    const cashOut = money(row.cashOut?.totalCashOut ?? row.cash_out ?? 0) / 1e8;
    cashSheet.addRow([row.period ?? `M${row.monthIndex ?? index}`, cashIn, cashOut, null, null, false]);
    cashSheet.getCell(`D${excelRow}`).value = { formula: `B${excelRow}-C${excelRow}` };
    cashSheet.getCell(`E${excelRow}`).value = { formula: index === 0 ? `D${excelRow}` : `E${excelRow - 1}+D${excelRow}` };
  });
  cashSheet.getColumn(2).numFmt = cashSheet.getColumn(3).numFmt = cashSheet.getColumn(4).numFmt = cashSheet.getColumn(5).numFmt = '#,##0.0;[Red]-#,##0.0';

  const waterfall = workbook.addWorksheet("02_Waterfall");
  addTitle(waterfall, "상환 Waterfall", "시나리오별 가용현금과 Tranche 청구액·부족액");
  waterfall.addRow(["시나리오", "가용현금", "총 청구액", "총 부족액", "잔여현금"]);
  setHeader(waterfall.getRow(3));
  for (const row of (runs.waterfall?.resultSnapshot?.rows ?? []) as AnyRecord[]) waterfall.addRow([row.scenarioId, money(row.cashAvailable) / 1e8, money(row.totalClaimAmount) / 1e8, money(row.totalShortfall) / 1e8, money(row.remainingCash) / 1e8]);

  const recovery = workbook.addWorksheet("03_Tranche회수율");
  addTitle(recovery, "Tranche별 회수율 및 금액", "이자·수수료 포함 총청구액, 회수액, 부족액, 회수율 (미산출은 빈칸)");
  recovery.addRow(["시나리오", "Tranche", "총청구액", "회수액", "부족액", "회수율"]);
  setHeader(recovery.getRow(3));
  for (const scenario of (runs.tranche_recovery?.resultSnapshot?.rows ?? []) as AnyRecord[]) {
    for (const tranche of (scenario.tranches ?? []) as AnyRecord[]) {
      const amounts = trancheAmounts(tranche);
      recovery.addRow([scenario.scenarioId, tranche.tranche, amountInEok(amounts.claimAmount), amountInEok(amounts.recoveredAmount), amountInEok(amounts.shortfall), amounts.recoveryRatio === null ? null : `${(amounts.recoveryRatio * 100).toFixed(1)}%`]);
    }
  }

  const ltv = workbook.addWorksheet("04_미분양LTV");
  addTitle(ltv, "미분양 LTV Matrix", "분양률·할인율별 미분양 환가가치와 LTV");
  ltv.addRow(["분양률", "미분양률", "할인율", "할인 후 미분양가치", "미분양 LTV", "위험등급"]);
  setHeader(ltv.getRow(3));
  for (const row of (runs.unsold_ltv?.resultSnapshot?.rows ?? []) as AnyRecord[]) ltv.addRow([`${money(row.saleRate) * 100}%`, `${money(row.unsoldRate) * 100}%`, `${money(row.discountRate) * 100}%`, money(row.discountedUnsoldValue) / 1e8, `${money(row.unsoldLtv) * 100}%`, row.riskLevel ?? "-"]);

  const stress = workbook.addWorksheet("05_할인분양Stress");
  addTitle(stress, "할인분양 Stress", "할인율별 Exit 분양률과 선순위 회수율");
  stress.addRow(["할인율", "Exit 분양률", "선순위 회수율"]);
  setHeader(stress.getRow(3));
  for (const [key, metric] of Object.entries((runs.discount_stress?.resultSnapshot?.metrics ?? {}) as AnyRecord)) if (key.endsWith(".exitSaleRate")) stress.addRow([key.replace(".exitSaleRate", "").replace("discount", "") + "%", `${money(metric.value) * 100}%`, `${money((runs.discount_stress?.resultSnapshot?.metrics ?? {})[key.replace("exitSaleRate", "seniorRecoveryRatio")]?.value) * 100}%`]);

  const statutoryCosts = input.statutoryCostSelection as SavedStatutoryCostSelection | undefined;
  if (purpose === "draft" && Array.isArray(statutoryCosts?.items) && statutoryCosts.items.length > 0) {
    const costs = workbook.addWorksheet("06_법정비용");
    addTitle(costs, "법정 비용 검토", "저장된 계산 입력에서 비용 반영 근거를 표시합니다.");
    costs.addRow(["항목", "금액(원)", "금액 기준", "반영 방식", "납부 시점", "판단 이유", "원본 문서", "원본 위치"]);
    setHeader(costs.getRow(3));
    const amountKinds: Record<string, string> = { estimate: "추정", notified: "고지", paid: "납부 확인" };
    const inclusionKinds: Record<string, string> = { included: "기존 비용에 포함", additional: "비용 추가", replace_existing: "기존 추정액 교체", not_applicable: "비적용" };
    for (const item of statutoryCosts.items) {
      const source = item.sourceLocator;
      costs.addRow([
        item.label ?? item.key,
        Number.isSafeInteger(item.amountKrw) ? item.amountKrw : null,
        item.amountKind == null ? null : amountKinds[item.amountKind] ?? "미확인",
        inclusionKinds[item.inclusion] ?? "미확인",
        Number.isSafeInteger(item.paymentMonthIndex) ? `M${item.paymentMonthIndex}` : null,
        item.reason ?? null,
        [source?.fileName, source?.archiveId].filter(Boolean).join(" · ") || null,
        source?.location ?? null,
      ]);
      if (item.replacement) {
        costs.addRow([item.label, item.replacement.previousAmountKrw, "교체 전 추정액", "비용 대사", "M" + item.replacement.previousMonthIndex,
          null, item.replacement.sourceLocator?.fileName ?? null, item.replacement.sourceLocator?.location ?? null]);
        costs.addRow([item.label, item.replacement.deltaKrw, "교체 차액"]);
      }
      if (item.noticeDates) {
        costs.addRow([item.label, null, "고지서 날짜", item.noticeDates.issuedOn, item.noticeDates.dueOn,
          item.noticeCashFlowTiming ? "기준월 " + item.noticeCashFlowTiming.calendarBaseMonth + " · M" + item.noticeCashFlowTiming.paymentMonthIndex : null,
          source?.fileName ?? null, source?.location ?? null]);
      }
    }
    costs.addRows([
      ["별도 추가 합계", statutoryCosts.additionalCostKrw ?? null],
      ["기준 계산 ID", statutoryCosts.baseCalculationRunId ?? null],
      ["기준 입력 SHA-256", statutoryCosts.baseFinancialInputHash ?? null],
    ]);
    if (statutoryCosts.netChangeKrw != null) costs.addRow(["총사업비 변동", statutoryCosts.netChangeKrw]);
    if (statutoryCosts.previousReviewCalculationRunId || statutoryCosts.items.some((item) => item.amountRecords)) {
      if (statutoryCosts.previousReviewCalculationRunId) {
        costs.addRow(["직전 검토 계산 ID", statutoryCosts.previousReviewCalculationRunId]);
      }
      setHeader(costs.addRow(["비용 항목", "금액(원)", "금액 구분", "반영 방식", "납부 시점", "실제 납부일", "원본 문서", "원본 위치"]));
      for (const item of statutoryCosts.items) {
        const before = item.previousAdoption;
        if (before) {
          costs.addRow([item.label, before.amountKrw, before.amountKind ? "직전 · " + STATUTORY_AMOUNT_KIND[before.amountKind] : "직전",
            STATUTORY_COST_INCLUSION[before.inclusion], before.paymentMonthIndex == null ? null : "M" + before.paymentMonthIndex,
            null, before.sourceLocator.fileName + " · " + before.sourceLocator.archiveId, before.sourceLocator.location]);
          if (before.noticeDates) costs.addRow([item.label, null, "직전 고지서 날짜", before.noticeDates.issuedOn, before.noticeDates.dueOn]);
          if (before.amountKrw != null && item.amountKrw != null) {
            costs.addRow([item.label, item.amountKrw - before.amountKrw, "채택액 차이"]);
          }
        }
        for (const [kind, label] of Object.entries(STATUTORY_AMOUNT_KIND)) {
          const record = item.amountRecords?.[kind as StatutoryAmountKind];
          if (!record) continue;
          costs.addRow([item.label, record.amountKrw, label, "대사 근거",
            record.paymentMonthIndex == null ? null : "M" + record.paymentMonthIndex, record.paidOn ?? null,
            record.sourceLocator.fileName + " · " + record.sourceLocator.archiveId, record.sourceLocator.location]);
          if (record.noticeDates) costs.addRow([item.label, null, "고지 근거 날짜", record.noticeDates.issuedOn, record.noticeDates.dueOn]);
        }
      }
    }
    const school = statutoryCosts.items.find((item) => item.key === "school_site_charge");
    const lawBasis = school?.legalBasis as SchoolSiteLawBasis | undefined;
    if (lawBasis?.schemaVersion === "realytics-school-site-law-basis-v1") {
      const { event, edition, publicReference, publicEstimateRule } = lawBasis;
      costs.addRows([
        ["학교용지부담금 사건", event.kind ? SCHOOL_EVENT_LABELS[event.kind] : null, event.date,
          event.status === "assumed" ? "가정" : event.status === "actual" ? "증빙 연결" : "미확인",
          null, null, [event.sourceLocator?.fileName, event.sourceLocator?.archiveId].filter(Boolean).join(" · ") || null,
          event.sourceLocator?.location ?? null],
        ["법령 판본 상태", SCHOOL_EDITION_LABELS[lawBasis.editionStatus], "사업 적용 미확인"],
        ["법령 판본 근거 SHA-256", lawBasis.basisHash],
      ]);
      if (publicReference) {
        costs.addRow(["공개 시행본 참고", publicReference.officialVersionId, publicReference.effectiveFrom,
          null, null, null, "원문", publicReference.url]);
        costs.addRow(["공개 개정문·부칙", null, null, null, null, null, "개정문", publicReference.amendmentUrl]);
      }
      if (publicEstimateRule) {
        for (const provision of [publicEstimateRule.article, publicEstimateRule.transition]) {
          costs.addRow(["공개 원문 추정 근거", publicEstimateRule.officialVersionId, provision.path,
            publicEstimateRule.ratePerThousand + "/1,000", null, provision.contentHash, "공개 원문", provision.url]);
        }
      }
      const amendmentTransition = publicEstimateRule?.amendmentTransition ?? edition?.chargeEstimateRule?.amendmentTransition;
      if (amendmentTransition) {
        costs.addRow(["개정 적용례", publicEstimateRule?.officialVersionId ?? edition?.officialVersionId,
          amendmentTransition.path, null, null, amendmentTransition.contentHash, "원문", amendmentTransition.url]);
      }
      if (edition) {
        costs.addRow(["법령 판본 및 시행기간", edition.officialVersionId, edition.effectiveFrom, edition.effectiveTo,
          null, edition.contentHash, edition.title, edition.url]);
        for (const provision of edition.provisions) {
          costs.addRow(["조문·부칙 원문", provision.path, null, null, null, provision.contentHash, edition.title, provision.url]);
        }
      }
    }
    costs.getColumn(2).numFmt = "#,##0";
    for (const column of [6, 7, 8]) {
      costs.getColumn(column).width = 32;
      costs.getColumn(column).alignment = { vertical: "top", wrapText: true };
    }
  }

  const areaBasis = input.programAreaBasis as ProgramAreaBasis | undefined;
  if (purpose === "draft" && areaBasis) {
    const area = workbook.addWorksheet("07_면적근거");
    addTitle(area, "토지·시공 면적 근거", "선택한 저장 계산에 반영한 면적과 출처입니다.");
    setHeader(area.addRow(["항목", "반영 면적(㎡)", "단가(원/㎡)", "반영액(원)", "근거", "문서", "위치", "참조", "원장 면적(㎡)"]));
    const { land, construction } = areaBasis;
    if (land) {
      area.addRow(["토지비 추정", land.includedAreaSqm, land.unitPriceKrw ?? null, land.amountKrw,
        "공시지가", null, null, land.parcelSetHash ?? null]);
      for (const row of land.parcels ?? []) {
        area.addRow([row.pnu ?? "필지 " + row.parcelIndex, row.includedAreaSqm, row.unitPriceKrw, row.estimatedCostKrw,
          row.excluded ? "제외" : "원장 편입 후보", row.sourceLocator?.sheetName ?? null,
          row.sourceLocator?.cell ?? row.sourceLocator?.rowNumber ?? null, row.sourceLocator?.archiveId ?? null,
          row.ledgerAreaSqm ?? null]);
      }
    }
    if (construction) {
      area.addRow(["공사비 추정", construction.grossFloorAreaSqm, construction.unitPriceKrw, construction.amountKrw,
        construction.revision ?? "기존 건축계획 입력", construction.sourceLocator?.fileName ?? null,
        construction.sourceLocator?.location ?? null, construction.sourceLocator?.archiveId ?? null]);
      const comparison = construction.drawingComparison;
      if (comparison) {
        area.addRow(["기존 건축계획 연면적", comparison.planGrossFloorAreaSqm, null, null, "구성 당시 프로젝트 입력"]);
        const difference = comparison.drawingMinusPlanSqm;
        const meaning = difference == null ? "비교 기준 미확인" : difference > 0 ? "도면이 큼" : difference < 0 ? "도면이 작음" : "일치";
        area.addRow(["도면 − 기존 계획 면적", difference, null, null, meaning]);
      }
    }
    for (const column of [2, 3, 4, 9]) area.getColumn(column).numFmt = "#,##0";
    area.getColumn(8).width = 32;
  }

  const approvedSalePrice = input.approvedSalePriceSelection as SavedApprovedSalePriceSelection | undefined;
  const revenueBasis = input.programRevenueBasis as ProgramRevenueBasis | undefined;
  if (purpose === "draft" && revenueBasis?.status === "estimated" && revenueBasis.rows.length) {
    const revenue = workbook.addWorksheet("08_상품별수입근거");
    const collectionLabel = revenueBasis.collectionBasis
      ? PROGRAM_REVENUE_COLLECTION_LABEL[revenueBasis.collectionBasis] : "수금 방식 미확인";
    addTitle(revenue, approvedSalePrice ? "기준 계산의 상품별 수입 근거" : "상품별 수입 근거", collectionLabel + " · 계약면적 원값을 사용");
    setHeader(revenue.addRow(["상품", "수량", "계약면적(평)", "평당가(원)", "추정 수입(원)", "단가 근거"]));
    for (const product of revenueBasis.rows) {
      const row = revenue.addRow([product.type, product.units, product.contractAreaPy, product.pricePerPy,
        null, programPriceSourceLabel(product.priceSource)]);
      row.getCell(5).value = { formula: "ROUND(B" + row.number + "*C" + row.number + "*D" + row.number + ",0)",
        result: product.revenue ?? undefined };
    }
    const last = revenue.rowCount;
    const total = revenue.addRow(["합계"]);
    total.font = { bold: true };
    total.getCell(5).value = { formula: "SUM(E4:E" + last + ")", result: revenueBasis.amountKrw ?? undefined };
    for (const column of [2, 3, 4, 5]) revenue.getColumn(column).numFmt = "#,##0";
    revenue.getColumn(1).width = 30;
    revenue.getColumn(6).width = 34;
  }

  if (purpose === "draft" && approvedSalePrice?.schemaVersion === "realytics-approved-sale-price-selection-v1") {
    const adopted = workbook.addWorksheet("09_승인분양가와수금");
    addTitle(adopted, "승인 분양가와 수금 검토", "저장된 실행의 주택형·승인 근거·월별 수금");
    setHeader(adopted.addRow(["주택형", "세대수", "승인 세대당 원", "승인 분양수입(원)", "공고 원본", "공고 위치", "수금 원본", "수금 위치"]));
    for (const product of approvedSalePrice.products) {
      const row = adopted.addRow([product.housingType, product.unitCount, product.approvedUnitPriceKrw, null,
        product.priceSourceLocator.fileName + " · " + product.priceSourceLocator.archiveId, product.priceSourceLocator.location,
        product.collectionSourceLocator.fileName + " · " + product.collectionSourceLocator.archiveId, product.collectionSourceLocator.location]);
      row.getCell(4).value = { formula: "B" + row.number + "*C" + row.number, result: product.approvedRevenueKrw };
    }
    adopted.addRows([
      ["기준 전체 매출", approvedSalePrice.baselineTotalRevenueKrw],
      ["반영 전체 매출", approvedSalePrice.approvedScenarioTotalRevenueKrw],
      ["매출 차이", approvedSalePrice.changeKrw],
      ["기준 계산 ID", approvedSalePrice.baseCalculationRunId],
      ["기준 입력 SHA-256", approvedSalePrice.baseFinancialInputHash],
      ["수금 기준월(M0)", approvedSalePrice.baseMonth],
    ]);
    setHeader(adopted.addRow(["주택형", "수금 월차", "계약금(원)", "중도금(원)", "잔금(원)", "월 수금 합계(원)"]));
    for (const product of approvedSalePrice.products) {
      for (const month of product.collections) {
        const row = adopted.addRow([product.housingType, "M" + month.monthIndex, month.contractKrw, month.interimKrw, month.balanceKrw, null]);
        row.getCell(6).value = { formula: "SUM(C" + row.number + ":E" + row.number + ")",
          result: month.contractKrw + month.interimKrw + month.balanceKrw };
      }
    }
    for (const column of [2, 3, 4, 5, 6]) adopted.getColumn(column).numFmt = "#,##0";
    adopted.columns.forEach((column) => { column.width = 24; column.alignment = { vertical: "top", wrapText: true }; });
  }

  for (const sheet of workbook.worksheets) {
    if (purpose === "draft") sheet.getCell("A1").value = `검토용 초안 — ${sheet.getCell("A1").value}`;
    sheet.headerFooter.oddFooter = purpose === "draft" ? "검토용 초안 — 승인·투자의사결정용 자료 아님" : "승인 보고서용 계산자료";
    sheet.eachRow((row) => row.eachCell((cell) => { cell.border = { top: { style: "thin", color: { argb: "FFE2E8F0" } }, bottom: { style: "thin", color: { argb: "FFE2E8F0" } } }; }));
    sheet.views = [{ state: "frozen", ySplit: 3 }];
  }
  const buffer = await workbook.xlsx.writeBuffer();
  const artifact = new Uint8Array(buffer);
  const safeProjectId = id.replace(/[^A-Za-z0-9._-]/g, "_").slice(0, 100) || "project";
  const fileName = `REALYTICS_${safeProjectId}_CashFlow_${purpose === "draft" ? "DRAFT" : "APPROVED"}.xlsx`;
  try {
    await recordExportCompletion(id, exportPackage, artifact, fileName);
  } catch (error) {
    return exportErrorResponse(error);
  }
  return new NextResponse(artifact, { status: 200, headers: { "Content-Disposition": `attachment; filename="${fileName}"`, "Content-Type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "Cache-Control": "private, no-cache, no-store, must-revalidate" } });
}
