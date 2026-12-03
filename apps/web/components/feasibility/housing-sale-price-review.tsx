import Link from "next/link";
import { useState, type FormEvent } from "react";
import { authHeaders } from "../../lib/auth-client";

type ArchiveDocument = { archiveId: string; fileName: string };
type LawReference = {
  title: string;
  article?: string;
  url: string;
  officialVersionId?: string;
  effectiveFrom?: string;
  publishedEffectiveDate?: string;
};
type LawResearch = {
  asOfDate: string;
  lookupStatus: Record<string, string>;
  references: LawReference[];
  publicReferences?: LawReference[];
  candidateReferences?: LawReference[];
  requiredProjectEvidence: string[];
};
const PRICE_COMPONENTS = {
  landCost: "택지비 합계",
  aboveGroundBasicConstructionCost: "지상층 기본형건축비",
  belowGroundBasicConstructionCost: "지하층 기본형건축비",
  constructionAddOns: "건축비 가산비",
};
type PriceComponentKey = keyof typeof PRICE_COMPONENTS;
type AmountSource = { documentSourceId: string; locator: string; filename: string };
type CostEstimate = {
  status: "calculated" | "provisional";
  basisDate: string;
  provisionalReason?: "formula_edition_unsupported" | "law_editions_unverified" | null;
  ruleEditionId?: string | null;
  formulaReference: LawReference | null;
  estimatedPricePerUnitKrw: number;
  estimatedRevenueKrw: number;
  differencePerUnitKrw: number | null;
  differenceTotalKrw: number | null;
  missingLawTitles: string[];
  components: { key: PriceComponentKey; amountPerUnitKrw: number; source: AmountSource }[];
};
type PriceReview = {
  status: "documents_required" | "within_entered_limit" | "exceeds_entered_limit";
  proposedRevenueKrw: number | null;
  documentedUpperRevenueKrw: number | null;
  differencePerUnitKrw: number | null;
  differenceTotalKrw: number | null;
  source: AmountSource | null;
  costEstimate?: CostEstimate | null;
  lawResearch: LawResearch | null;
  requiredDocuments: string[];
};

const FIELD = "mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-950";

const LAW_LOOKUP: Record<string, string> = {
  reference_found: "기준일 공식 판본 확인",
  published_edition: "공개 시행본 확인",
  unverified: "기준일 판본 미확인",
  no_match: "일치하는 자료 미확인",
  unavailable: "조회 연결 실패",
};

function LawLinks({ references }: { references: LawReference[] }) {
  return <ul className="space-y-1">
    {references.map((reference) => {
      let url: URL;
      try { url = new URL(reference.url); } catch { return null; }
      if (url.protocol !== "https:" || !["law.go.kr", "www.law.go.kr"].includes(url.hostname)) return null;
      const effectiveFrom = reference.effectiveFrom ?? reference.publishedEffectiveDate;
      return <li key={reference.title + url.href}>
        <a href={url.href} target="_blank" rel="noreferrer" className="text-blue-700 underline">{reference.title}{reference.article ? " " + reference.article : ""}</a>
        {reference.officialVersionId ? " · 판본 " + reference.officialVersionId : ""}
        {effectiveFrom ? " · 시행 " + effectiveFrom : ""}
      </li>;
    })}
  </ul>;
}

function won(value: number) {
  return value.toLocaleString("ko-KR", { maximumFractionDigits: 0 }) + "원";
}

