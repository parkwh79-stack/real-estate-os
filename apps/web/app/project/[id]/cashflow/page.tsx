"use client";

import Link from "next/link";
import { PfLiquiditySizing } from "../../../../components/feasibility/pf-liquidity-sizing";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useParams, useSearchParams } from "next/navigation";
import { AlertTriangle, ArrowLeft, Calculator, Loader2, PlayCircle, RefreshCw, ShieldCheck, TrendingDown, Wallet } from "lucide-react";
import { apiBase, authHeaders } from "../../../../lib/auth-client";
import { fetchCashFlowDependentRuns, fetchLatestCashflow, fetchSavedCashflow, type CalculationRunRecord, type CashflowResult } from "../../../../lib/project-client";
import { projectWorkspaceHref } from "../../../../lib/project-navigation";
import { trancheAmounts, amountInEok } from "../../../../lib/tranche-display";
import { CashFlowPeriodBasisPanel, cashFlowPeriodLabel, type SavedRunPeriod } from "../../../../components/feasibility/cash-flow-period-basis";
import { CashflowWorkbookEdits } from "../../../../components/feasibility/cashflow-workbook-edits";
import { CashflowExportOptions } from "../../../../components/feasibility/cashflow-export-options";
import { CashFlowPeriodChart } from "../../../../components/feasibility/cash-flow-period-chart";
import { PfFollowupStatus } from "../../../../components/feasibility/pf-followup-status";
import { readPfFollowupExecution } from "../../../../lib/pf-followup-status";
import { cashFlowRecalculationInput, type CashFlowRecalculationBasis } from "../../../../lib/cash-flow-recalculation";
import { CashFlowRecalculationBasisSelector } from "../../../../components/feasibility/cash-flow-recalculation-basis";

import { DrawingAreaForm, ProgramAreaBasisPanel } from "../../../../components/feasibility/program-area-review";
import type { AreaDrawing, ProgramAreaBasis } from "../../../../lib/program-area-basis";
import type { ProgramRevenueBasis } from "../../../../lib/program-revenue-basis";
import { ProgramRevenueReview } from "../../../../components/feasibility/program-revenue-review";
import { MarketAssumptionSummary, type SavedMarketAssumption } from "../../../../components/feasibility/market-sale-assumption-review";
import { ApprovedPriceSummary } from "../../../../components/feasibility/approved-sale-price-review";
import type { SavedApprovedSalePriceSelection } from "../../../../lib/approved-sale-price-selection";

const FEAS_METHOD_LABEL: Record<string, string> = {
  feasibility_workbook_v2: "사업수지 워크북(정본)",
  parsed_fact: "파싱된 사업수지 후보값",
  derived: "토지·규제·상품기획 기반 추정",
  program_composition: "필지·도면·상품구성 기반 추정",
  no_source: "근거 없음",
};

function formatEok(value?: number | null): string {
  if (typeof value !== "number" || Number.isNaN(value)) return "미확인";
  return `${(Math.abs(value) < 0.5 ? 0 : value).toLocaleString("ko-KR", { maximumFractionDigits: 0 })}억원`;
}

function formatCashflowCell(value: number | null): string {
  if (value === null) return "미확인";
  return (Math.abs(value) < 0.5 ? 0 : value).toLocaleString("ko-KR", { maximumFractionDigits: 0 });
}

function wonSummaryToEok(value: unknown): number | null {
  if (value === null || value === undefined || value === "") return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed / 1e8 : null;
}

function formatValue(value: unknown): string {
  if (typeof value !== "number") return String(value ?? "-");
  return (Math.abs(value) < 0.5 ? 0 : value).toLocaleString("ko-KR", { maximumFractionDigits: 0 });
}

function formatPercent(value: number): string {
  if (!Number.isFinite(value)) return "미확인";
  const percent = value * 100;
  return `${Number.isInteger(percent) ? "" : "약 "}${formatValue(percent)}%`;
}

