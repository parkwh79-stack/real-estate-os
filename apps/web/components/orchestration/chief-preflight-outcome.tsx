import Link from "next/link";
import { projectWorkspaceHref } from "../../lib/project-navigation";
import { ArrowRight, CheckCircle2, CircleDashed, FileText } from "lucide-react";
import type { ChiefPreflightCashFlowReview, ChiefPreflightFundingReview, ChiefPreflightMarketPriceReview, ChiefPreflightMaterial, ChiefPreflightResult, ChiefPreflightSourceLocator } from "../../lib/chief-deal-orchestration";
import { ProjectWorkspaceLink } from "../layout/project-workspace-link";
import styles from "./chief-deal-room-workspace.module.css";

const lookupLabels: Record<ChiefPreflightResult["publicLookups"][number]["status"], string> = {
  checked: "조회 확인",
  available: "기존 근거 활용",
  failed: "조회 실패",
  unavailable: "연결 이용 불가",
  needs_input: "조회 조건 필요",
  deferred: "추가 확인 대기",
  empty: "조회 결과 없음",
};

const marketAssetLabels: Record<string, string> = {
  apartment: "아파트", commercial: "상업·업무시설", officetel: "오피스텔",
  land: "토지", row_house: "연립·다세대", detached_house: "단독·다가구",
};
const lookupUnits: Record<string, string> = { market: "개 유형" };
const wholeNumber = new Intl.NumberFormat("ko-KR", { maximumFractionDigits: 0 });

function amount(value: number | null | undefined) {
  return typeof value === "number" && Number.isFinite(value) ? wholeNumber.format(value) + "원" : "미확인";
}

export function preflightSourceLabels(locators?: ChiefPreflightSourceLocator[]) {
  return [...new Set((locators ?? []).flatMap((source) => {
    const name = source.documentName || source.sourceName;
    if (name === "저장된 프로젝트 입력") return [];
    const page = source.pageNumber != null && source.pageNumber !== "" ? source.pageNumber + "쪽" : null;
    const label = [name, page, source.sheetName, source.cellRange ?? source.cell].filter(Boolean).join(" · ");
    return label ? [label] : [];
  }))].slice(0, 3);
}

function CashFlowSourceReview({ review, projectId }: { review: ChiefPreflightCashFlowReview; projectId: string }) {
  const calendar = review.periodKind === "calendar_monthly";
  const metrics = [
    { label: "원본 계획 총매출", value: review.businessDeclaredTotals?.total_revenue },
    { label: "원본 계획 총사업비", value: review.businessDeclaredTotals?.total_cost },
    { label: "영업 현금 수입", value: review.operatingReceiptsKrw },
    { label: "영업 현금 지급", value: review.operatingPaymentsKrw },
    { label: "조달 전 최대 자금 부족", value: review.peakUnfinancedOperatingRequirementKrw },
  ];
  return <section aria-label="원본 사업수지 현금흐름" className="space-y-3 rounded-xl bg-re-subtle p-3 sm:p-4">
    <div className="flex flex-wrap items-start justify-between gap-2">
      <div className="min-w-0">
        <h4 className="flex items-center gap-2 font-bold text-re-text"><FileText className="h-4 w-4 shrink-0" aria-hidden="true" />원본 사업수지 현금흐름</h4>
        <p className="mt-1 break-all text-sm text-re-secondary">
          {review.sourceDocument?.originalFileName ?? "보관 사업수지 Excel"}
          {calendar && review.calendarStart ? " · 기준월 " + review.calendarStart : ""}
          {Number.isSafeInteger(review.periodCount) && review.periodCount > 0 ? " · " + wholeNumber.format(review.periodCount) + (calendar ? "개월" : "개 기간") : ""}
        </p>
      </div>
      <ProjectWorkspaceLink projectId={projectId} path="documents/review" className="inline-flex min-h-9 items-center gap-1 text-sm font-semibold text-re-action hover:underline">
        원본 문서 검토 <ArrowRight className="h-4 w-4" aria-hidden="true" />
      </ProjectWorkspaceLink>
    </div>
    <dl className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-5">
      {metrics.map(({ label, value }) => <div key={label} className="min-w-0 rounded-lg bg-re-surface px-2 py-2">
        <dt className="text-xs text-re-secondary">{label}</dt>
        <dd className="break-words text-sm font-bold tabular-nums text-re-text">{amount(value)}</dd>
        {label === "조달 전 최대 자금 부족" && review.peakPeriod ? <dd className="break-words text-xs text-re-secondary">부족 시점 {review.peakPeriod}</dd> : null}
      </div>)}
    </dl>
    <p className="text-xs leading-5 text-re-secondary">보관 Excel에서 읽은 계획 금액과 현금 움직임입니다. 이 결과는 사전 분석용이며 정식 금융 심사에서 근거를 확인합니다.</p>
  </section>;
}

