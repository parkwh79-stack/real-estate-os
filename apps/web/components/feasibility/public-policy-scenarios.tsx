"use client";

import { useState, type FormEvent } from "react";
import { apiBase, authHeaders } from "../../lib/auth-client";

type Source = { archiveId: string; fileName: string };
type Basis = { calculationRunId: string; inputHash: string; resultHash: string; period: { rowCount: number } };
type Alternative = {
  title: string; archiveId: string; location: string; landCessionSqm: string;
  cashKrw: string; cashPeriod: string; facilityKrw: string; facilityPeriod: string; recognizedKrw: string;
};
type Result = {
  baselineTotalCostKrw: number;
  baselinePeakFundingGapKrw: number;
  scenarios: Array<{
    title: string; landCessionSqm: number; recognizedValueKrw: number | null;
    facilityCost: { amountKrw: number } | null; cashPayment: { amountKrw: number } | null;
    totalProjectCostKrw: number; peakFundingGapKrw: number;
    sourceLocator: { fileName: string; location: string };
  }>;
};

const blank: Alternative = {
  title: "", archiveId: "", location: "", landCessionSqm: "", cashKrw: "", cashPeriod: "",
  facilityKrw: "", facilityPeriod: "", recognizedKrw: "",
};
const inputClass = "mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm";
const number = new Intl.NumberFormat("ko-KR", { maximumFractionDigits: 0 });
const fields: Array<{ key: keyof Alternative; name: string; maxLength?: number; step?: string }> = [
  { key: "title", name: "대안 이름", maxLength: 100 },
  { key: "location", name: "원본 쪽 또는 셀 위치", maxLength: 200 },
  { key: "landCessionSqm", name: "토지 제공 면적(㎡)", step: "any" },
  { key: "recognizedKrw", name: "근거에 기재된 인정가액(원)" },
  { key: "facilityKrw", name: "추가 시설 공사비(원)" },
  { key: "facilityPeriod", name: "시설 공사비 지급 기간" },
  { key: "cashKrw", name: "추가 현금 납부액(원)" },
  { key: "cashPeriod", name: "현금 납부 기간" },
];