export default function ProjectCashflowPage() {
  const params = useParams<{ id: string }>();
  const search = useSearchParams();
  const requestedRunId = search.get("calculationRunId");
  return <CashflowWorkspace key={JSON.stringify([params.id, requestedRunId])}
    projectId={params.id} requestedRunId={requestedRunId} track={search.get("track")} />;
}

function CashflowWorkspace({ projectId, requestedRunId, track }: {
  projectId: string;
  requestedRunId: string | null;
  track: string | null;
}) {
  const viewingSavedRun = requestedRunId !== null;
  const cashflowPath = projectWorkspaceHref(projectId, "cashflow", track);
  const [loadedCashflow, setLoadedCashflow] = useState<{ projectId: string; result: CashflowResult | null }>();
  const cashflow = loadedCashflow?.projectId === projectId ? loadedCashflow.result : null;
  const [savedPeriodRun, setSavedPeriodRun] = useState<SavedRunPeriod>();
  const [periodPending, setPeriodPending] = useState(false);
  const loadGeneration = useRef(0);
  const activeProject = useRef<string | null>(null);
  const [followupRegistry, setFollowupRegistry] = useState<Awaited<ReturnType<typeof fetchCashFlowDependentRuns>>>({ runs: {}, unavailable: [] });
  const [followupExecution, setFollowupExecution] = useState<ReturnType<typeof readPfFollowupExecution>>();
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);
  const [recalculationBasis, setRecalculationBasis] = useState<CashFlowRecalculationBasis>("project");
  const [calculationNotice, setCalculationNotice] = useState<string | null>(null);
  const [buildingFeas, setBuildingFeas] = useState(false);
  const [feasInfo, setFeasInfo] = useState<{ method?: string; needsReview?: boolean; missing?: string[];
    hasRevenueAndCost?: boolean; applied?: boolean; staleProgramCosts?: string[];
    programRevenueIncomplete?: boolean;
    programBreakdown?: { programAreaBasis?: ProgramAreaBasis; programRevenueBasis?: ProgramRevenueBasis };
  } | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    const generation = ++loadGeneration.current;
    const current = () => activeProject.current === projectId && loadGeneration.current === generation;
    setLoading(true);
    setError(null);
    setSavedPeriodRun(undefined);
    setPeriodPending(false);
    try {
      // Scenario registry is supplementary. A transient scenario/API failure
      // must not hide the primary persisted Cash Flow calculation.
      if (requestedRunId !== null && !requestedRunId.trim()) {
        throw new Error("저장 계산 ID를 확인할 수 없습니다.");
      }
      const cashflowResult = requestedRunId === null
        ? await fetchLatestCashflow(projectId)
        : await fetchSavedCashflow(projectId, requestedRunId);
      if (!current()) return;
      setLoadedCashflow({ projectId, result: cashflowResult });
      setFollowupRegistry({ runs: {}, unavailable: [] });
      setLoading(false);
      if (cashflowResult && !cashflowResult.periodBasis && !cashflowResult.monthlyFinancing
          && cashflowResult.sourceMetadata?.sourceType === "saved_working_input_budget") {
        setPeriodPending(true);
        void fetch(`${apiBase}/projects/${encodeURIComponent(projectId)}/cash-flow/comparison`, {
            cache: "no-store", headers: authHeaders("web"),
          }).then(async (response) => {
            if (!response.ok) return undefined;
            const body = await response.json() as { availableRuns?: SavedRunPeriod[] };
            return Array.isArray(body.availableRuns)
              ? body.availableRuns.find((run) => run.calculationRunId === cashflowResult.runId) : undefined;
          }).then((run) => { if (current()) setSavedPeriodRun(run); })
          .catch(() => undefined).finally(() => { if (current()) setPeriodPending(false); });
      }
      const followups = await fetchCashFlowDependentRuns(projectId, cashflowResult);
      if (current()) setFollowupRegistry(followups);
    } catch (err) {
      if (current()) {
        if (requestedRunId !== null) setLoadedCashflow({ projectId, result: null });
        setError(err instanceof Error ? err.message : "계산 결과를 불러오지 못했습니다.");
      }
    } finally {
      if (current()) setLoading(false);
    }
  }, [projectId, requestedRunId]);

  useEffect(() => {
    activeProject.current = projectId;
    void load();
    return () => { activeProject.current = null; loadGeneration.current += 1; };
  }, [load, projectId]);

  const recalculateCashFlow = useCallback(async () => {
    setRunning(true);
    setError(null);
    setCalculationNotice(null);
    try {
      const res = await fetch(`${apiBase}/projects/${encodeURIComponent(projectId)}/cash-flow/run`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders("web") },
        body: JSON.stringify(await cashFlowRecalculationInput(projectId, recalculationBasis)),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) {
        const detail = body?.detail;
        throw new Error(typeof detail === "string" ? detail
          : typeof detail?.message === "string" ? detail.message
          : `Cash Flow 재계산을 처리하지 못했습니다. (${res.status})`);
      }
      if (typeof body?.calculationRunId !== "string" || !body.calculationRunId) {
        throw new Error("계산 저장 결과를 확인하지 못했습니다. 새로고침하여 저장 상태를 확인해 주세요.");
      }
      setFollowupExecution(readPfFollowupExecution(body));
      await load();
      setCalculationNotice("Cash Flow 계산을 저장했습니다.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Cash Flow 재계산에 실패했습니다.");
    } finally {
      setRunning(false);
    }
  }, [load, projectId, recalculationBasis]);

  const buildFeasibilityInput = useCallback(async (drawing?: AreaDrawing, prices?: Record<string, number>) => {
    setBuildingFeas(true);
    setError(null);
    try {
      const res = await fetch(`${apiBase}/projects/${projectId}/feasibility/build-input`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders("web") },
        body: JSON.stringify({ apply: true, ...(drawing ? { drawing } : {}),
          ...(prices ? { options: { product_prices_per_py: prices } } : {}) }),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(String(body.detail ?? "사업수지 구성에 실패했습니다."));
      setFeasInfo(body);
      if (body.applied && body.hasRevenueAndCost) {
        await recalculateCashFlow(); // feasibility_input이 채워졌으니 Cash Flow를 계산
      } else {
        await load();
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "사업수지 구성에 실패했습니다.");
    } finally {
      setBuildingFeas(false);
    }
  }, [projectId, recalculateCashFlow, load]);

  const areaBasis = cashflow?.inputSnapshot?.programAreaBasis as ProgramAreaBasis | undefined;
  const previewAreaBasis = feasInfo?.programBreakdown?.programAreaBasis;
  const revenueBasis = cashflow?.inputSnapshot?.programRevenueBasis as ProgramRevenueBasis | undefined;
  const adoptedSales = cashflow?.inputSnapshot?.approvedSalePriceSelection as SavedApprovedSalePriceSelection | undefined;
  const marketScenario = cashflow?.inputSnapshot?.marketSaleAssumption as SavedMarketAssumption | undefined;
  const previewRevenueBasis = feasInfo?.programBreakdown?.programRevenueBasis;
  const rows = useMemo(() => cashflow?.monthly ?? [], [cashflow]);
  const summary = cashflow?.summary ?? {};
  const runId = cashflow?.runId ?? "-";
  const monthlyReview = cashflow?.monthlyFinancing != null || cashflow?.inputSnapshot?.monthlyFinancing != null;
  const sourceSequence = cashflow?.periodBasis?.kind === "source_sequence";
  const inputScheduleEvidence = cashflow?.inputSnapshot
    ? JSON.stringify(
        (Array.isArray(cashflow.inputSnapshot.productMix) ? cashflow.inputSnapshot.productMix : [])
          .map((item: Record<string, unknown>) => item.collectionSourceLocator)
          .filter(Boolean),
      )
    : "-";

  return (
    <div className="space-y-6 pb-8">
      <header className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
        <div className="flex items-start gap-3">
          <Link href={`/project/${projectId}`} className="mt-1 inline-flex h-9 w-9 items-center justify-center rounded-lg border border-slate-200 bg-white text-slate-600 hover:bg-slate-50" aria-label="프로젝트로 돌아가기"><ArrowLeft className="h-4 w-4" /></Link>
          <div>
            <p className="text-xs font-black uppercase tracking-wider text-indigo-600">Feasibility-Cashflow Pod</p>
            <h1 className="mt-1 flex items-center gap-2 text-2xl font-black text-slate-950"><Wallet className="h-6 w-6 text-indigo-600" />{sourceSequence ? "원본 순서별 현금흐름 및 Max Minus" : "월별 현금흐름 및 Max Minus"}</h1>
            <p className="mt-1 max-w-3xl text-sm font-semibold leading-6 text-slate-500">{viewingSavedRun ? "선택한 저장 계산의" : "최신 CalculationRun의"} {sourceSequence ? "원본 순서별" : "월별"} 현금흐름, PF 인출, 상환·회수 시나리오를 같은 원장에서 확인합니다.</p>
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <button type="button" onClick={() => void load()} disabled={loading || running || buildingFeas} className="inline-flex h-10 items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 text-sm font-bold text-slate-700 disabled:opacity-40"><RefreshCw className="h-4 w-4" />새로고침</button>
          {viewingSavedRun ? <Link href={cashflowPath} prefetch={false}
            className="inline-flex h-10 items-center gap-2 rounded-lg border border-indigo-300 bg-indigo-50 px-3 text-sm font-black text-indigo-700">최신 현금흐름 열기</Link> : <>
            <button type="button" onClick={() => void buildFeasibilityInput()} disabled={loading || running || buildingFeas} className="inline-flex h-10 items-center gap-2 rounded-lg border border-indigo-300 bg-indigo-50 px-3 text-sm font-black text-indigo-700 disabled:opacity-40"><Calculator className="h-4 w-4" />{buildingFeas ? "사업수지 구성 중…" : "AI 사업수지 구성"}</button>
            <button type="button" onClick={() => void recalculateCashFlow()} disabled={loading || running || buildingFeas} className="inline-flex h-10 items-center gap-2 rounded-lg bg-slate-950 px-4 text-sm font-black text-white disabled:opacity-40">{running ? <Loader2 className="h-4 w-4 animate-spin" /> : <PlayCircle className="h-4 w-4" />}{running ? "계산 중" : "Cash Flow 재실행"}</button>
          </>}
        </div>
      </header>

      {cashflow?.artifactType === "calculation_run" && cashflow.runId && !loading && !running && !buildingFeas
        ? <><CashflowExportOptions projectId={projectId} runId={cashflow.runId} />
          <CashflowWorkbookEdits key={`workbook-edits-${projectId}`} projectId={projectId} track={track} />
          {cashflow.periodBasis?.kind === "calendar_monthly" ? <PfLiquiditySizing key={`pf-sizing-${cashflow.runId}`}
            projectId={projectId} runId={cashflow.runId} track={track}
            supportsReplacement={(cashflow.inputSnapshot?.capturedWorkbookCashFlow as { sourceProfile?: string } | undefined)?.sourceProfile === "sangbong-sale-feasibility"} /> : null}</> : null}

      {!viewingSavedRun ? <>
        <CashFlowRecalculationBasisSelector value={recalculationBasis} onChange={setRecalculationBasis} disabled={loading || running || buildingFeas} />
        <DrawingAreaForm key={projectId} projectId={projectId} disabled={loading || running || buildingFeas} onSave={buildFeasibilityInput} />
      </> : null}
      {areaBasis ? <ProgramAreaBasisPanel basis={areaBasis} projectId={projectId} saved /> : null}
      {previewAreaBasis && (!areaBasis || !feasInfo?.applied || !feasInfo.hasRevenueAndCost)
        ? <ProgramAreaBasisPanel basis={previewAreaBasis} projectId={projectId} saved={false} /> : null}
      {marketScenario ? <MarketAssumptionSummary projectId={projectId} assumption={marketScenario} /> : null}
      {adoptedSales ? <ApprovedPriceSummary selection={adoptedSales} projectId={projectId} /> : null}
      {revenueBasis ? adoptedSales ? <details className="rounded-lg border border-slate-200 bg-white p-4">
        <summary className="cursor-pointer text-sm font-semibold">기준 계산의 상품별 수입 보기</summary>
        <ProgramRevenueReview basis={revenueBasis} saved />
      </details> : <ProgramRevenueReview basis={revenueBasis} saved /> : null}
      {previewRevenueBasis && (!revenueBasis || !feasInfo?.applied || !feasInfo.hasRevenueAndCost)
        ? <ProgramRevenueReview basis={previewRevenueBasis} saved={false} busy={buildingFeas}
          onSavePrices={(prices) => void buildFeasibilityInput(undefined, prices)} /> : null}
      {calculationNotice ? <p role="status" className="rounded-lg border border-slate-200 bg-slate-50 px-4 py-3 text-sm text-slate-700">{calculationNotice}</p> : null}
      {error ? <div role="alert" className="rounded-lg border border-rose-200 bg-rose-50 p-4 text-sm font-bold text-rose-700">{error}</div> : null}
      {feasInfo ? (
        <div className="rounded-lg border border-indigo-200 bg-indigo-50 p-3 text-xs font-semibold text-indigo-800">
          {feasInfo.programRevenueIncomplete
            ? "상품별 수입 근거를 확인하세요. 수량·계약면적·평당가에 누락이 있으면 계산 입력을 저장할 수 없습니다."
            : feasInfo.staleProgramCosts?.length
            ? "기존 추정 비용을 갱신하려면 편입 필지의 공시지가와 시공 연면적을 보완하세요."
            : feasInfo.hasRevenueAndCost
            ? `사업수지 구성 완료 — 출처: ${FEAS_METHOD_LABEL[feasInfo.method ?? ""] ?? feasInfo.method}${feasInfo.needsReview ? " · 일부 추정값(검토 필요)" : ""}${feasInfo.missing?.length ? ` · 미확보: ${feasInfo.missing.join(", ")}` : ""}`
            : `총수입·총사업비 근거를 찾지 못했습니다. 사업수지 Excel(또는 사업계획서)을 업로드하거나 상품구성·분양가를 입력하세요. (출처: ${FEAS_METHOD_LABEL[feasInfo.method ?? ""] ?? feasInfo.method})`}
        </div>
      ) : null}
      {loading ? <EmptyState title="CalculationRun을 조회하는 중입니다." body="프로젝트 원장에서 계산 결과와 근거를 읽고 있습니다." loading /> : !cashflow && viewingSavedRun ? null : !cashflow ? <EmptyState title="저장된 Cash Flow 계산 결과가 없습니다." body="파싱된 사업수지가 있으면 ‘AI 사업수지 구성’으로 total_revenue·total_cost를 채운 뒤 Cash Flow를 계산합니다. 없으면 사업수지 Excel/사업계획서를 먼저 업로드하세요." action={<div className="flex gap-2"><button type="button" onClick={() => void buildFeasibilityInput()} disabled={buildingFeas} className="inline-flex h-10 items-center gap-2 rounded-lg border border-indigo-300 bg-indigo-50 px-4 text-sm font-black text-indigo-700 disabled:opacity-40"><Calculator className="h-4 w-4" />AI 사업수지 구성</button><button type="button" onClick={() => void recalculateCashFlow()} className="inline-flex h-10 items-center gap-2 rounded-lg bg-slate-950 px-4 text-sm font-black text-white"><PlayCircle className="h-4 w-4" />Cash Flow 계산</button></div>} /> : (
        <>
          <section className="grid gap-3 md:grid-cols-2 xl:grid-cols-5">
            <KpiCard label="Max Minus" value={cashflow.maxMinusEok === null ? "미확인" : formatEok(Math.abs(cashflow.maxMinusEok))} sub={cashflow.maxMinusPeriodIndex === null ? "발생 위치 미확인" : `${cashFlowPeriodLabel(cashflow.periodBasis, cashflow.maxMinusPeriodIndex)} 발생`} icon={<TrendingDown className="h-5 w-5 text-rose-600" />} tone="text-rose-700" />
            <KpiCard label="총수입" value={formatEok(wonSummaryToEok(summary.totalRevenue))} sub="분양·매각·기타 수입" icon={<Calculator className="h-5 w-5 text-emerald-600" />} />
            <KpiCard label="총사업비" value={formatEok(wonSummaryToEok(summary.totalProjectCost))} sub="토지비·공사비·금융비" icon={<Calculator className="h-5 w-5 text-sky-600" />} />
            <KpiCard label="PF 한도" value={formatEok(wonSummaryToEok(summary.pfLimit))} sub={`총 인출 ${formatEok(wonSummaryToEok(summary.totalPfDraw))}`} icon={<Wallet className="h-5 w-5 text-indigo-600" />} />
            <KpiCard label="계산 상태" value={summary.status ? String(summary.status) : "미확인"} sub={`CalculationRun ${runId.slice(0, 18)}`} icon={<ShieldCheck className="h-5 w-5 text-slate-600" />} />
          </section>

          <CashFlowPeriodBasisPanel basis={cashflow.periodBasis} runId={runId} projectId={projectId}
            savedRun={savedPeriodRun} calculationRowCount={cashflow.monthly.length} periodPending={periodPending} />
          <CashFlowPeriodChart cashflow={cashflow} />
          <PfFollowupStatus projectId={projectId} cashflow={cashflow} runs={followupRegistry.runs}
            unavailableEngines={followupRegistry.unavailable} execution={followupExecution} />
          {["waterfall", "tranche_recovery", "unsold_ltv"].some((key) => followupRegistry.runs[key])
            ? <ScenarioDetailPanel runs={followupRegistry.runs} /> : null}
          <section className="grid gap-4 xl:grid-cols-[1.6fr_1fr]">
            <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
              <div className="flex items-center justify-between border-b border-slate-200 p-5"><div><h2 className="text-lg font-black text-slate-950">{sourceSequence ? "원본 순서별 Cash Flow" : "월별 Cash Flow"}</h2><p className="mt-1 text-xs font-semibold text-slate-500">{monthlyReview
                ? "PF 인출 포함 수입 − 사업·금융비와 원금상환 포함 지출 = 순현금흐름. 월말 잔액은 운영·상환계정 합계입니다. 단위: 억원"
                : sourceSequence ? "저장된 원본 순서별 분석입니다. 각 행을 실제 한 달로 해석하지 않습니다. 단위: 억원 · 표시값은 정수 반올림" : "저장된 CalculationRun의 실데이터입니다. 단위: 억원 · 표시값은 정수 반올림"}</p></div><span className="rounded-full bg-emerald-50 px-3 py-1 text-xs font-black text-emerald-700">원장 기준</span></div>
              <div className="max-h-[620px] overflow-auto"><table className="w-full min-w-[720px] border-collapse text-right text-sm"><thead className="sticky top-0 z-10 border-b border-slate-200 bg-slate-50 text-xs text-slate-500"><tr><th className="p-3 text-left">기간</th><th className="p-3">{monthlyReview ? "수입 (PF 포함)" : "Cash-In"}</th><th className="p-3">{monthlyReview ? "지출 (원금상환 포함)" : "Cash-Out"}</th><th className="p-3">{monthlyReview ? "순현금흐름" : "Net CF"}</th><th className="p-3">{monthlyReview ? "월말 계정합계" : "누적 CF"}</th></tr></thead><tbody className="divide-y divide-slate-100">{rows.map((row, index) => <tr key={row.period} className={cashflow.maxMinusPeriodIndex !== null && index === cashflow.maxMinusPeriodIndex ? "bg-rose-50" : ""}><td className="p-3 text-left font-black">{row.period}</td><td className="p-3">{formatCashflowCell(row.cashInEok)}</td><td className="p-3">{formatCashflowCell(row.cashOutEok)}</td><td className={`p-3 font-bold ${row.netCashFlowEok !== null && row.netCashFlowEok < 0 ? "text-rose-600" : ""}`}>{formatCashflowCell(row.netCashFlowEok)}</td><td className={`p-3 font-black ${row.cumulativeEok !== null && row.cumulativeEok < 0 ? "text-rose-600" : ""}`}>{formatCashflowCell(row.cumulativeEok)}</td></tr>)}</tbody></table></div>
            </div>
            <aside className="space-y-4"><InfoPanel title="계산 근거"><Fact label="CalculationRun" value={runId} /><Fact label="Engine" value="cash_flow_engine" /><Fact label="Input snapshot" value={inputScheduleEvidence} /><Fact label="완료 시각" value={cashflow.completedAt || "-"} /><Fact label="Source locator" value={JSON.stringify(cashflow.sourceMetadata ?? {})} /></InfoPanel><InfoPanel title="Cash Flow 위험"><RiskList flags={cashflow.riskFlags ?? []} /></InfoPanel></aside>
          </section>
        </>
      )}
    </div>
  );
}

