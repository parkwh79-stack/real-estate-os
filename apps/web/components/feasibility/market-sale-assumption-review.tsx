import Link from "next/link";
import { useEffect, useState, type FormEvent } from "react";
import { apiBase, authHeaders } from "../../lib/auth-client";
import type { ApprovedProduct, CollectionMonth } from "../../lib/approved-sale-price-selection";
import type { CashflowResult } from "../../lib/project-client";

type ComparableKind = "official_presale_offer" | "presale_contract" | "trade";
type ScenarioInput = {
  plannedRecruitmentDate: string;
  housingType: string;
  unitCount: number;
  contractAreaPy: number;
  comparableKind: ComparableKind;
  priceIncludesVat: boolean;
  includedItems: string[];
};
export type RecruitmentReadiness = {
  message: string;
  status: string;
  missingEvidence: { key: string; label: string }[];
  scenario?: { beforeDocumentedStart: boolean | null } | null;
};
type MarketPreview = ScenarioInput & {
  status: "comparable_basis_available" | "insufficient_comparables";
  marketObservedAsOf: string;
  unitPriceKrw: number | null;
  grossSaleRevenueKrw: number | null;
  marketBasisHash: string | null;
  calculationBlockReason?: string | null;
  calculationBlockMessage?: string | null;
  comparableBasis: {
    count: number;
    medianPerPy: number | null;
    cases: { name: string; sourceName: string; sourceLocator: { archiveId: string; pageNumber?: number; sheetName?: string; cellReference?: string }; reviewRecordKey: string; baseDate: string; pricePerPy: number }[];
  };
  recruitmentReadiness?: RecruitmentReadiness;
};
export type SavedMarketAssumption = MarketPreview & {
  schemaVersion: "realytics-market-sale-assumption-v1";
  baseMonth: string;
  baselineTotalRevenueKrw: number;
  scenarioTotalRevenueKrw: number;
  changeKrw: number;
  collections: CollectionMonth[];
};
type BasisRun = { calculationRunId: string; basisKind?: "captured_workbook"; financialInputHash: string; baseMonth: string; lastMonthIndex: number; products: ApprovedProduct[] };

const FIELD = "w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-sm text-slate-900";
const BUTTON = "rounded-lg bg-blue-700 px-3 py-2 text-sm font-semibold text-white hover:bg-blue-800 disabled:opacity-50";
const KINDS = { official_presale_offer: "공식 모집공고", presale_contract: "분양 계약", trade: "신고 실거래" };
const SHARE_FIELDS = [["contractBps", "계약금"], ["interimBps", "중도금"], ["balanceBps", "잔금"]] as const;
const won = (value: number) => value.toLocaleString("ko-KR", { maximumFractionDigits: 0 }) + "원";

async function readResponse(response: Response, fallback: string) {
  const body = await response.json().catch(() => ({}));
  if (response.ok) return body;
  const detail = body.detail;
  throw new Error(typeof detail === "string" ? detail
    : Array.isArray(detail) && typeof detail[0]?.msg === "string" ? detail[0].msg.replace(/^Value error, /, "") : fallback);
}

export function RecruitmentEvidenceSummary({ readiness }: { readiness: RecruitmentReadiness }) {
  return <div className="space-y-1 rounded-lg border border-slate-200 bg-slate-50 p-3 text-sm text-slate-700">
    <p className="font-semibold text-slate-950">착공·입주자모집 근거</p>
    <p>{readiness.message}</p>
    {readiness.scenario?.beforeDocumentedStart && <p className="font-semibold text-amber-800">가정한 모집일이 확인된 착공일보다 앞섭니다.</p>}
    {readiness.missingEvidence.length > 0 && <p>보완 자료 · {readiness.missingEvidence.map((item) => item.label).join(" · ")}</p>}
  </div>;
}

