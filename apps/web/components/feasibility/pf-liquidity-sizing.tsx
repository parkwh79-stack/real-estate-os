"use client";

import { useState } from "react";
import Link from "next/link";
import { projectWorkspaceHref } from "../../lib/project-navigation";
import { apiBase, authHeaders } from "../../lib/auth-client";

type Stage = "bridge" | "main_pf";
type Mode = "replace_planned_pf" | "supplemental";
type Monthly = { month: string; monthIndex?: number; sourceCell?: string; baseClosingCashWon: number; drawWon: number;
  interestWon: number; feeWon: number; principalRepaidWon: number; projectedClosingCashWon: number;
  restrictedReservePaidWon?: number; projectedCombinedCashWon?: number };
type Plan = { status: string; reason?: string; drawMonth: string | null; principalWon: number | null; minimumCashWon: number;
  firstShortfallMonth: string | null; minimumProjectedCashWon: number; firstUncoveredMonth: string | null;
  endingOutstandingPrincipalWon: number; maturityShortfallWon: number | null; monthly: Monthly[];
  drawCount?: number; totalFinancingCostWon?: number };
type DrawComparison = { singleDraw: Plan; stagedDraw: Plan; cashBasis: string;
  reserve: { requiredReserveWon: number; percentOfEssentialCost?: string | null } };
type FundingCosts = { categoryTotalsWon: Record<string, number>; items: { category: string; label: string;
  grossPaymentsWon: number; sourceLocator?: { sheetName?: string; cell?: string } }[] };
type Draft = {
  calculationRunId: string;
  inputSnapshot: { parentCalculationRunId: string; basisMode: Mode; stage: Stage };
  resultSnapshot: {
    sizing: Plan;
    comparison?: DrawComparison;
    costUses?: FundingCosts;
    baseline: { recordedPlanMinCashWon: number; archivedPfDrawWon: number | null };
    termSheet: { title: string; rows: { label: string; value: string }[]; pendingClauses: string[]; notes: string[];
      comparisonRows?: { label: string; singleDraw: string; stagedDraw: string }[] };
  };
};
type SavedDraft = { calculationRunId: string; stage: Stage; createdAt?: string; drawMonth: string | null;
  principalWon: number | null; comparison?: boolean };

const integer = new Intl.NumberFormat("ko-KR", { maximumFractionDigits: 0 });
const amount = (value: number | null) => value === null ? "미산정" : `${integer.format(value)}원`;
const stageLabel = { main_pf: "본PF", bridge: "브리지" };
const messages: Record<string, string> = {
  not_needed: "현재 계획은 선택한 최소잔액을 충족합니다.",
  covered_through_maturity: "가정한 만기에 원금을 상환한 뒤에도 월말 최소잔액을 충족합니다.",
  covered_through_horizon: "월말 최소잔액을 충족합니다. 검토 기간 안에 상환되지 않은 원금은 별도로 표시합니다.",
  infeasible: "이 조건으로 일부 달의 최소잔액을 충족할 수 없습니다.",
  shortfall_before_draw_availability: "첫 부족월에 인출할 수 없습니다. 선행 자금 또는 인출 가능월을 확인하세요.",
  shortfall_not_before_maturity: "자금 부족이 만기보다 먼저 시작되지 않습니다. 일정과 만기를 확인하세요.",
  financing_cost_exceeds_principal: "입력한 비용과 기간으로 부족액을 충당할 수 없습니다.",
  repayment_headroom_insufficient: "만기 이후 현금이 부족합니다. 상환 재원·상환 시기 또는 별도 자금을 검토하세요.",
  financing_cost_exceeds_cash_headroom: "이자와 수수료를 반영하면 충족하지 못하는 달이 있습니다.",
};

const control = "mt-1 block w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-slate-900";
const button = "rounded-md border border-slate-300 px-3 py-2 font-semibold text-slate-800 hover:bg-slate-100 disabled:opacity-50";

