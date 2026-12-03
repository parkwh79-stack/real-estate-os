"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import { drawKey, readDrawTargets, SourceField, useDrawConditionSources, type SourceSelection } from "./draw-condition-editor";

type Movement = {
  movementId: string;
  label: string;
  date: string;
  kind: "receipt" | "construction_payment" | "other_payment";
  amount: number;
  shiftWithPermit: boolean;
  source?: SourceSelection | null;
};

type OperatingDraw = { trancheId: string; drawDate: string; shiftWithPermit: boolean };

export type PermitScheduleSelection = {
  baselinePermitDate: string;
  revisedPermitDate: string;
  permitSource?: SourceSelection | null;
  openingOperatingCash: number;
  operatingCashMovements: Movement[];
  operatingDraws: OperatingDraw[];
};

export type PermitScheduleDraft = Omit<PermitScheduleSelection, "openingOperatingCash" | "operatingCashMovements"> & {
  openingOperatingCash: string;
  operatingCashMovements: (Omit<Movement, "amount"> & { amount: string })[];
};

const inputClass = "min-w-0 rounded-lg border border-re-border bg-re-surface p-2";
const buttonClass = "rounded-lg border border-re-border px-3 py-2 text-sm font-semibold text-re-action disabled:opacity-50";
const emptySource: SourceSelection = { archiveId: "", location: "" };
const movementLabels: Record<Movement["kind"], string> = {
  receipt: "운영 입금",
  construction_payment: "공사비 지급",
  other_payment: "기타 운영 지급",
};

export function permitScheduleDraft(saved?: PermitScheduleSelection): PermitScheduleDraft {
  return saved ? {
    ...saved,
    openingOperatingCash: String(saved.openingOperatingCash),
    operatingCashMovements: saved.operatingCashMovements.map((movement) => ({
      ...movement, amount: String(movement.amount),
    })),
  } : {
    baselinePermitDate: "", revisedPermitDate: "", openingOperatingCash: "",
    operatingCashMovements: [], operatingDraws: [],
  };
}

function parseWon(value: string, minimum: number, label: string) {
  const text = value.trim();
  const amount = Number(text.replaceAll(",", ""));
  if (!/^(?:\d+|\d{1,3}(?:,\d{3})+)$/.test(text) || !Number.isSafeInteger(amount)
    || amount < minimum || amount > 100_000_000_000_000) {
    throw new Error(label + (minimum > 0
      ? "에 1원부터 100조원까지의 금액을 입력해 주세요."
      : "에 0원부터 100조원까지의 금액을 입력해 주세요."));
  }
  return amount;
}

export function permitScheduleSelection(draft: PermitScheduleDraft): PermitScheduleSelection {
  if (!draft.baselinePermitDate || !draft.revisedPermitDate || draft.revisedPermitDate <= draft.baselinePermitDate) {
    throw new Error("변경 인허가일을 기준 인허가일보다 늦게 입력해 주세요.");
  }
  return {
    ...draft,
    openingOperatingCash: parseWon(draft.openingOperatingCash, 0, "기초 운영자금"),
    operatingCashMovements: draft.operatingCashMovements.map((movement, index) => ({
      ...movement, amount: parseWon(movement.amount, 1, "운영계정 거래 " + (index + 1)),
    })),
  };
}

