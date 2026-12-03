"use client";

import { useCallback, useEffect, useState } from "react";
import { Building2, Loader2 } from "lucide-react";
import { apiBase, authHeaders } from "../../lib/auth-client";
import Link from "next/link";

type ScenarioEligibility = {
  eligibility?: "eligible" | "conditional" | "ineligible" | "not_assessable";
  reportGrade?: boolean;
  appliedFar?: number | null;
  legalFar?: number | null;
  appliedBcr?: number | null;
  legalBcr?: number | null;
  blockingConstraintIds?: string[];
  conditionIds?: string[];
};

type PlanRow = {
  assetType: string;
  assetTypeLabel: string;
  incomeAsset?: boolean;
  grossFloorAreaSqm?: number;
  exclusiveAreaSqm?: number;
  efficiency?: number;
  unitCount?: number | null;
  parkingSpaces?: number | null;
  pricePerPy?: number | null;
  salesRevenue?: number | null;
  annualNoi?: number | null;
  incomeValue?: number | null;
  assumptionBasis?: string;
  notes?: string[];
  scenarioEligibility?: ScenarioEligibility;
};

type PlanResult = {
  schemaVersion: string;
  landAreaSqm?: number;
  appliedFar?: number;
  scenarioCount?: number;
  pricedCount?: number;
  rows: PlanRow[];
  topByValue?: { assetTypeLabel?: string; value?: number; valueKind?: string } | null;
  exploratoryTopByValue?: { assetTypeLabel?: string; value?: number; valueKind?: string } | null;
  recommendationStatus?: "report_grade" | "exploratory" | "blocked";
  dataQualityNotes?: string[];
  planningInputEvidence?: Record<string, {
    status: "applied" | "site_recheck_required";
    value: number;
    reason?: string | null;
    sourceLocator?: { fileSha256?: string; sheetName?: string; cellReference?: string; pageNumber?: number };
  }>;
  notes?: string;
};

function eok(value?: number | null) {
  if (!value) return "—";
  return `${(value / 100_000_000).toLocaleString("ko-KR", { maximumFractionDigits: 0 })}억`;
}
function sqm(value?: number) {
  if (!value) return "—";
  return `${value.toLocaleString("ko-KR")}㎡`;
}
function count(value?: number | null, unit = "") {
  if (value === null || value === undefined) return "—";
  return `${value.toLocaleString("ko-KR")}${unit}`;
}
function pct(value?: number) {
  if (!value) return "—";
  return `${(value * 100).toLocaleString("ko-KR", { maximumFractionDigits: 0 })}%`;
}

const REVIEW_ACTIONS: Record<string, string> = {
  APPLIED_FAR_MISSING: "시나리오 비교 용적률 산정에 필요한 면적·용적률 입력을 확인하세요.",
  LEGAL_FAR_MISSING: "허용 용적률의 적용 기준과 원본 근거를 확인하세요.",
  LEGAL_FAR_EXCEEDED: "시나리오 비교 용적률이 입력된 허용 용적률을 초과합니다. 적용 기준과 인센티브 조건, 승인 도서의 용적률 산정 면적을 대조하세요.",
  LEGAL_BCR_EXCEEDED: "계획 건폐율이 허용 건폐율을 초과합니다. 건축면적과 산정 대지면적을 대조하세요.",
  NO_INCLUDED_PARCELS: "토지 원장에서 분석에 편입할 필지를 확인하세요.",
  PNU_MISSING: "편입 필지의 PNU를 확인하세요.",
  PNU_INVALID: "편입 필지의 PNU 형식을 확인하세요.",
  PNU_DUPLICATE: "토지 원장의 중복 PNU와 편입 범위를 확인하세요.",
  PARCEL_AREA_MISSING: "편입 필지의 면적과 원본 근거를 확인하세요.",
  PARCEL_LEGAL_FAR_MISSING: "필지별 허용 용적률의 적용 기준과 원본 근거를 확인하세요.",
  SITE_AREA_MISMATCH: "사업지 면적과 편입 필지 합계가 다릅니다. 원대지·실대지·기부채납 범위를 대조하세요.",
  CONSTRAINT_SNAPSHOT_APPROVAL_REQUIRED: "계산에 사용한 규제 기준의 승인 근거를 확인하세요. 현재 결과는 승인 전 탐색용입니다.",
};

function far(value?: number | null) {
  if (value == null || !Number.isFinite(value)) return "미확인";
  return `${Number.isInteger(value) ? "" : "약 "}${value.toLocaleString("ko-KR", { maximumFractionDigits: 0 })}%`;
}

