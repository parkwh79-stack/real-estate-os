"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { ArrowRight, CheckCircle2, ClipboardList, Loader2 } from "lucide-react";
import { requestChiefPreflight, type ChiefPreflightResult } from "../../lib/chief-deal-orchestration";
import { projectWorkspaceHref } from "../../lib/project-navigation";
import type { WorkflowTrack } from "../../lib/workflow-track";

const pods = [
  { key: "land_legal", title: "토지·법률", path: "land", sections: ["landSecuring", "drawdownConditions"],
    next: "편입 필지 목록과 인허가 원본을 해당 필지에 연결하세요." },
  { key: "market_product", title: "시장·상품", path: "marketability", sections: ["marketAnalysis", "salesPaymentSchedule"],
    next: "승인 분양가와 주택형별 수금 근거를 확인하세요." },
  { key: "cost_schedule", title: "원가·일정", path: "feasibility", sections: ["projectSchedule", "useOfFunds"],
    next: "공사비·부담금과 지급 예정일을 근거 자료에 연결하세요." },
  { key: "feasibility_cashflow", title: "사업성·현금흐름", path: "cashflow", sections: ["businessFeasibility", "summaryCashFlow"],
    next: "수입·지출·조달을 대사하고 보고서 기준 계산을 선택하세요." },
  { key: "pf_credit", title: "PF 신용", path: "pf-structure", sections: ["financialTerms", "exitStrategy"],
    next: "단계별 대출 약정과 회수에 필요한 최소 분양률을 확인하세요." },
  { key: "public_policy", title: "공공정책", path: "land", sections: ["claimPreservation", "eodTriggers"],
    next: "지구단위계획과 공공기여 조건의 적용 범위를 확인하세요." },
] as const;

type SavedLink = {
  sectionKey?: string;
  sourceLocatorCoverage?: { linkedWithLocator?: number };
  podAiReviewFindings?: { podKey?: string; artifactBindingStatus?: string; message?: string; recommendedAction?: string }[];
};

