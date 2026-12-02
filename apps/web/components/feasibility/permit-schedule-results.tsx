"use client";

import Link from "next/link";
import { archiveReviewPath, drawKey, type ArchiveSource } from "./draw-condition-editor";
import { drawReasons, evidenceStatuses } from "./draw-condition-results";

type ScenarioSummary = {
  firstOperatingShortfallDate: string | null;
  peakOperatingShortfall: number;
  endingOperatingCash: number;
  totalOperatingDrawn: number;
  pendingOperatingMovementCount: number;
  pendingOperatingDrawCount: number;
  totalDrawn: number;
  totalInterestAccrued: number;
  peakMaturityShortfall: number | null;
};

type OperatingRow = {
  date: string;
  openingCash: number;
  receipts: number;
  operatingDrawn: number;
  constructionPayments: number;
  otherPayments: number;
  closingCash: number;
  shortfall: number;
};

type Decision = {
  date: string;
  trancheId: string;
  drawn: number;
  reason: string | null;
  conditionReview?: {
    otherConditionsMet: boolean;
    conditions: { label: string; status: string }[];
  };
};

type Scenario = { summary: ScenarioSummary; operatingLedger: OperatingRow[]; draws: Decision[] };
type MovementChange = {
  movementId: string;
  label: string;
  amount: number;
  baselineDate: string;
  revisedDate: string;
  source?: ArchiveSource | null;
};
type DrawChange = { trancheId: string; requested: number; baselineDate: string; revisedDate: string };

export type PermitScheduleReview = {
  baselinePermitDate: string;
  revisedPermitDate: string;
  delayDays: number;
  asOfDate: string;
  permitSource?: ArchiveSource | null;
  movedPayments: MovementChange[];
  movedDraws: DrawChange[];
  baseline: Scenario;
  revised: Scenario;
};

const moneyMetrics = [
  ["peakOperatingShortfall", "최대 운영자금 부족액"],
  ["endingOperatingCash", "기말 순자금 (부족 포함)"],
  ["totalOperatingDrawn", "운영계정 PF 유입액"],
  ["totalDrawn", "전체 PF 인출액"],
  ["totalInterestAccrued", "발생 이자"],
  ["peakMaturityShortfall", "최대 만기 부족액"],
] as const;

function SourceLink({ projectId, source }: { projectId: string; source: ArchiveSource }) {
  return <span>
    <Link className="text-re-action underline" href={archiveReviewPath(projectId, source.archiveId)}
      target="_blank" rel="noreferrer">{source.fileName}</Link>
    {" · "}{source.location}
  </span>;
}

function DecisionText({ decision, date, asOfDate, money }: {
  decision: Decision | undefined; date: string; asOfDate: string; money: (value: unknown) => string;
}) {
  if (date > asOfDate) return <span className="text-re-secondary">분석 기준일 이후 · 미계산</span>;
  if (!decision) return <span className="text-re-secondary">인출 결과 없음</span>;
  if (!decision.reason) return <span>인출 {money(decision.drawn)}</span>;
  const blockers = decision.conditionReview?.conditions.filter((condition) => condition.status !== "met") ?? [];
  const otherConditionsMissing = decision.conditionReview?.otherConditionsMet === false;
  return <div className="space-y-1 text-re-danger">
    <p>보류 · {drawReasons[decision.reason] ?? "조건 확인 필요"}</p>
    {!!blockers.length && <ul className="list-disc pl-4">
      {blockers.map((condition, index) => <li key={index}>
        {condition.label} · {evidenceStatuses[condition.status] ?? "확인 필요"}
      </li>)}
    </ul>}
    {otherConditionsMissing && <p>검토 입력의 다른 인출 조건도 미충족입니다.</p>}
  </div>;
}

