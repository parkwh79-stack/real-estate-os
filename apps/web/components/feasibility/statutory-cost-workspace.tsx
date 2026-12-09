"use client";

import { useEffect, useState, type FormEvent } from "react";
import Link from "next/link";
import { apiBase, authHeaders } from "../../lib/auth-client";
import { SCHOOL_EDITION_LABELS, SCHOOL_EVENT_LABELS, type SchoolEventKind, type SchoolSiteLawBasis } from "../../lib/school-site-law-basis";
import type { CashflowResult } from "../../lib/project-client";
import { HousingSalePriceReview } from "./housing-sale-price-review";
import { SchoolSiteEstimateReview, type SchoolSiteEstimate, type SchoolEventRequest } from "./school-site-estimate-review";
import {
  STATUTORY_AMOUNT_KIND, STATUTORY_COST_INCLUSION, type SavedStatutoryCostItem, type SavedStatutoryCostSelection,
  type StatutoryAmountKind, type StatutoryCostInclusion, type StatutoryNoticeDates,
  type ReplaceableCostRow, type ReplaceableSchoolSiteCharge,
} from "../../lib/statutory-cost-review";

type Evidence = { label: string; sourceType: string; status: string; value?: number | string; locator?: Record<string, unknown> };
export type StatutoryCostItem = { key: string; label: string; status: string; amountKrw: number | null; noticeBackedOnly?: boolean; legalLookupStatus?: string; missingInputs: string[]; evidence: Evidence[] };
type Basis = { calculationRunId: string; financialInputHash: string; createdAt: string; totalProjectCost: number; lastMonthIndex: number; calendarBaseMonth?: string | null;
  sourceBasis?: string; replaceableSchoolSiteCharge?: ReplaceableSchoolSiteCharge | null; replaceableCosts?: Record<string, ReplaceableCostRow[]> };
type LawPreview = { asOf: string; lookupStatus: string; evidence: Evidence[] };
type Review = { items: StatutoryCostItem[]; basisRuns: Basis[]; documents: { archiveId: string; fileName: string }[];
  workbookSubtotal?: { amountKrw: number | null; label: string } | null };
type PaymentDraft = { amount: string; date: string; archiveId: string; location: string };
type InstallmentDraft = { id: number; amount: string; dueOn: string; location: string };
type Choice = { amount: string; amountKind: StatutoryAmountKind; inclusion: StatutoryCostInclusion;
  archiveId: string; location: string; reason: string; month: string; payment?: PaymentDraft; noticeDates?: StatutoryNoticeDates;
  installments?: InstallmentDraft[]; estimateFormula?: string };
type SchoolEvent = { status: "unknown" | "actual" | "assumed"; kind: SchoolEventKind | "";
  eventDate: string; archiveId: string; location: string };
const EMPTY_SCHOOL_EVENT: SchoolEvent = { status: "unknown", kind: "", eventDate: "", archiveId: "", location: "" };
type RunReceipt = { calculationRunId: string };
const FIELD = "w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-950";
const EMPTY_CHOICE: Choice = { amount: "", amountKind: "estimate", inclusion: "included", archiveId: "", location: "", reason: "", month: "" };
const LEGAL_LOOKUP: Record<string, string> = {
  unavailable: "법령 조회에 연결하지 못했습니다.",
  no_match: "조회 결과에서 해당 법령을 확인하지 못했습니다.",
  reference_found: "법령 검색 자료가 있습니다. 판본·조문 상태를 확인하세요.",
};
const EMPTY_NOTICE: StatutoryNoticeDates = { issuedOn: "", dueOn: "" };
const EMPTY_PAYMENT: PaymentDraft = { amount: "", date: "", archiveId: "", location: "" };
const blankInstallment = (id: number): InstallmentDraft => ({ id, amount: "", dueOn: "", location: "" });

function won(value: number): string {
  return value.toLocaleString("ko-KR", { maximumFractionDigits: 0 }) + "원";
}

function savedSelection(cashflow: CashflowResult | null): SavedStatutoryCostSelection | undefined {
  const selection = cashflow?.inputSnapshot?.statutoryCostSelection as SavedStatutoryCostSelection | undefined;
  return selection?.schemaVersion === "realytics-statutory-cost-selection-v1" && Array.isArray(selection.items)
    ? selection : undefined;
}

function adoptionLabel(item: SavedStatutoryCostItem | NonNullable<SavedStatutoryCostItem["previousAdoption"]>) {
  const month = item.paymentMonthIndex == null ? "" : "M" + item.paymentMonthIndex;
  return [
    item.amountKind ? STATUTORY_AMOUNT_KIND[item.amountKind] : "",
    item.amountKrw == null ? "" : won(item.amountKrw),
    STATUTORY_COST_INCLUSION[item.inclusion],
    month,
    item.noticeDates ? "고지 기한 " + item.noticeDates.dueOn : "",
    item.noticeSchedule ? "고지 분할 " + item.noticeSchedule.installments.length + "회" : "",
  ].filter(Boolean).join(" · ");
}

