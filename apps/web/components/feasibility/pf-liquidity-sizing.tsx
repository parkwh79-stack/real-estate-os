"use client";

import { useState } from "react";
import { apiBase, authHeaders } from "../../lib/auth-client";

type Stage = "bridge" | "main_pf";
type Mode = "replace_planned_pf" | "supplemental";
type Draft = {
  calculationRunId: string;
  inputSnapshot: { parentCalculationRunId: string; basisMode: Mode; stage: Stage };
  resultSnapshot: {
    sizing: {
      status: string; reason?: string; drawMonth: string | null; principalWon: number | null; minimumCashWon: number;
      firstShortfallMonth: string | null; minimumProjectedCashWon: number; firstUncoveredMonth: string | null;
      endingOutstandingPrincipalWon: number; maturityShortfallWon: number | null;
      monthly: { month: string; monthIndex?: number; sourceCell?: string; baseClosingCashWon: number; drawWon: number;
        interestWon: number; feeWon: number; principalRepaidWon: number; projectedClosingCashWon: number }[];
    };
    baseline: { recordedPlanMinCashWon: number; archivedPfDrawWon: number | null };
    termSheet: { title: string; rows: { label: string; value: string }[]; pendingClauses: string[]; notes: string[] };
  };
};
type SavedDraft = { calculationRunId: string; stage: Stage; createdAt?: string; drawMonth: string | null; principalWon: number | null };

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

