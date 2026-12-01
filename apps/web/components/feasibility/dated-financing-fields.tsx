"use client";

type Entry = Record<string, unknown>;
type Loan = Entry & { draws: Entry[]; rateSchedule: Entry[] };
type FinancingPlan = Entry & { tranches: Loan[]; repaymentCashMovements: Entry[] };

const fieldClass = "min-w-0 rounded-lg border border-re-border bg-re-surface p-2";
const actionClass = "rounded-lg border border-re-border px-3 py-2 text-sm font-semibold text-re-action disabled:opacity-50";
const wonLimit = 100_000_000_000_000;

function isEntry(value: unknown): value is Entry {
  return Boolean(value && typeof value === "object" && !Array.isArray(value));
}

function isRows(value: unknown): value is Entry[] {
  return Array.isArray(value) && value.every(isEntry);
}

function readPlan(json: string): FinancingPlan | null {
  if (!json.trim()) return { currency: "KRW", tranches: [], repaymentCashMovements: [] };
  try {
    const plan: unknown = JSON.parse(json);
    if (!isEntry(plan) || plan.currency !== "KRW" || !isRows(plan.tranches) || !isRows(plan.repaymentCashMovements)) return null;
    if (!plan.tranches.every((loan) => isRows(loan.draws) && isRows(loan.rateSchedule))) return null;
    return plan as FinancingPlan;
  } catch {
    return null;
  }
}

function shiftDecimal(value: string | number, places: number): number {
  const [significand, exponent = "0"] = String(value).split(/e/i);
  return Number(`${significand}e${Number(exponent) + places}`);
}

type Field = {
  key: string;
  label: string;
  kind: "date" | "text" | "won" | "signed_won" | "positive_won" | "priority" | "rate";
};

function fieldsText(entry: Entry, { key, kind }: Field) {
  const value = entry[key];
  if (kind === "rate" && typeof value === "number") return String(shiftDecimal(value, 2));
  return typeof value === "string" || typeof value === "number" ? String(value) : "";
}

function EntryFields({ entry, fields, onChange }: { entry: Entry; fields: readonly Field[]; onChange: (value: Entry) => void }) {
  return fields.map((field) => {
    const { key, label, kind } = field;
    const isNumeric = kind !== "text" && kind !== "date";
    const min = kind === "signed_won" ? -wonLimit : kind === "positive_won" || kind === "priority" ? 1 : 0;
    return <label key={key} className="grid min-w-0 gap-1 self-start text-sm font-semibold">
      {label}
      <input className={fieldClass} required type={isNumeric ? "number" : kind} value={fieldsText(entry, field)}
        min={isNumeric ? min : kind === "date" ? "0001-01-01" : undefined}
        max={isNumeric ? kind === "rate" || kind === "priority" ? 100 : wonLimit : kind === "date" ? "9999-12-31" : undefined}
        maxLength={kind === "text" ? 80 : undefined}
        step={isNumeric ? kind === "rate" ? "any" : 1 : undefined}
        onChange={(event) => {
          const value = event.target.value;
          const next = isNumeric ? value === "" ? null : kind === "rate" ? shiftDecimal(value, -2) : Number(value) : value;
          onChange({ ...entry, [key]: next });
        }} />
    </label>;
  });
}

const planFields: Field[] = [
  { key: "asOfDate", label: "분석 기준일", kind: "date" },
  { key: "openingRepaymentCash", label: "기초 상환계정 잔액 (원)", kind: "won" },
];
const termsFields: Field[] = [
  { key: "trancheId", label: "대출 이름", kind: "text" },
  { key: "commitment", label: "약정한도 (원)", kind: "positive_won" },
  { key: "repaymentPriority", label: "상환순위 (1부터)", kind: "priority" },
  { key: "drawAvailableFrom", label: "인출 가능 시작일", kind: "date" },
  { key: "drawAvailableThrough", label: "인출 가능 종료일", kind: "date" },
  { key: "maturityDate", label: "만기일", kind: "date" },
];
const dateField = { key: "date", kind: "date" } as const;
const rateFields: Field[] = [
  { ...dateField, label: "금리 적용일" },
  { key: "annualRate", label: "연 금리 (%)", kind: "rate" },
];
const drawFields: Field[] = [
  { ...dateField, label: "인출 예정일" },
  { key: "amount", label: "인출 요청액 (원)", kind: "positive_won" },
];
const repaymentFields: Field[] = [
  { ...dateField, label: "입출금일" },
  { key: "amount", label: "입출금액 (원, 출금은 음수)", kind: "signed_won" },
];