export function PermitScheduleEditor({ projectId, endpoint, assumptions, draft, onChange }: {
  projectId: string;
  endpoint: string;
  assumptions: string;
  draft: PermitScheduleDraft | null;
  onChange: (value: PermitScheduleDraft | null) => void;
}) {
  const targets = useMemo(() => readDrawTargets(assumptions), [assumptions]);
  const [chosenKey, setChosenKey] = useState("");
  const usesSource = Boolean(draft?.permitSource || draft?.operatingCashMovements.some((movement) => movement.source));
  const { catalog, refreshCatalog } = useDrawConditionSources(endpoint, usesSource);
  const documents = catalog?.documents ?? [];

  if (!draft) return <button type="button" className={buttonClass} onClick={() => onChange(permitScheduleDraft())}>
    인허가 일정 비교 추가
  </button>;

  const current = draft;
  function updateMovement(movementId: string, patch: Partial<PermitScheduleDraft["operatingCashMovements"][number]>) {
    onChange({ ...current, operatingCashMovements: current.operatingCashMovements.map((movement) =>
      movement.movementId === movementId ? { ...movement, ...patch } : movement) });
  }

  const linkedDrawKeys = new Set(current.operatingDraws.map((draw) => drawKey(draw.trancheId, draw.drawDate)));
  const availableTargets = [...targets].filter(([key]) => !linkedDrawKeys.has(key));
  const chosen = chosenKey ? availableTargets.find(([key]) => key === chosenKey)?.[1] : undefined;

  return <section aria-label="인허가 일정 비교 입력" className="space-y-4 rounded-lg border border-re-border p-3 text-sm">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h3 className="font-bold">인허가 일정 비교</h3>
      <button type="button" className={buttonClass} onClick={() => { onChange(null); setChosenKey(""); }}>일정 비교 입력 제거</button>
    </div>
    <p className="text-re-secondary">인허가일과 함께 밀리는 공사비 지급과 PF 인출을 지정하세요. 다른 일정은 기존 날짜를 유지합니다.</p>
    <div className="grid gap-2 sm:grid-cols-3">
      <label className="grid min-w-0 gap-1 font-semibold">기준 인허가일
        <input className={inputClass} required type="date" value={current.baselinePermitDate}
          onChange={(event) => onChange({ ...current, baselinePermitDate: event.target.value })} />
      </label>
      <label className="grid min-w-0 gap-1 font-semibold">변경 인허가일
        <input className={inputClass} required type="date" value={current.revisedPermitDate}
          onChange={(event) => onChange({ ...current, revisedPermitDate: event.target.value })} />
      </label>
      <label className="grid min-w-0 gap-1 font-semibold">기초 운영자금 (원)
        <input className={inputClass} required inputMode="numeric" maxLength={22} value={current.openingOperatingCash}
          onChange={(event) => onChange({ ...current, openingOperatingCash: event.target.value })} />
      </label>
    </div>
    {current.permitSource ? <div className="space-y-2">
      <SourceField projectId={projectId} documents={documents} label="인허가 일정 근거" value={current.permitSource}
        onChange={(permitSource) => onChange({ ...current, permitSource })} />
      <button type="button" className={buttonClass}
        onClick={() => onChange({ ...current, permitSource: undefined })}>인허가 일정 근거 제거</button>
    </div> : <button type="button" className={buttonClass}
      onClick={() => onChange({ ...current, permitSource: emptySource })}>인허가 일정 근거 연결</button>}
    {usesSource && <div className="flex flex-wrap items-center gap-2">
      {!catalog ? <span role="status">보관 문서를 불러오는 중입니다.</span> : <>
        {!documents.length && <p>{catalog.error ?? "연결할 보관 문서가 없습니다."}</p>}
        <Link href={"/project/" + encodeURIComponent(projectId) + "/input-package"} target="_blank" rel="noreferrer"
          className="font-semibold text-re-action underline">자료 입력 열기</Link>
        <button type="button" className={buttonClass} onClick={refreshCatalog}>보관 문서 목록 새로고침</button>
      </>}
    </div>}

    <div className="space-y-2">
      <h4 className="font-semibold">운영계정 입금과 지급</h4>
      <p className="text-re-secondary">운영계정에서 상환계정으로 보낸 금액은 기타 지급에 입력하세요. 상환계정 입출금은 날짜별 금융 입력에서 관리합니다.</p>
      {current.operatingCashMovements.map((movement, index) => <fieldset key={movement.movementId}
        className="min-w-0 space-y-2 rounded-lg border border-re-border bg-re-subtle p-3">
        <legend className="px-1 font-semibold">운영계정 거래 {index + 1}</legend>
        <div className="grid gap-2 sm:grid-cols-2">
          <label className="grid min-w-0 gap-1">거래 종류
            <select className={inputClass} value={movement.kind} onChange={(event) => {
              const kind = event.target.value as Movement["kind"];
              updateMovement(movement.movementId, { kind, shiftWithPermit: kind === "construction_payment" && movement.shiftWithPermit });
            }}>
              {Object.entries(movementLabels).map(([kind, label]) => <option key={kind} value={kind}>{label}</option>)}
            </select>
          </label>
          <label className="grid min-w-0 gap-1">거래 이름
            <input className={inputClass} required maxLength={120} value={movement.label}
              onChange={(event) => updateMovement(movement.movementId, { label: event.target.value })} />
          </label>
          <label className="grid min-w-0 gap-1">기준 거래일
            <input className={inputClass} required type="date" value={movement.date}
              onChange={(event) => updateMovement(movement.movementId, { date: event.target.value })} />
          </label>
          <label className="grid min-w-0 gap-1">거래 금액 (원)
            <input className={inputClass} required inputMode="numeric" maxLength={22} value={movement.amount}
              onChange={(event) => updateMovement(movement.movementId, { amount: event.target.value })} />
          </label>
        </div>
        {movement.kind === "construction_payment" && <label className="flex items-center gap-2">
          <input type="checkbox" checked={movement.shiftWithPermit}
            onChange={(event) => updateMovement(movement.movementId, { shiftWithPermit: event.target.checked })} />
          인허가일 변경에 따라 지급일 이동
        </label>}
        {movement.source && <SourceField projectId={projectId} documents={documents} label="거래 근거"
          value={movement.source} onChange={(source) => updateMovement(movement.movementId, { source })} />}
        <div className="flex flex-wrap gap-2">
          <button type="button" className={buttonClass} onClick={() =>
            updateMovement(movement.movementId, { source: movement.source ? undefined : emptySource })}>
            {movement.source ? "거래 근거 제거" : "거래 근거 연결"}
          </button>
          <button type="button" className={buttonClass} onClick={() => onChange({ ...current,
            operatingCashMovements: current.operatingCashMovements.filter((row) => row.movementId !== movement.movementId),
          })}>거래 제거</button>
        </div>
      </fieldset>)}
      <button type="button" className={buttonClass} disabled={current.operatingCashMovements.length >= 200}
        onClick={() => onChange({ ...current, operatingCashMovements: [...current.operatingCashMovements, {
          movementId: crypto.randomUUID(), label: "", date: "", amount: "", kind: "construction_payment", shiftWithPermit: false,
        }] })}>운영계정 거래 추가</button>
    </div>

    <div className="space-y-2">
      <h4 className="font-semibold">운영계정으로 입금할 PF 인출</h4>
      <p className="text-re-secondary">여기서 선택한 인출 중 약정 조건을 충족해 반영된 금액이 운영자금에 들어갑니다.</p>
      <div className="flex flex-wrap items-end gap-2">
        <label className="grid min-w-0 gap-1">운영계정 인출 일정
          <select className={inputClass} value={chosen ? chosenKey : ""} disabled={!availableTargets.length}
            onChange={(event) => setChosenKey(event.target.value)}>
            <option value="">대출과 인출일 선택</option>
            {availableTargets.map(([key, target]) => <option key={key} value={key}>{target.trancheId} · {target.drawDate}</option>)}
          </select>
        </label>
        <button type="button" className={buttonClass} disabled={!chosen || current.operatingDraws.length >= 50} onClick={() => {
          if (chosen) onChange({ ...current, operatingDraws: [...current.operatingDraws, { ...chosen, shiftWithPermit: false }] });
          setChosenKey("");
        }}>운영계정 인출 추가</button>
      </div>
      {!targets.size && <p className="text-re-secondary">검토 입력에 날짜별 인출 일정을 추가해 주세요.</p>}
      {current.operatingDraws.map((draw) => {
        const key = drawKey(draw.trancheId, draw.drawDate);
        return <fieldset key={key} className="min-w-0 space-y-2 rounded-lg border border-re-border p-3">
          <legend className="px-1 font-semibold">운영계정 인출 {draw.trancheId} · {draw.drawDate}</legend>
          {!targets.has(key) && <p role="alert" className="text-re-danger">검토 입력에서 이 인출 일정을 찾을 수 없습니다.</p>}
          <label className="flex items-center gap-2"><input type="checkbox" checked={draw.shiftWithPermit}
            onChange={(event) => onChange({ ...current, operatingDraws: current.operatingDraws.map((row) =>
              drawKey(row.trancheId, row.drawDate) === key ? { ...row, shiftWithPermit: event.target.checked } : row),
            })} />인허가일 변경에 따라 인출일 이동</label>
          <button type="button" className={buttonClass} onClick={() => onChange({ ...current,
            operatingDraws: current.operatingDraws.filter((row) => drawKey(row.trancheId, row.drawDate) !== key),
          })}>운영계정 인출 제거</button>
        </fieldset>;
      })}
    </div>
  </section>;
}
