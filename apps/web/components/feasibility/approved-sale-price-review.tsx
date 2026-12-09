import Link from "next/link";
import { useEffect, useState, type FormEvent } from "react";
import { apiBase, authHeaders } from "../../lib/auth-client";
import type { CashflowResult } from "../../lib/project-client";
import type { ApprovedPriceSource, ApprovedProduct, SavedApprovedSalePriceSelection } from "../../lib/approved-sale-price-selection";

type Document = { archiveId: string; fileName: string };
type BasisRun = {
  calculationRunId: string;
  financialInputHash: string;
  createdAt: string;
  baseMonth: string;
  lastMonthIndex: number;
  basisKind?: "captured_workbook";
  products: ApprovedProduct[];
};
type SelectionOptions = {
  documents: Document[];
  basisRuns: BasisRun[];
  basisUnavailableReason: "no_saved_calculation" | "calendar_month_unconfirmed" | "housing_breakdown_unconfirmed" | "basis_input_unavailable" | null;
};

const FIELD = "w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-sm text-slate-950";
const BUTTON = "rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-semibold text-slate-900 disabled:opacity-40";
const INITIAL_ROWS = [0];
const COLLECTIONS = [["contractKrw", "계약금"], ["interimKrw", "중도금"], ["balanceKrw", "잔금"]] as const;

function won(amount: number) {
  return amount.toLocaleString("ko-KR", { maximumFractionDigits: 0 }) + "원";
}

async function readBody(response: Response, fallback: string) {
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = body.detail;
    throw new Error(typeof detail === "string" ? detail
      : Array.isArray(detail) && typeof detail[0]?.msg === "string" ? detail[0].msg.replace(/^Value error, /, "") : fallback);
  }
  return body;
}

function EvidenceRef({ projectId, source }: { projectId: string; source: ApprovedPriceSource }) {
  return <><Link className="text-blue-700 underline"
    href={"/project/" + encodeURIComponent(projectId) + "/documents/review?archiveId=" + encodeURIComponent(source.archiveId)}>{source.fileName}</Link>
    {" · "}{source.location}</>;
}

export function ApprovedPriceSummary({ selection, projectId }: {
  projectId: string; selection: SavedApprovedSalePriceSelection;
}) {
  return <div className="space-y-2 rounded-lg border border-blue-100 bg-blue-50 p-3 text-sm text-slate-800">
    <p className="font-semibold text-slate-950">{selection.basisKind === "captured_workbook" ? "영업 현금수입" : "전체 사업 매출"} {won(selection.baselineTotalRevenueKrw)} → {won(selection.approvedScenarioTotalRevenueKrw)}</p>
    {selection.capturedWorkbookOverlay ? <>
      <p>공동주택 수금 {won(selection.capturedWorkbookOverlay.baselineHousingReceiptsKrw)} → {won(selection.capturedWorkbookOverlay.reviewedHousingReceiptsKrw)}</p>
      <p>확인한 공동주택 수금을 반영했습니다. 원본의 옵션·상가·공공 매각 수입과 금융 거래를 유지합니다.</p>
    </> : null}
    <p>매출 차이 {won(selection.changeKrw)} · 월차 기준 {selection.baseMonth}</p>
    <ul className="space-y-2">{selection.products.map((row) => <li key={row.productId}>
      <p className="font-semibold">{row.housingType} · {row.unitCount.toLocaleString("ko-KR")}세대 × {won(row.approvedUnitPriceKrw)} = {won(row.approvedRevenueKrw)}</p>
      {row.sourceHousingType ? <p>원본 주택형 {row.sourceHousingType}</p> : null}
      <p>분양가 <EvidenceRef projectId={projectId} source={row.priceSourceLocator} /></p>
      <p>수금계획 <EvidenceRef projectId={projectId} source={row.collectionSourceLocator} /></p>
      <ul className="mt-1 list-inside list-disc">{row.collections.map((month) => <li key={month.monthIndex}>
        M{month.monthIndex} · 계약 {won(month.contractKrw)} · 중도 {won(month.interimKrw)} · 잔금 {won(month.balanceKrw)}
      </li>)}</ul>
    </li>)}</ul>
  </div>;
}