function FundingSourceReview({ review }: { review: ChiefPreflightFundingReview }) {
  return <section aria-label="원본 PF 계획 대조" className="rounded-xl border border-re-border p-3 sm:p-4">
    <h4 className="font-bold text-re-text">원본 PF 계획 대조</h4>
    <dl className="mt-2 grid grid-cols-2 gap-2">
      <div className="min-w-0 rounded-lg bg-re-subtle p-2"><dt className="text-xs text-re-secondary">원본 PF 계획 한도</dt>
        <dd className="break-words text-sm font-bold tabular-nums">{amount(review.workbookPlannedPfLimitKrw)}</dd></div>
      <div className="min-w-0 rounded-lg bg-re-subtle p-2"><dt className="text-xs text-re-secondary">부족액과 계획 한도의 차이</dt>
        <dd className="break-words text-sm font-bold tabular-nums">{amount(review.peakLessWorkbookPlannedPfLimitKrw)}</dd></div>
    </dl>
    <p className="mt-2 text-xs leading-5 text-re-secondary">조달 전 운영 부족액에서 Excel의 PF 계획 한도를 뺀 값입니다.</p>
    {review.unconfirmedItems?.length ? <ul aria-label="정식 심사에서 확인할 조달 조건" className="mt-1 space-y-1 text-xs text-re-secondary">
      {review.unconfirmedItems.map((item) => <li key={item}>{item}</li>)}
    </ul> : null}
    <details className="mt-2 text-sm text-re-secondary">
      <summary className="cursor-pointer font-semibold">원본 조달 일정 금액</summary>
      <p className="mt-1 break-words text-xs leading-5">예정 PF 인출 {amount(review.scheduledPfDrawKrw)} · 원금 상환 {amount(review.scheduledPrincipalRepaymentKrw)} · 자기자본 투입 {amount(review.scheduledEquityContributionKrw)}</p>
    </details>
  </section>;
}

const reviewPriceLabels = { presaleOffers: "분양 공고가", presales: "분양 계약가", transactions: "신고 실거래가" };
const areaBasisLabels: Record<string, string> = { exclusive: "전용", supply: "공급", contract: "계약" };

