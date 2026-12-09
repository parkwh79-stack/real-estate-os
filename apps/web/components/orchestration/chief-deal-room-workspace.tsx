"use client";

import { StatutoryCostEvidence } from "../feasibility/statutory-cost-workspace";
import { useCallback, useEffect, useId, useRef, useState } from "react";
import {
  ArrowRight, Building2, CheckCircle2, ChevronDown, ClipboardList, FileCheck2,
  FileText, Landmark, LineChart, Loader2, MapPin, RefreshCw, ShieldCheck, Sparkles, X,
} from "lucide-react";
import { DashboardAtmosphere } from "../dashboard/dashboard-atmosphere";
import { ProjectWorkspaceLink } from "../layout/project-workspace-link";
import { isNormalizedLegalEvidenceApprovalEligible } from "../../lib/legal-approval-readiness";
import { apiBase, authHeaders } from "../../lib/auth-client";
import { useAuth } from "../auth/auth-context";
import {
  clearChiefPreflightMemory, isChiefPreflightResult, readChiefPreflightMemory, rememberChiefPreflight,
  type ChiefPreflightMemory, type ChiefPreflightMaterial,
} from "../../lib/chief-deal-orchestration";
import { TRACK_LABELS } from "../../lib/workflow-track";
import type { ApprovalReadiness, ChiefDealOrchestrationPlan, ChiefReanalysisResult, PodKey } from "./chief-deal-room-map";
import { ChiefPreflightOutcome, preflightSourceLabels } from "./chief-preflight-outcome";
import styles from "./chief-deal-room-workspace.module.css";

type PreflightMaterial = ChiefPreflightMaterial;

type TaskGroup = { title: string; path: string; action: string; items: PreflightMaterial[] };

const podLabels = {
  land_legal: { title: "토지·인허가", description: "필지, 용도지역, 권리관계", path: "land", icon: MapPin },
  market_product: { title: "시장·상품", description: "수요, 가격, 비교사례", path: "marketability", icon: Building2 },
  cost_schedule: { title: "공사비·일정", description: "공사비와 사업 일정", path: "feasibility", icon: ClipboardList },
  feasibility_cashflow: { title: "사업성·현금흐름", description: "수입, 비용, 자금 부족액", path: "cashflow", icon: LineChart },
  pf_credit: { title: "PF·금융구조", description: "대출조건, 담보와 상환", path: "pf-structure", icon: Landmark },
  public_policy: { title: "도시계획·공공성", description: "공공기여 대안과 조달 전 부족액", path: "developer-business-plan", icon: FileCheck2 },
} satisfies Record<PodKey, { title: string; description: string; path: string; icon: typeof MapPin }>;

const preflightPodTitles = Object.fromEntries(Object.entries(podLabels).map(([key, value]) => [key, value.title]));

const nextActions = {
  documents: { title: "심사 자료 올리기", path: "input-package", action: "자료 입력" },
  review: { title: "보관한 문서에서 후보값 확인", path: "documents/review", action: "문서 검토" },
  land: { title: "필지와 토지 근거 확인", path: "land", action: "토지 검토" },
  market: { title: "시장·상품 자료 확인", path: "marketability", action: "시장 검토" },
  feasibility: { title: "사업수지와 일정 입력", path: "feasibility", action: "사업성 검토" },
  finance: { title: "대출 조건 확인", path: "pf-structure", action: "금융구조 검토" },
};

const inputActions: Record<string, keyof typeof nextActions> = {
  source_documents_missing: "documents",
  pnu_or_land_ledger_missing: "land",
  land_evidence_missing: "land",
  registry_evidence_missing: "land",
  regulation_data_missing: "land",
  legal_cp_missing: "documents",
  market_evidence_missing: "market",
  product_mix_missing: "market",
  revenue_assumption_missing: "feasibility",
  cost_assumption_missing: "feasibility",
  schedule_missing: "feasibility",
  pf_structure_missing: "finance",
};

const preflightPodStatus = { checked: "확인 완료", partial: "일부 확인", needs_material: "자료 필요" };
const preflightCheckStatus = { available: "확인", missing: "미확인", needs_review: "검토 필요" };

const stateLabels = {
  planned: "대기",
  running: "검토 중",
  completed: "검토 완료",
  blocked: "보완 필요",
  failed: "다시 확인 필요",
  needs_recalculation: "재검토 필요",
} as const;

function taskGroups(items: PreflightMaterial[]) {
  const groups = new Map<string, TaskGroup>();
  for (const item of items) {
    const key = item.action === "review_document" ? "review" : inputActions[item.itemId] ?? "documents";
    const existing = groups.get(key);
    if (existing) existing.items.push(item);
    else groups.set(key, { ...nextActions[key], items: [item] });
  }
  return [...groups.values()];
}

function materialDescription(description: string) {
  return description === "Run Evidence Graph/source locator enrichment or attach locator-backed evidence."
    ? "원본 문서의 페이지·표·셀 위치와 연결된 근거를 확인해 주세요."
    : description;
}