function SavedCostAmounts({ item, projectId }: { item: SavedStatutoryCostItem; projectId: string }) {
  const before = item.previousAdoption;
  const beforeLabel = before && adoptionLabel(before);
  const currentLabel = adoptionLabel(item);
  const delta = before?.amountKrw != null && item.amountKrw != null ? item.amountKrw - before.amountKrw : null;
  return <>
    {beforeLabel && beforeLabel !== currentLabel ? <p className="mt-1">
      직전 반영 <strong>{beforeLabel}</strong> → 이번 반영 <strong>{currentLabel}</strong>
      {delta ? " · 채택액 차이 " + (delta > 0 ? "+" : "−") + won(Math.abs(delta)) : ""}
    </p> : null}
    {item.amountRecords ? <ul className="mt-1 space-y-1">
      {Object.entries(STATUTORY_AMOUNT_KIND).map(([key, label]) => {
        const record = item.amountRecords?.[key as StatutoryAmountKind];
        if (!record) return null;
        const { sourceLocator } = record;
        const href = "/project/" + encodeURIComponent(projectId) + "/documents/review?archiveId=" + encodeURIComponent(sourceLocator.archiveId);
        return <li key={key} className="break-words">
          {label} · {won(record.amountKrw)}
          {record.paidOn ? " · 실제 납부일 " + record.paidOn : ""}
          {record.noticeDates ? " · 고지 " + record.noticeDates.issuedOn + " · 납부기한 " + record.noticeDates.dueOn : ""}
          {record.noticeSchedule ? " · 고지 " + record.noticeSchedule.issuedOn + " · 분할 " + record.noticeSchedule.installments.length + "회" : ""}
          {record.paymentMonthIndex == null ? "" : " · 검토 M" + record.paymentMonthIndex}
          {" · "}<Link className="underline" href={href}>{sourceLocator.fileName}</Link>{" "}{sourceLocator.location}
        </li>;
      })}
    </ul> : null}
    {item.noticeSchedule ? <ul className="mt-2 space-y-1">
      {item.noticeSchedule.installments.map((entry) => <li key={entry.dueOn + entry.sourceLocator.location}>
        M{entry.paymentMonthIndex} · {entry.dueOn} · {won(entry.amountKrw)} · {entry.sourceLocator.location}
      </li>)}
    </ul> : null}
  </>;
}

function officialUrl(locator?: Record<string, unknown>): string | undefined {
  const raw = locator?.url ?? locator?.sourceUrl ?? locator?.source_url;
  if (typeof raw !== "string") return;
  try {
    const url = new URL(raw);
    if (url.protocol === "https:" && (url.hostname === "law.go.kr" || url.hostname.endsWith(".law.go.kr"))) return url.href;
  } catch {
    return;
  }
}

function SchoolLawBasisSummary({ basis }: { basis: SchoolSiteLawBasis }) {
  const { edition, event, publicReference, publicEstimateRule } = basis;
  const lawUrl = officialUrl({ url: edition?.url });
  const publicUrl = officialUrl({ url: publicReference?.url });
  const amendmentUrl = officialUrl({ url: publicReference?.amendmentUrl });
  const amendmentTransition = publicEstimateRule?.amendmentTransition ?? edition?.chargeEstimateRule?.amendmentTransition;
  const transitionUrl = officialUrl({ url: amendmentTransition?.url });
  return (
    <div className="text-sm text-slate-700">
      <p>{event.kind && event.date ? SCHOOL_EVENT_LABELS[event.kind] + " · " + event.date
        + (event.status === "assumed" ? " (가정)" : " (증빙 연결)") + " · " : ""}{SCHOOL_EDITION_LABELS[basis.editionStatus]}</p>
      {event.sourceLocator ? <p>{event.sourceLocator.fileName} · {event.sourceLocator.location}</p> : null}
      {edition ? <p>
        {lawUrl ? <a className="underline text-blue-700" href={lawUrl} target="_blank" rel="noreferrer">{edition.title}</a> : edition.title}
        {" · 판본 " + edition.officialVersionId + " · 시행 " + edition.effectiveFrom}
        {edition.provisions.length ? " · " + edition.provisions.map((row) => row.path).join(", ") : ""}
      </p> : null}
      {publicReference && publicUrl ? <p className="mt-1">
        공개 시행본 참고 · {publicReference.effectiveFrom} 시행 ·{" "}
        <a className="underline text-blue-700" href={publicUrl} target="_blank" rel="noreferrer">원문 보기</a>
        {amendmentUrl ? <>{" · "}
          <a className="underline text-blue-700" href={amendmentUrl} target="_blank" rel="noreferrer">개정문·부칙 보기</a>
        </> : null}
      </p> : null}
      {publicEstimateRule ? <div className="mt-1">
        <p>공개 시행본에서 추정 산식 확인 · {publicEstimateRule.ratePerThousand}/1,000</p>
        <ul className="flex flex-wrap gap-x-3">
          {[publicEstimateRule.article, publicEstimateRule.transition].map((provision) => {
            const url = officialUrl({ url: provision.url });
            return <li key={provision.path}>{url
              ? <a className="text-blue-700 underline" href={url} target="_blank" rel="noreferrer">{provision.path}</a>
              : provision.path}</li>;
          })}
        </ul>
      </div> : null}
      {amendmentTransition ? <p className="mt-1">
        개정 적용례 확인 · {transitionUrl
          ? <a href={transitionUrl} target="_blank" rel="noreferrer" className="text-blue-700 underline">{amendmentTransition.path}</a>
          : amendmentTransition.path}
      </p> : null}
      <p className="text-xs text-slate-600">사업 적용 여부 미확인 · 적용례와 경과조치를 별도로 검토하세요.</p>
    </div>
  );
}

