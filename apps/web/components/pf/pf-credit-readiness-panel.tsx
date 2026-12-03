import Link from "next/link";
import { CircleCheck, CircleHelp, FileSearch, Workflow } from "lucide-react";
import type { PfCreditReadiness } from "../../lib/pf-credit-execution";
import { projectWorkspaceHref } from "../../lib/project-navigation";

const DEPENDENCY_DESTINATIONS: Record<string, [string, string]> = {
  land_legal: ["토지·인허가 검토", "land"],
  market_product: ["시장·분양성 검토", "marketability"],
  cost_schedule: ["공사비·공정 검토", "feasibility"],
  feasibility_cashflow: ["사업성·현금흐름 검토", "feasibility"],
  public_policy: ["공공성 검토", "chief-orchestration"],
};

const STATUS_LABELS: Record<string, string> = {
  completed: "실행 완료",
  completed_with_warnings: "실행 완료 · 검토 사항 있음",
  needs_recalculation: "변경 반영 필요",
  blocked: "자료 보완 필요",
  needs_material: "자료 보완 필요",
  failed: "실행 실패",
  running: "실행 중",
  planned: "실행 전",
  pending: "실행 전",
  not_run: "실행 전",
};

function isCompleted(status: string): boolean {
  return status === "completed" || status === "completed_with_warnings";
}

export function PfCreditReadinessPanel({ projectId, track, readiness, blocked }: {
  projectId: string;
  track?: string;
  readiness: PfCreditReadiness;
  blocked: PfCreditReadiness | null;
}) {
  const dependencies = blocked?.dependencies ?? readiness.dependencies;
  const missingInputs = blocked?.missingInputs ?? readiness.missingInputs;
  const cashflow = blocked?.cashFlowReference ?? readiness.cashFlowReference;
  const landUnavailable = Boolean(blocked?.landEvidenceUnavailable || readiness.landEvidenceUnavailable);
  const cashFlowUnavailable = !cashflow && readiness.cashFlowReferenceUnavailable;
  const periodLabel = cashflow?.periodCount
    ? cashflow.calendarStart ? cashflow.periodCount + "개월" : "기간 " + cashflow.periodCount + "개"
    : "";
  const hasOutstanding = dependencies.some((item) => !isCompleted(item.status)) || missingInputs.length > 0;
  if (!blocked && !dependencies.length && !missingInputs.length && !cashflow && !landUnavailable && !cashFlowUnavailable) return null;
  return (
    <section aria-label="PF 검토 연결 상태" className="rounded-xl border border-re-border bg-re-surface p-4 sm:p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="flex items-center gap-2 text-base font-bold text-re-text">
            <Workflow className="h-4 w-4 text-re-action" aria-hidden="true" />
            PF 검토 연결 상태
          </h2>
          {blocked?.message || readiness.message ? (
            <p role={blocked ? "alert" : undefined} className="mt-2 text-sm leading-6 text-re-secondary">
              {blocked?.message || readiness.message}
            </p>
          ) : null}
        </div>
        {hasOutstanding || blocked ? (
          <Link href={projectWorkspaceHref(projectId, "chief-orchestration", track)}
            className="rounded-lg border border-re-border px-3 py-2 text-sm font-semibold text-re-action hover:bg-re-subtle">
            AI 딜룸에서 선행 검토 열기
          </Link>
        ) : null}
      </div>
      {dependencies.length > 0 ? (
        <ul className="mt-4 grid gap-2 md:grid-cols-3">
          {dependencies.map((row) => {
            const [label, path] = DEPENDENCY_DESTINATIONS[row.podKey] ?? ["선행 검토", "chief-orchestration"];
            const ready = isCompleted(row.status);
            const Icon = ready ? CircleCheck : CircleHelp;
            return (
              <li key={row.podKey} className="rounded-lg border border-re-border bg-re-subtle p-3">
                <Link href={projectWorkspaceHref(projectId, path, track)} className="flex items-center gap-2 text-sm font-semibold text-re-action hover:underline">
                  <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
                  {label}
                </Link>
                <p className="mt-1 text-xs text-re-secondary">{STATUS_LABELS[row.status] ?? "상태 확인 필요"}</p>
              </li>
            );
          })}
        </ul>
      ) : null}
      {missingInputs.length > 0 ? (
        <div className="mt-4 rounded-lg bg-amber-50 px-3 py-2.5 text-sm leading-6 text-amber-950 dark:bg-amber-950/30 dark:text-amber-100">
          <h3 className="font-semibold">확인할 자료</h3>
          <ul className="mt-1 list-disc pl-5">
            {missingInputs.map((item, index) => (
              <li key={item.itemId || index}>
                {item.description}
                {item.acceptableSources.length ? <span className="block text-xs">확인할 원본 · {item.acceptableSources.join(" · ")}</span> : null}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {landUnavailable || cashFlowUnavailable ? (
        <p className="mt-3 text-sm text-re-secondary">
          {landUnavailable ? "토지 증빙을 조회하지 못했습니다. " : ""}
          {cashFlowUnavailable ? "저장된 현금흐름을 조회하지 못했습니다. " : ""}
          화면을 새로고침해 주세요.
        </p>
      ) : null}
      {cashflow ? (
        <div className="mt-4 flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-re-border pt-3 text-sm text-re-secondary">
          <FileSearch className="h-4 w-4 shrink-0" aria-hidden="true" />
          <Link href={projectWorkspaceHref(projectId, "cashflow", track)} className="font-semibold text-re-action hover:underline">
            현금흐름 화면 열기
          </Link>
          <span>{[cashflow.analysisOnly ? "분석용" : "저장 계산", cashflow.calendarStart, periodLabel].filter(Boolean).join(" · ")}</span>
        </div>
      ) : null}
    </section>
  );
}
