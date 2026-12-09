"use client";

import { useEffect, useRef, useState } from "react";
import { ClipboardCheck, Sparkles } from "lucide-react";
import { useAuth } from "../auth/auth-context";
import { apiBase, authHeaders } from "../../lib/auth-client";
import { hasPermission } from "../../lib/authorization";
import { CashflowExportOptions } from "./cashflow-export-options";

type Finding = {
  id: string;
  title: string;
  detail: string;
  action: string;
  severity: string;
  evidence: {
    label?: string;
    value?: unknown;
    period?: string;
    unit?: string;
    sourceLocator?: { sheetName?: string; cell?: string; archiveId?: string; sourceDocument?: string };
  }[];
};

type Diagnosis = {
  schemaVersion: string;
  calculationRunId: string;
  financialInputHash: string;
  mode: "deterministic" | "local_ai";
  aiStatus: "not_requested" | "local_unavailable" | "invalid_output" | "used";
  analysisOnly: boolean;
  reportEligible: boolean;
  basis: { periodCount: number; baseMonth?: string | null };
  summary: { totalReceiptsWon?: number; totalPaymentsWon?: number; peakFundingNeedWon?: number; peakFundingPeriod?: string };
  findings: Finding[];
  nextModels: { id: string; title: string; description: string }[];
};

const modelLinks: Record<string, string> = {
  monthly_basis: "#workbook-review",
  receipt_assumptions: "#market-sale-assumption",
  statutory_cost: "#statutory-cost-review",
  dated_financing: "#dated-financing-review",
  scenario_comparison: "#cash-flow-comparison",
};

function amount(value: number | undefined) {
  return typeof value === "number" && Number.isFinite(value)
    ? value.toLocaleString("ko-KR", { maximumFractionDigits: 0 }) + "원" : "미확인";
}