export function StatutoryCostEvidence({ items }: { items: StatutoryCostItem[] }) {
  return (
    <div className="grid gap-3 md:grid-cols-2">{items.map((item) => <article key={item.key} className="rounded-lg border border-slate-200 p-4 text-sm">
            <h3 className="font-bold text-slate-950">{item.label}</h3>
            <p className="mt-1 text-slate-700">{item.amountKrw === null ? "산정액 미확인" : "산정 후보 " + won(item.amountKrw)}</p>
            {item.legalLookupStatus && LEGAL_LOOKUP[item.legalLookupStatus] ? <p className="mt-1 text-xs text-slate-600">
            {LEGAL_LOOKUP[item.legalLookupStatus]}
          </p> : null}
          {item.evidence.length > 0 ? <ul className="mt-2 space-y-1 text-slate-600">{item.evidence.map((evidence, index) => {
              const url = officialUrl(evidence.locator);
              return <li key={evidence.sourceType + "-" + index}>
                {url ? <a href={url} target="_blank" rel="noreferrer" className="font-medium text-blue-700 underline">{evidence.label}</a> : evidence.label}
                {evidence.value === undefined ? null : " · " + evidence.value.toLocaleString("ko-KR")}
              </li>;
            })}</ul> : null}
            {item.missingInputs.length > 0 ? <details className="mt-2 text-slate-600">
              <summary className="cursor-pointer font-medium">확인할 항목 {item.missingInputs.length}개</summary>
              <ul className="mt-1 list-inside list-disc">{item.missingInputs.map((field) => <li key={field}>{field}</li>)}</ul>
            </details> : null}
          </article>)}</div>
  );
}

async function bodyOrError(response: Response, fallback: string) {
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(typeof body.detail === "string" ? body.detail : fallback);
  }
  return body;
}

function StatutoryLawEditionPreview({ costKey, endpoint }: { costKey: string; endpoint: string }) {
  const [date, setDate] = useState("");
  const [result, setResult] = useState<LawPreview>();
  const [message, setMessage] = useState("");
  const [loading, setLoading] = useState(false);
  async function lookup() {
    setLoading(true);
    setMessage("");
    setResult(undefined);
    try {
      const query = new URLSearchParams({ cost_key: costKey, as_of: date });
      const response = await fetch(endpoint + "/law-basis?" + query, { headers: authHeaders("web"), cache: "no-store" });
      setResult(await bodyOrError(response, "공식 시행본을 조회하지 못했습니다."));
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "공식 시행본을 조회하지 못했습니다.");
    } finally {
      setLoading(false);
    }
  }
  return <details className="mt-3 border-t border-slate-200 pt-2 text-xs text-slate-700">
    <summary className="cursor-pointer font-semibold">검토일의 공식 법령 확인</summary>
    <div className="mt-2 flex flex-wrap items-end gap-2">
      <label>법령 검토일<input type="date" className={FIELD} value={date} onChange={(event) => {
        setDate(event.target.value);
        setResult(undefined);
      }} disabled={loading} /></label>
      <button type="button" onClick={() => void lookup()} disabled={!date || loading}
        className="rounded border border-slate-300 px-3 py-2 font-semibold disabled:opacity-50">
        {loading ? "조회 중…" : "시행본 조회"}
      </button>
    </div>
    {message ? <p role="alert" className="mt-2 text-rose-700">{message}</p> : null}
    {result ? <div className="mt-2" role="status">
      <p>{result.asOf} 기준 · {LEGAL_LOOKUP[result.lookupStatus] ?? "법령 미확인"} · 사업 적용 여부 미확인</p>
      <ul>{result.evidence.map((entry, index) => {
        const url = officialUrl(entry.locator);
        return <li key={index}>{url
          ? <a href={url} className="underline text-blue-700" target="_blank" rel="noreferrer">{entry.label}</a>
          : entry.label}
          {" · "}{entry.status === "verified_article" ? "해당 일자 조문 확인" : "참고 시행본"}
        </li>;
      })}</ul>
    </div> : null}
  </details>;
}

