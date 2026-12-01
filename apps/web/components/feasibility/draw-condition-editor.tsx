"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { authHeaders } from "../../lib/auth-client";

export type SourceSelection = { archiveId: string; location: string };
type DatedSource<T = SourceSelection> = { date: string; source: T };
type Condition<T = SourceSelection> = {
  label: string;
  agreement: T;
  permitCondition: T;
  fulfillment?: DatedSource<T> | null;
  lenderConfirmation?: DatedSource<T> | null;
};
type DrawKey = { trancheId: string; drawDate: string };
type Binding = DrawKey & { conditions: Condition[] };
export type DrawConditionSelection = { bindings: Binding[] };
export type ArchiveSource = SourceSelection & { fileName: string };
export type DrawConditionReview = {
  bindings: (DrawKey & { otherConditionsMet: boolean; conditions: (Condition<ArchiveSource> & { status: string })[] })[];
};

const EMPTY_SOURCE: SourceSelection = { archiveId: "", location: "" };
const inputClass = "min-w-0 rounded-lg border border-re-border bg-re-surface p-2";
const buttonClass = "rounded-lg border border-re-border px-3 py-2 text-sm font-semibold text-re-action disabled:opacity-50";

function record(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : null;
}

export function drawKey(trancheId: string, drawDate: string) {
  return JSON.stringify([trancheId, drawDate]);
}

export function archiveReviewPath(projectId: string, archiveId: string) {
  return "/project/" + encodeURIComponent(projectId) + "/documents/review?archiveId=" + encodeURIComponent(archiveId);
}

export function restoreDrawAssumptions(snapshot?: Record<string, unknown>): unknown {
  const assumptions = record(snapshot?.assumptions);
  const review = record(snapshot?.drawConditionReview);
  if (!assumptions || !Array.isArray(assumptions.tranches) || !Array.isArray(review?.bindings)) {
    return snapshot?.assumptions;
  }
  const manualFlags = new Map<string, boolean>();
  for (const binding of review.bindings) {
    const row = record(binding);
    if (typeof row?.trancheId === "string" && typeof row.drawDate === "string" && typeof row.otherConditionsMet === "boolean") {
      manualFlags.set(drawKey(row.trancheId, row.drawDate), row.otherConditionsMet);
    }
  }
  return { ...assumptions, tranches: assumptions.tranches.map((item) => {
    const tranche = record(item);
    if (typeof tranche?.trancheId !== "string" || !Array.isArray(tranche.draws)) return item;
    const trancheId = tranche.trancheId;
    return { ...tranche, draws: tranche.draws.map((entry: unknown) => {
      const draw = record(entry);
      if (typeof draw?.date !== "string") return entry;
      const flag = manualFlags.get(drawKey(trancheId, draw.date));
      return flag === undefined ? entry : { ...draw, conditionsMet: flag };
    }) };
  }) };
}

export function readDrawTargets(assumptions: string): Map<string, DrawKey> {
  const targets = new Map<string, DrawKey>();
  try {
    const parsed = record(JSON.parse(assumptions));
    if (!Array.isArray(parsed?.tranches)) return targets;
    for (const entry of parsed.tranches) {
      const tranche = record(entry);
      if (typeof tranche?.trancheId !== "string" || !tranche.trancheId.trim() || !Array.isArray(tranche.draws)) continue;
      for (const row of tranche.draws) {
        const draw = record(row);
        if (typeof draw?.date !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(draw.date)) continue;
        targets.set(drawKey(tranche.trancheId, draw.date), { trancheId: tranche.trancheId, drawDate: draw.date });
      }
    }
  } catch {
    // The model form shows JSON validation when the user submits.
  }
  return targets;
}

type ArchiveDocument = { archiveId: string; fileName: string };
type SourceFieldProps = { projectId: string; documents: ArchiveDocument[]; label: string };