export function PfLiquiditySizing({ projectId, runId, supportsReplacement, reportId, track }: {
  projectId: string; runId: string; supportsReplacement: boolean; reportId?: string;
  track?: string | null;
}) {
  const path = `${apiBase}/projects/${encodeURIComponent(projectId)}`;
  const [stage, setStage] = useState<Stage>("main_pf");
  const [mode, setMode] = useState<Mode>(supportsReplacement ? "replace_planned_pf" : "supplemental");
  const [floor, setFloor] = useState("0");
  const [reservePercent, setReservePercent] = useState(supportsReplacement ? "3" : "");
  const [useSourceTerms, setUseSourceTerms] = useState(true);
  const [repayments, setRepayments] = useState("");
  const [selectedPlan, setSelectedPlan] = useState<"singleDraw" | "stagedDraw">("singleDraw");
  const [includeReport, setIncludeReport] = useState(!!reportId);
  const [createdReportId, setCreatedReportId] = useState("");
  const [interest, setInterest] = useState("");
  const [fee, setFee] = useState("");
  const [available, setAvailable] = useState("");
  const [maturity, setMaturity] = useState("");
  const [draft, setDraft] = useState<Draft>();
  const [saved, setSaved] = useState<SavedDraft[]>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [downloading, setDownloading] = useState("");

  async function jsonRequest(url: string, body?: object) {
    const response = await fetch(url, {
      cache: "no-store",
      headers: { ...authHeaders("web"), ...(body ? { "Content-Type": "application/json" } : {}) },
      ...(body ? { method: "POST", body: JSON.stringify(body) } : {}),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw Error(typeof data.detail === "string" ? data.detail :
      response.status === 403 ? "이 프로젝트에서 사용할 수 있는 권한을 확인해 주세요." : "입력 조건 또는 저장 상태를 확인해 주세요.");
    return data;
  }

  async function refreshSaved() {
    try {
      const data = await jsonRequest(`${path}/pf-liquidity-sizing?anchor_calculation_run_id=${encodeURIComponent(runId)}`);
      setSaved(data.records);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "저장 초안의 목록을 불러오지 못했습니다.");
    }
  }

  async function reflectReport(result: Draft) {
    const created = await jsonRequest(`${path}/pf-liquidity-sizing/${encodeURIComponent(result.calculationRunId)}/report`,
      { sourceReportId: reportId ?? null });
    if (typeof created.report_id !== "string") throw Error("PF 보고서 저장 결과를 확인할 수 없습니다.");
    setCreatedReportId(created.report_id);
  }

  function scheduledPrincipal() {
    const schedule: Record<string, number> = {};
    for (const line of repayments.trim().split(/\n/).filter(Boolean)) {
      const match = /^(\d{4}-(?:0[1-9]|1[0-2]))\s+([\d,]+)$/.exec(line.trim());
      const month = match?.[1];
      const value = Number(match?.[2]?.replaceAll(",", ""));
      if (!month || !Number.isSafeInteger(value) || value <= 0 || month in schedule) {
        throw Error("원금 상환월과 금액을 줄마다 한 건씩 입력하세요. 예를 들어 2029-09 100000000과 같이 입력합니다.");
      }
      schedule[month] = value;
    }
    return Object.keys(schedule).length ? schedule : null;
  }

  async function loadOrCreate(savedId?: string) {
    setBusy(true);
    setError("");
    setCreatedReportId("");
    setSelectedPlan("singleDraw");
    try {
      const result: Draft = savedId
        ? await jsonRequest(`${path}/calculation-runs/${encodeURIComponent(savedId)}`)
        : await jsonRequest(`${path}/pf-liquidity-sizing`, {
            anchorCalculationRunId: runId, stage, basisMode: mode, minimumCashWon: Number(floor),
            annualInterestRatePct: interest || null, upfrontFeeRatePct: fee || null,
            availableFromMonth: available || null, maturityMonth: maturity || null,
            compareDrawStrategies: true, useSourceTerms, reservePercentOfEssentialCost: reservePercent || null,
            scheduledPrincipalWon: scheduledPrincipal(),
          });
      if (!result.calculationRunId || result.inputSnapshot.parentCalculationRunId !== runId || !result.resultSnapshot.termSheet) {
        throw Error("선택한 현금흐름과 연결된 초안을 확인할 수 없습니다.");
      }
      setDraft(result);
      if (!savedId) {
        void refreshSaved();
        if (includeReport && result.resultSnapshot.comparison) await reflectReport(result);
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "PF 초안을 만들지 못했습니다.");
    } finally {
      setBusy(false);
    }
  }

  async function download(format: "xlsx" | "pdf" | "docx") {
    if (!draft || downloading) return;
    setDownloading(format);
    setError("");
    try {
      const response = await fetch(`${path}/pf-liquidity-sizing/${encodeURIComponent(draft.calculationRunId)}/download?format=${format}`, {
        cache: "no-store", headers: authHeaders("web"),
      });
      if (!response.ok) throw Error("파일 다운로드 권한 또는 저장 상태를 확인해 주세요.");
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = url;
      link.download = `${stageLabel[draft.inputSnapshot.stage]} 조달 검토 초안.${format}`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "파일을 내려받지 못했습니다.");
    } finally {
      setDownloading("");
    }
  }

  const data = draft?.resultSnapshot;
  const comparison = data?.comparison;
  const result = comparison?.[selectedPlan] ?? data?.sizing;
  const lowest = result?.monthly.reduce((a, b) => b.projectedClosingCashWon < a.projectedClosingCashWon ? b : a);
  const baseLowest = result?.monthly.reduce((a, b) => b.baseClosingCashWon < a.baseClosingCashWon ? b : a);
  const period = (row: NonNullable<typeof lowest>) => row.monthIndex === undefined ? row.month : `M${row.monthIndex} · ${row.month}`;
  return <details id="pf-liquidity-sizing" className="scroll-mt-20 rounded-xl border border-slate-200 bg-white p-4 text-sm text-slate-800"
    onToggle={(event) => { if (event.currentTarget.open && !saved) void refreshSaved(); }}>
    <summary className="cursor-pointer text-base font-bold text-slate-950">PF 실행월·필요액 산정과 Term Sheet 초안</summary>
    <p className="mt-2 text-slate-600">월별 현금흐름에 예비비를 남기면서 일시 인출과 필요월 분할 인출을 같은 기준으로 비교합니다.</p>
    {saved?.length ? <label className="mt-3 block max-w-xl font-semibold">저장 초안 다시 열기
      <select className={control} disabled={busy} value={draft?.calculationRunId ?? ""} onChange={(event) => {
        if (event.target.value) void loadOrCreate(event.target.value);
      }}><option value="">초안 선택</option>{saved.map((record) =>
        <option key={record.calculationRunId} value={record.calculationRunId}>
          {stageLabel[record.stage]} · {record.drawMonth ?? "인출월 미산정"} · {amount(record.principalWon)} · {record.comparison ? "인출 비교" : "기존 검토"} · {record.calculationRunId.slice(-8)}
        </option>)}</select>
    </label> : null}
    <form className="mt-4 space-y-3" onSubmit={(event) => { event.preventDefault(); if (!busy) void loadOrCreate(); }}>
      <fieldset disabled={busy} className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <label>대출 단계<select className={control} value={stage} onChange={(event) => {
          const value = event.target.value as Stage;
          setStage(value);
          if (value === "bridge") setMode("supplemental");
        }}><option value="main_pf">본PF</option><option value="bridge">브리지</option></select></label>
        <label>조달 기준<select className={control} value={mode} onChange={(event) => setMode(event.target.value as Mode)}>
          <option value="supplemental">기존 계획에 추가</option>
          {supportsReplacement && stage === "main_pf" ? <option value="replace_planned_pf">기존 본PF 재산정</option> : null}
        </select></label>
        <label>월말 최소잔액(원)<input className={control} type="number" min="0" step="1" required value={floor} onChange={(event) => setFloor(event.target.value)} /></label>
        <label>필수 사업비 대비 예비비(%)<input className={control} type="number" min="0" max="100" step="any"
          placeholder="선택" value={reservePercent} onChange={(event) => setReservePercent(event.target.value)} /></label>
        <label>인출 가능 시작월<input className={control} type="month" value={available} onChange={(event) => setAvailable(event.target.value)} /></label>
        <label>가정 연 금리(%)<input className={control} type="number" min="0" max="100" step="any" placeholder="미입력" value={interest} onChange={(event) => setInterest(event.target.value)} /></label>
        <label>가정 선취수수료율(%)<input className={control} type="number" min="0" max="100" step="any" placeholder="미입력" value={fee} onChange={(event) => setFee(event.target.value)} /></label>
        <label>가정 만기월<input className={control} type="month" value={maturity} onChange={(event) => setMaturity(event.target.value)} /></label>
      </fieldset>
      <label className="flex items-start gap-2"><input type="checkbox" className="mt-1" checked={useSourceTerms}
        onChange={(event) => setUseSourceTerms(event.target.checked)} />같은 실행의 원본 계획 조건을 분석 가정에 반영</label>
      <details><summary className="cursor-pointer font-semibold">월별 원금 상환 가정 입력</summary>
        <label className="mt-2 block">원금 상환월과 금액(원)
          <textarea className={control} rows={3} placeholder="2029-09 100000000" value={repayments} onChange={(event) => setRepayments(event.target.value)} />
        </label>
      </details>
      <p className="text-slate-500">예비비와 고정 최소잔액 중 큰 값으로 검토합니다. 원본에서 확인되지 않았거나 직접 입력한 조건은 가정으로 표시합니다.</p>
      {reportId ? <label className="flex gap-2"><input type="checkbox" checked={includeReport}
        onChange={(event) => setIncludeReport(event.target.checked)} />비교 결과로 새 PF 심사보고서 초안도 저장</label> : null}
      <button type="submit" disabled={busy} className="rounded-md bg-blue-800 px-4 py-2 font-bold text-white disabled:opacity-50">
        {busy ? "조달 초안 확인 중…" : "계산하고 분석 초안 저장"}
      </button>
    </form>
    {error ? <p role="alert" className="mt-3 text-rose-800">{error}</p> : null}
    {draft && data && result && lowest && baseLowest ? <div className="mt-5 space-y-4 border-t border-slate-200 pt-4">
      <h3 className="text-lg font-bold">{data.termSheet.title}</h3>
      {comparison ? <FundingComparisonSummary comparison={comparison} costs={data.costUses} /> : null}
      {comparison ? <label className="block max-w-sm font-semibold">월별 검토안
        <select className={control} value={selectedPlan} onChange={(event) => setSelectedPlan(event.target.value as "singleDraw" | "stagedDraw")}>
          <option value="singleDraw">일시 인출</option><option value="stagedDraw">필요월 분할 인출</option>
        </select>
      </label> : null}
      <dl className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {[
          ["필요 인출월", result.drawMonth ?? "미산정"],
          ["필요 대출 원금", amount(result.principalWon)],
          [`조달안 적용 전 최저잔액 · ${period(baseLowest)}`, amount(baseLowest.baseClosingCashWon)],
          [`조달안 적용 후 최저잔액 · ${period(lowest)}`, amount(result.minimumProjectedCashWon)],
        ].map(([label, value]) => <div key={label} className="rounded-lg bg-slate-100 p-3">
          <dt className="text-slate-600">{label}</dt><dd className="mt-1 text-base font-bold tabular-nums">{value}</dd>
        </div>)}
      </dl>
      <p className="font-semibold">{messages[result.status] ?? result.status}{result.firstUncoveredMonth ? ` 첫 미충족월 ${result.firstUncoveredMonth}.` : ""}</p>
      {result.reason && messages[result.reason] ? <p className="text-amber-900">{messages[result.reason]}</p> : null}
      {result.endingOutstandingPrincipalWon > 0 ? <p>검토 종료 시 상환 예정 원금 {amount(result.endingOutstandingPrincipalWon)}</p> : null}
      <div className="flex flex-wrap gap-2">
        {comparison && !createdReportId ? <button type="button" className={button} disabled={busy} onClick={() => {
          setBusy(true); setError("");
          void reflectReport(draft).catch((cause: unknown) => setError(cause instanceof Error ? cause.message : "보고서 초안 저장을 확인해 주세요."))
            .finally(() => setBusy(false));
        }}>비교를 새 PF 보고서에 반영</button> : null}
        {createdReportId ? <Link className={button} href={{ pathname: projectWorkspaceHref(projectId, "report"),
          query: { reportId: createdReportId, ...(track ? { track } : {}) }, hash: "pf-report-preview" }}>저장한 PF 보고서 열기</Link> : null}
        <button type="button" className={button} disabled={!!downloading} onClick={() => void download("xlsx")}>월별 수식 Excel</button>
        <button type="button" className={button} disabled={!!downloading} onClick={() => void download("pdf")}>초안 PDF</button>
        <button type="button" className={button} disabled={!!downloading} onClick={() => void download("docx")}>초안 Word</button>
      </div>
      <details><summary className="cursor-pointer font-semibold">거래조건서 미리보기</summary>
        <dl className="mt-2 divide-y divide-slate-100">{data.termSheet.rows.map((row) => <div key={row.label} className="grid gap-1 py-2 sm:grid-cols-2">
          <dt className="font-semibold">{row.label}</dt><dd>{row.value}</dd>
        </div>)}</dl>
        {data.termSheet.comparisonRows?.length ? <dl className="my-2 divide-y divide-slate-100">
          {data.termSheet.comparisonRows.map((row) => <div key={row.label} className="grid gap-1 py-2 sm:grid-cols-3">
            <dt className="font-semibold">{row.label}</dt><dd>{row.singleDraw}</dd><dd>{row.stagedDraw}</dd>
          </div>)}
        </dl> : null}
        <ul className="list-disc space-y-1 pl-5">{[...data.termSheet.notes, ...data.termSheet.pendingClauses].map((note) => <li key={note}>{note}</li>)}</ul>
      </details>
      <details><summary className="cursor-pointer font-semibold">월별 인출·이자·상환과 잔액</summary>
        <div className="mt-2 max-h-96 overflow-auto" tabIndex={0} aria-label="월별 PF 조달 검토표">
          <table className="w-full whitespace-nowrap text-right tabular-nums">
            <thead className="bg-slate-100"><tr>{["기준월", "원본 잔액 셀", "적용 전", "인출", "이자·수수료", "상환", "적용 후", ...(comparison ? ["상환용 적립금 사용", "합산 잔액"] : [])].map((label) =>
              <th key={label} scope="col" className="p-2">{label}</th>)}</tr></thead>
            <tbody>{result.monthly.map((row) => <tr key={row.month} className="border-b border-slate-100">
              <th scope="row" className="p-2 font-medium">{period(row)}</th>
              <td className="p-2">{row.sourceCell ?? "—"}</td>
              {[row.baseClosingCashWon, row.drawWon, row.interestWon + row.feeWon, row.principalRepaidWon, row.projectedClosingCashWon,
                ...(comparison ? [row.restrictedReservePaidWon ?? 0, row.projectedCombinedCashWon ?? row.projectedClosingCashWon] : [])]
                .map((value, index) => <td key={index} className={`p-2 ${value < 0 ? "text-rose-800" : ""}`}>{amount(value)}</td>)}
            </tr>)}</tbody>
          </table>
        </div>
      </details>
    </div> : null}
  </details>;
}