function ScenarioDetailPanel({ runs }: { runs: Record<string, CalculationRunRecord | null> }) {
  const recoveryRows = Array.isArray(runs.tranche_recovery?.resultSnapshot?.rows)
    ? runs.tranche_recovery?.resultSnapshot?.rows as Array<Record<string, unknown>>
    : [];
  const waterfallRows = Array.isArray(runs.waterfall?.resultSnapshot?.rows)
    ? runs.waterfall?.resultSnapshot?.rows as Array<Record<string, unknown>>
    : [];
  const ltvRows = Array.isArray(runs.unsold_ltv?.resultSnapshot?.rows)
    ? runs.unsold_ltv?.resultSnapshot?.rows as Array<Record<string, unknown>>
    : [];
  const trancheRows = recoveryRows.flatMap((scenario) =>
    (Array.isArray(scenario.tranches) ? scenario.tranches : []).map((tranche) => ({
      scenario: String(scenario.scenarioId ?? "-"),
      saleRate: Number(scenario.saleRate ?? 0),
      discountRate: Number(scenario.discountRate ?? 0),
      tranche: String((tranche as Record<string, unknown>).tranche ?? "-"),
      ...trancheAmounts(tranche as Record<string, unknown>),
    })),
  ).slice(0, 18);
  return (
    <section className="grid gap-3 xl:grid-cols-3">
      <DetailTable title="Tranche별 회수 및 금액" run={runs.tranche_recovery} headers={["시나리오", "Tranche", "총청구액", "회수액", "부족액", "회수율"]} rows={trancheRows.map((row) => [row.scenario, row.tranche, formatValue(amountInEok(row.claimAmount)), formatValue(amountInEok(row.recoveredAmount)), formatValue(amountInEok(row.shortfall)), row.recoveryRatio === null ? "-" : formatPercent(row.recoveryRatio)])} />
      <DetailTable title="상환 Waterfall" run={runs.waterfall} headers={["시나리오", "가용현금", "청구액", "부족액", "잔여현금"]} rows={waterfallRows.slice(0, 8).map((row) => [String(row.scenarioId ?? "-"), formatValue(Number(row.cashAvailable ?? 0) / 1e8), formatValue(Number(row.totalClaimAmount ?? 0) / 1e8), formatValue(Number(row.totalShortfall ?? 0) / 1e8), formatValue(Number(row.remainingCash ?? 0) / 1e8)])} />
      <DetailTable title="미분양 LTV 주요 구간" run={runs.unsold_ltv} headers={["분양률", "할인율", "미분양가치", "미분양 LTV", "위험등급"]} rows={ltvRows.slice(0, 8).map((row) => [ formatPercent(Number(row.saleRate ?? 0)), formatPercent(Number(row.discountRate ?? 0)), formatValue(Number(row.discountedUnsoldValue ?? 0) / 1e8), formatPercent(Number(row.unsoldLtv ?? 0)), String(row.riskLevel ?? "-") ])} />
    </section>
  );
}