export function SourceField({ projectId, documents, label, value, onChange }: SourceFieldProps & {
  value: SourceSelection; onChange: (source: SourceSelection) => void;
}) {
  return <div className="grid min-w-0 gap-2 sm:grid-cols-2">
    <label className="grid min-w-0 gap-1">
      <span>{label} 문서</span>
      <select className={inputClass} required value={value.archiveId}
        onChange={(event) => onChange({ ...value, archiveId: event.target.value })}>
        <option value="">보관 문서 선택</option>
        {value.archiveId && !documents.some((item) => item.archiveId === value.archiveId)
          && <option value={value.archiveId}>저장된 문서 · 목록 확인 필요</option>}
        {documents.map((item) => <option key={item.archiveId} value={item.archiveId}>{item.fileName}</option>)}
      </select>
    </label>
    <label className="grid min-w-0 gap-1">
      <span>{label} 위치</span>
      <input className={inputClass} placeholder="쪽, 조항 또는 표 번호" required maxLength={200} value={value.location}
        onChange={(event) => onChange({ ...value, location: event.target.value })} />
    </label>
    {value.archiveId && <Link target="_blank" rel="noreferrer" className="font-semibold text-re-action underline"
      href={archiveReviewPath(projectId, value.archiveId)}>{label} 원본 열기</Link>}
  </div>;
}

function OptionalEvidence({ value, onChange, ...fields }: SourceFieldProps & {
  value?: DatedSource | null;
  onChange: (evidence?: DatedSource) => void;
}) {
  return <div className="space-y-2">
    {value ? <>
      <div className="flex flex-wrap items-center gap-2">
        <label className="grid gap-1"><span>{fields.label} 날짜</span>
          <input className={inputClass} required type="date" value={value.date}
            onChange={(event) => onChange({ ...value, date: event.target.value })} />
        </label>
        <button type="button" className={buttonClass} onClick={() => onChange()}>{fields.label} 입력 지우기</button>
      </div>
      <SourceField {...fields} value={value.source} onChange={(source) => onChange({ ...value, source })} />
    </> : <button type="button" className={buttonClass}
      onClick={() => onChange({ date: "", source: EMPTY_SOURCE })}>{fields.label} 연결</button>}
  </div>;
}

function blankCondition(): Condition {
  return { label: "", agreement: EMPTY_SOURCE, permitCondition: EMPTY_SOURCE };
}

export function useDrawConditionSources(endpoint: string, active: boolean) {
  const [catalog, setCatalog] = useState<{ documents: ArchiveDocument[]; error?: string } | null>(null);
  const [catalogRequest, setCatalogRequest] = useState(0);

  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    const load = async () => {
      try {
        const response = await fetch(endpoint + "/feasibility/draw-condition-sources", {
          cache: "no-store", headers: authHeaders("web"), signal: controller.signal,
        });
        if (!response.ok) throw new Error("보관 문서를 불러오지 못했습니다.");
        const body = await response.json() as { documents?: ArchiveDocument[] };
        if (!controller.signal.aborted) setCatalog({ documents: Array.isArray(body.documents) ? body.documents : [] });
      } catch {
        if (!controller.signal.aborted) setCatalog({ documents: [], error: "보관 문서를 불러오지 못했습니다." });
      }
    };
    void load();
    return () => controller.abort();
  }, [catalogRequest, endpoint, active]);

  function refreshCatalog() {
    setCatalog(null);
    setCatalogRequest((number) => number + 1);
  }

  return { catalog, refreshCatalog };
}

