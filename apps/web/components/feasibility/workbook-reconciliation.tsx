"use client";

import Link from "next/link";
import { useState } from "react";
import { apiBase, authHeaders } from "../../lib/auth-client";

type Metric = {
  key: string;
  label: string;
  unit: string;
  workbookValue: number | null;
  workingValue: number | null;
  differenceWon: number | null;
  status: string;
};

type CollectionBasisReview = {
  status: "group_reconciled" | "needs_review";
  baseMonth: string | null;
  lastMonth: string | null;
  periodCount: number | null;
  operatingReceiptsKrw: number | null;
  housingCollectionsByTypeAvailable: false;
  groups: Array<{
    key: string;
    label: string;
    sourceCell: string;
    amountKrw: number | null;
    firstReceiptMonth: string | null;
    lastReceiptMonth: string | null;
    monthlyReceipts?: Array<{ month: string; amountKrw: number; sourceCell: string }>;
  }>;
  housingTypes?: Array<{
    key: string;
    label: string;
    unitCount: number;
    declaredPlanRevenueKrw: number | null;
    sourceCell: string;
  }>;
  nextAction: string;
};

type CostLocator = { sheetName?: string; cell?: string };
type CapturedCostReview = {
  items: Array<{
    key: string;
    label: string;
    status: "scheduled" | "refunds_only" | "no_scheduled_payment" | "bundled_or_ambiguous" | "not_identified";
    rows: Array<{
      sourceRow: number;
      declaredTotalKrw: number | null;
      scheduledPaymentKrw: number;
      scheduledRefundKrw: number;
      sourceLocator: CostLocator;
      differenceKrw?: number | null;
      reconciliationStatus?: "matched" | "within_rounding_bound" | "different" | "declared_total_missing";
      transactions: Array<{
        calendarMonth: string;
        kind: "scheduled_payment" | "scheduled_refund";
        amountKrw: number;
        sourceLocator: CostLocator;
      }>;
    }>;
  }>;
};

type Reconciliation = {
  status: string;
  sourceDocument?: { archiveId?: string; originalFileName?: string; fileName?: string };
  rows: Array<Metric & {
    sourceCell?: string;
    sourceUnit?: string;
    nextAction?: string;
    workingReason?: string;
  }>;
  periodComparison?: { message: string };
  collectionBasisReview?: CollectionBasisReview;
  capturedCostReconciliation?: CapturedCostReview;
  calculationComparison?: { message: string; metrics?: Metric[] };
};

function valueText(value: number | null | undefined, unit: string) {
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
  return value.toLocaleString("ko-KR", { maximumFractionDigits: 0 }) + (unit === "KRW" ? "원" : "");
}

function monthRange(first: string | null, last: string | null) {
  if (!first || !last) return "미확인";
  return first === last ? first : `${first} ~ ${last}`;
}