function DetailTable({ title, run, headers, rows }: { title: string; run: CalculationRunRecord | null | undefined; headers: string[]; rows: string[][] }) {
  if (!run) return null;
  return <div className="overflow-hidden rounded-xl border border-slate-200 bg-white p-4 shadow-sm"><div className="flex items-center justify-between"><h3 className="text-sm font-black text-slate-950">{title}</h3><span className={`rounded-full px-2 py-1 text-[11px] font-black ${run ? "bg-emerald-50 text-emerald-700" : "bg-amber-50 text-amber-700"}`}>{run ? "계산 완료" : "재실행 필요"}</span></div>{rows.length ? <div className="mt-3 max-h-64 overflow-auto"><table className="w-full min-w-[420px] text-right text-[11px]"><thead className="sticky top-0 bg-slate-50 text-slate-500"><tr>{headers.map((header) => <th key={header} className="p-2">{header}</th>)}</tr></thead><tbody className="divide-y divide-slate-100">{rows.map((row, index) => <tr key={`${title}-${index}`}>{row.map((cell, cellIndex) => <td key={`${index}-${cellIndex}`} className="p-2 font-semibold">{cell}</td>)}</tr>)}</tbody></table></div> : <p className="mt-4 text-xs font-semibold text-slate-500">Cash Flow를 재실행하면 최신 CalculationRun 결과가 표시됩니다.</p>}</div>;
}