export function PfLiquiditySizing({ projectId, runId, supportsReplacement }: {
  projectId: string; runId: string; supportsReplacement: boolean;
}) {
  const path = `${apiBase}/projects/${encodeURIComponent(projectId)}`;
  const [stage, setStage] = useState<Stage>("main_pf");
  const [mode, setMode] = useState<Mode>(supportsReplacement ? "replace_planned_pf" : "supplemental");
  const [floor, setFloor] = useState("0");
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

  async function loadOrCreate(savedId?: string) {
    setBusy(true);
    setError("");
    try {
      const result: Draft = savedId
        ? await jsonRequest(`${path}/calculation-runs/${encodeURIComponent(savedId)}`)
        : await jsonRequest(`${path}/pf-liquidity-sizing`, {
            anchorCalculationRunId: runId, stage, basisMode: mode, minimumCashWon: Number(floor),
            annualInterestRatePct: interest || null, upfrontFeeRatePct: fee || null,
            availableFromMonth: available || null, maturityMonth: maturity || null,
          });
      if (!result.calculationRunId || result.inputSnapshot.parentCalculationRunId !== runId || !result.resultSnapshot.termSheet) {
        throw Error("선택한 현금흐름과 연결된 초안을 확인할 수 없습니다.");
      }
      setDraft(result);
      if (!savedId) void refreshSaved();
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
  const result = data?.sizing;
  const lowest = result?.monthly.reduce((a, b) => b.projectedClosingCashWon < a.projectedClosingCashWon ? b : a);
  const baseLowest = result?.monthly.reduce((a, b) => b.baseClosingCashWon < a.baseClosingCashWon ? b : a);
  const period = (row: NonNullable<typeof lowest>) => row.monthIndex === undefined ? row.month : `M${row.monthIndex} · ${row.month}`;
  return <details id="pf-liquidity-sizing" className="scroll-mt-20 rounded-xl border border-slate-200 bg-white p-4 text-sm text-slate-800"
    onToggle={(event) => { if (event.currentTarget.open && !saved) void refreshSaved(); }}>
    <summary className="cursor-pointer text-base font-bold text-slate-950">PF 실행월·필요액 산정과 Term Sheet 초안</summary>
    <p className="mt-2 text-slate-600">저장된 월별 현금흐름에서 첫 부족월과 최소 필요액을 계산합니다. 입력한 대출조건은 분석 가정입니다.</p>
    {saved?.length ? <label className="mt-3 block max-w-xl font-semibold">저장 초안 다시 열기
      <select className={control} disabled={busy} value={draft?.calculationRunId ?? ""} onChange={(event) => {
        if (event.target.value) void loadOrCreate(event.target.value);
      }}><option value="">초안 선택</option>{saved.map((record) =>
        <option key={record.calculationRunId} value={record.calculationRunId}>
          {stageLabel[record.stage]} · {record.drawMonth ?? "인출월 미산정"} · {amount(record.principalWon)} · {record.calculationRunId.slice(-8)}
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
        <label>인출 가능 시작월<input className={control} type="month" value={available} onChange={(event) => setAvailable(event.target.value)} /></label>
        <label>가정 연 금리(%)<input className={control} type="number" min="0" max="100" step="any" placeholder="미입력" value={interest} onChange={(event) => setInterest(event.target.value)} /></label>
        <label>가정 선취수수료율(%)<input className={control} type="number" min="0" max="100" step="any" placeholder="미입력" value={fee} onChange={(event) => setFee(event.target.value)} /></label>
        <label>가정 만기월<input className={control} type="month" value={maturity} onChange={(event) => setMaturity(event.target.value)} /></label>
      </fieldset>
      <p className="text-slate-500">금리·수수료를 비우면 추가 금융비용을 제외해 검토합니다. 만기를 비우면 원금 상환 전의 자금 유지만 계산합니다.</p>
      <button type="submit" disabled={busy} className="rounded-md bg-blue-800 px-4 py-2 font-bold text-white disabled:opacity-50">
        {busy ? "조달 초안 확인 중…" : "계산하고 분석 초안 저장"}
      </button>
    </form>
    {error ? <p role="alert" className="mt-3 text-rose-800">{error}</p> : null}
    {draft && data && result && lowest && baseLowest ? <div className="mt-5 space-y-4 border-t border-slate-200 pt-4">
      <h3 className="text-lg font-bold">{data.termSheet.title}</h3>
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
        <button type="button" className={button} disabled={!!downloading} onClick={() => void download("xlsx")}>월별 수식 Excel</button>
        <button type="button" className={button} disabled={!!downloading} onClick={() => void download("pdf")}>초안 PDF</button>
        <button type="button" className={button} disabled={!!downloading} onClick={() => void download("docx")}>초안 Word</button>
      </div>
      <details><summary className="cursor-pointer font-semibold">거래조건서 미리보기</summary>
        <dl className="mt-2 divide-y divide-slate-100">{data.termSheet.rows.map((row) => <div key={row.label} className="grid gap-1 py-2 sm:grid-cols-2">
          <dt className="font-semibold">{row.label}</dt><dd>{row.value}</dd>
        </div>)}</dl>
        <ul className="list-disc space-y-1 pl-5">{[...data.termSheet.notes, ...data.termSheet.pendingClauses].map((note) => <li key={note}>{note}</li>)}</ul>
      </details>
      <details><summary className="cursor-pointer font-semibold">월별 인출·이자·상환과 잔액</summary>
        <div className="mt-2 max-h-96 overflow-auto" tabIndex={0} aria-label="월별 PF 조달 검토표">
          <table className="w-full whitespace-nowrap text-right tabular-nums">
            <thead className="bg-slate-100"><tr>{["기준월", "원본 잔액 셀", "적용 전", "인출", "이자·수수료", "상환", "적용 후"].map((label) =>
              <th key={label} scope="col" className="p-2">{label}</th>)}</tr></thead>
            <tbody>{result.monthly.map((row) => <tr key={row.month} className="border-b border-slate-100">
              <th scope="row" className="p-2 font-medium">{period(row)}</th>
              <td className="p-2">{row.sourceCell ?? "—"}</td>
              {[row.baseClosingCashWon, row.drawWon, row.interestWon + row.feeWon, row.principalRepaidWon, row.projectedClosingCashWon]
                .map((value, index) => <td key={index} className={`p-2 ${value < 0 ? "text-rose-800" : ""}`}>{amount(value)}</td>)}
            </tr>)}</tbody>
          </table>
        </div>
      </details>
    </div> : null}
  </details>;
}
