"use client";

import Link from "next/link";
import { archiveReviewPath, drawKey, type ArchiveSource, type DrawConditionReview } from "./draw-condition-editor";

export const drawReasons: Record<string, string> = {
  outside_draw_window: "약정 인출 기간 밖",
  conditions_not_met: "인출 선행조건 미충족",
  commitment_exceeded: "인출 가능 한도 초과",
};

export const evidenceStatuses: Record<string, string> = {
  met: "인출일까지 증빙 충족",
  fulfillment_missing: "이행 증빙 필요",
  lender_confirmation_missing: "대주 확인 필요",
  fulfilled_after_draw: "이행일이 인출일 이후",
  confirmed_after_draw: "대주 확인일이 인출일 이후",
};

type DrawDecision = {
  date: string;
  trancheId: string;
  requested: number;
  drawn: number;
  undrawnRequest: number;
  reason: string | null;
};

function SourceLine({ projectId, label, source, date }: { projectId: string; label: string; source: ArchiveSource; date?: string }) {
  return <>
    <dt className="font-semibold">{label}</dt>
    <dd className="min-w-0 break-words">
      <Link className="text-re-action underline" target="_blank" rel="noreferrer"
        href={archiveReviewPath(projectId, source.archiveId)}>{source.fileName}</Link>
      <span> · {source.location}{date && " · " + date}</span>
    </dd>
  </>;
}

export function DrawConditionResults({ projectId, result, money }: {
  projectId: string; result: Record<string, unknown>; money: (value: unknown) => string;
}) {
  const draws = Array.isArray(result.draws) ? result.draws as DrawDecision[] : [];
  const review = result.drawConditionReview as DrawConditionReview | undefined;
  const bindings = Array.isArray(review?.bindings) ? review.bindings : [];
  if (!draws.length && !bindings.length) return null;

  const keyFor = (draw: DrawDecision) => drawKey(draw.trancheId, draw.date);
  const processedKeys = new Set(draws.map(keyFor));
  const bindingsByKey = new Map(bindings.map((binding) => [drawKey(binding.trancheId, binding.drawDate), binding]));
  const pending = bindings.filter((binding) => !processedKeys.has(drawKey(binding.trancheId, binding.drawDate)));
  return <section aria-label="인출 결정과 증빙" className="space-y-3">
    <h3 className="text-sm font-bold">인출 결정과 증빙</h3>
    {!!draws.length && <ul className="space-y-2">
      {draws.map((draw) => {
        const key = keyFor(draw);
        const binding = bindingsByKey.get(key);
        const blockers = binding?.conditions.filter((condition) => condition.status !== "met") ?? [];
        return <li key={key} className="space-y-2 rounded-lg border border-re-border p-3 text-sm">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <strong>{draw.trancheId} · {draw.date}</strong>
            <span className={draw.reason ? "font-semibold text-re-danger" : "font-semibold"}>
              {draw.reason ? "보류 · " + (drawReasons[draw.reason] ?? "조건 확인 필요") : "인출 반영"}
            </span>
          </div>
          <dl className="grid grid-cols-2 gap-2 sm:grid-cols-3">
            {[["요청액", draw.requested], ["분석상 인출액", draw.drawn], ["미인출액", draw.undrawnRequest]].map(([label, value]) =>
              <div key={label}><dt className="text-re-secondary">{label}</dt><dd>{money(value)}</dd></div>)}
          </dl>
          {!!blockers.length && <ul aria-label="보완할 인출 조건" className="space-y-1 text-re-danger">
            {blockers.map((condition, index) => <li key={index}>
              {condition.label} · {evidenceStatuses[condition.status] ?? "확인 필요"}
            </li>)}
          </ul>}
          {binding && !binding.otherConditionsMet && <p className="text-re-danger">검토 입력의 다른 인출 조건도 미충족입니다.</p>}
          {binding ? <details className="rounded-lg bg-re-subtle p-2">
            <summary className="cursor-pointer font-semibold">연결한 조건과 증빙</summary>
            {binding.conditions.map((condition, index) => <div key={index} className="mt-2 border-t border-re-border pt-2">
              <p className="font-semibold">{condition.label}{condition.status === "met" && " · " + evidenceStatuses.met}</p>
              <dl className="mt-1 grid gap-x-2 gap-y-1 sm:grid-cols-[auto_1fr]">
                <SourceLine projectId={projectId} label="대출 약정" source={condition.agreement} />
                <SourceLine projectId={projectId} label="인허가 조건" source={condition.permitCondition} />
                {condition.fulfillment && <SourceLine projectId={projectId} label="이행 증빙"
                  source={condition.fulfillment.source} date={condition.fulfillment.date} />}
                {condition.lenderConfirmation && <SourceLine projectId={projectId} label="대주 확인"
                  source={condition.lenderConfirmation.source} date={condition.lenderConfirmation.date} />}
              </dl>
            </div>)}
          </details> : <p className="text-re-secondary">검토 입력의 인출 조건 가정을 적용했습니다.</p>}
        </li>;
      })}
    </ul>}
    {!!pending.length && <ul className="space-y-1 text-sm text-re-secondary">
      {pending.map((binding) => <li key={drawKey(binding.trancheId, binding.drawDate)}>
        {binding.trancheId} · {binding.drawDate} · {typeof result.asOfDate === "string" && binding.drawDate > result.asOfDate
          ? "분석 기준일 이후 · 미계산" : "인출 계산 결과 없음"}
      </li>)}
    </ul>}
  </section>;
}