function MarketPriceReview({ review, projectId, track }: {
  review: ChiefPreflightMarketPriceReview;
  projectId: string;
  track: string;
}) {
  const reviewPath = projectWorkspaceHref(projectId, "documents/review", track);
  return <section aria-label="사업성 검토에 전달된 시장 가격 근거" className="space-y-2 rounded-xl border border-re-border p-3 sm:p-4">
    <h4 className="font-bold text-re-text">사업성 검토에 전달된 시장 가격 근거</h4>
    <p className="text-xs leading-5 text-re-secondary">검토된 비교사례의 평당 중간값입니다. 주택형별 사업 매출은 채택한 분양가와 수금 일정으로 계산합니다.</p>
    <ul className="grid gap-2 lg:grid-cols-2">
      {review.subjects.map((subject, index) => <li key={index} className="min-w-0 rounded-lg bg-re-subtle p-2.5">
        <p className="break-words text-sm font-semibold text-re-text">
          {subject.productName || marketAssetLabels[subject.productType] || "검토 상품"} · {areaBasisLabels[subject.areaBasis] || "비교 면적"} {wholeNumber.format(subject.areaSqm)}㎡
        </p>
        <p className="text-xs text-re-secondary">비교 기준일 {subject.baseDate}</p>
        <ul className="mt-2 space-y-2">
          {subject.referencePrices.map((reference) => <li key={reference.kind}>
            <p className="break-words text-xs text-re-text">
              {reviewPriceLabels[reference.kind]} · {wholeNumber.format(reference.count)}건 · 평당 {amount(reference.medianPerPy)}
            </p>
            <div className="flex flex-wrap gap-x-2 text-xs text-re-action">
              {reference.sourceLocators.map((source, sourceIndex) => {
                const where = [
                  source.pageNumber == null ? null : source.pageNumber + "쪽",
                  source.sheetName,
                  source.cellReference ?? (source.row == null ? null : source.row + "행"),
                ].filter(Boolean).join(" ");
                return <Link key={sourceIndex} href={reviewPath + (reviewPath.includes("?") ? "&" : "?") + "archiveId=" + encodeURIComponent(source.archiveId)}
                  className="inline-flex min-h-8 items-center hover:underline">{where ? "근거 " + where : "근거 문서 " + (sourceIndex + 1)}</Link>;
              })}
            </div>
          </li>)}
        </ul>
      </li>)}
    </ul>
  </section>;
}