function OperatingLedger({ label, rows, money }: { label: string; rows: OperatingRow[]; money: (value: unknown) => string }) {
  if (!rows.length) return null;
  const tableFields = [
    ["openingCash", "기초 순자금"], ["receipts", "운영 입금"], ["operatingDrawn", "PF 유입"],
    ["constructionPayments", "공사비 지급"], ["otherPayments", "기타 지급"],
    ["closingCash", "기말 순자금"], ["shortfall", "부족액"],
  ] as const;
  return <details className="text-sm">
    <summary className="cursor-pointer font-semibold">{label} 날짜별 운영계정</summary>
    <div className="mt-2 overflow-x-auto">
      <table aria-label={label + " 날짜별 운영계정"} className="w-full whitespace-nowrap text-left">
        <thead><tr className="border-b border-re-border">
          <th scope="col" className="p-2">날짜</th>
          {tableFields.map(([key, title]) => <th key={key} scope="col" className="p-2">{title}</th>)}
        </tr></thead>
        <tbody>{rows.map((row) => <tr key={row.date} className="border-b border-re-border">
          <th scope="row" className="p-2 font-normal">{row.date}</th>
          {tableFields.map(([key]) => <td key={key} className="p-2 tabular-nums">{money(row[key])}</td>)}
        </tr>)}</tbody>
      </table>
    </div>
  </details>;
}

type PendingFixedDraw = { trancheId: string; drawDate: string; requested?: number };

function readPendingFixedDraws(inputSnapshot: Record<string, unknown> | undefined, asOfDate: string): PendingFixedDraw[] {
  const selection = inputSnapshot?.permitScheduleSelection as { operatingDraws?: unknown } | undefined;
  if (!Array.isArray(selection?.operatingDraws)) return [];
  const assumptions = inputSnapshot?.assumptions as { tranches?: unknown } | undefined;
  const requests = new Map<string, number>();
  if (Array.isArray(assumptions?.tranches)) {
    for (const tranche of assumptions.tranches) {
      if (typeof tranche?.trancheId !== "string" || !Array.isArray(tranche.draws)) continue;
      for (const draw of tranche.draws) {
        if (typeof draw?.date === "string" && Number.isSafeInteger(draw.amount) && draw.amount > 0) {
          requests.set(drawKey(tranche.trancheId, draw.date), draw.amount);
        }
      }
    }
  }
  return selection.operatingDraws.flatMap((item) => {
    if (item?.shiftWithPermit !== false || typeof item.trancheId !== "string"
        || typeof item.drawDate !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(item.drawDate)
        || item.drawDate <= asOfDate) return [];
    return [{ trancheId: item.trancheId, drawDate: item.drawDate, requested: requests.get(drawKey(item.trancheId, item.drawDate)) }];
  });
}