export function ReportPodReview({
  projectId, track, links, hasReport, hasBoundCashFlow,
}: {
  projectId: string;
  track?: WorkflowTrack;
  links: SavedLink[];
  hasReport: boolean;
  hasBoundCashFlow: boolean;
}) {
  const active = useRef<AbortController | null>(null);
  const [review, setReview] = useState<ChiefPreflightResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    const clear = () => {
      active.current?.abort();
      active.current = null;
      setReview(null);
      setBusy(false);
      setError("");
    };
    window.addEventListener("realytics-auth-session-changed", clear);
    return () => {
      window.removeEventListener("realytics-auth-session-changed", clear);
      active.current?.abort();
      active.current = null;
    };
  }, []);

  async function runReview() {
    if (active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setBusy(true);
    setError("");
    let result = review;
    try {
      for (let round = 0; round < 3; round++) {
        result = await requestChiefPreflight(projectId, track ?? "pf", result, {
          signal: controller.signal, retryFailed: round === 0 && Boolean(result?.reviewLoop.canRetryFailed),
        });
        if (controller.signal.aborted) return;
        setReview(result);
        if (result.reviewLoop.status !== "limit_reached" || !result.reviewLoop.canContinue) break;
      }
    } catch {
      if (!controller.signal.aborted) {
        setReview(null);
        setError("자료 검토를 완료하지 못했습니다. 다시 확인하거나 AI 딜룸에서 상태를 확인하세요.");
      }
    } finally {
      if (active.current === controller) {
        active.current = null;
        setBusy(false);
      }
    }
  }

  const connected = links.filter((link) => (link.sourceLocatorCoverage?.linkedWithLocator ?? 0) > 0).length;
  const pending = review?.reviewLoop.pendingPodKeys.length ?? 0;
  const materialCount = review?.materialRequests.filter((item) => item.nextActor !== "pod").length ?? 0;
  const completed = review?.pods.filter((item) => item.executionStatus === "completed").length ?? 0;
  const handoffs = review?.handoffs?.filter((item) => item.payload?.fromPod && item.payload.toPod).length ?? 0;
  const settled = review?.reviewLoop.status === "stable" || review?.reviewLoop.status === "needs_material";
  const reviewable = settled || (review?.reviewLoop.status === "retry_needed"
    && review.reviewLoop.canRunAvailablePods === true && pending === 0);

  return (
    <section id="report-pod-review" aria-labelledby="report-pod-review-title" className="rounded-2xl border border-slate-200 bg-white shadow-sm dark:border-slate-800 dark:bg-slate-900">
      <div className="flex flex-wrap items-start justify-between gap-3 px-4 py-4 sm:px-6">
        <div>
          <h3 id="report-pod-review-title" className="flex items-center gap-2 text-base font-bold text-slate-950 dark:text-white"><ClipboardList className="h-4 w-4 text-blue-700 dark:text-blue-300" aria-hidden="true" /> 다음 할 일</h3>
          <p className="mt-1 text-sm text-slate-600 dark:text-slate-300">
            {hasReport && links.length ? `원본 위치가 연결된 절 ${connected}/${links.length}` : "저장된 문단별 근거를 먼저 확인하세요."}
            {hasBoundCashFlow ? " · 기준 현금흐름 연결" : ""}
          </p>
        </div>
        <button type="button" disabled={busy} onClick={() => void runReview()}
          className="inline-flex min-h-10 items-center gap-2 rounded-lg border border-blue-200 bg-blue-50 px-3 py-2 text-sm font-semibold text-blue-900 hover:bg-blue-100 disabled:opacity-60 dark:border-blue-800 dark:bg-blue-950/50 dark:text-blue-200">
          {busy ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" /> : <CheckCircle2 className="h-4 w-4" aria-hidden="true" />}
          {busy ? "Pod가 자료를 확인하는 중" : review?.reviewLoop.canContinue ? "자료 검토 이어가기" : "Pod 보완자료 확인"}
        </button>
      </div>
      {error ? <p role="alert" className="mx-4 mb-3 text-sm text-rose-800 dark:text-rose-200">{error}</p> : null}
      {review ? <p role="status" className="mx-4 mb-3 rounded-lg bg-slate-50 px-3 py-2 text-sm text-slate-600 dark:bg-slate-800 dark:text-slate-200">
        {busy ? "선행 결과를 다음 검토에 전달하는 중입니다." : settled ? `현재 프로젝트 자료 검토 · 사용자 확인 ${materialCount}건` :
          pending ? `검토 대기 ${pending}개 Pod · 추가 조회가 필요합니다.` : "현재 자료 검토 중 조회 실패가 있었습니다."}
        {!busy ? ` · Pod 검토 완료 ${completed}개 · 인계 ${handoffs}건` : ""}
        {!busy && reviewable ? <>{" · "}<a href="#pf-calculation-basis" className="font-semibold text-blue-800 underline dark:text-blue-200">새 초안의 계산 선택</a></> : null}
      </p> : null}
      <details open={review && !busy ? true : undefined} className="border-t border-slate-100 dark:border-slate-800">
        <summary className="cursor-pointer px-4 py-2.5 text-sm font-semibold text-blue-800 hover:underline dark:text-blue-200 sm:px-6">Pod별 근거와 보완 작업</summary>
        <ul className="grid gap-px overflow-hidden rounded-b-2xl bg-slate-100 sm:grid-cols-2 dark:bg-slate-800">
          {pods.map((pod) => {
            const saved = links.filter((link) => pod.sections.some((section) => section === link.sectionKey));
            const backed = saved.filter((link) => (link.sourceLocatorCoverage?.linkedWithLocator ?? 0) > 0).length;
            const finding = saved.flatMap((link) => link.podAiReviewFindings ?? []).find((item) =>
              item.podKey === pod.key && item.artifactBindingStatus === "matched" && (item.recommendedAction || item.message));
            const current = review?.pods.find((item) => item.podKey === pod.key);
            const requests = review?.materialRequests.filter((item) => item.nextActor !== "pod" && item.podKeys?.includes(pod.key)) ?? [];
            const action = reviewable ? requests[0] : undefined;
            return <li key={pod.key} className="min-w-0 bg-white px-4 py-3 dark:bg-slate-900 sm:px-6">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-semibold text-slate-900 dark:text-white">{pod.title}</span>
                <span className="text-xs font-medium text-slate-600 dark:text-slate-300">{
                  current?.executionStatus === "failed" ? "조회 재시도 필요" :
                  current?.executionStatus === "pending" ? "검토 대기" :
                  backed ? `출처 연결 ${backed}/${pod.sections.length}개 절` : "보고서 근거 확인 필요"
                }</span>
              </div>
              <p className="mt-1 text-sm leading-5 text-slate-600 dark:text-slate-300">
                {action ? action.description : finding?.recommendedAction || finding?.message || pod.next}
              </p>
              {action?.acceptableSources?.length ? <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">{action.acceptableSources.slice(0, 2).join(" · ")}</p> : null}
              <Link className="mt-2 inline-flex min-h-7 items-center gap-1 text-xs font-semibold text-blue-800 hover:underline dark:text-blue-200" href={projectWorkspaceHref(projectId, pod.path, track)}>검토 화면 <ArrowRight className="h-3 w-3" aria-hidden="true" /></Link>
            </li>;
          })}
        </ul>
      </details>
    </section>
  );
}