function EntryRows({ name, rows, fields, newRow, onChange, drawCondition }: {
  name: string; rows: Entry[]; fields: Field[]; newRow: Entry;
  onChange: (rows: Entry[]) => void; drawCondition?: boolean;
}) {
  const replaceRow = (index: number, patch: Entry) => onChange(rows.map((row, position) => index === position ? patch : row));
  return <div className="space-y-2">
    {rows.map((row, index) => <fieldset key={index}
      className="min-w-0 space-y-2 rounded-lg border border-re-border bg-re-surface p-3">
      <legend className="px-1 text-sm font-semibold">{name} {index + 1}</legend>
      <div className="grid gap-2 sm:grid-cols-2">
        <EntryFields entry={row} fields={fields} onChange={(next) => replaceRow(index, next)} />
      </div>
      {drawCondition && <label className="flex items-start gap-2 text-sm">
        <input type="checkbox" className="mt-1" checked={row.conditionsMet === true}
          onChange={(event) => replaceRow(index, { ...row, conditionsMet: event.target.checked })} />
        검토 가정에서 다른 인출 선행조건 충족
      </label>}
      <button type="button" className={actionClass} onClick={() => onChange(rows.filter((_, position) => position !== index))}>
        {name} 제거
      </button>
    </fieldset>)}
    <button type="button" className={actionClass} disabled={rows.length >= 2000}
      onClick={() => onChange([...rows, newRow])}>{name} 추가</button>
  </div>;
}

function LoanFields({ loan, index, onChange, onRemove }: {
  loan: Loan; index: number; onChange: (loan: Loan) => void; onRemove: () => void;
}) {
  return <fieldset className="min-w-0 space-y-3 rounded-xl border border-re-border bg-re-subtle p-3">
    <legend className="px-2 font-semibold">대출 {index + 1}</legend>
    <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
      <EntryFields entry={loan} fields={termsFields} onChange={(entry) => onChange({ ...loan, ...entry })} />
      <label className="grid gap-1 text-sm font-semibold">이자 일수 기준
        <select className={fieldClass} required value={typeof loan.dayCount === "string" ? loan.dayCount : ""}
          onChange={(event) => onChange({ ...loan, dayCount: event.target.value })}>
          <option value="">약정 기준 선택</option>
          <option value="ACT/365F">ACT/365F · 365일</option>
          <option value="ACT/360">ACT/360 · 360일</option>
        </select>
      </label>
    </div>
    <p className="text-sm text-re-secondary">최초 금리의 적용일을 인출 가능 시작일과 같게 입력하세요.</p>
    <EntryRows name="금리 일정" fields={rateFields} rows={loan.rateSchedule} newRow={{ date: "", annualRate: null }}
      onChange={(rateSchedule) => onChange({ ...loan, rateSchedule })} />
    <EntryRows name="인출 일정" fields={drawFields} rows={loan.draws} newRow={{ date: "", amount: null, conditionsMet: false }}
      onChange={(draws) => onChange({ ...loan, draws })} drawCondition />
    <button type="button" className={actionClass} onClick={onRemove}>대출 제거</button>
  </fieldset>;
}

export function DatedFinancingFields({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  const plan = readPlan(value);
  if (!plan) return <p role="status" className="rounded-lg border border-re-border bg-re-subtle p-3 text-sm">
    입력 양식에서 이 JSON을 열 수 없습니다. 고급 JSON 입력에서 통화와 대출·금리·거래 목록을 확인하세요.
  </p>;
  const change = (next: FinancingPlan) => onChange(JSON.stringify(next, null, 2));
  return <section aria-label="날짜별 금융 입력 양식" className="space-y-3 rounded-xl border border-re-border p-3">
    <div className="grid gap-2 sm:grid-cols-2">
      <EntryFields entry={plan} fields={planFields} onChange={(entry) => change({ ...plan, ...entry })} />
    </div>
    {plan.tranches.map((loan, index) => <LoanFields key={index} loan={loan} index={index}
      onChange={(next) => change({ ...plan, tranches: plan.tranches.map((row, position) => position === index ? next : row) })}
      onRemove={() => change({ ...plan, tranches: plan.tranches.filter((_, position) => position !== index) })} />)}
    <button type="button" className={actionClass} disabled={plan.tranches.length >= 30}
      onClick={() => change({ ...plan, tranches: [...plan.tranches, {
        trancheId: "", rateSchedule: [{ date: "", annualRate: null }], draws: [],
        scheduledPrincipal: [], interestPaymentDates: [], fees: [],
      }] })}>대출 추가</button>
    <div className="space-y-2">
      <h4 className="text-sm font-semibold">상환계정 입출금</h4>
      <EntryRows name="상환계정 거래" rows={plan.repaymentCashMovements} fields={repaymentFields}
        newRow={{ date: "", amount: null }} onChange={(repaymentCashMovements) => change({ ...plan, repaymentCashMovements })} />
    </div>
  </section>;
}
