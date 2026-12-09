"use client";

import { useState } from "react";
import {
  PROGRAM_REVENUE_COLLECTION_LABEL, programPriceSourceLabel, type ProgramRevenueBasis,
} from "../../lib/program-revenue-basis";

const MISSING_LABELS = { units: "수량", contractAreaPy: "계약면적", pricePerPy: "평당가" };
const integer = new Intl.NumberFormat("ko-KR", { maximumFractionDigits: 0 });

function display(value: number | null) {
  return value == null ? "—" : integer.format(value);
}

export function ProgramRevenueReview({ basis, saved, onSavePrices, busy = false }: {
  basis: ProgramRevenueBasis;
  saved: boolean;
  onSavePrices?: (prices: Record<string, number>) => void;
  busy?: boolean;
}) {
  const [values, setValues] = useState<Record<string, string>>({});
  const editable = saved || !onSavePrices ? [] : basis.rows.filter((row) => row.allowPriceOverride);
  const entered = editable.filter((row) => values[row.productId]?.trim());
  const prices = Object.fromEntries(entered.map((row) => [row.productId, Number(values[row.productId])]));
  const isValid = Object.values(prices).every((value) => Number.isSafeInteger(value) && value > 0);
  return (
    <details className="rounded-xl border border-slate-200 bg-white p-4 text-sm" open={basis.status === "incomplete" ? true : undefined}>
      <summary className="cursor-pointer font-bold text-slate-900">
        {saved ? "저장된 계산의 상품별 수입 근거" : "상품별 수입 구성 결과"}
      </summary>
      <p className="mt-3 text-slate-700">
        {basis.status === "incomplete"
          ? "누락 항목을 보완하면 상품별 합계가 총수입에 반영됩니다."
          : `상품별 추정 수입 합계 ${display(basis.amountKrw)}원`}
        {basis.collectionBasis ? ` · ${PROGRAM_REVENUE_COLLECTION_LABEL[basis.collectionBasis]}` : ""}
      </p>
      <p className="mt-1 text-xs text-slate-600">수량 × 계약면적 × 평당가로 산정합니다. 계산에는 계약면적 원값을 사용합니다.</p>
      <div className="mt-3 overflow-x-auto">
        <table className="w-full min-w-[44rem] text-left">
          <thead className="border-b border-slate-200 text-xs text-slate-600">
            <tr>{["상품", "수량", "계약면적(평)", "평당가(원)", "추정 수입(원)", "단가 근거·보완 항목"].map((label) =>
              <th key={label} scope="col" className="px-2 py-2">{label}</th>)}</tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {basis.rows.map((row) => (
              <tr key={row.productId}>
                <th scope="row" className="px-2 py-2 font-medium">{row.type}</th>
                {[row.units, row.contractAreaPy, row.pricePerPy, row.revenue].map((value, index) =>
                  <td key={index} className="whitespace-nowrap px-2 py-2 tabular-nums">{display(value)}</td>)}
                <td className="px-2 py-2">
                  {row.missing.length ? row.missing.map((key) => MISSING_LABELS[key]).join(" · ") + " 확인 필요"
                    : programPriceSourceLabel(row.priceSource)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {editable.length > 0 && onSavePrices && (
        <div className="mt-4 space-y-3 border-t border-slate-200 pt-4">
          <p className="font-semibold text-slate-900">상품별 검토용 계약면적 기준 단가</p>
          <div className="grid gap-2 sm:grid-cols-2">
            {editable.map((row) => <label key={row.productId} className="text-xs font-medium text-slate-700">
              {row.type} (원/평)
              <input type="number" inputMode="numeric" min={1} step={1} disabled={busy}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                value={values[row.productId] ?? ""}
                onChange={(event) => setValues({ ...values, [row.productId]: event.target.value })} />
            </label>)}
          </div>
          <button type="button" disabled={busy || entered.length === 0 || !isValid}
            className="rounded-lg bg-indigo-700 px-3 py-2 font-semibold text-white disabled:opacity-50"
            onClick={() => onSavePrices(prices)}>
            단가를 반영해 사업수지 구성
          </button>
        </div>
      )}
    </details>
  );
}