function approvalSummary(readiness: ApprovalReadiness) {
  if (readiness.state === "loading") return "확인 중";
  if (readiness.state === "unavailable") return "조회 불가";
  const { gate } = readiness;
  if (gate.assessmentStatus !== "assessed") return "평가 전";
  return gate.pass === true && isNormalizedLegalEvidenceApprovalEligible(gate) ? "승인 준비 검토 통과" : "추가 확인 필요";
}

const runIssueLabels: Record<string, string> = {
  pod_input_validation_failed: "이 검토에 필요한 자료나 선행 검토를 확인해 주세요.",
  pod_execution_failed: "검토 실행을 마치지 못했습니다. 관련 화면에서 다시 확인해 주세요.",
  pod_evidence_authority_unavailable: "저장된 증빙을 불러오지 못했습니다. 관련 화면에서 연결 상태를 확인해 주세요.",
};

function runIssue(code?: string) {
  return code ? runIssueLabels[code] ?? "관련 화면에서 검토 상태와 필요한 자료를 확인해 주세요." : null;
}

export function ReanalysisResultNotice({ result }: { result: ChiefReanalysisResult }) {
  const counts = [
    { label: "해제", items: result.newlyUnblocked },
    { label: "보완 필요", items: result.stillBlocked },
    { label: "실패", items: result.failedPods },
    { label: "재계산 대기", items: result.pendingRecalculation },
    { label: "결과 대기", items: result.awaitingResult },
    { label: "검토 대기", items: result.awaitingReview },
  ];
  const complete = result.cascadeComplete === true && counts.slice(1).every(({ items }) => !items?.length);
  const noWork = result.reason === "no_prior_analysis"
    ? "이전 분석 이력이 아직 없습니다."
    : "변경된 근거나 다시 검토할 항목이 없습니다.";
  return <section aria-label="재분석 결과" className={styles.panel + " p-4 sm:p-5"}>
    <h3 className="text-base font-bold text-re-text">{result.triggered ? complete ? "재분석 완료" : "재분석 후 확인 필요" : "재분석할 항목 없음"}</h3>
    {result.triggered ? <>
      <p className="mt-1 flex flex-wrap gap-x-3 text-sm text-re-secondary">
        <span>재검토 {result.rerunCount ?? 0}회</span>
        {result.reusedCount ? <span>기존 결과 재사용 {result.reusedCount}회</span> : null}
      </p>
      <dl className="mt-3 grid grid-cols-2 gap-2 text-sm sm:grid-cols-3">
        {counts.map(({ label, items }) => <div key={label} className="min-w-0 rounded-lg bg-re-subtle p-2">
          <dt className="text-xs text-re-secondary">{label}</dt>
          <dd className="font-bold text-re-text">{items?.length ?? 0}개</dd>
          {items?.length ? <dd className="break-words text-xs text-re-secondary">{items.map((key) => podLabels[key]?.title).filter(Boolean).join(" · ")}</dd> : null}
        </div>)}
      </dl>
    </> : <p className="mt-1 text-sm text-re-secondary">{noWork}</p>}
  </section>;
}

const primaryButton = "inline-flex min-h-11 items-center justify-center gap-2 rounded-xl bg-white px-4 py-2 text-sm font-bold text-slate-950 shadow-lg shadow-slate-950/20 transition-colors hover:bg-cyan-50 disabled:cursor-not-allowed disabled:opacity-60";
const secondaryButton = "inline-flex min-h-10 items-center justify-center gap-2 rounded-xl border border-re-border bg-re-surface px-3 py-2 text-sm font-semibold text-re-text transition-colors hover:border-re-border-strong hover:bg-re-subtle disabled:cursor-not-allowed disabled:opacity-60";