export function ApprovedSalePriceReview({ projectId, cashflow, onSaved }: {
  projectId: string;
  cashflow: CashflowResult | null;
  onSaved: (runId: string) => Promise<void>;
}) {
  const [opened, setOpened] = useState(false);
  const [error, setError] = useState("");
  const [options, setOptions] = useState<SelectionOptions>();
  const [attempt, setAttempt] = useState(0);
  const [basisId, setBasisId] = useState("");
  const endpoint = apiBase + "/projects/" + encodeURIComponent(projectId) + "/approved-sale-price-adoption";
  const saved = cashflow?.inputSnapshot?.approvedSalePriceSelection as SavedApprovedSalePriceSelection | undefined;

  useEffect(() => {
    if (!opened) return;
    const controller = new AbortController();
    void fetch(endpoint, { cache: "no-store", headers: authHeaders("web"), signal: controller.signal })
      .then((response) => readBody(response, "분양가 반영 자료를 불러오지 못했습니다."))
      .then((body) => { if (!controller.signal.aborted) setOptions(body); })
      .catch((caught: unknown) => { if (!controller.signal.aborted) setError(caught instanceof Error ? caught.message : "자료 조회에 실패했습니다."); });
    return () => controller.abort();
  }, [attempt, endpoint, opened]);

  const bases = options?.basisRuns ?? [];
  const basis = bases.find((run) => run.calculationRunId === basisId)
    ?? bases.find((run) => run.calculationRunId === cashflow?.runId) ?? bases[0];

  return <details id="approved-sale-price" className="rounded-xl border border-slate-200 bg-white px-5 py-4 shadow-sm"
    onToggle={(event) => { if (event.currentTarget.open) setOpened(true); }}>
    <summary className="cursor-pointer font-bold text-slate-950">승인 분양가·수금계획 반영
      {saved ? <span className="ml-2 text-sm font-medium text-blue-700">선택한 실행에 반영</span> : null}
    </summary>
    <div className="mt-3 space-y-3">
      {saved ? <>
        <ApprovedPriceSummary selection={saved} projectId={projectId} />
        {cashflow?.runId ? <a className="inline-block text-sm font-semibold text-blue-700 underline" download
          href={"/api/projects/" + encodeURIComponent(projectId) + "/cashflow/export?scope=" + (saved.basisKind === "captured_workbook" ? "editable_cashflow" : "monthly_cashflow") + "&anchorCalculationRunId=" + encodeURIComponent(cashflow.runId)}>
          선택한 계산의 검토용 Excel
        </a> : null}
      </> : null}
      {error ? <p role="alert" className="text-sm text-rose-700">{error}{" "}
        <button type="button" className="underline" onClick={() => { setError(""); setAttempt((n) => n + 1); }}>다시 조회</button>
      </p> : !options ? <p role="status" className="text-sm text-slate-600">기준 계산과 보관 원본을 불러오는 중…</p> : null}
      {options && !basis ? <p className="text-sm text-slate-700">
        {options.basisUnavailableReason === "no_saved_calculation" ? "저장된 월별 기준 계산을 먼저 준비하세요."
          : options.basisUnavailableReason === "calendar_month_unconfirmed" ? "달력과 연결된 기준월(M0)을 먼저 확인하세요."
          : "주택형·세대수·면적과 상품별 수금 계획이 연결된 기준 계산을 준비하세요."}{" "}
        <Link className="text-blue-700 underline" href={"/project/" + encodeURIComponent(projectId) + "/cashflow"}>월별 현금흐름 열기</Link>
      </p> : null}
      {options ? <p className="text-sm text-slate-600">모집공고의 공급금액과 납부 일정이 적힌 보관 원본을 사용하세요.</p> : null}
      {options && !options.documents.length ? <p className="text-sm text-slate-700">
        입주자모집 승인 또는 공고와 수금계획 원본을 이 프로젝트에 보관해 주세요.{" "}
        <Link className="text-blue-700 underline" href={"/project/" + encodeURIComponent(projectId) + "/input-package"}>자료 입력</Link>
      </p> : null}
      {basis && options?.documents.length ? <>
        <label className="block max-w-lg text-sm font-medium text-slate-800">분양가 반영 기준 계산
          <select className={FIELD} value={basis.calculationRunId} onChange={(event) => setBasisId(event.target.value)}>
            {bases.map((run) => <option key={run.calculationRunId} value={run.calculationRunId}>
              {run.createdAt ? new Date(run.createdAt).toLocaleString("ko-KR") + " · " : ""}{run.basisKind === "captured_workbook" ? "보관 원본 · " : ""}{run.products.length}개 주택형 · {run.calculationRunId.slice(-8)}
            </option>)}
          </select>
        </label>
        <AdoptionForm key={basis.calculationRunId} endpoint={endpoint} projectId={projectId} basis={basis}
          documents={options.documents} onSaved={async (runId) => { await onSaved(runId); setAttempt((n) => n + 1); }} />
      </> : null}
    </div>
  </details>;
}