export function ChiefPreflightOutcome({ result, projectId, podTitles, pendingLookups }: {
  result: ChiefPreflightResult;
  projectId: string;
  pendingLookups: ChiefPreflightMaterial[];
  podTitles: Readonly<Partial<Record<string, string>>>;
}) {
  const cashFlow = result.pods.map((pod) => pod.sourceCashFlowReview).find((review) =>
    review?.status === "replayed" && review.sourceBasis === "captured_workbook_cash_flow"
    && review.analysisOnly === true && review.reportEligible === false);
  const marketPrice = result.pods.find((pod) => pod.podKey === "feasibility_cashflow")?.marketPriceBenchmarkReview;
  const verifiedMarketPrice = marketPrice?.status === "available" && marketPrice.analysisOnly === true
    && marketPrice.reportEligible === false && marketPrice.subjects.length > 0;
  const funding = cashFlow?.resultHash ? result.pods.find((pod) => pod.podKey === "pf_credit")?.sourceCashFlowFundingReview : undefined;
  const verifiedFunding = funding?.status === "review_required"
    && funding.comparisonBasis === "captured_workbook_plan_limit_vs_peak_before_all_financing"
    && funding.sourceResultHash === cashFlow?.resultHash && funding.analysisOnly === true && funding.reportEligible === false;
  const transmissions = new Map<string, { from: string; to: string; accepted: boolean }>();
  for (const transfer of result.handoffs ?? []) {
    if (transfer.handoffType !== "preflight_agent_result" || transfer.payload?.analysisOnly !== true) continue;
    const from = podTitles[transfer.payload.fromPod ?? ""];
    const to = podTitles[transfer.payload.toPod ?? ""];
    if (!from || !to) continue;
    transmissions.set(from + ":" + to, { from, to, accepted: transfer.status === "accepted" });
  }
  if (!cashFlow && !verifiedMarketPrice && !result.publicLookups.length && !transmissions.size && !pendingLookups.length) return null;
  return <section aria-labelledby="deal-auto-evidence" className={styles.panel + " space-y-4 p-4 sm:p-5"}>
    <h3 id="deal-auto-evidence" className="flex items-center gap-2 font-bold text-re-text">
      <CheckCircle2 className="h-5 w-5 text-re-action" aria-hidden="true" />자동 검토 결과
    </h3>
    {cashFlow ? <CashFlowSourceReview review={cashFlow} projectId={projectId} /> : null}
    {verifiedFunding ? <FundingSourceReview review={funding} /> : null}
    {verifiedMarketPrice ? <MarketPriceReview review={marketPrice} projectId={projectId} track={result.workflowTrack} /> : null}
    {result.publicLookups.length ? <section aria-label="공개자료 조회 결과">
      <ul className="grid gap-2 md:grid-cols-2">
        {result.publicLookups.map((lookup) => {
          const confirmed = lookup.status === "checked" || lookup.status === "available";
          const quantity = Number.isSafeInteger(lookup.requestedCount) && (lookup.requestedCount ?? 0) > 0
            ? " · " + (lookup.checkedCount ?? 0) + "/" + lookup.requestedCount + (lookupUnits[lookup.key] ?? "필지") : "";
          const Icon = confirmed ? CheckCircle2 : CircleDashed;
          return <li key={lookup.key} className="flex min-w-0 items-start gap-2 rounded-lg border border-re-border px-3 py-2 text-sm">
            <Icon className="mt-0.5 h-4 w-4 shrink-0 text-re-action" aria-hidden="true" />
            <div className="min-w-0">
              <p className="font-semibold text-re-text">{lookupLabels[lookup.status] ?? "상태 확인 필요"}</p>
              <p className="break-words text-xs leading-5 text-re-secondary">{lookup.label}{quantity} · {lookup.message}</p>
              {lookup.comparisonScope === "district" && lookup.previewOnly ? <p className="mt-1 text-xs text-re-secondary">
                {lookup.comparisonBasis === "registered_workbook" ? "보관 Excel의 상품 유형 기준 · " : ""}
                시군구·유형별 참고 조회
              </p> : null}
              {lookup.segmentResults?.length ? <ul aria-label="부동산 유형별 조회" className="mt-2 space-y-1 text-xs text-re-secondary">
                {lookup.segmentResults.map((segment) => <li key={segment.assetType}>
                  {marketAssetLabels[segment.assetType] ?? "기타 유형"} · {lookupLabels[segment.status]}
                  {segment.status === "checked" ? " " + wholeNumber.format(segment.resultCount) + "건" : ""}
                </li>)}
              </ul> : null}
            </div>
          </li>;
        })}
      </ul>
      <p className="mt-2 text-xs leading-5 text-re-secondary">공개 근거는 이번 분석에서만 사용합니다. 공사 견적·대출 약정·최종 승인 자료는 원본 확인이 필요합니다.</p>
    </section> : null}
    {pendingLookups.length ? <section aria-label="Pod가 이어서 확인할 항목" className="rounded-lg bg-re-subtle px-3 py-2">
      <h4 className="text-sm font-semibold text-re-text">Pod가 이어서 확인할 항목 {pendingLookups.length}건</h4>
      <ul className="mt-1 space-y-1 text-sm text-re-secondary">
        {pendingLookups.map((item) => <li key={item.itemId}>{item.description}
          {item.lookupStatus === "failed" ? <span className="ml-2 text-xs font-semibold">조회 재시도</span> : null}
        </li>)}
      </ul>
    </section> : null}
    {transmissions.size ? <details className="rounded-lg border border-re-border px-3 py-2">
      <summary className="cursor-pointer text-sm font-semibold text-re-text">검토 영역 간 결과 전달 {transmissions.size}건</summary>
      <ul className="mt-2 grid gap-1 text-sm text-re-secondary sm:grid-cols-2">
        {[...transmissions].map(([key, { from, to, accepted }]) => <li key={key}>{from} → {to} · {accepted ? "검토에 전달" : "추가 확인 필요"}</li>)}
      </ul>
    </details> : null}
  </section>;
}