function CollectionReview({ review }: { review: CollectionBasisReview }) {
  return <section aria-label="원본 월별 수금 대사" className="min-w-0 space-y-3 rounded-lg border border-re-border p-3 sm:p-4">
    <div className="flex flex-wrap items-baseline justify-between gap-2">
      <h3 className="font-bold">원본 월별 수금 대사</h3>
      <p className="text-sm font-medium text-re-secondary">
        {review.status === "group_reconciled" ? "수입 항목별 대사 확인" : "수입 근거 확인 필요"}
      </p>
    </div>
    <dl className="grid gap-3 sm:grid-cols-2">
      <div>
        <dt className="text-re-secondary">원본 달력</dt>
        <dd className="font-semibold">
          {monthRange(review.baseMonth, review.lastMonth)}
          {review.periodCount != null && ` · ${review.periodCount}개월`}
        </dd>
      </div>
      <div>
        <dt className="text-re-secondary">원본 운영 수입 합계</dt>
        <dd className="font-semibold tabular-nums">{valueText(review.operatingReceiptsKrw, "KRW")}</dd>
      </div>
    </dl>
    {review.groups.length > 0 && <ul className="divide-y divide-re-border border-y border-re-border">
      {review.groups.map((group) => <li key={group.key} className="min-w-0 py-2">
        <div className="grid gap-x-4 gap-y-1 sm:grid-cols-[minmax(0,1fr)_auto_9rem] sm:items-baseline">
          <div className="min-w-0">
            <p className="break-words font-medium">{group.label}</p>
            <p className="break-all text-xs text-re-secondary">{group.sourceCell}</p>
          </div>
          <p className="font-semibold tabular-nums">{valueText(group.amountKrw, "KRW")}</p>
          <p className="text-re-secondary">
            {group.amountKrw === 0 && !group.firstReceiptMonth && !group.lastReceiptMonth
              ? "수금 월 없음"
              : monthRange(group.firstReceiptMonth, group.lastReceiptMonth)}
          </p>
        </div>
        {!!group.monthlyReceipts?.length && <details className="mt-2">
          <summary className="cursor-pointer text-sm font-medium text-re-action">
            월별 수금 {group.monthlyReceipts.length}개월
          </summary>
          <ul className="mt-1 space-y-1">
            {group.monthlyReceipts.map((receipt) => <li key={receipt.month} className="flex flex-wrap gap-x-3 gap-y-1 py-1">
              <span>{receipt.month}</span>
              <span className="tabular-nums">{valueText(receipt.amountKrw, "KRW")}</span>
              <span className="break-all text-re-secondary">{receipt.sourceCell}</span>
            </li>)}
          </ul>
        </details>}
      </li>)}
    </ul>}
    {!!review.housingTypes?.length && <details>
      <summary className="cursor-pointer font-semibold">주택형별 원본 사업계획 금액</summary>
      <ul className="mt-2 space-y-2">
        {review.housingTypes.map((type) => <li key={type.key} className="flex flex-wrap gap-x-3 gap-y-1">
          <span className="font-medium">{type.label}</span>
          <span>{valueText(type.unitCount, "COUNT")}세대</span>
          <span className="tabular-nums">{valueText(type.declaredPlanRevenueKrw, "KRW")}</span>
          <span className="break-all text-re-secondary">{type.sourceCell}</span>
        </li>)}
      </ul>
    </details>}
    <p className="break-words font-medium">{review.nextAction}</p>
  </section>;
}

const costStatusLabels = {
  scheduled: "원본 계획 지출 확인",
  refunds_only: "원본 환입 확인",
  no_scheduled_payment: "원본에 계획 지출 없음",
  bundled_or_ambiguous: "비용 구분 확인 필요",
  not_identified: "원본 지출행 미확인",
};

function costReference(locator: CostLocator) {
  return [locator.sheetName, locator.cell].filter(Boolean).join("!");
}

function CapturedCostRows({ review }: { review: CapturedCostReview }) {
  return <section aria-label="원본 부담금·법정 비용" className="rounded-lg border border-re-border p-3 sm:p-4">
    <h3 className="font-bold">원본 부담금·법정 비용</h3>
    <p className="mt-1 text-re-secondary">Excel에 기재된 지출을 확인합니다. 고지 금액과 실제 납부는 별도 근거가 필요합니다.</p>
    <ul className="mt-2 divide-y divide-re-border">
      {review.items.map((item) => <li key={item.key} className="min-w-0 space-y-2 py-2">
        <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
          <p className="font-semibold">{item.label}</p>
          <p className="text-re-secondary">{costStatusLabels[item.status]}</p>
        </div>
        {item.rows.map((row) => <details key={row.sourceRow} className="min-w-0">
          <summary className="cursor-pointer break-words font-medium text-re-action">
            계획 지급 {valueText(row.scheduledPaymentKrw, "KRW")}
            {row.scheduledRefundKrw > 0 && " · 환입 " + valueText(row.scheduledRefundKrw, "KRW")}
          </summary>
          <p className="mt-1 break-all text-xs text-re-secondary">{costReference(row.sourceLocator)}</p>
          {row.declaredTotalKrw != null && <p className="text-xs text-re-secondary">원본 기재 소계 {valueText(row.declaredTotalKrw, "KRW")}</p>}
          {row.reconciliationStatus === "different" && <p className="text-xs text-re-danger">
            월별 순지출과 원본 소계 차이 {valueText(row.differenceKrw, "KRW")}
          </p>}
          {row.transactions.length > 0 && <ul className="mt-2 space-y-1">
            {row.transactions.map((transaction) => <li key={transaction.calendarMonth + transaction.kind} className="flex flex-wrap gap-x-3 gap-y-1">
              <span>{transaction.calendarMonth}</span>
              <span className="tabular-nums">{transaction.kind === "scheduled_refund" ? "환입 " : "지급 "}{valueText(transaction.amountKrw, "KRW")}</span>
              <span className="break-all text-re-secondary">{costReference(transaction.sourceLocator)}</span>
            </li>)}
          </ul>}
        </details>)}
      </li>)}
    </ul>
  </section>;
}