function EligibilityReview({ value, assetLabel }: { value?: ScenarioEligibility; assetLabel: string }) {
  const passed = value?.eligibility === "eligible" && value.reportGrade === true;
  const label = passed ? "규제 기준 검토 통과"
    : value?.eligibility === "eligible" ? "기준 충족 · 승인 근거 확인"
      : value?.eligibility === "conditional" ? "승인 근거 확인 필요"
        : value?.eligibility === "ineligible" ? "입력 기준 부적합"
          : value?.eligibility === "not_assessable" ? "자료 보완 필요" : "검토 상태 미확인";
  const tone = passed ? "text-emerald-700 dark:text-emerald-300"
    : value?.eligibility === "ineligible" ? "text-rose-700 dark:text-rose-300" : "text-amber-800 dark:text-amber-200";
  const reasons = [...new Set([...(value?.blockingConstraintIds ?? []), ...(value?.conditionIds ?? [])])];
  return <div className="mt-2 min-w-48 max-w-sm text-xs font-normal">
    <p className={`font-bold ${tone}`}>{label}</p>
    <details className="mt-1 text-slate-600 dark:text-slate-300">
      <summary aria-label={`${assetLabel} 검토 사유`} className="cursor-pointer font-semibold">확인할 기준</summary>
      <dl className="mt-2 space-y-1">
        <div className="flex flex-wrap justify-between gap-x-3"><dt>시나리오 비교 용적률</dt><dd>{far(value?.appliedFar)}</dd></div>
        <div className="flex flex-wrap justify-between gap-x-3"><dt>계산에 사용한 허용 용적률</dt><dd>{far(value?.legalFar)}</dd></div>
        <div className="flex flex-wrap justify-between gap-x-3"><dt>계획 건폐율</dt><dd>{far(value?.appliedBcr)}</dd></div>
        <div className="flex flex-wrap justify-between gap-x-3"><dt>계산에 사용한 허용 건폐율</dt><dd>{far(value?.legalBcr)}</dd></div>
      </dl>
      {reasons.length ? <ul className="mt-2 list-disc space-y-1 pl-4 leading-5">
        {reasons.map((reason) => <li key={reason}>{REVIEW_ACTIONS[reason] ?? "추가 규제 검토 항목이 있습니다. 해당 원본과 적용 기준을 확인하세요."}</li>)}
      </ul> : <p className="mt-2 leading-5">{passed ? "계산에 사용한 규제 기준에 대한 검토 결과입니다. 최종 사업승인과 보고서 발행은 해당 검토에서 확인하세요." : "서버의 상세 검토 사유가 없습니다. 규제 기준과 원본 근거를 확인하세요."}</p>}
    </details>
  </div>;
}