function FundingComparisonSummary({ comparison, costs }: { comparison: DrawComparison; costs?: FundingCosts }) {
  const reserve = comparison.reserve;
  const labels: Record<string, string> = { essential: "필수 사업비", deferrable: "이연 검토", unclassified: "분류 확인 필요",
    financing: "원본 금융비용", contingency: "원본 사업비 예비비" };
  const comparisonRows = [
    ["인출 횟수", (plan: Plan) => String(plan.drawCount ?? "—")],
    ["최초 인출월", (plan: Plan) => plan.drawMonth ?? "해당 없음"],
    ["총 인출 원금", (plan: Plan) => amount(plan.principalWon)],
    ["가정 금융비용", (plan: Plan) => amount(plan.totalFinancingCostWon ?? null)],
    ["월말 가용 최저잔액", (plan: Plan) => amount(plan.minimumProjectedCashWon)],
    ["목표 미충족월", (plan: Plan) => plan.firstUncoveredMonth ?? "없음"],
  ] as const;
  return <section className="space-y-3" aria-label="일시·분할 인출 비교">
    <p className="rounded-lg bg-blue-50 px-3 py-2 font-semibold">
      최소 보유 현금 {amount(reserve.requiredReserveWon)}
      {reserve.percentOfEssentialCost != null ? ` · 분류된 필수 사업비의 ${reserve.percentOfEssentialCost}% 반영` : ""}
    </p>
    {comparison.cashBasis === "combined_cash_not_operating_liquidity"
      ? <p className="text-amber-900">계좌 배분을 검증할 수 없어 합산 잔액을 비교합니다. 운영계정의 부족 여부를 별도로 확인하세요.</p>
      : <p className="text-slate-600">가용 운영현금에 예비비를 남깁니다. 상환용 적립금은 원금 상환에만 반영합니다.</p>}
    <div className="overflow-x-auto"><table className="w-full min-w-72 text-right tabular-nums">
      <thead><tr className="bg-slate-100"><th scope="col" className="p-2 text-left">검토 항목</th>
        <th scope="col" className="p-2">일시 인출</th><th scope="col" className="p-2">필요월 분할 인출</th></tr></thead>
      <tbody>{comparisonRows.map(([label, format]) => <tr key={label} className="border-b border-slate-100">
        <th scope="row" className="p-2 text-left font-semibold">{label}</th>
        <td className="p-2">{format(comparison.singleDraw)}</td><td className="p-2">{format(comparison.stagedDraw)}</td>
      </tr>)}</tbody>
    </table></div>
    {costs ? <details><summary className="cursor-pointer font-semibold">필수 사업비와 분류 근거</summary>
      <dl className="mt-2 grid gap-2 sm:grid-cols-3">{Object.entries(costs.categoryTotalsWon).map(([key, value]) =>
        <div className="rounded-lg bg-slate-100 p-2" key={key}><dt>{labels[key] ?? key}</dt><dd className="font-bold">{amount(value)}</dd></div>)}</dl>
      <p className="my-2 text-slate-600">이연 검토와 미분류 비용은 월별 지출에 계속 반영합니다. 필수 사업비의 금융 인정 범위는 약정 확인이 필요합니다.</p>
      <ul className="max-h-64 space-y-1 overflow-auto rounded-lg border border-slate-200 p-3">
        {costs.items.map((item, index) => <li key={index}>
          {labels[item.category] ?? item.category} · {item.label} · {amount(item.grossPaymentsWon)}
          {item.sourceLocator?.cell ? ` · ${item.sourceLocator.sheetName ?? ""}! ${item.sourceLocator.cell}` : ""}
        </li>)}
      </ul>
    </details> : null}
  </section>;
}