export function MarketAssumptionSummary({ projectId, assumption }: { projectId: string; assumption: MarketPreview | SavedMarketAssumption }) {
  return <div className="space-y-2 rounded-lg border border-blue-100 bg-blue-50 p-3 text-sm text-slate-800">
    <p className="font-semibold text-blue-950">분석용 시나리오 · {assumption.housingType} {assumption.unitCount.toLocaleString("ko-KR")}세대</p>
    <p>가정 모집일 {assumption.plannedRecruitmentDate} · 비교자료 조회 기준일 {assumption.marketObservedAsOf} · {KINDS[assumption.comparableKind]}</p>
    {assumption.unitPriceKrw !== null && assumption.grossSaleRevenueKrw !== null
      ? <p>{assumption.comparableBasis.count}건 기준 · 세대당 {won(assumption.unitPriceKrw)} · 해당 주택형 예상 매출 {won(assumption.grossSaleRevenueKrw)}</p>
      : <p>조건이 일치하는 검토 완료 비교사례가 부족합니다. 예상 분양가는 미확인입니다.</p>}
    {assumption.comparableBasis.cases.length > 0 && <details>
      <summary className="cursor-pointer font-medium">비교사례와 근거 보기</summary>
      <ul className="mt-2 space-y-1">
        {assumption.comparableBasis.cases.map((item) => <li key={item.reviewRecordKey}>
          {item.name} · {item.baseDate} · 평당 {won(item.pricePerPy)}{" · "}
          <Link className="text-blue-700 underline" href={"/project/" + encodeURIComponent(projectId) + "/documents/review?archiveId=" + encodeURIComponent(item.sourceLocator.archiveId)}>{item.sourceName}</Link>
          {" · "}{item.sourceLocator.pageNumber ? item.sourceLocator.pageNumber + "쪽" : [item.sourceLocator.sheetName, item.sourceLocator.cellReference].filter(Boolean).join(" ")}
        </li>)}
      </ul>
    </details>}
    {"collections" in assumption && <>
      <p>사업 전체 예상 매출 {won(assumption.baselineTotalRevenueKrw)} → {won(assumption.scenarioTotalRevenueKrw)} · 기준월 {assumption.baseMonth}</p>
      <ul className="list-inside list-disc">
        {assumption.collections.map((row) => <li key={row.monthIndex}>
          M{row.monthIndex} · 계약 {won(row.contractKrw)} · 중도 {won(row.interimKrw)} · 잔금 {won(row.balanceKrw)}
        </li>)}
      </ul>
    </>}
    {assumption.calculationBlockMessage && <p className="text-amber-800">{assumption.calculationBlockMessage}</p>}
    {assumption.recruitmentReadiness && <RecruitmentEvidenceSummary readiness={assumption.recruitmentReadiness} />}
  </div>;
}