export function ChiefDealRoomWorkspace({
  projectId, plan, loading, error, readiness, executing, canAnalyze, reanalysis, onRefresh, onRun, onReanalyze,
}: {
  projectId: string;
  plan: ChiefDealOrchestrationPlan | null;
  loading: boolean;
  error: string | null;
  readiness: ApprovalReadiness;
  executing: boolean;
  canAnalyze: boolean;
  reanalysis: ChiefReanalysisResult | null;
  onRefresh: () => void;
  onRun: () => void;
  onReanalyze: () => void;
}) {
  const details = useRef<HTMLDialogElement>(null);
  const detailsTitleId = useId();
  const [selected, setSelected] = useState<PodKey | null>(null);

  const { status: authStatus, user, session } = useAuth();
  const actor = authStatus === "authenticated" && user?.userId && user.tenantId
    ? JSON.stringify([user.metadata?.issuer, user.metadata?.subject, user.userId, user.tenantId, session?.sessionId, session?.createdAt])
    : "";
  const track = plan?.taskGraph?.workflowTrack;
  const revision = plan?.preflightInputRevision;
  const scope = actor && track ? JSON.stringify([actor, projectId, track]) : "";
  const planReady = Boolean(plan) && !loading && !error;
  const refreshRef = useRef(onRefresh);
  refreshRef.current = onRefresh;
  const preflightRequest = useRef<AbortController | null>(null);
  const [reviewState, setReviewState] = useState<{ scope: string; value: ChiefPreflightMemory } | null>(null);
  const [preflightBusy, setPreflightBusy] = useState(false);
  const currentReview = reviewState?.scope === scope ? reviewState.value : null;
  const preflight = currentReview?.result && currentReview.result.inputRevision === revision ? currentReview.result : null;
  const preflightError = currentReview?.error === true;
  const statutoryCosts = preflight?.pods.find((pod) => pod.podKey === "cost_schedule")?.statutoryCostReview?.items;

  const startPreflight = useCallback(async (retryFailed = false) => {
    if (preflightRequest.current || !scope || !track || !revision || !canAnalyze || !planReady) return;
    const controller = new AbortController();
    preflightRequest.current = controller;
    const previous = readChiefPreflightMemory(actor, scope);
    let result = previous?.result ?? null;
    let value: ChiefPreflightMemory = { attemptedRevision: revision, result, settled: false, error: false };
    function remember(next: ChiefPreflightMemory) {
      const stored = rememberChiefPreflight(actor, scope, next);
      setReviewState({ scope, value: stored });
    }
    remember(value);
    setPreflightBusy(true);
    try {
      for (let requestIndex = 0; requestIndex < 3; requestIndex += 1) {
        const response = await fetch(apiBase + "/projects/" + encodeURIComponent(projectId) + "/chief-orchestration/preflight", {
          method: "POST",
          cache: "no-store",
          headers: { ...authHeaders("web"), "Content-Type": "application/json" },
          body: JSON.stringify({
            workflowTrack: track,
            ...(result ? { previousReview: { receiptId: result.receiptId, resumeState: result.resumeState } } : {}),
            ...(retryFailed && requestIndex === 0 ? { retryFailed: true } : {}),
          }),
          signal: controller.signal,
        });
        if (!response.ok) {
          if (response.status === 409) result = null;
          throw new Error("Preflight unavailable");
        }
        const body: unknown = await response.json();
        if (!isChiefPreflightResult(body, projectId, track)) throw new Error("Preflight contract mismatch");
        if (controller.signal.aborted) return;
        result = body;
        value = { attemptedRevision: result.inputRevision, result, settled: false, error: false };
        remember(value);
        if (result.reviewLoop.status !== "limit_reached" || !result.reviewLoop.canContinue) break;
      }
      if (!controller.signal.aborted) {
        remember({ ...value, settled: true });
        if (result?.inputRevision !== revision) refreshRef.current();
      }
    } catch {
      if (!controller.signal.aborted) remember({ attemptedRevision: revision, result, settled: true, error: true });
    } finally {
      if (preflightRequest.current === controller) {
        preflightRequest.current = null;
        setPreflightBusy(false);
      }
    }
  }, [actor, scope, track, revision, canAnalyze, planReady, projectId]);

  useEffect(() => {
    const cancel = () => {
      preflightRequest.current?.abort();
      preflightRequest.current = null;
      setPreflightBusy(false);
    };
    const onIdentityChange = () => {
      cancel();
      clearChiefPreflightMemory();
      setReviewState(null);
    };
    window.addEventListener("realytics-auth-session-changed", onIdentityChange);
    if (!actor) {
      onIdentityChange();
    } else if (scope && revision && planReady) {
      const saved = readChiefPreflightMemory(actor, scope);
      setReviewState(saved ? { scope, value: saved } : null);
      if (saved && ((!saved.settled && !saved.error) || (saved.result?.inputRevision !== revision && saved.attemptedRevision !== revision))) {
        void startPreflight();
      }
    }
    return () => {
      cancel();
      window.removeEventListener("realytics-auth-session-changed", onIdentityChange);
    };
  }, [actor, scope, revision, planReady, startPreflight]);

  useEffect(() => {
    const expiresAt = currentReview?.expiresAt;
    if (!expiresAt) return;
    const timer = window.setTimeout(() => {
      preflightRequest.current?.abort();
      preflightRequest.current = null;
      setPreflightBusy(false);
      setReviewState(null);
    }, Math.max(0, expiresAt - Date.now()));
    return () => window.clearTimeout(timer);
  }, [scope, currentReview?.expiresAt]);

  function refreshPlan() {
    onRefresh();
  }

  const loop = preflight?.reviewLoop;
  const preflightSettled = Boolean(loop && !preflightError && !preflightBusy);
  const loopFinished = preflightSettled && (loop?.status === "stable" || loop?.status === "needs_material");
  const availableAnalysis = preflightSettled && loop?.status === "retry_needed"
    && loop.canRunAvailablePods === true && loop.pendingPodKeys.length === 0;
  const canUsePreflight = loopFinished || availableAnalysis;

  const pods = new Set<PodKey>();
  const order = plan?.taskGraph?.recommendedRunOrder;
  if (order?.length) {
    for (const key of order) {
      if (Object.hasOwn(podLabels, key)) pods.add(key as PodKey);
    }
  }
  if (!pods.size) {
    for (const row of [...(plan?.agentPods ?? []), ...(plan?.podRuns ?? [])]) {
      if (Object.hasOwn(podLabels, row.podKey)) pods.add(row.podKey);
    }
  }
  const runs = new Map(plan?.podRuns?.map((row) => [row.podKey, row]));
  const summary = plan?.runAllSummary;
  const summaryRows = new Map(summary?.rows?.map((row) => [row.podKey, row]));
  const hasAnalysis = Boolean(summary || reanalysis?.triggered || plan?.podRuns?.some((run) =>
    run.attempted || run.status === "completed" || run.status === "failed" || run.status === "needs_recalculation"));
  const serverMaterials = plan?.sharedDealStateGraph?.missingInputRegister ?? [];
  const preflightMaterials = preflight?.materialRequests ?? [];
  const pendingLookups = preflightMaterials.filter((item) => item.nextActor === "pod"
    && !(item.severity === "blocking" && item.requiredFor?.includes("all_pods")));
  const pendingLookupIds = new Set(pendingLookups.map((item) => item.itemId));
  const missingById = new Map<string, PreflightMaterial>();
  if (canUsePreflight) {
    for (const item of serverMaterials) {
      if (!pendingLookupIds.has(item.itemId) && item.severity === "blocking" && (hasAnalysis || item.requiredFor?.includes("all_pods"))) {
        missingById.set(item.itemId, item);
      }
    }
    for (const item of preflightMaterials) {
      if (!pendingLookupIds.has(item.itemId)) missingById.set(item.itemId, item);
    }
  }
  const missing = [...missingById.values()];
  const groups = taskGroups(missing);
  const phases = [...pods].map((key) => {
    const related = missing.filter((item) => item.requiredFor?.some((target) => target === key || target === "all_pods"));
    const run = runs.get(key);
    const result = summaryRows.get(key);
    const state = run?.status ?? result?.status ?? "planned";
    const blocked = related.some((item) => item.severity === "blocking");
    return {
      key,
      related,
      prepared: preflight?.pods.find((pod) => pod.podKey === key),
      state: blocked && state === "planned" ? "blocked" as const : state,
      issue: !reanalysis && result?.status === state ? runIssue(result.error) : null,
      handoffCount: run?.handoffIds?.length ?? 0,
    };
  });
  const completed = phases.filter((phase) => phase.state === "completed").length;
  const blockedCount = phases.filter((phase) => phase.state === "blocked").length;
  const executionFailed = phases.some((phase) => phase.state === "failed");
  const activeRun = executing || phases.some((phase) => phase.state === "running");
  const next = groups[0];
  const hardGate = [...preflightMaterials, ...serverMaterials].some((item) =>
    item.severity === "blocking" && item.requiredFor?.includes("all_pods"));
  const canRun = Boolean(plan) && canAnalyze && !hardGate && !activeRun && !loading && !error && canUsePreflight;
  const selectedPhase = phases.find(({ key }) => key === selected);
  const needsRetry = loop?.status === "retry_needed" && loop.canRetryFailed !== false;
  const needsContinuation = loop?.status === "limit_reached" && loop.canContinue;
  const limitReached = (loop?.status === "limit_reached" && !loop.canContinue) || (loop?.status === "retry_needed" && !needsRetry);
  const analysisLabel = hasAnalysis ? "새 자료 반영 재분석" : availableAnalysis ? "가능한 분석 시작" : "분석 시작";
  const runAnalysis = hasAnalysis ? onReanalyze : onRun;
  const title = loading ? "프로젝트 상태 확인 중"
    : !plan ? "검토 상태를 불러올 수 없습니다"
    : preflightBusy ? "각 검토가 자료를 확인하고 있습니다"
    : activeRun ? "분석을 진행하고 있습니다"
    : preflightError ? "자동 확인을 완료하지 못했습니다"
    : availableAnalysis ? hardGate ? "필수 원본 자료를 먼저 확인하세요" : "확인된 자료로 분석을 진행할 수 있습니다"
    : needsRetry ? "다시 확인할 검토가 있습니다"
    : needsContinuation ? "진행 중인 확인을 이어가세요"
    : limitReached ? "자동 확인 범위에 도달했습니다"
    : !loopFinished ? "저장된 자료부터 자동으로 확인하세요"
    : blockedCount > 0 || hardGate ? (completed ? "완료 결과와 보완 자료를 확인하세요" : "남은 확인 자료를 검토하세요")
    : executionFailed ? "다시 확인할 검토가 있습니다"
    : completed ? "검토 결과를 확인하세요"
    : "사업 분석을 시작하세요";

  const description = loading ? "저장된 자료와 분석 이력을 확인하고 있습니다."
    : !plan ? "잠시 후 다시 확인하거나 프로젝트 자료를 먼저 열어보세요."
    : preflightBusy ? "각 영역의 에이전트가 자료를 검토하고 필요한 결과를 서로 전달합니다."
    : activeRun ? "결과가 도착하면 아래 검토 현황에 반영됩니다."
    : preflightError ? "요청 연결 상태를 확인한 뒤 자동 확인을 다시 실행해 주세요."
    : availableAnalysis ? hardGate ? "공통 검토에 필요한 원본을 확인한 뒤 분석할 수 있습니다."
      : "일부 공개자료를 불러오지 못했습니다. 저장된 자료로 가능한 검토를 진행할 수 있습니다."
    : needsRetry ? "확인 중 실패한 영역을 다시 시도할 수 있습니다."
    : needsContinuation ? "확인한 결과를 유지하며 남은 영역을 이어서 검토합니다."
    : limitReached ? "아래에서 확인한 범위와 아직 검토가 남은 영역을 확인해 주세요."
    : !loopFinished ? "가능한 검토와 공개자료 조회를 마친 뒤 추가로 확인할 자료를 안내합니다."
    : next ? "다음 할 일에서 검토 목적과 필요한 자료를 확인할 수 있습니다."
    : completed ? "완료한 검토와 승인 준비 상태를 확인할 수 있습니다."
    : "저장된 프로젝트 자료로 검토를 시작할 수 있습니다.";

  return (
    <div className="mx-auto max-w-6xl space-y-6 pb-8 sm:space-y-8" aria-busy={loading || executing || preflightBusy}>
      <section className={styles.hero} aria-labelledby="deal-room-title">
        <DashboardAtmosphere className={styles.atmosphere} testId="deal-room-parallax" strength={0.16} />
        <div className="relative grid min-w-0 gap-6 p-5 sm:p-8 lg:grid-cols-[minmax(0,1fr)_minmax(15rem,19rem)] lg:items-center lg:gap-8 lg:p-10">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2 text-sm font-semibold text-cyan-100">
              <Sparkles className="h-4 w-4 shrink-0" aria-hidden="true" />
              <h1 id="deal-room-title">AI 딜룸</h1>
              {track ? <span className="rounded-full border border-white/25 bg-white/10 px-2.5 py-0.5 text-xs text-white">{TRACK_LABELS[track]}</span> : null}
            </div>
            <h2 className="mt-4 max-w-2xl break-keep text-2xl font-bold leading-tight tracking-tight text-white sm:text-4xl">{title}</h2>
            <p className="mt-3 max-w-xl text-sm leading-6 text-slate-200 sm:text-base">{description}</p>
            <div className="mt-5 flex flex-wrap items-center gap-3">
              {loading || activeRun || preflightBusy ? (
                <span role="status" className="inline-flex min-h-11 items-center gap-2 text-sm font-semibold text-white">
                  <Loader2 className="h-4 w-4 motion-safe:animate-spin" aria-hidden="true" />
                  {loading ? "검토 상태 확인 중" : preflightBusy ? "사전 검토 중" : "분석 중"}
                </span>
              ) : plan && canAnalyze && !canUsePreflight && !limitReached && !error ? (
                <button
                  type="button"
                  onClick={() => void startPreflight(needsRetry)}
                  disabled={!scope || !revision || !planReady}
                  className={primaryButton}
                >
                  {preflightError ? "사전 검토 다시 실행" : needsRetry ? "실패한 확인 다시 시도" : needsContinuation ? "자동 확인 계속" : "사전 검토 실행"}
                  <ArrowRight className="h-4 w-4" aria-hidden="true" />
                </button>
              ) : next ? (
                <ProjectWorkspaceLink projectId={projectId} path={next.path} className={primaryButton}>
                  {next.action}<ArrowRight className="h-4 w-4" aria-hidden="true" />
                </ProjectWorkspaceLink>
              ) : canRun && !hasAnalysis ? (
                <button type="button" onClick={runAnalysis} className={primaryButton}>{analysisLabel} <ArrowRight className="h-4 w-4" aria-hidden="true" /></button>
              ) : completed ? (
                <a href="#deal-review-progress" className={primaryButton}>검토 현황 보기 <ArrowRight className="h-4 w-4" aria-hidden="true" /></a>
              ) : (
                <button type="button" onClick={refreshPlan} className={primaryButton}>상태 다시 확인 <RefreshCw className="h-4 w-4" aria-hidden="true" /></button>
              )}
            </div>
          </div>
          <div className={styles.glass} data-testid="deal-room-glass">
            <p className="text-xs font-semibold text-cyan-100">검토 요약</p>
            <dl className="mt-3 grid grid-cols-2 gap-3">
              <div><dt className="text-xs text-slate-200">분석 완료 영역</dt><dd className="mt-1 text-2xl font-semibold text-white">{plan && phases.length ? completed + " / " + phases.length : "—"}</dd></div>
              <div><dt className="text-xs text-slate-200">확인·보완 항목</dt><dd className="mt-1 text-2xl font-semibold text-white">{canUsePreflight ? missing.length + "건" : "확인 중"}</dd></div>
            </dl>
            <p className="mt-3 border-t border-white/20 pt-3 text-sm text-slate-100">승인 준비 <span className="ml-1 font-semibold">{approvalSummary(readiness)}</span></p>
          </div>
        </div>
      </section>

      {error ? <p role="alert" className="rounded-xl border border-rose-200 bg-re-surface px-4 py-3 text-sm font-semibold text-re-danger">
        {plan ? "요청을 완료하지 못했습니다. 저장된 자료와 검토 상태를 다시 확인해 주세요." : "검토 상태를 확인하지 못했습니다. 상태 다시 확인을 눌러 주세요."}
      </p> : null}

      {preflight ? <ChiefPreflightOutcome
        result={preflight}
        projectId={projectId}
        podTitles={preflightPodTitles}
        pendingLookups={pendingLookups}
      /> : null}

      {preflight ? (
        <details className={styles.panel}>
          <summary className="cursor-pointer px-4 py-4 text-sm font-bold text-re-text sm:px-5">
            사전 검토 결과 · {preflight.pods.length}개 영역 · {canUsePreflight ? "제출·확인 항목 " + missing.length + "건" : "확인 진행 중"}
          </summary>
          <div className="border-t border-re-border px-4 py-4 sm:px-5">
            <p className="mb-3 text-sm text-re-secondary">{loopFinished ? "가능한 검토를 마쳤습니다. 남은 확인·제출 항목에서 사용 목적과 관련 자료를 볼 수 있습니다." : "영역별 확인 결과를 모으고 있습니다. 아직 마치지 못한 검토는 진행 상태로 표시합니다."}</p>
            <p className="mb-3 text-xs text-re-secondary">이번 실행 {preflight.reviewLoop.executedCount}개 · 기존 결과 재사용 {preflight.reviewLoop.reusedCount}개</p>
            <ul className="grid gap-2 md:grid-cols-2">
              {preflight.pods.map((pod) => {
                const meta = podLabels[pod.podKey];
                if (!meta) return null;
                const agentRuns = pod.agentExecutions ?? [];
                const agentComplete = agentRuns.filter((agent) => agent.status === "completed").length;
                const agentFailed = agentRuns.filter((agent) => agent.status === "failed").length;
                const agentMissing = agentRuns.filter((agent) => agent.status === "needs_material").length;
                return (
                  <li key={pod.podKey} className="rounded-xl border border-re-border bg-re-subtle px-3 py-2 text-sm">
                    <p className="font-bold text-re-text">{meta.title} <span className="ml-1 font-medium text-re-secondary">{
                      pod.executionStatus === "failed" ? "확인 실패" : pod.executionStatus === "pending" ? "확인 대기" : preflightPodStatus[pod.status]
                    }</span></p>
                    {agentRuns.length ? <p className="mt-1 text-xs text-re-secondary">
                      에이전트 {agentRuns.length}회 검토 · 완료 {agentComplete}회
                      {agentMissing > 0 ? " · 입력 필요 " + agentMissing + "회" : ""}
                      {agentFailed > 0 ? " · 실패 " + agentFailed + "회" : ""}
                    </p> : null}
                    <ul className="mt-1 space-y-1 text-xs text-re-secondary">
                      {pod.checks.map((check) => {
                        const sources = preflightSourceLabels(check.sourceLocators);
                        return <li key={check.key}>{check.label} · {preflightCheckStatus[check.status]}
                          {sources.length ? <span className="block break-all pl-2">{sources.join(" / ")}</span> : null}
                        </li>;
                      })}
                    </ul>
                  </li>
                );
              })}
            </ul>
            {statutoryCosts?.length ? <div className="mt-4 space-y-3">
              <h3 className="text-sm font-bold text-re-text">법정 비용 검토 근거</h3>
              <StatutoryCostEvidence items={statutoryCosts} />
              <ProjectWorkspaceLink projectId={projectId} path="feasibility" className="text-sm font-medium text-blue-700 underline">사업성에서 비용 검토</ProjectWorkspaceLink>
            </div> : null}
          </div>
        </details>
      ) : null}

      {preflightError ? <p role="alert" className="rounded-xl border border-re-border bg-re-surface px-4 py-3 text-sm text-re-secondary">
        사전 검토를 마치지 못했습니다. 다시 실행하거나 기존 자료 상태를 확인해 주세요.
      </p> : null}

      {reanalysis ? <ReanalysisResultNotice result={reanalysis} />
        : summary ? <section aria-label="최근 분석 결과" className={styles.panel + " p-4 sm:p-5"}>
          <h3 className="font-bold text-re-text">{summary.status === "completed" ? "분석 실행 완료" : "분석 후 확인 필요"}</h3>
          <p className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-sm text-re-secondary">
            <span>완료 {summary.completedCount}개</span><span>보완 필요 {summary.blockedCount}개</span>
            <span>실패 {summary.failedCount ?? summary.rows.filter((row) => row.status === "failed").length}개</span>
            <span>재계산 대기 {summary.pendingCount ?? summary.rows.filter((row) => row.status === "needs_recalculation").length}개</span>
          </p>
        </section> : null}

      {plan && !loading ? (
        <div className="grid min-w-0 gap-5 lg:grid-cols-[minmax(0,1.12fr)_minmax(0,1fr)]">
          <section className={styles.panel} aria-labelledby="deal-next-actions">
            <header className="border-b border-re-border px-4 py-4 sm:px-5">
              <div className="flex items-center gap-2 text-re-action"><ClipboardList className="h-5 w-5" aria-hidden="true" /><h2 id="deal-next-actions" className="text-lg font-bold text-re-text">다음 할 일</h2></div>
              <p className="mt-1 text-sm text-re-secondary">{availableAnalysis ? "현재까지 확인된 보완 항목입니다." : canUsePreflight ? "검토 후 남은 확인·제출 항목입니다." : "먼저 각 검토에서 확인할 수 있는 자료와 공개 근거를 검토합니다."}</p>
            </header>
            {groups.length ? (
              <ol className="divide-y divide-re-border">
                {groups.map((group, index) => (
                  <li key={group.path} className="grid grid-cols-[auto_minmax(0,1fr)] gap-3 px-4 py-4 sm:px-5">
                    <span aria-hidden="true" className="grid h-8 w-8 place-items-center rounded-lg bg-re-subtle text-sm font-bold text-re-action">{index + 1}</span>
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <h3 className="text-sm font-bold text-re-text">{group.title}</h3>
                        <ProjectWorkspaceLink projectId={projectId} path={group.path} className={secondaryButton}>{group.action}<ArrowRight className="h-4 w-4" aria-hidden="true" /></ProjectWorkspaceLink>
                      </div>
                      <details className={styles.accordion}>
                        <summary className="flex cursor-pointer list-none items-center gap-1 text-sm font-medium text-re-secondary">
                          {group.items.every((item) => item.action === "review_document") ? "검토할 항목" : "필요한 자료"} {group.items.length}건 <ChevronDown className="h-4 w-4 shrink-0" aria-hidden="true" />
                        </summary>
                        <ul className="mt-2 space-y-3 text-sm leading-5 text-re-text">
                          {group.items.map((item) => (
                            <li key={item.itemId}>
                              <p>{materialDescription(item.description)}</p>
                              {item.purpose ? <p className="mt-0.5 text-xs text-re-secondary">사용 목적 · {item.purpose}</p> : null}
                              {preflightSourceLabels(item.sourceLocators).map((label) => <p key={label} className="mt-0.5 break-all text-xs text-re-secondary">{label}</p>)}
                              {item.acceptableSources?.length ? <p className="mt-0.5 text-xs text-re-secondary">예시 자료 · {item.acceptableSources.join(" · ")}</p> : null}
                            </li>
                          ))}
                        </ul>
                      </details>
                    </div>
                  </li>
                ))}
              </ol>
            ) : (
              <p className="px-4 py-5 text-sm leading-6 text-re-secondary sm:px-5">
                {!canUsePreflight
                  ? preflightError ? "자동 확인 요청을 완료하지 못했습니다. 다시 실행해 주세요."
                    : needsRetry ? "실패한 확인을 다시 시도한 뒤 필요한 자료를 정리합니다."
                      : limitReached ? "자동 확인 한도에 도달했습니다. 아래 검토 현황에서 남은 영역을 확인해 주세요."
                        : "각 검토의 확인을 마친 뒤 필요한 자료를 안내합니다."
                  : blockedCount ? "중단된 검토가 있습니다. 각 검토에서 상태를 확인한 뒤 다시 시도하세요." : "현재 등록된 보완 자료 요청이 없습니다."}
              </p>
            )}
            <footer className="flex flex-wrap gap-2 border-t border-re-border px-4 py-3 sm:px-5">
              <button type="button" onClick={refreshPlan} disabled={executing || preflightBusy || loading} className={secondaryButton}><RefreshCw className="h-4 w-4" aria-hidden="true" />자료 반영 확인</button>
              {canAnalyze && availableAnalysis && needsRetry ? (
                <button type="button" onClick={() => void startPreflight(true)} disabled={activeRun || !planReady} className={secondaryButton}>실패한 공개자료 조회 다시 시도</button>
              ) : null}
              {canAnalyze && loopFinished ? (
                <button type="button" onClick={() => void startPreflight()} disabled={activeRun || preflightBusy || loading} className={secondaryButton}>
                  <ClipboardList className="h-4 w-4" aria-hidden="true" />사전 검토 다시 실행
                </button>
              ) : null}
              {canRun && (next || hasAnalysis) ? (
                <button type="button" onClick={runAnalysis} className={secondaryButton}>
                  <Sparkles className="h-4 w-4" aria-hidden="true" />{analysisLabel}
                </button>
              ) : null}
              {!canAnalyze ? <span className="self-center text-xs text-re-secondary">현재 계정은 검토 결과를 조회할 수 있습니다.</span> : null}
            </footer>
          </section>

          <section id="deal-review-progress" className={styles.panel} aria-labelledby="deal-review-title">
            <header className="border-b border-re-border px-4 py-4 sm:px-5">
              <div className="flex items-center gap-2 text-re-action"><CheckCircle2 className="h-5 w-5" aria-hidden="true" /><h2 id="deal-review-title" className="text-lg font-bold text-re-text">검토 현황</h2></div>
              <p className="mt-1 text-sm text-re-secondary">항목을 선택하면 필요한 자료와 관련 화면을 볼 수 있습니다.</p>
            </header>
            {phases.length ? (
              <ul className="grid min-w-0 gap-2 p-4 sm:grid-cols-2 sm:p-5">
                {phases.map((phase) => {
                  const meta = podLabels[phase.key];
                  const Icon = meta.icon;
                  return (
                    <li key={phase.key} className="min-w-0">
                      <button type="button" onClick={() => { setSelected(phase.key); details.current?.showModal(); }}
                        className={styles.reviewCard} data-state={phase.state} aria-haspopup="dialog">
                        <Icon className="h-5 w-5 shrink-0 text-re-action" aria-hidden="true" />
                        <span className="min-w-0 flex-1">
                          <span className="block break-keep text-sm font-semibold text-re-text">{meta.title}</span>
                          <span className={styles.reviewStatus}>{
                            !phase.prepared ? "자동 확인 전"
                              : phase.prepared.executionStatus === "failed" ? "자동 확인 실패"
                                : phase.prepared.executionStatus === "pending" ? "자동 확인 대기"
                                  : "사전 검토 · " + preflightPodStatus[phase.prepared.status]
                          }</span>
                          <span className="mt-1 block text-xs text-re-secondary">분석 · {stateLabels[phase.state] ?? "상태 확인 필요"}</span>
                        </span>
                        <ArrowRight className="h-4 w-4 shrink-0 text-re-muted" aria-hidden="true" />
                      </button>
                    </li>
                  );
                })}
              </ul>
            ) : <p className="px-4 py-5 text-sm text-re-secondary sm:px-5">표시할 검토 항목이 없습니다.</p>}
            <footer className="flex flex-wrap gap-2 border-t border-re-border px-4 py-3 sm:px-5">
              <ProjectWorkspaceLink projectId={projectId} path="risk" className={secondaryButton}><ShieldCheck className="h-4 w-4" aria-hidden="true" />리스크·승인</ProjectWorkspaceLink>
              {completed > 0 ? <ProjectWorkspaceLink projectId={projectId} path="report" className={secondaryButton}><FileText className="h-4 w-4" aria-hidden="true" />보고서 보기</ProjectWorkspaceLink> : null}
            </footer>
          </section>
        </div>
      ) : null}

      <dialog ref={details} aria-labelledby={detailsTitleId} className={styles.drawer}>
        {selectedPhase ? (
          <div className="p-5 sm:p-7">
            <header className="flex items-start justify-between gap-3">
              <div><h2 id={detailsTitleId} className="text-xl font-bold text-re-text">{podLabels[selectedPhase.key].title}</h2>
                <p className="mt-1 text-sm text-re-secondary">{podLabels[selectedPhase.key].description}</p></div>
              <form method="dialog"><button autoFocus type="submit" aria-label="검토 상세 닫기" className={secondaryButton}><X className="h-4 w-4" aria-hidden="true" /></button></form>
            </header>
            {selectedPhase.prepared ? (
              <div className="mt-5 space-y-2 rounded-lg bg-re-subtle px-3 py-3 text-sm text-re-text">
                <p className="font-semibold">사전 검토 · {selectedPhase.prepared.executionStatus === "failed" ? "확인 실패" : selectedPhase.prepared.executionStatus === "pending" ? "확인 대기" : preflightPodStatus[selectedPhase.prepared.status]}</p>
                <ul className="space-y-1 text-xs text-re-secondary">
                  {selectedPhase.prepared.checks.map((check) => <li key={check.key}>{check.label} · {preflightCheckStatus[check.status]}</li>)}
                </ul>
              </div>
            ) : null}
            <p className="mt-5 rounded-lg bg-re-subtle px-3 py-2 text-sm font-semibold text-re-text">분석 · {stateLabels[selectedPhase.state] ?? "상태 확인 필요"}</p>
            {selectedPhase.handoffCount > 0 ? <p className="mt-2 text-sm text-re-secondary">저장된 검토 전달 {selectedPhase.handoffCount}건</p> : null}
            {selectedPhase.issue ? <p className="mt-3 text-sm text-re-secondary">{selectedPhase.issue}</p> : null}
            {selectedPhase.related.length ? (
              <ul className="mt-4 list-disc space-y-2 pl-5 text-sm leading-6 text-re-text">
                {selectedPhase.related.map((item) => <li key={item.itemId}>{materialDescription(item.description)}</li>)}
              </ul>
            ) : (
              <p className="mt-4 text-sm leading-6 text-re-secondary">
                {selectedPhase.state === "blocked" ? "이 검토의 선행 작업을 확인하세요." : "관련 화면에서 저장 자료와 결과를 확인할 수 있습니다."}
              </p>
            )}
            <ProjectWorkspaceLink projectId={projectId} path={podLabels[selectedPhase.key].path} className={secondaryButton + " mt-5"}>
              관련 화면 열기 <ArrowRight className="h-4 w-4" aria-hidden="true" />
            </ProjectWorkspaceLink>
          </div>
        ) : null}
      </dialog>
    </div>
  );
}