export function StatutoryCostWorkspace({ projectId, cashflow, loading, onOpenRun, onSaved }: {
  projectId: string; cashflow: CashflowResult | null; loading: boolean; onOpenRun: (runId?: string) => Promise<void>;
  onSaved: (result: RunReceipt) => Promise<void>;
}) {
  const [opened, setOpened] = useState(false);
  const [review, setReview] = useState<Review>();
  const [error, setError] = useState("");
  const [requestVersion, setRequestVersion] = useState(0);
  const baseUrl = apiBase + "/projects/" + encodeURIComponent(projectId) + "/statutory-cost-review";
  const salePriceEndpoint = apiBase + "/projects/" + encodeURIComponent(projectId) + "/housing-sale-price-review/preview";
  const saved = savedSelection(cashflow);
  const baseRunId = saved?.baseCalculationRunId;
  const [openedPrior, setOpenedPrior] = useState(false);

  useEffect(() => {
    if (!opened) return;
    const controller = new AbortController();
    const url = baseRunId ? baseUrl + "?base_run_id=" + encodeURIComponent(baseRunId) : baseUrl;
    void fetch(url, { headers: authHeaders("web"), cache: "no-store", signal: controller.signal })
      .then((response) => bodyOrError(response, "법정 비용 검토 자료를 불러오지 못했습니다."))
      .then((body) => { if (!controller.signal.aborted) setReview(body); })
      .catch((caught: unknown) => { if (!controller.signal.aborted) setError(caught instanceof Error ? caught.message : "조회에 실패했습니다."); });
    return () => controller.abort();
  }, [baseRunId, baseUrl, opened, requestVersion]);

  return (
    <details className="rounded-xl border border-slate-200 bg-white px-5 py-4 shadow-sm" onToggle={(event) => {
      if (event.currentTarget.open) setOpened(true);
    }}>
      <summary className="cursor-pointer font-bold text-slate-950">
        법정 비용 검토 {saved ? <span className="ml-2 text-sm font-medium text-indigo-700">이 실행에 {saved.items.length}건 반영</span> : null}
      </summary>
      <div className="mt-4 space-y-4">
        <p className="text-sm text-slate-600">공식 근거와 기존 사업비를 확인한 뒤 채택할 금액을 선택하세요.</p>
        {saved ? <div className="rounded-lg bg-indigo-50 p-4 text-sm text-indigo-950">
          <p className="font-bold">이 실행의 법정 비용 · {saved.netChangeKrw == null
            ? "추가 " + won(saved.additionalCostKrw) : "사업비 변동 " + won(saved.netChangeKrw)}</p>
          {saved.capturedWorkbookOverlay ? <p className="mt-1">원본 금융 거래를 유지한 고지 일정 비교입니다. 인출·이자·상환은 다시 산정하지 않았습니다.</p> : null}
          {saved.previousReviewCalculationRunId ? <button type="button" className="mt-1 text-xs underline disabled:opacity-50" disabled={loading}
            onClick={() => { setOpenedPrior(true); void onOpenRun(saved.previousReviewCalculationRunId); }}>
            직전 검토안 열기 · {saved.previousReviewCalculationRunId.slice(-8)}
          </button> : null}
          {openedPrior ? <button type="button" className="ml-2 text-xs underline disabled:opacity-50" disabled={loading}
            onClick={() => { setOpenedPrior(false); void onOpenRun(); }}>최신 검토안 열기</button> : null}
          <ul className="mt-2 space-y-1">{saved.items.map((item) => <li key={item.key}>
            <p>{item.label} · {item.amountKind && item.amountKrw !== null
              ? [won(item.amountKrw), STATUTORY_AMOUNT_KIND[item.amountKind],
                item.inclusion === "additional" && item.paymentMonthIndex != null
                  ? "M" + item.paymentMonthIndex + " 추가" : STATUTORY_COST_INCLUSION[item.inclusion]].join(" · ")
              : STATUTORY_COST_INCLUSION[item.inclusion]} · {item.sourceLocator.fileName} {item.sourceLocator.location}</p>
            {item.replacement ? <p>기존 {item.replacement.previousRows?.length
              ? item.replacement.previousRows.length + "행"
              : "M" + item.replacement.previousMonthIndex} {won(item.replacement.previousAmountKrw)} 교체
              {item.paymentMonthIndex == null ? "" : " · 새 납부 M" + item.paymentMonthIndex}{" · 차액 "}{won(item.replacement.deltaKrw)}</p> : null}
            <SavedCostAmounts item={item} projectId={projectId} />
            {item.legalBasis ? <SchoolLawBasisSummary basis={item.legalBasis} /> : null}
          </li>)}</ul>
        </div> : null}
        {error ? <div className="text-sm text-rose-700" role="alert">{error}{" "}
          <button type="button" className="underline" onClick={() => { setError(""); setRequestVersion(requestVersion + 1); }}>다시 조회</button>
        </div> : opened && !review ? <p role="status" className="text-sm text-slate-500">검토 자료를 불러오는 중…</p> : null}
        {review ? <>
          {review.workbookSubtotal ? <p className="text-sm text-slate-700">
            원본 {review.workbookSubtotal.label} · {review.workbookSubtotal.amountKrw === null ? "금액 미확인" : won(review.workbookSubtotal.amountKrw)}
          </p> : null}
          <HousingSalePriceReview endpoint={salePriceEndpoint} documents={review.documents} projectId={projectId} />
          <StatutoryCostEvidence items={review.items} />
          <Link className="text-sm font-medium text-blue-700 underline" href={"/project/" + encodeURIComponent(projectId) + "/chief-orchestration"}>AI 딜룸에서 근거 사전 검토</Link>
          <CostSelectionForm key={cashflow?.runId ?? "no-run"} review={review} runId={cashflow?.runId} saved={saved}
            endpoint={baseUrl} onSaved={async (result) => { setOpenedPrior(false); await onSaved(result); }} />
        </> : null}
      </div>
    </details>
  );
}