export function DrawConditionEditor({ projectId, endpoint, assumptions, selection, onChange }: {
  projectId: string;
  endpoint: string;
  assumptions: string;
  selection: DrawConditionSelection;
  onChange: (selection: DrawConditionSelection) => void;
}) {
  const targets = useMemo(() => readDrawTargets(assumptions), [assumptions]);
  const [chosenKey, setChosenKey] = useState("");
  const hasBindings = selection.bindings.length > 0;
  const { catalog, refreshCatalog } = useDrawConditionSources(endpoint, hasBindings);
  const documents = catalog?.documents ?? [];
  const availableTargets = [...targets].filter(([key]) =>
    !selection.bindings.some((binding) => drawKey(binding.trancheId, binding.drawDate) === key));
  const canAdd = availableTargets.some(([key]) => key === chosenKey);

  function replaceConditions(index: number, conditions: Condition[]) {
    onChange({ bindings: selection.bindings.map((binding, current) => current === index ? { ...binding, conditions } : binding) });
  }

  return <section aria-label="인출 조건과 증빙" className="space-y-3 rounded-lg border border-re-border p-3">
    <h3 className="text-sm font-bold">인출 조건과 증빙</h3>
    <p className="text-sm text-re-secondary">
      인출 일정별 약정 조항과 인허가 조건을 연결하세요. 확인 가능한 이행 증빙과 대주 확인만 추가하세요.
      검토 입력의 다른 인출 조건 충족 여부도 함께 적용합니다.
    </p>
    <div className="flex flex-wrap items-end gap-2">
      <label className="grid min-w-0 gap-1 text-sm font-semibold">
        <span>연결할 인출 일정</span>
        <select className={inputClass} value={canAdd ? chosenKey : ""} disabled={!availableTargets.length}
          onChange={(event) => setChosenKey(event.target.value)}>
          <option value="">대출과 인출일 선택</option>
          {availableTargets.map(([key, target]) =>
            <option key={key} value={key}>{target.trancheId} · {target.drawDate}</option>)}
        </select>
      </label>
      <button type="button" className={buttonClass} disabled={!canAdd} onClick={() => {
        const target = targets.get(chosenKey);
        if (target) onChange({ bindings: [...selection.bindings, { ...target, conditions: [blankCondition()] }] });
        setChosenKey("");
      }}>인출 일정 연결</button>
    </div>
    {!targets.size && <p className="text-sm text-re-secondary">검토 입력에 인출 일정이 있으면 해당 약정과 증빙을 연결할 수 있습니다.</p>}
    {hasBindings && <div className="flex flex-wrap items-center gap-2 text-sm">
      {!catalog ? <span role="status">보관 문서를 불러오는 중입니다.</span>
        : <>
          {!documents.length && <p>{catalog.error ?? "연결할 보관 문서가 없습니다."}</p>}
          <Link href={"/project/" + encodeURIComponent(projectId) + "/input-package"} target="_blank" rel="noreferrer"
            className="font-semibold text-re-action underline">자료 입력 열기</Link>
          <button type="button" className={buttonClass} onClick={refreshCatalog}>보관 문서 다시 조회</button>
        </>}
    </div>}
    {selection.bindings.map((binding, index) => <fieldset key={drawKey(binding.trancheId, binding.drawDate)}
      className="min-w-0 space-y-3 rounded-lg border border-re-border bg-re-subtle p-3 text-sm">
      <legend className="font-semibold">{binding.trancheId} · {binding.drawDate}</legend>
      {!targets.has(drawKey(binding.trancheId, binding.drawDate))
        && <p role="alert" className="text-re-danger">검토 입력에서 이 인출 일정을 찾을 수 없습니다. 일정을 수정하거나 연결을 제거하세요.</p>}
      <button type="button" className={buttonClass}
        onClick={() => onChange({ bindings: selection.bindings.filter((_, current) => current !== index) })}>이 일정의 연결 제거</button>
      {binding.conditions.map((condition, conditionIndex) => {
        function update(change: Partial<Condition>) {
          replaceConditions(index, binding.conditions.map((item, current) => current === conditionIndex ? { ...item, ...change } : item));
        }
        return <fieldset key={conditionIndex} className="min-w-0 space-y-3 rounded-lg border border-re-border bg-re-surface p-3">
          <legend className="font-semibold">조건 {conditionIndex + 1}</legend>
          <label className="grid gap-1"><span>인출 조건 이름</span>
            <input className={inputClass} required maxLength={160} value={condition.label}
              onChange={(event) => update({ label: event.target.value })} />
          </label>
          <SourceField projectId={projectId} documents={documents} label="대출 약정"
            value={condition.agreement} onChange={(agreement) => update({ agreement })} />
          <SourceField projectId={projectId} documents={documents} label="인허가 조건"
            value={condition.permitCondition} onChange={(permitCondition) => update({ permitCondition })} />
          <OptionalEvidence projectId={projectId} documents={documents} label="이행 증빙"
            value={condition.fulfillment} onChange={(fulfillment) => update({ fulfillment })} />
          <OptionalEvidence projectId={projectId} documents={documents} label="대주 확인"
            value={condition.lenderConfirmation} onChange={(lenderConfirmation) => update({ lenderConfirmation })} />
          {binding.conditions.length > 1 && <button type="button" className={buttonClass} onClick={() =>
            replaceConditions(index, binding.conditions.filter((_, current) => current !== conditionIndex))}>이 조건 제거</button>}
        </fieldset>;
      })}
      <button type="button" className={buttonClass}
        onClick={() => replaceConditions(index, [...binding.conditions, blankCondition()])}>약정 조건 추가</button>
    </fieldset>)}
  </section>;
}