export function PermitScheduleResults({ projectId, review, inputSnapshot, money }: {
  projectId: string; review: PermitScheduleReview; inputSnapshot?: Record<string, unknown>; money: (value: unknown) => string;
}) {
  const { baseline, revised } = review;
  const pendingFixedDraws = readPendingFixedDraws(inputSnapshot, review.asOfDate);
  const baselineDraws = new Map(baseline.draws.map((draw) => [drawKey(draw.trancheId, draw.date), draw]));
  const revisedDraws = new Map(revised.draws.map((draw) => [drawKey(draw.trancheId, draw.date), draw]));
  const amounts = [baseline.summary, revised.summary];
  const hasPending = amounts.some((summary) => summary.pendingOperatingMovementCount > 0 || summary.pendingOperatingDrawCount > 0);
  const shiftedDrawKeys = new Set(review.movedDraws.map((draw) => drawKey(draw.trancheId, draw.revisedDate)));
  const otherBlockedDraws = revised.draws.filter((draw) => draw.reason && !shiftedDrawKeys.has(drawKey(draw.trancheId, draw.date)));

  return <section aria-label="인허가 일정 비교 결과" className="space-y-4 rounded-lg border border-re-border p-3">
    <div className="space-y-1">
      <h3 className="font-bold">인허가 일정 비교 결과</h3>
      <p className="text-sm">{review.baselinePermitDate} → {review.revisedPermitDate} · {review.delayDays.toLocaleString("ko-KR")}일 지연</p>
      <p className="text-sm text-re-secondary">분석 기준일 {review.asOfDate}까지 입력한 운영계정 일정을 비교했습니다.</p>
      {review.permitSource && <p className="break-words text-sm">인허가 일정 근거 <SourceLink projectId={projectId} source={review.permitSource} /></p>}
    </div>
    <div className="overflow-x-auto">
      <table aria-label="기준안과 변경안 비교" className="w-full min-w-[28rem] text-left text-sm">
        <thead><tr className="border-b border-re-border">
          <th scope="col" className="p-2">검토 항목</th>
          <th scope="col" className="p-2">기준안</th>
          <th scope="col" className="p-2">변경안</th>
        </tr></thead>
        <tbody>
          <tr className="border-b border-re-border bg-re-subtle font-semibold">
            <th scope="row" className="p-2">첫 운영자금 부족일</th>
            {amounts.map((summary, index) => <td key={index} className="p-2">
              {summary.firstOperatingShortfallDate ?? "기간 내 부족 없음"}
            </td>)}
          </tr>
          {moneyMetrics.map(([key, label]) => <tr key={key} className="border-b border-re-border">
            <th scope="row" className="p-2 font-normal">{label}</th>
            {amounts.map((summary, index) => <td key={index} className="whitespace-nowrap p-2 tabular-nums">{money(summary[key])}</td>)}
          </tr>)}
          {hasPending && <tr className="border-b border-re-border text-re-secondary">
            <th scope="row" className="p-2 font-normal">분석 기준일 이후 · 미계산</th>
            {amounts.map((summary, index) => <td key={index} className="p-2">
              거래 {summary.pendingOperatingMovementCount}건 · 인출 {summary.pendingOperatingDrawCount}건
            </td>)}
          </tr>}
        </tbody>
      </table>
    </div>
    {(review.movedPayments.length > 0 || review.movedDraws.length > 0) && <div className="space-y-2">
      <h4 className="text-sm font-semibold">변경된 지급일과 인출일</h4>
      <ul className="space-y-2 text-sm">
        {review.movedPayments.map((item) => <li key={item.movementId} className="space-y-1 rounded-lg border border-re-border p-2">
          <p className="break-words"><strong>{item.label}</strong> · {money(item.amount)}</p>
          <p>{item.baselineDate} → {item.revisedDate}{item.revisedDate > review.asOfDate && " · 분석 기준일 이후 · 미계산"}</p>
          {item.source && <p className="break-words"><SourceLink projectId={projectId} source={item.source} /></p>}
        </li>)}
        {review.movedDraws.map((item) => <li key={drawKey(item.trancheId, item.baselineDate)} className="space-y-1 rounded-lg border border-re-border p-2">
          <p className="break-words"><strong>{item.trancheId} PF 인출</strong> · 요청 {money(item.requested)}</p>
          <p>{item.baselineDate} → {item.revisedDate}</p>
          <dl className="grid gap-2 sm:grid-cols-2">
            <div><dt className="font-semibold">기준안</dt><dd><DecisionText decision={baselineDraws.get(drawKey(item.trancheId, item.baselineDate))}
              date={item.baselineDate} asOfDate={review.asOfDate} money={money} /></dd></div>
            <div><dt className="font-semibold">변경안</dt><dd><DecisionText decision={revisedDraws.get(drawKey(item.trancheId, item.revisedDate))}
              date={item.revisedDate} asOfDate={review.asOfDate} money={money} /></dd></div>
          </dl>
        </li>)}
      </ul>
    </div>}
    {otherBlockedDraws.length > 0 && <div className="space-y-2 text-sm">
      <h4 className="font-semibold">변경안의 기타 보류 인출</h4>
      <ul className="space-y-2">
        {otherBlockedDraws.map((item) => <li key={drawKey(item.trancheId, item.date)} className="rounded-lg border border-re-border p-2">
          <strong>{item.trancheId} · {item.date}</strong>
          <DecisionText decision={item} date={item.date} asOfDate={review.asOfDate} money={money} />
        </li>)}
      </ul>
    </div>}
    {pendingFixedDraws.length > 0 && <section aria-label="분석 기준일 이후 고정 인출" className="space-y-2 text-sm">
      <h4 className="font-semibold">분석 기준일 이후 고정 인출</h4>
      <ul className="space-y-2">
        {pendingFixedDraws.map((item) => <li key={drawKey(item.trancheId, item.drawDate)} className="space-y-1 rounded-lg border border-re-border p-2">
          <p className="break-words"><strong>{item.trancheId} PF 인출</strong> · {item.drawDate}</p>
          <p>{item.requested === undefined ? "요청액 미기록" : "요청 " + money(item.requested)}</p>
          <p className="text-re-secondary">기준안·변경안 모두 미계산</p>
        </li>)}
      </ul>
    </section>}
    <OperatingLedger label="기준안" rows={baseline.operatingLedger} money={money} />
    <OperatingLedger label="변경안" rows={revised.operatingLedger} money={money} />
  </section>;
}