function CostSelectionForm({ review, runId, saved, endpoint, onSaved }: {
  review: Review; runId?: string; saved?: SavedStatutoryCostSelection; endpoint: string; onSaved: (result: RunReceipt) => Promise<void>;
}) {
  const [basisId, setBasisId] = useState(saved?.baseCalculationRunId ?? runId ?? "");
  const [choices, setChoices] = useState<Record<string, Choice>>(() => Object.fromEntries((saved?.items ?? []).map((item) => (
    [item.key, { amount: String(item.amountKrw ?? ""), amountKind: item.amountKind ?? "estimate", inclusion: item.inclusion,
      archiveId: item.sourceLocator.archiveId, location: item.sourceLocator.location, reason: item.reason,
      noticeDates: item.noticeDates ?? (item.noticeSchedule ? { issuedOn: item.noticeSchedule.issuedOn, dueOn: "" } : undefined),
      installments: item.noticeSchedule?.installments.map((entry, id) => ({
        id, amount: String(entry.amountKrw), dueOn: entry.dueOn, location: entry.sourceLocator.location,
      })), month: String(item.paymentMonthIndex ?? "") }]
  ))));
  const [status, setStatus] = useState<{ kind: "error" | "success"; message: string }>();
  const savedSchoolBasis = saved?.items.find((item) => item.key === "school_site_charge")?.legalBasis;
  const [schoolEvent, setSchoolEvent] = useState<SchoolEvent>(() => {
    const event = savedSchoolBasis?.event;
    return event ? {
      status: event.status, kind: event.kind ?? "", eventDate: event.date ?? "",
      archiveId: event.sourceLocator?.archiveId ?? "", location: event.sourceLocator?.location ?? "",
    } : EMPTY_SCHOOL_EVENT;
  });
  const [schoolBasis, setSchoolBasis] = useState(savedSchoolBasis);
  const [checkingBasis, setCheckingBasis] = useState(false);
  const [saving, setSaving] = useState(false);
  const basis = review.basisRuns.find((row) => row.calculationRunId === basisId) ?? (basisId === "" && !runId ? review.basisRuns[0] : undefined);

  function change(key: string, patch: Partial<Choice>) {
    const changesAmountBasis = "amount" in patch || "amountKind" in patch || "archiveId" in patch || "location" in patch;
    setChoices((rows) => ({
      ...rows, [key]: { ...(rows[key] ?? EMPTY_CHOICE), ...(changesAmountBasis ? { estimateFormula: undefined } : {}), ...patch },
    }));
  }

  function select(key: string, checked: boolean) {
    setChoices((rows) => Object.fromEntries(checked ? [...Object.entries(rows), [key, { ...EMPTY_CHOICE }]] : Object.entries(rows).filter(([current]) => current !== key)));
  }

  function changeSchoolEvent(patch: Partial<SchoolEvent>) {
    setSchoolEvent((current) => ({ ...current, ...patch }));
    setSchoolBasis(undefined);
    setStatus(undefined);
    setChoices((rows) => rows.school_site_charge?.estimateFormula
      ? { ...rows, school_site_charge: { ...rows.school_site_charge, estimateFormula: undefined } }
      : rows);
  }

  function schoolEventPayload(): SchoolEventRequest {
    if (schoolEvent.status === "unknown") return { status: schoolEvent.status };
    return {
      status: schoolEvent.status, kind: schoolEvent.kind, eventDate: schoolEvent.eventDate,
      ...(schoolEvent.status === "actual" ? { archiveId: schoolEvent.archiveId, location: schoolEvent.location } : {}),
    };
  }

  async function checkSchoolBasis() {
    setCheckingBasis(true);
    setSchoolBasis(undefined);
    setStatus(undefined);
    try {
      const response = await fetch(endpoint + "/school-site-law-basis", {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders("web") },
        body: JSON.stringify(schoolEventPayload()),
      });
      const basis = await bodyOrError(response, "사건일과 증빙 위치를 확인하세요.");
      setSchoolBasis(basis);
    } catch (caught) {
      setStatus({ kind: "error", message: caught instanceof Error ? caught.message : "법령 판본을 조회하지 못했습니다." });
    } finally {
      setCheckingBasis(false);
    }
  }

  function pickSchoolEstimate(estimate: SchoolSiteEstimate) {
    if (estimate.estimatedAmountKrw == null || estimate.ratePerThousand == null) return;
    change("school_site_charge", {
      amount: String(estimate.estimatedAmountKrw), amountKind: "estimate", reason: "",
      archiveId: estimate.sourceLocator.archiveId, location: estimate.sourceLocator.location,
      estimateFormula: "공동주택 부과 대상 분양가격 " + won(estimate.chargeableSalePriceKrw) + " × " + estimate.ratePerThousand + "/1,000"
        + (estimate.transitionReviewConfirmed ? " · 개정 적용례 확인" : ""),
    });
  }

  const previousReviewId = saved && basis?.calculationRunId === saved.baseCalculationRunId
    && saved.items.some((item) => choices[item.key]) ? runId : undefined;

  const waitingForSchoolBasis = !!choices.school_site_charge && schoolEvent.status !== "unknown" && !schoolBasis;

  const waitingForNoticeBasis = !basis?.calendarBaseMonth && Object.values(choices).some((choice) =>
    (choice.inclusion === "additional" || choice.inclusion === "replace_existing") && choice.amountKind === "notified" && choice.noticeDates);

  async function calculate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!basis || saving || checkingBasis || waitingForSchoolBasis || waitingForNoticeBasis) return;
    setSaving(true);
    setStatus(undefined);
    try {
      const response = await fetch(endpoint + "/calculate", {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders("web") },
        body: JSON.stringify({
          baseCalculationRunId: basis.calculationRunId,
          expectedFinancialInputHash: basis.financialInputHash,
          ...(previousReviewId ? { previousReviewCalculationRunId: previousReviewId } : {}),
          ...(choices.school_site_charge && schoolEvent.status !== "unknown" ? {
            schoolSiteEvent: { ...schoolEventPayload(), expectedBasisHash: schoolBasis?.basisHash },
          } : {}),
          items: Object.entries(choices).map(([key, choice]) => ({
            key, amountKrw: choice.inclusion === "not_applicable" ? null : Number(choice.amount),
            amountKind: choice.inclusion === "not_applicable" ? null : choice.amountKind, inclusion: choice.inclusion,
            archiveId: choice.archiveId, location: choice.location,
            reason: choice.estimateFormula && choice.inclusion !== "not_applicable"
              ? choice.reason + " · " + choice.estimateFormula
              : choice.reason,
            paymentMonthIndex: choice.inclusion === "additional" && !(choice.amountKind === "notified" && choice.noticeDates)
              ? Number(choice.month) : null,
            ...(choice.inclusion !== "not_applicable" && choice.amountKind === "notified" && choice.noticeDates
              ? choice.installments ? {
                noticeSchedule: {
                  issuedOn: choice.noticeDates.issuedOn,
                  installments: choice.installments.map((entry) => ({
                    amountKrw: Number(entry.amount), dueOn: entry.dueOn, location: entry.location,
                  })),
                },
              } : { noticeDates: choice.noticeDates } : {}),
            ...(choice.inclusion === "replace_existing"
              ? basis.replaceableCosts?.[key] ? { replaceExistingSchedule: basis.replaceableCosts[key].map((row) => ({
                sourceRowIndex: row.sourceRowIndex, expectedAmountKrw: row.previousAmountKrw,
                expectedMonthIndex: row.previousMonthIndex,
              })) }
                : key === "school_site_charge" && basis.replaceableSchoolSiteCharge ? { replaceExisting: {
                  expectedAmountKrw: basis.replaceableSchoolSiteCharge.previousAmountKrw,
                  expectedMonthIndex: basis.replaceableSchoolSiteCharge.previousMonthIndex,
                } } : {}
              : {}),
            ...(choice.payment && choice.inclusion !== "not_applicable" && choice.amountKind !== "paid" ? {
              paymentEvidence: {
                amountKrw: Number(choice.payment.amount), paidOn: choice.payment.date,
                archiveId: choice.payment.archiveId, location: choice.payment.location,
              },
            } : {}),
          })),
        }),
      });
      const result = await bodyOrError(response, "금액·월차·근거를 확인한 뒤 다시 계산하세요.");
      if (typeof result.calculationRunId !== "string" || !result.calculationRunId) throw new Error("계산 저장 결과를 확인하지 못했습니다.");
      setStatus({ kind: "success", message: "법정 비용을 반영한 검토 계산을 저장했습니다. 비교에서 기준안과 변경안을 확인할 수 있습니다." });
      await onSaved(result);
    } catch (caught) {
      setStatus({ kind: "error", message: caught instanceof Error ? caught.message : "계산을 저장하지 못했습니다." });
    } finally {
      setSaving(false);
    }
  }

  return (
    <form className="space-y-4 border-t border-slate-200 pt-4" onSubmit={(event) => void calculate(event)}>
      <label className="block max-w-xl text-sm font-medium text-slate-800">
        기준 현금흐름
        <select className={FIELD} value={basis?.calculationRunId ?? ""} onChange={(event) => {
          setBasisId(event.target.value);
          setChoices({});
          changeSchoolEvent(EMPTY_SCHOOL_EVENT);
        }} disabled={saving || checkingBasis} required>
          <option value="">기준 계산 선택</option>
          {review.basisRuns.map((row) => <option key={row.calculationRunId} value={row.calculationRunId}>
            {row.createdAt ? new Date(row.createdAt).toLocaleString("ko-KR") + " · " : ""}{won(row.totalProjectCost)} · {row.calculationRunId.slice(-8)}
            {row.sourceBasis === "captured_workbook_cash_flow" ? " · 원본 거래 기준" : ""}
          </option>)}
        </select>
      </label>
      {previousReviewId ? <p className="text-sm text-slate-600">현재 검토안의 금액 근거를 이어서 기록합니다.</p> : null}
      {review.basisRuns.length === 0 ? <p className="text-sm text-slate-600">실효 입력이 저장된 월별 현금흐름을 먼저 계산하세요. 원본 행 순서를 보존하는 실행은 기준으로 선택할 수 없습니다.</p> : null}
      {review.documents.length === 0 ? <p className="text-sm text-slate-600">산출 근거, 고지서 또는 납부 증빙을 이 프로젝트에 먼저 보관하세요.</p> : null}
      {review.documents.length > 0 ? review.items.map((item) => {
        const choice = choices[item.key];
        const replaceable = basis?.replaceableCosts?.[item.key]
          ?? (item.key === "school_site_charge" && basis?.replaceableSchoolSiteCharge ? [basis.replaceableSchoolSiteCharge] : []);
        const changesCashflow = choice?.inclusion === "additional" || choice?.inclusion === "replace_existing";
        const requiresNotice = Boolean(choice?.inclusion === "replace_existing" || (changesCashflow && item.noticeBackedOnly));
        return <fieldset key={item.key} disabled={saving || checkingBasis} className="rounded-lg border border-slate-200 p-3">
          <label className="flex items-center gap-2 text-sm font-bold text-slate-900">
            <input type="checkbox" checked={!!choice} onChange={(event) => select(item.key, event.target.checked)} />{item.label} 채택 검토
          </label>
          {choice ? <div className="mt-3 grid gap-3 text-sm text-slate-800 md:grid-cols-2 xl:grid-cols-3">
            <label>기준 사업비 반영<select className={FIELD} value={choice.inclusion} onChange={(event) => {
              const inclusion = event.target.value as Choice["inclusion"];
              const required = inclusion === "replace_existing" || (inclusion === "additional" && item.noticeBackedOnly);
              change(item.key, required ? { inclusion, amountKind: "notified", noticeDates: choice.noticeDates ?? EMPTY_NOTICE }
                : { inclusion, ...(inclusion !== "additional" ? { installments: undefined } : {}) });
            }}>
              <option value="included">이미 포함되어 있음</option><option value="additional" disabled={!basis || replaceable.length > 0}>미포함 확인 · 추가 반영</option>{replaceable.length > 0 && basis?.calendarBaseMonth
                ? <option value="replace_existing">별도 확인된 추정액을 고지액으로 교체</option> : null}
              <option value="not_applicable">비적용 근거 기록</option>
            </select></label>
            {choice.inclusion !== "not_applicable" ? <>
              <label>금액(원)<input aria-label={item.label + " 금액(원)"} className={FIELD} type="number" min="1" max="1000000000000000" step="1" required value={choice.amount} onChange={(event) => change(item.key, { amount: event.target.value })} /></label>
            <label>금액 구분<select className={FIELD} value={choice.amountKind} disabled={requiresNotice}
              onChange={(event) => change(item.key, { amountKind: event.target.value as Choice["amountKind"], installments: undefined })}>
              <option value="estimate">검토 추정액</option><option value="notified">고지액</option><option value="paid">실납부액</option>
            </select></label>
            </> : null}
            {choice.amountKind === "notified" && choice.inclusion !== "not_applicable" ? <div className="space-y-2 md:col-span-2">
              <label className="flex items-center gap-2"><input type="checkbox" checked={!!choice.noticeDates} disabled={requiresNotice}
                onChange={(event) => change(item.key, { noticeDates: event.target.checked ? EMPTY_NOTICE : undefined, installments: undefined })} />
                고지서의 발행일·납부기한 연결
              </label>
              {choice.noticeDates ? <div className="grid gap-2 sm:grid-cols-2">
                <label>고지 발행일<input className={FIELD} type="date" required value={choice.noticeDates.issuedOn}
                  onChange={(event) => change(item.key, { noticeDates: { ...choice.noticeDates!, issuedOn: event.target.value } })} /></label>
                {choice.installments ? null : <label>고지 납부기한<input className={FIELD} type="date" required min={choice.noticeDates.issuedOn || undefined} value={choice.noticeDates.dueOn}
                  onChange={(event) => change(item.key, { noticeDates: { ...choice.noticeDates!, dueOn: event.target.value } })} /></label>}
                {changesCashflow && (choice.inclusion === "additional" || basis?.replaceableCosts?.[item.key]) ? <label className="sm:col-span-2 flex items-center gap-2">
                  <input type="checkbox" checked={!!choice.installments} onChange={(event) => change(item.key, {
                    installments: event.target.checked ? [blankInstallment(0), blankInstallment(1)] : undefined,
                  })} />
                  고지서의 분할 납부 일정 입력
                </label> : null}
                {choice.installments ? <InstallmentFields entries={choice.installments} issuedOn={choice.noticeDates.issuedOn}
                  onChange={(installments) => change(item.key, { installments })} /> : null}
                {choice.inclusion === "replace_existing" ? <ul className="text-xs text-slate-700 sm:col-span-2">
                  {replaceable.map((row, index) => <li key={index}>기존 M{row.previousMonthIndex}의 {won(row.previousAmountKrw)} 교체</li>)}
                </ul> : null}
                {changesCashflow ? <p className="text-xs text-slate-600 sm:col-span-2">
                  {basis?.calendarBaseMonth ? "기준월(M0) " + basis.calendarBaseMonth + "부터 납부기한이 속한 월차를 계산합니다."
                    : "고지 날짜로 비용을 추가하려면 달력에 연결된 기준월(M0)이 있는 계산을 선택하세요."}
                </p> : null}
              </div> : null}
            </div> : null}
            {choice.inclusion === "additional" && basis && !(choice.amountKind === "notified" && choice.noticeDates) ? <label>납부 월차 (M0~M{basis.lastMonthIndex})<input className={FIELD} type="number" min="0" max={basis.lastMonthIndex} step="1" required value={choice.month} onChange={(event) => change(item.key, { month: event.target.value })} /></label> : null}
            <label>근거 문서<select className={FIELD} value={choice.archiveId} onChange={(event) => change(item.key, { archiveId: event.target.value })} required>
              <option value="">보관 원본 선택</option>{review.documents.map((document) => <option key={document.archiveId} value={document.archiveId}>{document.fileName}</option>)}
            </select></label>
            <label>문서 위치<input className={FIELD} placeholder="예: 고지서 2쪽 또는 사업수지!D52" required maxLength={200} value={choice.location} onChange={(event) => change(item.key, { location: event.target.value })} /></label>
            <label className="md:col-span-2">포함 여부를 확인한 근거<input className={FIELD} required maxLength={choice.estimateFormula ? 600 - choice.estimateFormula.length - 3 : 600} value={choice.reason} onChange={(event) => change(item.key, { reason: event.target.value })} /></label>
          </div> : null}

          {choice && choice.inclusion !== "not_applicable" && choice.amountKind !== "paid" ? <div className="mt-3 border-t border-slate-200 pt-3 text-sm">
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={!!choice.payment} onChange={(event) => change(item.key, { payment: event.target.checked ? EMPTY_PAYMENT : undefined })} />
              {item.label} 실납부 증빙 기록
            </label>
            {choice.payment ? <div className="mt-2 grid gap-3 md:grid-cols-2">
              <p className="md:col-span-2 text-xs text-slate-600">영수증 한 건의 금액과 날짜를 보관합니다. 계산에는 위에서 채택한 금액을 씁니다.</p>
              <label>영수증 금액(원)<input className={FIELD} type="number" min="1" max="1000000000000000" step="1" required
                value={choice.payment.amount} onChange={(event) => change(item.key, { payment: { ...choice.payment!, amount: event.target.value } })} /></label>
              <label>실제 납부일<input className={FIELD} type="date" required value={choice.payment.date}
                onChange={(event) => change(item.key, { payment: { ...choice.payment!, date: event.target.value } })} /></label>
              <label>납부 증빙 문서<select className={FIELD} required value={choice.payment.archiveId}
                onChange={(event) => change(item.key, { payment: { ...choice.payment!, archiveId: event.target.value } })}>
                <option value="">보관 원본 선택</option>
                {review.documents.map((document) => <option key={document.archiveId} value={document.archiveId}>{document.fileName}</option>)}
              </select></label>
              <label>납부 증빙 위치<input className={FIELD} type="text" required maxLength={200} value={choice.payment.location}
                onChange={(event) => change(item.key, { payment: { ...choice.payment!, location: event.target.value } })} /></label>
            </div> : null}
          </div> : null}

          {item.key !== "school_site_charge" && choice ? <StatutoryLawEditionPreview costKey={item.key} endpoint={endpoint} /> : null}
          {item.key === "school_site_charge" && choice ? <div className="mt-4 border-t border-slate-200 pt-3">
            <h4 className="mb-2 text-sm font-bold text-slate-900">사업 사건일과 법령 판본</h4>
            <div className="grid gap-3 text-sm text-slate-800 md:grid-cols-2 xl:grid-cols-3">
              <label>사건일 상태<select className={FIELD} value={schoolEvent.status} onChange={(event) => {
                changeSchoolEvent({ ...EMPTY_SCHOOL_EVENT, status: event.target.value as SchoolEvent["status"] });
              }}>
                <option value="unknown">미확인</option><option value="actual">증빙이 있는 실제 사건일</option><option value="assumed">검토 가정일</option>
              </select></label>
              {schoolEvent.status !== "unknown" ? <>
                <label>검토 기준 사건<select className={FIELD} required value={schoolEvent.kind} onChange={(event) => changeSchoolEvent({ kind: event.target.value as SchoolEvent["kind"] })}>
                  <option value="">사건 선택</option>
                  {Object.entries(SCHOOL_EVENT_LABELS).map(([kind, label]) => <option key={kind} value={kind}>{label}</option>)}
                </select></label>
                <label>사업 사건일<input className={FIELD} type="date" min="1900-01-01" max="9999-12-31" required value={schoolEvent.eventDate} onChange={(event) => changeSchoolEvent({ eventDate: event.target.value })} /></label>
              </> : null}
              {schoolEvent.status === "actual" ? <>
                <label>사건 증빙 문서<select className={FIELD} required value={schoolEvent.archiveId} onChange={(event) => changeSchoolEvent({ archiveId: event.target.value })}>
                  <option value="">보관 원본 선택</option>
                  {review.documents.map((document) => <option key={document.archiveId} value={document.archiveId}>{document.fileName}</option>)}
                </select></label>
                <label>사건 증빙 위치<input className={FIELD} required maxLength={200} value={schoolEvent.location} onChange={(event) => changeSchoolEvent({ location: event.target.value })} /></label>
              </> : null}
            </div>
            {schoolEvent.status === "unknown" ? <p className="mt-2 text-xs text-slate-600">사건일 미확인으로 기록합니다. 문서 금액은 검토 계산에 채택할 수 있습니다.</p> :
              <button type="button" className="my-2 rounded border border-slate-300 px-3 py-1.5 text-sm font-semibold disabled:opacity-40"
                disabled={!schoolEvent.kind || !schoolEvent.eventDate || (schoolEvent.status === "actual" && (!schoolEvent.archiveId || !schoolEvent.location.trim()))}
                onClick={() => void checkSchoolBasis()}>{checkingBasis ? "조회 중…" : "사건일 법령 판본 조회"}</button>}
            {schoolBasis ? <>
              <SchoolLawBasisSummary basis={schoolBasis} />
              {choice.inclusion !== "not_applicable" && choice.inclusion !== "replace_existing" ? <SchoolSiteEstimateReview key={schoolBasis.basisHash}
                endpoint={endpoint + "/school-site-estimate"} event={schoolEventPayload()} basis={schoolBasis}
                documents={review.documents} onPick={pickSchoolEstimate} /> : null}
            </> : null}
          </div> : null}
        </fieldset>;
      }) : null}
      <button type="submit" disabled={saving || checkingBasis || waitingForSchoolBasis || waitingForNoticeBasis || !basis || !Object.keys(choices).length} className="rounded-lg bg-slate-950 px-4 py-2 text-sm font-bold text-white disabled:opacity-40">
        {saving ? "저장 중…" : "법정 비용 반영·계산 저장"}
      </button>
      {status ? <p role={status.kind === "error" ? "alert" : "status"} className={status.kind === "error" ? "text-sm text-rose-700" : "text-sm text-emerald-800"}>{status.message}</p> : null}
    </form>
  );
}