export function ProductPlanningPanel({ projectId }: { projectId: string }) {
  const [result, setResult] = useState<PlanResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${apiBase}/projects/${projectId}/product-planning/compare`, {
        method: "POST",
        headers: { ...authHeaders("web"), "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      if (!res.ok) throw new Error(`상품기획 비교 실패 (${res.status})`);
      setResult((await res.json()) as PlanResult);
    } catch (err) {
      setError(err instanceof Error ? err.message : "상품기획 비교를 불러오지 못했습니다.");
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <section aria-label="자산유형별 상품기획" className="rounded-lg border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
      <div className="mb-1 flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Building2 className="h-5 w-5 text-indigo-600" />
          <h2 className="text-lg font-black text-slate-950 dark:text-white">자산유형별 상품기획</h2>
        </div>
        {result?.recommendationStatus === "report_grade" && result.topByValue?.assetTypeLabel ? (
          <span className="rounded-full bg-emerald-50 px-3 py-1 text-xs font-black text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300">
            최고 산출가치: {result.topByValue.assetTypeLabel}
          </span>
        ) : result?.recommendationStatus === "exploratory" && result.exploratoryTopByValue?.assetTypeLabel ? (
          <span className="rounded-full bg-amber-50 px-3 py-1 text-xs font-black text-amber-700 dark:bg-amber-950/40 dark:text-amber-300">
            탐색 후보(승인 전): {result.exploratoryTopByValue.assetTypeLabel}
          </span>
        ) : result?.recommendationStatus === "blocked" ? (
          <span className="rounded-full bg-rose-50 px-3 py-1 text-xs font-black text-rose-700 dark:bg-rose-950/40 dark:text-rose-300">
            법률·규제 검토 필요
          </span>
        ) : null}
      </div>
      <p className="mb-4 text-xs text-slate-500">
        동일 토지·규제 조건의 자산유형별 연면적·전용면적·세대/호실·전용률·주차·분양가·임대료입니다. 전용률·평형·주차원단위는 계획 벤치마크이며 실제 가정 입력 시 대체됩니다. 가격 근거가 없으면 산정하지 않습니다.
      </p>

      {!loading && !error && Object.entries(result?.planningInputEvidence ?? {}).length ? (
        <details className="mb-4 rounded-lg border border-re-border bg-re-subtle p-3 text-xs text-re-secondary">
          <summary className="cursor-pointer font-semibold text-re-text">반영한 계획 수치와 원본</summary>
          <ul className="mt-2 space-y-2">
            {Object.entries(result?.planningInputEvidence ?? {}).map(([key, item]) => {
              const locator = item.sourceLocator;
              const archive = locator?.fileSha256;
              return <li key={key}>
                <strong className="text-re-text">{key === "regulation.applied_far" ? "계획 용적률" : "계획 건폐율"} {far(item.value)}</strong>
                {item.status === "site_recheck_required" ? " · 재확인 필요 · " + (item.reason ?? "") : " · 반영"}
                {locator?.sheetName ? " · " + locator.sheetName + " " + (locator.cellReference ?? "") : locator?.pageNumber ? " · " + locator.pageNumber + "쪽" : ""}
                {archive && /^[a-f0-9]{64}$/i.test(archive) ? <Link href={"/project/" + encodeURIComponent(projectId) + "/documents/review?archiveId=" + archive} className="ml-2 font-semibold text-re-action underline">원본 확인</Link> : null}
              </li>;
            })}
          </ul>
        </details>
      ) : null}

      {loading ? (
        <div className="flex min-h-[120px] items-center justify-center text-sm font-bold text-slate-500">
          <Loader2 className="mr-2 h-5 w-5 animate-spin" />상품기획 산출 중입니다.
        </div>
      ) : error ? (
        <div className="rounded-lg border border-rose-200 bg-rose-50 p-4 text-sm font-bold text-rose-700 dark:border-rose-900 dark:bg-rose-950/30 dark:text-rose-200">{error}</div>
      ) : result ? (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[880px] text-left text-sm">
            <thead className="border-b border-slate-200 text-xs text-slate-500 dark:border-slate-800">
              <tr>
                <th className="px-3 py-2">자산유형</th>
                <th className="px-3 py-2">연면적</th>
                <th className="px-3 py-2">전용면적</th>
                <th className="px-3 py-2">전용률</th>
                <th className="px-3 py-2">세대/호실</th>
                <th className="px-3 py-2">주차</th>
                <th className="px-3 py-2">분양가/평</th>
                <th className="px-3 py-2">분양수입</th>
                <th className="px-3 py-2">NOI/수익환원</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
              {result.rows.map((row) => (
                <tr key={row.assetType}>
                  <td className="px-3 py-3 font-black text-slate-950 dark:text-white">
                    {row.assetTypeLabel}
                    {row.assumptionBasis === "planning_benchmark" ? (
                      <span className="ml-1.5 rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-bold text-slate-500 dark:bg-slate-800 dark:text-slate-400">벤치마크</span>
                    ) : null}
                    <EligibilityReview value={row.scenarioEligibility} assetLabel={row.assetTypeLabel} />
                  </td>
                  <td className="px-3 py-3 text-slate-600 dark:text-slate-300">{sqm(row.grossFloorAreaSqm)}</td>
                  <td className="px-3 py-3 text-slate-600 dark:text-slate-300">{sqm(row.exclusiveAreaSqm)}</td>
                  <td className="px-3 py-3 text-slate-600 dark:text-slate-300">{pct(row.efficiency)}</td>
                  <td className="px-3 py-3 text-slate-600 dark:text-slate-300">{count(row.unitCount, row.incomeAsset ? "실" : "세대")}</td>
                  <td className="px-3 py-3 text-slate-600 dark:text-slate-300">{count(row.parkingSpaces, "대")}</td>
                  <td className="px-3 py-3 text-slate-600 dark:text-slate-300">{row.pricePerPy ? `${(row.pricePerPy / 10000).toLocaleString("ko-KR")}만` : "—"}</td>
                  <td className="px-3 py-3 font-bold text-slate-950 dark:text-white">{eok(row.salesRevenue)}</td>
                  <td className="px-3 py-3 text-slate-600 dark:text-slate-300">{row.incomeAsset ? `${eok(row.annualNoi)}/${eok(row.incomeValue)}` : "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {result.dataQualityNotes?.length ? (
            <div className="mt-3 rounded-lg bg-amber-50 p-3 text-xs text-amber-900 dark:bg-amber-950/30 dark:text-amber-100">
              {result.dataQualityNotes.map((note, i) => <p key={i}>{note}</p>)}
            </div>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
