"use client";

import { useEffect, useState } from "react";
import { Download } from "lucide-react";
import { apiBase, authHeaders } from "../../lib/auth-client";

type ExportScope = "full" | "monthly_cashflow" | "editable_cashflow";
type ExportAvailability = Partial<Record<ExportScope, {
  available: boolean;
  missingEngineKeys?: string[];
  ineligibleEngineKeys?: string[];
}>>;

const ENGINE_NAMES: Record<string, string> = {
  cash_flow_engine: "현금흐름", waterfall: "상환순서", tranche_recovery: "트랜치 회수율",
  unsold_ltv: "미분양 담보비율", discount_stress: "할인 스트레스",
};

const EXPORTS: { scope: ExportScope; label: string }[] = [
  { scope: "editable_cashflow", label: "편집용 사업수지 Excel" },
  { scope: "monthly_cashflow", label: "월별 검토 Excel" },
  { scope: "full", label: "전체 PF 계산서 Excel" },
];

export function CashflowExportOptions({ projectId, runId }: { projectId: string; runId: string }) {
  return <RunExportOptions key={JSON.stringify([projectId, runId])} projectId={projectId} runId={runId} />;
}

function RunExportOptions({ projectId, runId }: { projectId: string; runId: string }) {
  const [scopes, setScopes] = useState<ExportAvailability>();
  const [error, setError] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    const query = new URLSearchParams({ anchorCalculationRunId: runId });
    void fetch(`${apiBase}/projects/${encodeURIComponent(projectId)}/cashflow-export-eligibility?${query}`, {
      cache: "no-store", headers: authHeaders("web"), signal: controller.signal,
    }).then(async (res) => {
      if (!res.ok) throw new Error("Export eligibility unavailable");
      const data = await res.json() as { anchorCalculationRunId?: string; scopes?: ExportAvailability };
      if (data.anchorCalculationRunId !== runId || EXPORTS.some(({ scope }) => typeof data.scopes?.[scope]?.available !== "boolean")) {
        throw new Error("Export scope mismatch");
      }
      if (!controller.signal.aborted) setScopes(data.scopes);
    }).catch(() => {
      if (!controller.signal.aborted) setError(true);
    });
    return () => controller.abort();
  }, [projectId, runId]);

  const missingChecks = [...new Set([...(scopes?.full?.missingEngineKeys ?? []),
    ...(scopes?.full?.ineligibleEngineKeys ?? [])])].map((key) => ENGINE_NAMES[key]).filter(Boolean);
  const href = `/api/projects/${encodeURIComponent(projectId)}/cashflow/export?anchorCalculationRunId=${encodeURIComponent(runId)}`;
  return <section aria-label="Excel 다운로드" className="space-y-2 text-sm text-slate-600 dark:text-slate-300">
    <div className="flex flex-wrap gap-2">
      {EXPORTS.filter(({ scope }) => scopes?.[scope]?.available === true).map(({ scope, label }) => (
        <a key={scope} href={scope === "full" ? href : `${href}&scope=${scope}`} download
          className="inline-flex min-h-10 items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 text-sm font-bold text-slate-700 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200">
          <Download className="h-4 w-4" />{label}
        </a>
      ))}
    </div>
    <div aria-live="polite" className="space-y-1 empty:hidden">
      {error ? <p>Excel 다운로드 자격을 확인하지 못했습니다. 새로고침하여 다시 확인할 수 있습니다.</p> : null}
      {!error && !scopes ? <p>다운로드 가능한 계산서를 확인 중입니다.</p> : null}
      {scopes?.full?.available === false ? <p>전체 PF 계산서는 같은 실행의 후속 계산이 모두 필요합니다.{missingChecks.length ? ` 확인이 필요한 계산 · ${missingChecks.join(", ")}` : ""}</p> : null}
      {scopes?.monthly_cashflow?.available === false ? <p>월별 검토 Excel은 달력 기준 검토 계산에서 받을 수 있습니다.</p> : null}
      {scopes?.editable_cashflow?.available === false ? <p>편집용 Excel은 기간별 수입·지출·조달 금액이 모두 대사된 계산에서 만들 수 있습니다.</p> : null}
    </div>
  </section>;
}