export function MarketSaleAssumptionReview({ projectId, cashflow, onSaved }: {
  projectId: string;
  cashflow: CashflowResult | null;
  onSaved: (runId: string) => Promise<void>;
}) {
  const [opened, setOpened] = useState(false);
  const [basisRuns, setBasisRuns] = useState<BasisRun[]>();
  const [basisLoadFailed, setBasisLoadFailed] = useState(false);
  const [basisId, setBasisId] = useState("");
  const [productId, setProductId] = useState("");
  const [preview, setPreview] = useState<MarketPreview>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const project = "/project/" + encodeURIComponent(projectId);
  const endpoint = apiBase + "/projects/" + encodeURIComponent(projectId);
  const marketEndpoint = endpoint + "/market-sale-assumption";
  const saved = cashflow?.inputSnapshot?.marketSaleAssumption as SavedMarketAssumption | undefined;

  useEffect(() => {
    if (!opened) return;
    const controller = new AbortController();
    void fetch(endpoint + "/approved-sale-price-adoption", { headers: authHeaders("web"), signal: controller.signal, cache: "no-store" })
      .then((response) => readResponse(response, "기준 계산을 불러오지 못했습니다."))
      .then((body: { basisRuns: BasisRun[] }) => {
        if (!controller.signal.aborted) setBasisRuns(body.basisRuns.filter((basis) => basis.basisKind !== "captured_workbook"));
      })
      .catch(() => { if (!controller.signal.aborted) setBasisLoadFailed(true); });
    return () => controller.abort();
  }, [endpoint, opened]);

  const basis = basisRuns?.find((run) => run.calculationRunId === basisId);
  const product = basis?.products.find((item) => item.productId === productId);
  async function previewScenario(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setError("");
    setPreview(undefined);
    setBusy(true);
    try {
      const response = await fetch(marketEndpoint + "/preview", {
        method: "POST", headers: { "Content-Type": "application/json", ...authHeaders("web") },
        body: JSON.stringify({
          plannedRecruitmentDate: String(form.get("recruitment")),
          housingType: product?.housingType ?? String(form.get("housingType")).trim(),
          unitCount: product?.unitCount ?? Number(form.get("units")),
          contractAreaPy: product?.contractAreaPy ?? Number(form.get("area")),
          comparableKind: String(form.get("comparableKind")),
          priceIncludesVat: form.get("vat") === "included",
          includedItems: String(form.get("includedItems") ?? "").split(",").map((item) => item.trim()).filter(Boolean),
        }),
      });
      const body = await readResponse(response, "분양가 가정을 조회하지 못했습니다.");
      setPreview(body);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "분양가 가정을 조회하지 못했습니다.");
    } finally {
      setBusy(false);
    }
  }

  async function calculate(collections: { monthIndex: number; contractBps: number; interimBps: number; balanceBps: number }[]) {
    if (!preview?.marketBasisHash || !basis || !product) return;
    const { plannedRecruitmentDate, housingType, unitCount, contractAreaPy, comparableKind, priceIncludesVat, includedItems } = preview;
    setBusy(true);
    setError("");
    try {
      const response = await fetch(marketEndpoint + "/calculate", {
        method: "POST", headers: { "Content-Type": "application/json", ...authHeaders("web") },
        body: JSON.stringify({
          plannedRecruitmentDate, housingType, unitCount, contractAreaPy, comparableKind, priceIncludesVat, includedItems,
          baseCalculationRunId: basis.calculationRunId, expectedFinancialInputHash: basis.financialInputHash, productId: product.productId,
          expectedMarketBasisHash: preview.marketBasisHash, collections,
        }),
      });
      const body = await readResponse(response, "분양 시나리오를 계산하지 못했습니다.");
      if (typeof body.calculationRunId !== "string") throw new Error("저장된 계산을 확인하지 못했습니다.");
      await onSaved(body.calculationRunId);
      setPreview(undefined);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "분양 시나리오를 계산하지 못했습니다.");
    } finally {
      setBusy(false);
    }
  }

  return <details id="market-sale-assumption" className="rounded-xl border border-slate-200 bg-white px-5 py-4 shadow-sm"
    onToggle={(event) => { if (event.currentTarget.open) setOpened(true); }}>
    <summary className="cursor-pointer font-bold text-slate-950">인근 사례로 분양 시나리오 검토
      {saved && <span className="ml-2 text-sm font-medium text-blue-700">선택한 실행에 반영</span>}
    </summary>
    <div className="mt-3 space-y-4">
      {saved && <MarketAssumptionSummary projectId={projectId} assumption={saved} />}
      {saved && cashflow?.runId && <a download className="text-sm font-semibold text-blue-700 underline"
        href={"/api/projects/" + encodeURIComponent(projectId) + "/cashflow/export?scope=monthly_cashflow&anchorCalculationRunId=" + encodeURIComponent(cashflow.runId)}>이 시나리오의 월별 검토 Excel</a>}
      <p className="text-sm text-slate-700">착공·입주자모집 근거가 부족하면 모집일과 수금비율을 가정할 수 있습니다. 세대당 예상가는 같은 면적·가격 기준의 검토 완료 인근 사례로 산정합니다.</p>
      <form onSubmit={(event) => void previewScenario(event)} onChange={() => { setPreview(undefined); setError(""); }}>
        <fieldset disabled={busy} className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {basisRuns?.length ? <label className="text-sm">월별 기준 계산
            <select className={FIELD} value={basisId} onChange={(event) => { setBasisId(event.target.value); setProductId(""); }}>
              <option value="">가격만 검토</option>
              {basisRuns.map((run) => <option key={run.calculationRunId} value={run.calculationRunId}>{run.baseMonth} · {run.calculationRunId.slice(-8)}</option>)}
            </select>
          </label> : null}
          {basis ? <label className="text-sm">비교할 주택형
            <select className={FIELD} required value={productId} onChange={(event) => setProductId(event.target.value)}>
              <option value="">주택형 선택</option>
              {basis.products.map((item) => <option key={item.productId} value={item.productId}>{item.housingType} · {item.unitCount}세대</option>)}
            </select>
          </label> : <>
            <label className="text-sm">비교할 주택형<input required maxLength={80} className={FIELD} name="housingType" /></label>
            <label className="text-sm">분양 세대수<input required min={1} step={1} type="number" className={FIELD} name="units" /></label>
            <label className="text-sm">세대당 계약면적(평)<input required min={0.0001} step="any" type="number" className={FIELD} name="area" /></label>
          </>}
          <label className="text-sm">가정 입주자모집일<input required type="date" className={FIELD} name="recruitment" /></label>
          <label className="text-sm">비교자료 종류<select className={FIELD} name="comparableKind">
            {Object.entries(KINDS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select></label>
          <label className="text-sm">부가세 기준<select className={FIELD} name="vat">
            <option value="included">포함</option><option value="excluded">제외</option>
          </select></label>
          <label className="text-sm">가격에 포함된 항목<input className={FIELD} name="includedItems" placeholder="예시 · 발코니 확장, 옵션" /></label>
          <button className={BUTTON + " self-end"} type="submit">예상 분양가 확인</button>
        </fieldset>
      </form>
      {basisLoadFailed && <p className="text-sm text-slate-700">기준 계산을 조회하지 못했습니다. 가격 미리보기는 사용할 수 있습니다.</p>}
      {preview && <MarketAssumptionSummary projectId={projectId} assumption={preview} />}
      {preview?.status === "insufficient_comparables" && <Link className="text-sm font-semibold text-blue-700 underline" href={project + "/marketability"}>시장성 근거 확인</Link>}
      {preview?.marketBasisHash && !preview.calculationBlockReason && basis && product
        ? <CollectionPlan key={preview.marketBasisHash} basis={basis} plannedDate={preview.plannedRecruitmentDate} busy={busy} onCalculate={calculate} />
        : preview?.marketBasisHash && !preview.calculationBlockReason && <p className="text-sm text-slate-700">월별 수금에 반영하려면 달력 기준월과 주택형이 기록된 기준 계산을 선택하세요.</p>}
      {error && <p role="alert" className="text-sm text-rose-700">{error}</p>}
    </div>
  </details>;
}

function CollectionPlan({ basis, plannedDate, busy, onCalculate }: {
  basis: BasisRun;
  plannedDate: string;
  busy: boolean;
  onCalculate: (collections: { monthIndex: number; contractBps: number; interimBps: number; balanceBps: number }[]) => Promise<void>;
}) {
  const [count, setCount] = useState(1);
  const [error, setError] = useState("");
  const firstMonth = (Number(plannedDate.slice(0, 4)) - Number(basis.baseMonth.slice(0, 4))) * 12
    + Number(plannedDate.slice(5, 7)) - Number(basis.baseMonth.slice(5, 7));

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const collections = Array.from({ length: count }, (_, index) => ({
      monthIndex: Number(form.get(index + "-month")),
      contractBps: Math.round(Number(form.get(index + "-contractBps")) * 100),
      interimBps: Math.round(Number(form.get(index + "-interimBps")) * 100),
      balanceBps: Math.round(Number(form.get(index + "-balanceBps")) * 100),
    }));
    if (collections.reduce((total, row) => total + row.contractBps + row.interimBps + row.balanceBps, 0) !== 10000) {
      setError("전체 월의 계약금·중도금·잔금 비율 합계가 100%여야 합니다.");
      return;
    }
    setError("");
    void onCalculate(collections);
  }

  if (firstMonth < 0 || firstMonth > basis.lastMonthIndex) return <p className="text-sm text-amber-800">가정한 모집일이 기준 계산의 기간을 벗어납니다. 모집일을 포함하는 계산을 선택하세요.</p>;

  return <form className="space-y-3 rounded-lg border border-slate-200 p-3" onSubmit={submit}>
    <p className="font-semibold text-slate-950">가정 수금 일정</p>
    <p className="text-sm text-slate-700">M0는 {basis.baseMonth}이며 수금은 M{firstMonth}부터 입력할 수 있습니다. 각 월의 계약금·중도금·잔금 비율을 입력하세요.</p>
    <fieldset className="space-y-2" disabled={busy}>
      {Array.from({ length: count }, (_, index) => <div key={index} className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        <label className="text-sm">수금 월차<input className={FIELD} required type="number" name={index + "-month"} min={firstMonth} max={basis.lastMonthIndex} defaultValue={Math.min(firstMonth + index, basis.lastMonthIndex)} /></label>
        {SHARE_FIELDS.map(([key, label]) => <label key={key} className="text-sm">{label}(%)<input className={FIELD} type="number" name={index + "-" + key} min={0} max={100} step={0.01} /></label>)}
      </div>)}
      <div className="flex flex-wrap gap-2">
        <button className="rounded-lg border border-slate-300 px-3 py-2 text-sm" type="button" onClick={() => setCount(count + 1)} disabled={count >= Math.min(60, basis.lastMonthIndex - firstMonth + 1)}>수금 월 추가</button>
        {count > 1 && <button className="rounded-lg border border-slate-300 px-3 py-2 text-sm" type="button" onClick={() => setCount(count - 1)}>마지막 월 삭제</button>}
        <button type="submit" className={BUTTON}>{busy ? "계산 중…" : "검토용 계산 저장"}</button>
      </div>
    </fieldset>
    {error && <p role="alert" className="text-sm text-rose-700">{error}</p>}
  </form>;
}