export function WorkbookReconciliation({ projectId }: { projectId: string }) {
  const [result, setResult] = useState<Reconciliation | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function load() {
    setBusy(true);
    setResult(null);
    setError("");
    try {
      const response = await fetch(`${apiBase}/projects/${encodeURIComponent(projectId)}/feasibility-input/workbook-reconciliation`, {
        cache: "no-store", headers: authHeaders("web"),
      });
      if (!response.ok) throw new Error("현재 프로젝트의 Excel 대사 자료를 불러오지 못했습니다.");
      setResult(await response.json() as Reconciliation);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Excel 대사를 완료하지 못했습니다.");
    } finally {
      setBusy(false);
    }
  }

  const sourceDocument = result?.sourceDocument;
  const fileName = sourceDocument?.originalFileName ?? sourceDocument?.fileName ?? "연결된 원본";

  return <details id="workbook-review" className="min-w-0 scroll-mt-24 rounded-xl border border-re-border bg-re-surface p-5">
    <summary className="cursor-pointer font-bold">Excel과 검토 입력 대사</summary>
    <p className="mt-2 text-sm text-re-secondary">원본 셀의 저장값과 현재 사업수지 입력을 원 단위로 대조합니다.</p>
    <button type="button" onClick={() => void load()} disabled={busy}
      className="mt-3 rounded-lg border border-re-border px-3 py-2 text-sm font-semibold text-re-action disabled:opacity-50">
      {busy ? "대사 중" : "최신 입력 대사"}
    </button>
    {error && <p role="alert" className="mt-2 text-sm text-re-danger">{error}</p>}
    {result && <div className="mt-4 space-y-3 text-sm">
      <p className="break-words font-semibold">
        {result.collectionBasisReview && sourceDocument?.archiveId ? <Link className="text-re-action underline" prefetch={false}
          href={`/project/${encodeURIComponent(projectId)}/documents/review?archiveId=${encodeURIComponent(sourceDocument.archiveId)}`}>
          {fileName}
        </Link> : fileName}
      </p>
      {result.rows.length ? <div className="overflow-x-auto">
        <table className="w-full text-left">
          <thead><tr className="border-b border-re-border">
            <th className="p-2" scope="col">항목과 출처</th><th className="p-2" scope="col">Excel 입력</th>
            <th className="p-2" scope="col">검토 입력</th><th className="p-2" scope="col">차이</th>
            <th className="p-2" scope="col">확인할 일</th>
          </tr></thead>
          <tbody>{result.rows.map((row) => <tr key={row.key} className="border-b border-re-border">
            <th className="min-w-36 p-2 font-medium" scope="row">{row.label}
              {row.sourceCell && <span className="block text-xs text-re-secondary">{row.sourceCell} {row.sourceUnit}</span>}
            </th>
            <td className="whitespace-nowrap p-2">{valueText(row.workbookValue, row.unit)}</td>
            <td className="whitespace-nowrap p-2">{valueText(row.workingValue, row.unit)}</td>
            <td className="whitespace-nowrap p-2">{valueText(row.differenceWon, row.unit)}</td>
            <td className="min-w-44 p-2">{row.nextAction ?? (row.status === "matched" ? "일치" : "입력 확인")}
              {row.workingReason && <span className="block text-xs text-re-secondary">{row.workingReason}</span>}
            </td>
          </tr>)}</tbody>
        </table>
      </div> : <p>대사할 Excel 입력을 확인할 수 없습니다. 보관된 사업수지의 검토 상태를 확인해 주세요.</p>}
      {result.periodComparison?.message && <p>{result.periodComparison.message}</p>}
      {result.collectionBasisReview && <CollectionReview review={result.collectionBasisReview} />}
      {result.capturedCostReconciliation && <CapturedCostRows review={result.capturedCostReconciliation} />}
      {result.calculationComparison?.message && <p className="font-semibold">{result.calculationComparison.message}</p>}
      <dl className="grid gap-2 sm:grid-cols-2">
        {result.calculationComparison?.metrics?.map((metric) => <div key={metric.key} className="rounded-lg border border-re-border p-3">
          <dt>{metric.label}</dt>
          <dd className="text-re-secondary">Excel 입력 {valueText(metric.workbookValue, metric.unit)} · 검토 입력 {valueText(metric.workingValue, metric.unit)}</dd>
        </div>)}
      </dl>
    </div>}
  </details>;
}