function RiskList({ flags }: { flags: Array<Record<string, unknown>> }) { return flags.length ? <div className="space-y-2">{flags.slice(0, 8).map((flag, index) => <div key={String(flag.code ?? index)} className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs"><p className="font-black text-amber-800">{String(flag.code ?? "RISK_FLAG")}</p><p className="mt-1 font-semibold text-amber-700">{String(flag.message ?? flag.severity ?? "검토 필요")}</p></div>)}</div> : <p className="text-xs font-semibold text-slate-500">저장된 Cash Flow 위험이 없습니다.</p>; }
function EmptyState({ title, body, action, loading }: { title: string; body: string; action?: ReactNode; loading?: boolean }) { return <div className="rounded-xl border border-dashed border-slate-300 bg-white p-10 text-center"><div className="mx-auto flex h-9 w-9 items-center justify-center text-amber-500">{loading ? <Loader2 className="h-8 w-8 animate-spin" /> : <AlertTriangle className="h-8 w-8" />}</div><p className="mt-4 text-lg font-black text-slate-950">{title}</p><p className="mx-auto mt-2 max-w-2xl text-sm font-semibold leading-6 text-slate-500">{body}</p>{action ? <div className="mt-5 flex justify-center">{action}</div> : null}</div>; }
function KpiCard({ label, value, sub, icon, tone }: { label: string; value: string; sub: string; icon: ReactNode; tone?: string }) { return <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm"><div className="flex items-center justify-between"><p className="text-xs font-black tracking-wider text-slate-500">{label}</p>{icon}</div><p className={`mt-4 text-xl font-black ${tone ?? "text-slate-950"}`}>{value}</p><p className="mt-1 text-xs font-semibold text-slate-500">{sub}</p></div>; }
function InfoPanel({ title, children }: { title: string; children: ReactNode }) { return <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm"><h3 className="text-sm font-black text-slate-950">{title}</h3><div className="mt-3">{children}</div></div>; }
function Fact({ label, value }: { label: string; value: string }) { return <div className="flex items-start justify-between gap-3 border-b border-slate-100 py-2 text-xs last:border-0"><span className="font-bold text-slate-500">{label}</span><span className="max-w-[240px] break-all text-right font-black text-slate-900">{value}</span></div>; }
