import { useState } from "react";
import { authHeaders } from "../../lib/auth-client";
import type { SchoolEventKind, SchoolSiteLawBasis } from "../../lib/school-site-law-basis";

export type SchoolEventRequest = {
  status: "unknown" | "actual" | "assumed";
  kind?: SchoolEventKind | "";
  eventDate?: string;
  archiveId?: string;
  location?: string;
};

export type SchoolSiteEstimate = {
  status: "estimated" | "event_unsupported" | "edition_unsupported" | "provision_unverified" | "transition_review_required";
  estimatedAmountKrw: number | null;
  chargeableSalePriceKrw: number;
  ratePerThousand: number | null;
  transitionReviewConfirmed?: true;
  sourceLocator: { archiveId: string; fileName: string; location: string };
  message: string;
};

const FIELD = "w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-950";

function won(value: number) {
  return value.toLocaleString("ko-KR", { maximumFractionDigits: 0 }) + "원";
}

export function SchoolSiteEstimateReview({ endpoint, event, basis, documents, onPick }: {
  endpoint: string;
  event: SchoolEventRequest;
  basis: SchoolSiteLawBasis;
  documents: { archiveId: string; fileName: string }[];
  onPick: (estimate: SchoolSiteEstimate) => void;
}) {
  const [price, setPrice] = useState("");
  const [archiveId, setArchiveId] = useState("");
  const [location, setLocation] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [transitionConfirmed, setTransitionConfirmed] = useState(false);
  const [result, setResult] = useState<SchoolSiteEstimate>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const amendmentTransition = basis.publicEstimateRule?.amendmentTransition ?? basis.edition?.chargeEstimateRule?.amendmentTransition;
  const chargeableSalePriceKrw = Number(price);
  const validPrice = /^\d+$/.test(price) && Number.isSafeInteger(chargeableSalePriceKrw) && chargeableSalePriceKrw > 0
    && chargeableSalePriceKrw <= 1_000_000_000_000_000;

  async function estimate() {
    setBusy(true);
    setResult(undefined);
    setError("");
    try {
      const response = await fetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders("web") },
        body: JSON.stringify({
          event, expectedBasisHash: basis.basisHash, chargeableSalePriceKrw,
          archiveId, location, confirmChargeableBasis: confirmed,
          ...(amendmentTransition ? { confirmApplicableTransitionalRules: transitionConfirmed } : {}),
        }),
      });
      const body = await response.json().catch(() => null);
      if (!response.ok || !body?.status) {
        throw new Error(typeof body?.detail === "string" ? body.detail : "추정액을 계산하지 못했습니다. 사건일과 근거를 확인하세요.");
      }
      setResult(body);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "학교용지부담금 추정에 실패했습니다.");
    } finally {
      setBusy(false);
    }
  }

  return <details className="mt-3 rounded-lg border border-slate-200 bg-slate-50 p-3">
    <summary className="cursor-pointer text-sm font-semibold text-slate-950">학교용지부담금 추정</summary>
    {event.kind !== "sale_notice_approval" ? <p className="mt-2 text-sm text-slate-700">추정에는 최초 분양공고 승인일과 해당 법령 판본이 필요합니다.</p> : <>
      <p className="mt-2 text-sm text-slate-700">부과 대상이 확인된 공동주택의 세대별 분양가격 합계로 검토용 금액을 계산합니다.</p>
      <fieldset disabled={busy} onChange={() => { setResult(undefined); setError(""); }} className="mt-3 grid gap-3 text-sm text-slate-800 md:grid-cols-3">
        <label>부과 대상 분양가격 합계 (원)<input className={FIELD} inputMode="numeric" maxLength={16} value={price} onChange={(e) => { setPrice(e.target.value); setConfirmed(false); }} /></label>
        <label>금액 산출 원본<select className={FIELD} value={archiveId} onChange={(e) => { setArchiveId(e.target.value); setConfirmed(false); }}>
          <option value="">보관 원본 선택</option>
          {documents.map((doc) => <option key={doc.archiveId} value={doc.archiveId}>{doc.fileName}</option>)}
        </select></label>
        <label>금액 산출 위치<input className={FIELD} maxLength={200} value={location} onChange={(e) => { setLocation(e.target.value); setConfirmed(false); }} placeholder="예시 분양계획 3쪽" /></label>
        <label className="flex items-center gap-2 md:col-span-3"><input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />
          최초 승인일과 적용례, 제외·면제를 검토해 부과 대상 세대와 금액을 확인했습니다.
        </label>
        {amendmentTransition ? <label className="flex items-center gap-2 md:col-span-3">
          <input type="checkbox" checked={transitionConfirmed} onChange={(e) => setTransitionConfirmed(e.target.checked)} />
          사업의 허가·인가·승인(변경 포함) 일자를 기준으로 제21722호 부칙 제2~4조의 특수학교용지·리모델링·현금 기부채납 적용 여부를 확인했습니다.
        </label> : null}
      </fieldset>
      <button type="button" disabled={busy || !validPrice || !archiveId || !location.trim() || !confirmed || (!!amendmentTransition && !transitionConfirmed)}
        onClick={() => void estimate()} className="mt-3 rounded border border-slate-300 bg-white px-3 py-1.5 text-sm font-semibold disabled:opacity-50">
        {busy ? "추정 중…" : "추정액 미리보기"}
      </button>
      {error ? <p role="alert" className="mt-2 text-sm text-rose-700">{error}</p> : null}
      {result ? <div aria-live="polite" className="mt-2 space-y-1 text-sm text-slate-700">
        <p>{result.message}</p>
        {result.estimatedAmountKrw != null && result.ratePerThousand != null ? <>
          <p className="font-semibold text-slate-950">검토 추정액 {won(result.estimatedAmountKrw)}</p>
          <p>{won(result.chargeableSalePriceKrw)} × {result.ratePerThousand.toLocaleString("ko-KR")}/1,000 · {result.sourceLocator.fileName} · {result.sourceLocator.location}</p>
          <button type="button" onClick={() => onPick(result)} className="text-sm font-semibold text-blue-700 underline">추정액을 검토 입력에 가져오기</button>
        </> : null}
      </div> : null}
    </>}
  </details>;
}