function AdoptionForm({ endpoint, projectId, basis, documents, onSaved }: {
  endpoint: string; projectId: string; basis: BasisRun; documents: Document[]; onSaved: (runId: string) => Promise<void>;
}) {
  const [rows, setRows] = useState(() => Object.fromEntries(basis.products.map((row) => [row.productId, INITIAL_ROWS])));
  const [nextRow, setNextRow] = useState(1);
  const [preview, setPreview] = useState<SavedApprovedSalePriceSelection>();
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ error: boolean; text: string }>();

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const save = (event.nativeEvent as SubmitEvent).submitter?.getAttribute("value") === "calculate";
    if (busy || (save && !preview)) return;
    const form = new FormData(event.currentTarget);
    const products = basis.products.map((product) => {
      const id = product.productId;
      return {
        productId: id,
        housingType: String(form.get(id + "-housing-type") ?? "").trim(),
        unitCount: Number(form.get(id + "-unit-count")),
        contractAreaPy: Number(form.get(id + "-contract-area")),
        approvedUnitPriceKrw: Number(form.get(id + "-price")),
        priceEvidence: { archiveId: String(form.get(id + "-price-archive")), location: String(form.get(id + "-price-location")).trim() },
        collectionEvidence: { archiveId: String(form.get(id + "-collection-archive")), location: String(form.get(id + "-collection-location")).trim() },
        collections: (rows[id] ?? INITIAL_ROWS).map((row) => ({
          monthIndex: Number(form.get(id + "-" + row + "-month")),
          contractKrw: Number(form.get(id + "-" + row + "-contractKrw")),
          interimKrw: Number(form.get(id + "-" + row + "-interimKrw")),
          balanceKrw: Number(form.get(id + "-" + row + "-balanceKrw")),
        })),
      };
    });
    setBusy(true);
    setMessage(undefined);
    try {
      const response = await fetch(endpoint + (save ? "/calculate" : "/preview"), {
        method: "POST", headers: { "Content-Type": "application/json", ...authHeaders("web") },
        body: JSON.stringify({ baseCalculationRunId: basis.calculationRunId, expectedFinancialInputHash: basis.financialInputHash,
          confirmedApprovedEvidence: form.has("confirmedApprovedEvidence"), products }),
      });
      const result = await readBody(response, "분양가·수금계획을 검토하지 못했습니다.");
      if (!result.approvedSalePriceSelection) throw new Error("서버의 대사 결과를 확인하지 못했습니다.");
      setPreview(result.approvedSalePriceSelection);
      if (save) {
        if (typeof result.calculationRunId !== "string") throw new Error("저장된 계산 실행을 확인하지 못했습니다.");
        await onSaved(result.calculationRunId);
        setMessage({ error: false, text: "분양가와 수금계획을 별도 월별 계산으로 저장했습니다." });
      }
    } catch (caught) {
      setPreview(undefined);
      setMessage({ error: true, text: caught instanceof Error ? caught.message : "검토 요청에 실패했습니다." });
    } finally {
      setBusy(false);
    }
  }

  return <form onSubmit={(event) => void submit(event)} onChange={() => { setPreview(undefined); setMessage(undefined); }} className="space-y-4">
    <p className="text-sm text-slate-600">공고 원본에 적힌 주택형·세대수·계약면적을 입력하면 기준 계산과 대조합니다. 월별 계약금·중도금·잔금의 합은 해당 주택형의 전체 승인 분양수입과 일치해야 합니다. M0는 {basis.baseMonth}입니다.</p>
    {basis.basisKind === "captured_workbook" ? <p className="rounded-lg bg-slate-50 p-3 text-sm text-slate-700">
      주택형마다 공고의 명칭과 근거 위치를 연결하세요. 보관 원본에 합계로 저장된 공동주택 수금만 변경합니다.
    </p> : null}
    {basis.products.map((product) => <fieldset key={product.productId} disabled={busy} className="space-y-3 rounded-lg border border-slate-200 p-3">
      <legend className="px-1 text-sm font-bold">{product.housingType} · {product.unitCount.toLocaleString("ko-KR")}세대 · 계약면적 {Number.isInteger(product.contractAreaPy) ? "" : "약 "}{product.contractAreaPy.toLocaleString("ko-KR", { maximumFractionDigits: 0 })}평</legend>
      <div className="grid gap-2 text-sm sm:grid-cols-2 lg:grid-cols-3">
        <label>공고 주택형<input className={FIELD} name={product.productId + "-housing-type"} placeholder={product.housingType} maxLength={200} required /></label>
        <label>공고 분양 세대수<input className={FIELD} name={product.productId + "-unit-count"} placeholder={String(product.unitCount)} type="number" min="1" step="1" required /></label>
        <label>공고 계약면적 (평)<input className={FIELD} name={product.productId + "-contract-area"} placeholder={String(product.contractAreaPy)} type="number" min="0" step="any" required /></label>
        <label>승인 분양가 (세대당 원)<input className={FIELD} name={product.productId + "-price"} type="number" min="1" step="1" required /></label>
        {([["price", "승인 분양가"], ["collection", "수금계획"]] as const).map(([key, label]) => (
          <div className="contents" key={key}>
            <label>{label} 원본<select className={FIELD} name={product.productId + "-" + key + "-archive"} required>
              <option value="">보관 원본 선택</option>
              {documents.map((doc) => <option key={doc.archiveId} value={doc.archiveId}>{doc.fileName}</option>)}
            </select></label>
            <label>{label} 위치<input className={FIELD} name={product.productId + "-" + key + "-location"} maxLength={200} required /></label>
          </div>
        ))}
      </div>
      {(rows[product.productId] ?? INITIAL_ROWS).map((row, index) => <div key={row} className="grid gap-2 rounded bg-slate-50 p-2 text-sm sm:grid-cols-2 lg:grid-cols-5">
        <label>수금 월차 (M0~M{basis.lastMonthIndex})<input className={FIELD} name={product.productId + "-" + row + "-month"} required
          type="number" min="0" max={basis.lastMonthIndex} step="1" /></label>
        {COLLECTIONS.map(([key, label]) => <label key={key}>{label} (원)
          <input className={FIELD} name={product.productId + "-" + row + "-" + key} type="number" min="0" step="1" defaultValue="0" required />
        </label>)}
        <button className={BUTTON} type="button" disabled={(rows[product.productId] ?? INITIAL_ROWS).length <= 1} aria-label={index + 1 + "번째 월차 삭제"} onClick={() => {
          setRows((current) => ({ ...current, [product.productId]: (current[product.productId] ?? INITIAL_ROWS).filter((value) => value !== row) }));
          setPreview(undefined);
        }}>삭제</button>
      </div>)}
      <button type="button" className={BUTTON} disabled={(rows[product.productId] ?? INITIAL_ROWS).length >= basis.lastMonthIndex + 1} onClick={() => {
        setRows((current) => ({ ...current, [product.productId]: [...(current[product.productId] ?? INITIAL_ROWS), nextRow] }));
        setNextRow(nextRow + 1);
        setPreview(undefined);
      }}>수금 월차 추가</button>
    </fieldset>)}
    <label className="flex items-start gap-2 text-sm text-slate-800"><input type="checkbox" name="confirmedApprovedEvidence" required disabled={busy} />
      보관한 승인·공고 원본과 수금계획에서 주택형, 세대수, 면적, 분양가 범위를 대조했습니다.
    </label>
    <div className="flex flex-wrap gap-2">
      <button className={BUTTON} type="submit" value="preview" disabled={busy}>분양가·수금계획 대사</button>
      <button className="rounded-lg bg-slate-950 px-3 py-2 text-sm font-bold text-white disabled:opacity-40" type="submit" value="calculate" disabled={!preview || busy}>분양가·수금계획 반영·저장</button>
    </div>
    {message ? <p role={message.error ? "alert" : "status"} className={message.error ? "text-sm text-rose-700" : "text-sm text-emerald-800"}>{message.text}</p> : null}
    {preview ? <ApprovedPriceSummary selection={preview} projectId={projectId} /> : null}
  </form>;
}