function InstallmentFields({ entries, issuedOn, onChange }: {
  entries: InstallmentDraft[]; issuedOn: string; onChange: (entries: InstallmentDraft[]) => void;
}) {
  return <div className="space-y-2 sm:col-span-2">
    {entries.map((entry, index) => {
      const update = (patch: Partial<InstallmentDraft>) =>
        onChange(entries.map((row) => row.id === entry.id ? { ...row, ...patch } : row));
      return <fieldset key={entry.id} className="grid gap-2 rounded border border-slate-200 p-2 sm:grid-cols-3">
        <legend className="px-1 text-xs font-semibold">{index + 1}회 납부</legend>
        <label>금액(원)<input className={FIELD} type="number" min="1" max="1000000000000000" step="1" required
          value={entry.amount} onChange={(event) => update({ amount: event.target.value })} /></label>
        <label>납부 기한<input className={FIELD} type="date" min={issuedOn || undefined} required
          value={entry.dueOn} onChange={(event) => update({ dueOn: event.target.value })} /></label>
        <label>고지서 위치<input className={FIELD} maxLength={200} required
          value={entry.location} onChange={(event) => update({ location: event.target.value })} /></label>
        {entries.length > 1 ? <button type="button" className="justify-self-start text-xs text-rose-700"
          onClick={() => onChange(entries.filter((row) => row.id !== entry.id))}>이 회차 삭제</button> : null}
      </fieldset>;
    })}
    <div className="flex flex-wrap items-center gap-3 text-xs">
      <button type="button" className="rounded border border-slate-300 px-2 py-1 font-semibold" disabled={entries.length >= 60}
        onClick={() => onChange([...entries, blankInstallment(Math.max(...entries.map((entry) => entry.id)) + 1)])}>납부 회차 추가</button>
      <span>합계 {won(entries.reduce((sum, entry) => sum + Number(entry.amount), 0))}</span>
    </div>
  </div>;
}