export function HousingSalePriceReview({ endpoint, documents, projectId }: {
  endpoint: string;
  projectId: string;
  documents: ArchiveDocument[];
}) {
  const [method, setMethod] = useState("document");
  const [result, setResult] = useState<PriceReview>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function compare(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const housingType = String(form.get("housingType") ?? "").trim();
    const unitCount = Number(form.get("unitCount"));
    const proposedPrice = String(form.get("proposedPricePerUnitKrw") ?? "");
    const documentedUpperPricePerUnitKrw = Number(form.get("documentedUpperPricePerUnitKrw"));
    const documentSourceId = String(form.get("documentSourceId") ?? "");
    const locator = String(form.get("locator") ?? "").trim();
    const researchAsOfDate = String(form.get("researchAsOfDate") ?? "");
    const costBreakdown = method === "components" ? {
      basisEvent: String(form.get("basisEvent") ?? ""),
      confirmedSameScope: form.has("confirmedSameScope"),
      ...Object.fromEntries(Object.keys(PRICE_COMPONENTS).map((key) => [key, {
        amountPerUnitKrw: Number(form.get(key + "Amount")),
        source: {
          documentSourceId: String(form.get(key + "Document") ?? ""),
          locator: String(form.get(key + "Locator") ?? "").trim(),
        },
      }])),
    } : undefined;
    if (!housingType || (documentedUpperPricePerUnitKrw > 0 && (!documentSourceId || !locator))
      || (!documentedUpperPricePerUnitKrw && (documentSourceId || locator))) {
      setError("주택형을 적고, 문서 기재 가격을 비교하려면 보관 문서와 위치를 함께 선택하세요.");
      return;
    }

    setBusy(true);
    setResult(undefined);
    setError("");
    try {
      const response = await fetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders("web") },
        body: JSON.stringify({
          housingType, unitCount,
          ...(proposedPrice ? { proposedPricePerUnitKrw: Number(proposedPrice) } : {}),
          ...(researchAsOfDate ? { researchAsOfDate } : {}),
          ...(costBreakdown ? { costBreakdown } : {}),
          ...(documentedUpperPricePerUnitKrw > 0
            ? { documentedUpperPricePerUnitKrw, source: { documentSourceId, locator } }
            : {}),
        }),
      });
      const body = await response.json().catch(() => null);
      if (!response.ok || !body?.status) {
        throw new Error(typeof body?.detail === "string" ? body.detail : "분양가 검토를 불러오지 못했습니다.");
      }
      setResult(body);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "분양가를 비교하지 못했습니다.");
    } finally {
      setBusy(false);
    }
  }

  function sourceLink(source: AmountSource) {
    return <>
      <Link className="text-blue-700 underline" href={"/project/" + encodeURIComponent(projectId)
        + "/documents/review?archiveId=" + encodeURIComponent(source.documentSourceId)}>{source.filename}</Link>
      {" · "}{source.locator}
    </>;
  }

  const needed = result?.lawResearch?.requiredProjectEvidence?.length
    ? result.lawResearch.requiredProjectEvidence
    : result?.requiredDocuments ?? [];

  return (
    <details className="rounded-lg border border-slate-200 bg-slate-50 p-4">
      <summary className="cursor-pointer text-sm font-bold text-slate-950">분양가상한제 검토</summary>
      <p className="mt-2 text-sm text-slate-700">
        같은 주택형의 문서 기재 가격을 제안가와 비교하거나, 확인한 원가 항목으로 세대당 검토액을 계산하세요.
      </p>
      <form onSubmit={(event) => void compare(event)} onChange={() => { setResult(undefined); setError(""); }} className="mt-3 space-y-3">
        <fieldset disabled={busy} className="grid gap-3 text-sm text-slate-800 sm:grid-cols-2 lg:grid-cols-3">
          <label>주택형<input className={FIELD} name="housingType" required maxLength={120} placeholder="예시 84A" /></label>
          <label>해당 주택형 분양 세대수<input className={FIELD} name="unitCount" type="number" required min="1" max="100000" step="1" /></label>
          <label>제안가 (세대당 원)<input className={FIELD} name="proposedPricePerUnitKrw" type="number" required={method === "document"} min="1" max="1000000000000000" step="1" /></label>
          <label>분양가 검토 방식<select className={FIELD} value={method} onChange={(event) => setMethod(event.target.value)}>
            <option value="document">문서 기재 가격과 비교</option>
            <option value="components" disabled={!documents.length}>근거별 원가로 검토액 산정</option>
          </select></label>
          {method === "document" ? <>
            <label>문서 기재 상한 (세대당 원)<input className={FIELD} name="documentedUpperPricePerUnitKrw" type="number" min="1" max="1000000000000000" step="1" disabled={!documents.length} /></label>
            <label>상한 기재 문서<select className={FIELD} name="documentSourceId" disabled={!documents.length}>
              <option value="">보관 원본 선택</option>
              {documents.map((doc) => <option key={doc.archiveId} value={doc.archiveId}>{doc.fileName}</option>)}
            </select></label>
            <label>상한 기재 위치<input className={FIELD} name="locator" maxLength={200} placeholder="예시 승인서 2쪽" disabled={!documents.length} /></label>
          </> : <label>산정 기준 사건<select className={FIELD} name="basisEvent" required>
            <option value="">사건 선택</option>
            <option value="recruitment_approval_application">입주자모집 승인 신청</option>
            <option value="public_supplier_recruitment_notice">공공 사업주체의 입주자모집공고</option>
          </select></label>}
          <label>{method === "components" ? "산정 기준 사건일" : "법령 조회 기준일 (선택)"}<input className={FIELD}
            name="researchAsOfDate" type="date" min="1900-01-01" max="9999-12-31" required={method === "components"} /></label>
        </fieldset>
        {method === "components" ? <fieldset disabled={busy} className="rounded-lg border border-slate-200 bg-white px-3 pb-3">
          <legend className="px-1 text-sm font-semibold text-slate-950">동일 주택형의 세대당 비용과 원본</legend>
          <p className="mb-2 text-sm text-slate-700">분양대상 세대에 배분한 금액을 사용합니다. 택지비에 택지 가산비를 포함하고, 별도 선택품목은 제외하세요.</p>
          <div className="space-y-3">
            {Object.entries(PRICE_COMPONENTS).map(([key, label]) => {
              const zeroAllowed = key === "belowGroundBasicConstructionCost" || key === "constructionAddOns";
              return <div className="grid gap-2 border-b border-slate-100 pb-3 text-sm text-slate-800 sm:grid-cols-3" key={key}>
                <label>{label} (세대당 원)<input className={FIELD} name={key + "Amount"} type="number"
                  min={zeroAllowed ? 0 : 1} max="1000000000000000" step="1" required /></label>
                <label>{label} 원본<select className={FIELD} name={key + "Document"} required>
                  <option value="">보관 원본 선택</option>
                  {documents.map((doc) => <option key={doc.archiveId} value={doc.archiveId}>{doc.fileName}</option>)}
                </select></label>
                <label>{label} 위치<input className={FIELD} name={key + "Locator"} maxLength={200} required placeholder="예시 원가 명세서 2쪽" /></label>
              </div>;
            })}
          </div>
          <label className="mt-3 flex items-start gap-2 text-sm text-slate-800">
            <input className="mt-1" type="checkbox" name="confirmedSameScope" required />
            택지비를 함께 산정하는 일반 공동주택이며, 같은 주택형·세대 기준의 금액에 비용 중복이나 별도 선택품목이 없음을 확인했습니다.
          </label>
        </fieldset> : null}
        <button type="submit" disabled={busy} className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-semibold text-slate-900 disabled:opacity-50">
          {busy ? "검토 중…" : "분양가 검토 미리보기"}
        </button>
      </form>
      {error ? <p role="alert" className="mt-3 text-sm text-rose-700">{error}</p> : null}
      {result ? <div className="mt-3 space-y-2 rounded-lg border border-slate-200 bg-white p-3 text-sm text-slate-700" aria-live="polite">
        <p className="font-semibold text-slate-950">{result.costEstimate
          ? result.costEstimate.status === "calculated" ? "기준일 법령과 연결한 원가 검토액" : "원가 합계 · 기준일 법령 추가 확인 필요"
          : result.status === "exceeds_entered_limit" ? "제안가가 입력한 상한 후보를 초과합니다."
          : result.status === "within_entered_limit" ? "제안가가 입력한 상한 후보 이내입니다." : "상한을 확인할 보관 근거가 필요합니다."}</p>
        {result.proposedRevenueKrw == null ? null : <p>제안 분양수입 {won(result.proposedRevenueKrw)}
          {result.documentedUpperRevenueKrw == null ? "" : " · 입력한 상한 후보 기준 " + won(result.documentedUpperRevenueKrw)}</p>}
        {result.differencePerUnitKrw == null || result.differenceTotalKrw == null ? null : <p>
          제안가에서 입력한 상한 후보를 뺀 차이 · 세대당 {won(result.differencePerUnitKrw)} · 합계 {won(result.differenceTotalKrw)}
        </p>}
        {result.source ? <p>사용자가 연결한 원본 {sourceLink(result.source)}</p> : null}
        {result.costEstimate ? <>
          <p>{result.costEstimate.basisDate} 기준 · 세대당 {won(result.costEstimate.estimatedPricePerUnitKrw)} · 전체 검토 분양수입 {won(result.costEstimate.estimatedRevenueKrw)}</p>
          {result.costEstimate.differencePerUnitKrw == null || result.costEstimate.differenceTotalKrw == null ? null : <p>
            제안가에서 검토액을 뺀 차이 · 세대당 {won(result.costEstimate.differencePerUnitKrw)} · 합계 {won(result.costEstimate.differenceTotalKrw)}
          </p>}
          {result.costEstimate.formulaReference ? <LawLinks references={[result.costEstimate.formulaReference]} /> : null}
          {result.costEstimate.provisionalReason === "formula_edition_unsupported" ? <p>
            산정 규칙{result.costEstimate.ruleEditionId ? " 판본 " + result.costEstimate.ruleEditionId : ""}의 산식을 확인해야 합니다.
          </p> : null}
          {result.costEstimate.missingLawTitles.length ? <p>확인 필요 · {result.costEstimate.missingLawTitles.join(", ")}</p> : null}
          <details>
            <summary className="cursor-pointer font-medium">비용별 금액과 보관 근거</summary>
            <ul className="mt-1 space-y-1">
              {result.costEstimate.components.map((item) => <li key={item.key}>
                {PRICE_COMPONENTS[item.key]} · {won(item.amountPerUnitKrw)} · {sourceLink(item.source)}
              </li>)}
            </ul>
          </details>
          <p>검토용 금액입니다. 사업 적용과 승인 분양가 여부는 공고·승인 원본을 확인해야 합니다.</p>
        </> : null}
        {result.lawResearch ? <div className="space-y-2 border-t border-slate-200 pt-3">
          <p className="font-semibold text-slate-950">{result.lawResearch.asOfDate} 기준 Legal Pod 법령 조회</p>
          <ul>{Object.entries(result.lawResearch.lookupStatus).map(([title, status]) => <li key={title}>
            {title} · {LAW_LOOKUP[status] ?? "확인 필요"}
          </li>)}</ul>
          <LawLinks references={result.lawResearch.references} />
          {result.lawResearch.publicReferences?.length ? <LawLinks references={result.lawResearch.publicReferences} /> : null}
          {result.lawResearch.candidateReferences?.length ? <details>
            <summary className="cursor-pointer">판본 확인 전 공식 조회 후보</summary>
            <LawLinks references={result.lawResearch.candidateReferences} />
          </details> : null}
        </div> : null}
        {needed.length ? <details>
          <summary className="cursor-pointer font-medium">사업 적용 여부를 확인할 자료 {needed.length}개</summary>
          <ul className="mt-1 list-inside list-disc">{needed.map((document) => <li key={document}>{document}</li>)}</ul>
        </details> : null}
      </div> : null}
    </details>
  );
}