export function SavedFeasibilityDiagnosis({ projectId, runId, inputHash }: {
  projectId: string;
  runId: string;
  inputHash?: string;
}) {
  const { permissions } = useAuth();
  const canAnalyze = hasPermission(permissions, "project:analyze");
  const controller = useRef<AbortController | null>(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<Diagnosis>();

  useEffect(() => () => controller.current?.abort(), []);

  async function review(useLocalAi: boolean) {
    if (controller.current) return;
    const request = new AbortController();
    controller.current = request;
    setPending(true);
    setError("");
    try {
      const url = `${apiBase}/projects/${encodeURIComponent(projectId)}/feasibility/model-review/${encodeURIComponent(runId)}/diagnosis`;
      const response = await fetch(url + (useLocalAi ? "?use_local_ai=true" : ""), {
        method: "POST", cache: "no-store", headers: authHeaders("web"), signal: request.signal,
      });
      if (!response.ok) throw new Error(response.status === 422
        ? "저장 계산의 입력과 월별 합계를 대조할 수 없습니다."
        : "사업수지 검토를 불러오지 못했습니다. 다시 시도하세요.");
      const review = await response.json() as Diagnosis;
      if (request.signal.aborted) return;
      if (review.schemaVersion !== "realytics-ai-feasibility-model-review-v1" || review.calculationRunId !== runId
        || !review.financialInputHash || (inputHash && review.financialInputHash !== inputHash)
        || review.analysisOnly !== true || review.reportEligible !== false || !Array.isArray(review.findings)
        || !Array.isArray(review.nextModels)) {
        throw new Error("선택한 계산과 검토 결과가 일치하지 않습니다.");
      }
      setResult(review);
    } catch (cause) {
      if (!request.signal.aborted) setError(cause instanceof Error ? cause.message : "사업수지 검토에 실패했습니다.");
    } finally {
      if (controller.current === request) {
        controller.current = null;
        if (!request.signal.aborted) setPending(false);
      }
    }
  }

  const basis = result?.basis;
  const metrics = result?.summary;
  return <section aria-label="사업수지 모델 검토" aria-busy={pending}
    className="space-y-4 rounded-xl border border-re-border bg-re-surface p-4 sm:p-5">
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div className="max-w-2xl">
        <h2 className="flex items-center gap-2 font-bold">
          <ClipboardCheck className="h-5 w-5 text-re-action" aria-hidden="true" /> 사업수지 모델 검토
        </h2>
        <p className="mt-1 text-sm text-re-secondary">저장한 계산의 수금·지급·조달을 점검하고 보완할 근거와 검토안을 확인하세요.</p>
      </div>
      <button type="button" disabled={pending} onClick={() => void review(false)}
        className="rounded-lg bg-re-action px-3 py-2 text-sm font-semibold text-re-on-action disabled:opacity-50">
        {pending ? "검토 중…" : result ? "기준 다시 검토" : "저장 계산 검토"}
      </button>
    </div>
    {error && <p role="alert" className="text-sm text-re-danger">{error}</p>}
    {result && basis && metrics && <>
      <div className="flex flex-wrap items-center justify-between gap-2 text-sm text-re-secondary">
        <p>{basis.baseMonth ? basis.baseMonth + " 기준 · " : ""}{basis.periodCount}개 기간 · 분석용</p>
        {canAnalyze && <button type="button" disabled={pending} onClick={() => void review(true)}
          className="inline-flex items-center gap-1.5 rounded-lg border border-re-border px-3 py-2 font-semibold text-re-text disabled:opacity-50">
          <Sparkles className="h-4 w-4" aria-hidden="true" /> 로컬 AI로 보완 순서 검토
        </button>}
      </div>
      {result.aiStatus !== "not_requested" && <p role="status" className="text-sm text-re-secondary">
        {result.aiStatus === "used" ? "로컬 AI가 같은 중요도의 보완 항목을 정리했습니다."
          : result.aiStatus === "local_unavailable" ? "사용 가능한 로컬 AI 설정이 없어 규칙 기반 검토 결과를 표시합니다."
            : "로컬 AI 결과를 확인할 수 없어 규칙 기반 검토 결과를 표시합니다."}
      </p>}
      <dl className="grid gap-2 sm:grid-cols-3">
        {([
          ["현금 수입 합계", metrics.totalReceiptsWon],
          ["사업비 지급 합계", metrics.totalPaymentsWon],
          ["조달 전 최대 부족액", metrics.peakFundingNeedWon],
        ] as const).map(([label, value]) => <div key={label} className="rounded-lg border border-re-border p-3">
          <dt className="text-sm text-re-secondary">{label}</dt><dd className="mt-1 font-semibold tabular-nums">{amount(value)}</dd>
        </div>)}
      </dl>
      {result.findings.length ? <ul className="space-y-2">
        {result.findings.map((finding) => <li key={finding.id} className="min-w-0 rounded-lg border border-re-border p-3 text-sm">
          <h3 className="font-semibold">{finding.title}</h3>
          <p className="mt-1 text-re-secondary">{finding.detail}</p>
          {finding.evidence.length > 0 && <details className="mt-2 text-xs text-re-secondary">
            <summary className="cursor-pointer font-medium">검토 근거 보기</summary>
            <ul className="mt-2 space-y-1">
              {finding.evidence.map((item, index) => {
                const reference = [item.sourceLocator?.sourceDocument,
                  [item.sourceLocator?.sheetName, item.sourceLocator?.cell].filter(Boolean).join("!")].filter(Boolean).join(" · ");
                const value = typeof item.value === "number"
                  ? item.unit === "KRW" ? amount(item.value) : item.value.toLocaleString("ko-KR", { maximumFractionDigits: 0 })
                  : typeof item.value === "string" ? item.value : "미확인";
                return <li key={index} className="break-words">
                  {[item.label, value, item.period].filter(Boolean).join(" · ")}
                  {reference && <> · {item.sourceLocator?.archiveId ? <a className="font-medium text-re-action underline"
                    href={`/project/${encodeURIComponent(projectId)}/documents/review?archiveId=${encodeURIComponent(item.sourceLocator.archiveId)}`}>{reference}</a> : reference}</>}
                </li>;
              })}
            </ul>
          </details>}
          <p className="mt-2 font-medium">{finding.action}</p>
        </li>)}
      </ul> : <p className="text-sm text-re-secondary">현재 검사 범위에서 추가 확인할 항목을 찾지 못했습니다.</p>}
      {result.nextModels.length > 0 && <ul className="flex flex-wrap gap-2 text-sm">
        {result.nextModels.map((model) => {
          const href = modelLinks[model.id];
          return <li key={model.id}>
            {href ? <a href={href} onClick={() => {
              const target = document.getElementById(href.slice(1));
              if (target instanceof HTMLDetailsElement) target.open = true;
            }} className="inline-flex rounded-lg border border-re-border px-3 py-2 font-semibold text-re-action"
              title={model.description}>{model.title}</a> : <span className="inline-flex px-3 py-2">{model.title}</span>}
          </li>;
        })}
      </ul>}
      <CashflowExportOptions projectId={projectId} runId={runId} />
    </>}
  </section>;
}