export function PublicPolicyScenarios({ projectId, basis, sources }: {
  projectId: string;
  basis: Basis | undefined;
  sources: Source[];
}) {
  const [options, setOptions] = useState<Alternative[]>([{ ...blank }]);
  const [confirmed, setConfirmed] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<Result | null>(null);

  const enabled = Boolean(basis && sources.length);
  function update(index: number, key: keyof Alternative, value: string) {
    setResult(null);
    setOptions(options.map((option, position) => position === index ? { ...option, [key]: value } : option));
  }

  async function compare(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!basis || !confirmed) return;
    setPending(true);
    setError("");
    setResult(null);
    try {
      const scenarios = options.map((item) => ({
        title: item.title, archiveId: item.archiveId, location: item.location,
        landCessionSqm: Number(item.landCessionSqm),
        recognizedValueKrw: item.recognizedKrw === "" ? null : Number(item.recognizedKrw),
        facilityCost: item.facilityKrw === "" ? null : { amountKrw: Number(item.facilityKrw), periodIndex: Number(item.facilityPeriod) - 1 },
        cashPayment: item.cashKrw === "" ? null : { amountKrw: Number(item.cashKrw), periodIndex: Number(item.cashPeriod) - 1 },
      }));
      const response = await fetch(apiBase + "/projects/" + encodeURIComponent(projectId) + "/public-policy/scenarios/preview", {
        method: "POST",
        headers: { ...authHeaders(), "Content-Type": "application/json" },
        body: JSON.stringify({
          calculationBasis: { calculationRunId: basis.calculationRunId, inputHash: basis.inputHash, resultHash: basis.resultHash },
          additionalCostsConfirmed: confirmed,
          scenarios,
        }),
      });
      const body = await response.json();
      if (!response.ok) throw new Error(typeof body?.detail === "string" ? body.detail : "대안 비교를 처리하지 못했습니다.");
      setResult(body as Result);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "대안 비교에 실패했습니다.");
    } finally {
      setPending(false);
    }
  }

  return <details id="public-policy-scenarios" className="rounded-2xl border border-slate-200 bg-white p-5">
    <summary className="cursor-pointer font-bold text-slate-950">공공기여 대안 비교</summary>
    <p className="my-3 text-sm text-slate-600">토지 제공 면적과 인정가액을 기록하고, 시설 공사비·현금 납부만 조달 전 현금흐름에 더합니다. 결과는 화면에서 확인할 수 있습니다.</p>
    {!enabled ? <p className="text-sm text-slate-700">위에서 사업수지 계산을 선택하고 프로젝트에 비교 근거 원본을 등록하세요.</p> :
      <form onSubmit={compare} className="space-y-4">
        <p className="text-xs text-slate-600">납부 기간은 선택 계산의 첫 기간을 1로 입력합니다. 최대 {basis?.period.rowCount}기간입니다.</p>
        {options.map((option, index) => (
          <fieldset key={index} disabled={pending} className="grid gap-3 rounded-lg border border-slate-200 p-3 sm:grid-cols-2">
            <legend className="px-1 text-sm font-semibold">대안 {index + 1}</legend>
            <label className="text-sm font-medium sm:col-span-2">근거 원본
              <select required className={inputClass} value={option.archiveId} onChange={(event) => update(index, "archiveId", event.target.value)}>
                <option value="">보관 원본 선택</option>
                {sources.map((source) => <option key={source.archiveId} value={source.archiveId}>{source.fileName}</option>)}
              </select>
            </label>
            {fields.map(({ key, name, maxLength, step }) => {
              const period = key === "cashPeriod" || key === "facilityPeriod";
              const required = Boolean(maxLength || (key === "cashPeriod" && option.cashKrw) || (key === "facilityPeriod" && option.facilityKrw));
              return <label key={key} className="text-sm font-medium">{name}
                <input className={inputClass} type={maxLength ? "text" : "number"} maxLength={maxLength}
                  min={maxLength ? undefined : period ? 1 : 0} max={period ? basis?.period.rowCount : undefined}
                  step={step ?? 1} required={required} value={option[key]}
                  onChange={(event) => update(index, key, event.target.value)} />
              </label>;
            })}
            {options.length > 1 && <button type="button" className="justify-self-start text-sm text-slate-700 underline"
              onClick={() => { setResult(null); setOptions(options.filter((_, position) => position !== index)); }}>
              이 대안 빼기
            </button>}
          </fieldset>
        ))}
        <label className="flex items-start gap-2 text-sm font-medium">
          <input type="checkbox" checked={confirmed} disabled={pending} className="mt-1"
            onChange={(event) => { setResult(null); setConfirmed(event.target.checked); }} />
          입력한 시설비와 현금 납부액이 기준 사업수지에 이미 포함되지 않았음을 확인했습니다.
        </label>
        <div className="flex flex-wrap gap-2">
          <button type="button" disabled={pending || options.length >= 6} className="rounded-lg border border-slate-300 px-3 py-2 text-sm font-semibold disabled:opacity-50"
            onClick={() => { setResult(null); setOptions([...options, { ...blank }]); }}>대안 추가</button>
          <button type="submit" disabled={pending || !confirmed} className="rounded-lg bg-blue-700 px-3 py-2 text-sm font-semibold text-white disabled:opacity-50">
            {pending ? "비교 중" : "대안 계산"}
          </button>
        </div>
      </form>}
    {error && <p role="alert" className="mt-3 text-sm text-red-800">{error}</p>}
    {result && <>
      <p className="mt-4 text-sm text-slate-700">기준 사업비 {number.format(result.baselineTotalCostKrw)}원 · 조달 전 최대 부족액 {number.format(result.baselinePeakFundingGapKrw)}원</p>
      <div className="mt-2 overflow-x-auto">
        <table className="w-full min-w-[43rem] text-left text-sm">
          <thead className="bg-slate-50"><tr>{["대안·근거", "토지 제공", "시설비", "현금 납부", "인정가액", "총사업비", "최대 부족액"].map((label) =>
            <th className="px-2 py-2" key={label}>{label}</th>)}</tr></thead>
          <tbody className="divide-y divide-slate-100">{result.scenarios.map((row, index) => <tr key={index}>
            <th className="px-2 py-2 font-medium">{row.title}<span className="block text-xs text-slate-600">{row.sourceLocator.fileName} · {row.sourceLocator.location}</span></th>
            <td className="px-2 py-2">{number.format(row.landCessionSqm)}㎡</td>
            {[row.facilityCost?.amountKrw, row.cashPayment?.amountKrw, row.recognizedValueKrw,
              row.totalProjectCostKrw, row.peakFundingGapKrw].map((value, cell) =>
              <td key={cell} className="whitespace-nowrap px-2 py-2">{value == null ? "—" : number.format(value) + "원"}</td>)}
          </tr>)}</tbody>
        </table>
      </div>
    </>}
  </details>;
}
