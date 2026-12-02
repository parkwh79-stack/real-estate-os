"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { apiBase, authHeaders } from "../../lib/auth-client";
import type { CalculationRunRecord } from "../../lib/project-client";
import { DatedFinancingFields } from "./dated-financing-fields";
import { modelReviewOptions, type Model } from "./model-review-options";
import { DrawConditionEditor, restoreDrawAssumptions, type DrawConditionSelection } from "./draw-condition-editor";
import { DrawConditionResults } from "./draw-condition-results";
import { PermitScheduleEditor, permitScheduleDraft, permitScheduleSelection,
  type PermitScheduleDraft, type PermitScheduleSelection } from "./permit-schedule-editor";
import { PermitScheduleResults, type PermitScheduleReview } from "./permit-schedule-results";

function money(value: unknown) {
  return typeof value === "number" && Number.isFinite(value)
    ? value.toLocaleString("ko-KR", { maximumFractionDigits: 0 }) + "원" : "—";
}

const refinanceLabels: Record<string, string> = {
  funded: "실행 가정 충족", funding_after_maturity: "만기 이후 실행 예정",
  limit_exceeded: "차환 한도 초과", insufficient_closing_funds: "만기 정산 재원 부족",
};

export function ModelReviewWorkspace({ projectId }: { projectId: string }) {
  const [model, setModel] = useState<Model>("dated_financing");
  const config = modelReviewOptions[model];
  const [assumptions, setAssumptions] = useState("");
  const [jsonMode, setJsonMode] = useState(false);
  const [drawConditionSelection, setDrawConditionSelection] = useState<DrawConditionSelection>({ bindings: [] });
  const [scheduleDraft, setScheduleDraft] = useState<PermitScheduleDraft | null>(null);
  const detailsRef = useRef<HTMLDetailsElement>(null);
  const [reason, setReason] = useState("");
  const [runs, setRuns] = useState<CalculationRunRecord[]>([]);
  const [historyChecked, setHistoryChecked] = useState(false);
  const [selected, setSelected] = useState("");
  const [savedCalculation, setSavedCalculation] = useState<{
    resultSnapshot: Record<string, unknown>;
    inputSnapshot?: Record<string, unknown>;
  } | null>(null);
  const result = savedCalculation?.resultSnapshot;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const endpoint = `${apiBase}/projects/${encodeURIComponent(projectId)}`;

  useEffect(() => {
    const details = detailsRef.current;
    if (details && window.location.hash === "#" + details.id) {
      details.open = true;
      details.scrollIntoView();
    }
  }, []);

  function changeModel(value: Model) {
    setModel(value);
    setJsonMode(false);
    setAssumptions("");
    setDrawConditionSelection({ bindings: [] });
    setScheduleDraft(null);
    setReason("");
    setRuns([]);
    setHistoryChecked(false);
    setSelected("");
    setSavedCalculation(null);
    setError("");
  }

  async function loadHistory() {
    setBusy(true);
    setError("");
    try {
      const response = await fetch(`${endpoint}/calculation-runs?engine_key=${model}&limit=5`, {
        cache: "no-store", headers: authHeaders("web"),
      });
      if (!response.ok) throw new Error("저장한 검토안을 불러오지 못했습니다.");
      const body = await response.json() as { records: CalculationRunRecord[] };
      setRuns(body.records);
      setHistoryChecked(true);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "조회에 실패했습니다.");
    } finally {
      setBusy(false);
    }
  }

  function reopen(runId: string) {
    const run = runs.find((row) => row.calculationRunId === runId);
    setSelected(runId);
    const snapshot = run?.inputSnapshot;
    setSavedCalculation(run?.resultSnapshot ? { resultSnapshot: run.resultSnapshot, inputSnapshot: snapshot } : null);
    const selection = snapshot?.drawConditionSelection as DrawConditionSelection | undefined;
    setDrawConditionSelection(Array.isArray(selection?.bindings) ? selection : { bindings: [] });
    const savedSchedule = snapshot?.permitScheduleSelection as PermitScheduleSelection | undefined;
    setScheduleDraft(savedSchedule ? permitScheduleDraft(savedSchedule) : null);
    const inputs = model === "dated_financing" ? restoreDrawAssumptions(snapshot) : snapshot?.assumptions;
    setAssumptions(inputs ? JSON.stringify(inputs, null, 2) : "");
    setReason(typeof run?.inputSnapshot?.reason === "string" ? run.inputSnapshot.reason : "");
  }

  async function calculate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError("");
    setSavedCalculation(null);
    setSelected("");
    try {
      if (model === "dated_financing" && !assumptions.trim()) {
        throw new Error("분석 기준일을 입력하고 대출을 추가해 주세요.");
      }
      let input: unknown;
      try { input = JSON.parse(assumptions); }
      catch { throw new Error("입력 자료의 JSON 형식을 확인해 주세요."); }
      if (!input || Array.isArray(input) || typeof input !== "object") {
        throw new Error("검토 입력은 하나의 JSON 객체로 입력해 주세요.");
      }
      const schedule = model === "dated_financing" && scheduleDraft ? permitScheduleSelection(scheduleDraft) : null;
      const response = await fetch(`${endpoint}/feasibility/model-review`, {
        method: "POST",
        headers: { ...authHeaders("web"), "Content-Type": "application/json" },
        body: JSON.stringify({ model, assumptions: input, reason: reason.trim(),
          ...(model === "dated_financing" && drawConditionSelection.bindings.length ? { drawConditionReview: drawConditionSelection } : {}),
          ...(schedule ? { permitScheduleReview: schedule } : {}),
        }),
      });
      const body = await response.json() as Record<string, unknown>;
      if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : "입력값과 분석 권한을 확인해 주세요.");
      setSelected(String(body.calculationRunId));
      setSavedCalculation({
        resultSnapshot: body,
        inputSnapshot: schedule ? { assumptions: input, permitScheduleSelection: schedule } : undefined,
      });
      setHistoryChecked(false);
      setRuns([]);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "계산을 완료하지 못했습니다.");
    } finally {
      setBusy(false);
    }
  }

  const summary = result?.summary as Record<string, unknown> | undefined;
  const rows = result?.[config.detailKey];
  const refinance = result?.refinance as Record<string, unknown> | undefined;
  const scheduleReview = result?.permitScheduleReview as PermitScheduleReview | undefined;
  return <details id="dated-financing-review" ref={detailsRef} className="scroll-mt-24 rounded-xl border border-re-border bg-re-surface p-5">
    <summary className="cursor-pointer font-bold">날짜별 금융과 임대·회수 검토</summary>
    <form onSubmit={(event) => void calculate(event)} className="mt-4 space-y-3">
      <fieldset disabled={busy} className="space-y-3">
        <label className="grid gap-1 text-sm font-semibold">검토 방식
          <select value={model} onChange={(event) => changeModel(event.target.value as Model)}
            className="rounded-lg border border-re-border bg-re-surface p-2">
            {(Object.keys(modelReviewOptions) as Model[]).map((key) => <option value={key} key={key}>{modelReviewOptions[key].label}</option>)}
          </select>
        </label>
        <p className="text-sm text-re-secondary">{config.description}</p>
        <button type="button" onClick={() => {
          setAssumptions(JSON.stringify(config.example, null, 2));
          setDrawConditionSelection({ bindings: [] });
          setScheduleDraft(null);
          setReason(""); setSavedCalculation(null); setSelected(""); setError("");
        }} className="rounded-lg border border-re-border px-3 py-2 text-sm font-semibold text-re-action">합성 예시 입력</button>
        {model === "dated_financing" && <div className="flex flex-wrap items-center gap-2">
          <button type="button" onClick={() => setJsonMode(!jsonMode)}
            className="rounded-lg border border-re-border px-3 py-2 text-sm font-semibold text-re-action">
            {jsonMode ? "입력 양식 사용" : "고급 JSON 입력"}
          </button>
          {!jsonMode && <p className="text-sm text-re-secondary">중도상환·이자 지급일·수수료는 고급 JSON 입력에서 편집할 수 있습니다.</p>}
        </div>}
        {model === "dated_financing" && !jsonMode
          ? <DatedFinancingFields value={assumptions} onChange={setAssumptions} />
          : <label className="grid gap-1 text-sm font-semibold">검토 입력 (JSON)
            {model === "dated_financing" && <span id="dated-financing-json-rate" aria-hidden="true" className="font-normal text-re-secondary">고급 JSON에서 연 금리 5%는 0.05로 입력합니다.</span>}
            <textarea aria-describedby={model === "dated_financing" ? "dated-financing-json-rate" : undefined} className="min-h-48 rounded-lg border border-re-border bg-re-surface p-3 font-mono text-xs"
              spellCheck={false} value={assumptions} onChange={(event) => setAssumptions(event.target.value)} maxLength={240_000}
              required placeholder="예시를 불러오거나 검토할 입력을 붙여넣으세요." />
          </label>}
        {model === "dated_financing" && <>
          <DrawConditionEditor projectId={projectId} endpoint={endpoint} assumptions={assumptions}
            selection={drawConditionSelection} onChange={setDrawConditionSelection} />
          <PermitScheduleEditor projectId={projectId} endpoint={endpoint} assumptions={assumptions}
            draft={scheduleDraft} onChange={setScheduleDraft} />
        </>}
        <label className="grid gap-1 text-sm font-semibold">입력 근거와 검토 사유
          <input className="rounded-lg border border-re-border bg-re-surface p-2" type="text" value={reason}
            onChange={(event) => setReason(event.target.value)} maxLength={1000} required />
        </label>
        <div className="flex flex-wrap items-center gap-2">
          <button type="submit" className="rounded-lg bg-re-action px-3 py-2 text-sm font-semibold text-re-on-action disabled:opacity-50"
            disabled={!reason.trim()}>{busy ? "처리 중" : "분석안 계산·저장"}</button>
          <button type="button" onClick={() => void loadHistory()}
            className="rounded-lg border border-re-border px-3 py-2 text-sm font-semibold">저장한 검토안 보기</button>
        </div>
        {runs.length ? <label className="grid gap-1 text-sm font-semibold">저장한 검토안
          <select className="rounded-lg border border-re-border bg-re-surface p-2" value={runs.some((run) => run.calculationRunId === selected) ? selected : ""}
            onChange={(event) => reopen(event.target.value)}>
            <option value="">검토안을 선택하세요</option>
            {runs.map((run) => <option key={run.calculationRunId} value={run.calculationRunId}>
              {typeof run.inputSnapshot?.reason === "string" ? run.inputSnapshot.reason : config.label} · {run.createdAt ? new Date(run.createdAt).toLocaleString("ko-KR") : run.calculationRunId}
            </option>)}
          </select>
        </label> : historyChecked && <p className="text-sm text-re-secondary">저장한 검토안이 없습니다.</p>}
      </fieldset>
    </form>
    {error && <p role="alert" className="mt-3 text-sm text-re-danger">{error}</p>}
    {result && <section aria-label="저장된 분석 결과" className="mt-4 space-y-3">
      <p className="text-sm font-bold">저장된 분석 결과 <span className="font-normal text-re-secondary">· 검토용</span></p>
      {scheduleReview && <>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
          <span className="break-all text-re-secondary">계산 기록 {selected}</span>
          <Link className="font-semibold text-re-action underline"
            href={`/project/${encodeURIComponent(projectId)}/report?permitRunId=${encodeURIComponent(selected)}#pf-calculation-basis`}>
            PF 초안에서 이 계산 연결하기
          </Link>
        </div>
        <PermitScheduleResults projectId={projectId} review={scheduleReview} inputSnapshot={savedCalculation?.inputSnapshot} money={money} />
        <h3 className="text-sm font-bold">기준안의 금융 내역</h3>
      </>}
      {result.status === "partial" && <p className="text-sm text-re-danger">만기 미상환분의 추가 이자·비용을 입력하면 매각 정산과 배분을 계산할 수 있습니다.</p>}
      {model === "dated_financing" && Number(summary?.maturitiesPending) > 0 &&
        <p className="text-sm text-re-secondary">기준일 이후 만기가 {Number(summary?.maturitiesPending)}건 남았습니다.</p>}
      {refinance && <p className="text-sm">차환 검토 한도 {money(refinance.sizingLimit)} · 순유입 {money(refinance.netProceeds)}
        {" · "}{refinanceLabels[String(refinance.status)] ?? "조건 확인"}
      </p>}
      <dl className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
        {config.metrics.map(([key, label]) => <div key={key} className="rounded-lg border border-re-border p-3">
          <dt className="text-sm text-re-secondary">{label}</dt><dd className="mt-1 font-bold">{money(summary?.[key])}</dd>
        </div>)}
      </dl>
      {Array.isArray(rows) && rows.length > 0 && <div className="overflow-x-auto">
        <table className="w-full text-left text-sm">
          <thead><tr className="border-b border-re-border">
            {config.detailColumns.map(([key, label]) => <th key={key} scope="col" className="p-2">{label}</th>)}
          </tr></thead>
          <tbody>{(rows as Record<string, unknown>[]).map((row, index) => <tr key={index} className="border-b border-re-border">
            {config.detailColumns.map(([key, , numeric]) => <td key={key} className="whitespace-nowrap p-2">
              {numeric ? money(row[key]) : String(row[key] ?? "—")}
            </td>)}
          </tr>)}</tbody>
        </table>
      </div>}
      {model === "dated_financing" && <DrawConditionResults projectId={projectId} result={result} money={money} />}
      <details className="text-sm"><summary className="cursor-pointer font-semibold">계산 내역</summary>
        <pre className="mt-2 max-h-80 overflow-auto rounded-lg bg-re-subtle p-3 text-xs">{JSON.stringify(result, null, 2)}</pre>
      </details>
    </section>}
  </details>;
}
