export type StatementSource = {
  name?: string | null;
  sheetName?: string | null;
  cell?: string | null;
  fileHash?: string | null;
  unit?: string | null;
  profile?: string | null;
};

export type StatementAmount = {
  amountWon: number | null;
  key?: string | null;
  ratio?: number | null;
  sumOf?: string[] | null;
  subtractOf?: [string, string] | null;
  differenceWon?: number | null;
  source?: StatementSource | null;
};

export type StatementLine = StatementAmount & {
  key: string;
  label: string;
  kind?: "detail" | "subtotal" | "reference" | null;
  quantity?: number | null;
  quantityUnit?: string | null;
  unitPriceWon?: number | null;
  areaPy?: number | null;
  unitPriceBasis?: string | null;
  basisCells?: string | null;
  unavailableReason?: string | null;
};

export type StatementGroup = {
  key: string;
  label: string;
  lines: StatementLine[];
  total: StatementAmount;
  reconciled?: boolean | null;
  includeInSectionTotal?: boolean | null;
  note?: string | null;
};

export type StatementSection = {
  key: "revenue" | "cost" | "profit";
  title: string;
  groups: StatementGroup[];
  total: StatementAmount;
};

export type IntegratedFeasibilityStatement = {
  schemaVersion: "realytics-integrated-feasibility-v1";
  calculationRunId: string;
  financialInputHash: string;
  basis: "archived_plan" | "calculation_budget";
  detailStatus?: "archived_verified" | "saved_summary" | "saved_budget";
  unit: "KRW";
  assumptions?: { label: string; value: string | number; unit?: string | null }[];
  source?: StatementSource | null;
  sections: StatementSection[];
  cashFlow: {
    periodCount: number;
    baseMonth?: string | null;
    lastMonth?: string | null;
    totalReceiptsWon?: number | null;
    totalPaymentsWon?: number | null;
    totalDrawWon?: number | null;
    totalRepaymentWon?: number | null;
    endingCashWon?: number | null;
    peakFundingNeedWon?: number | null;
  };
};

function record(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === "object" && !Array.isArray(value);
}

function text(value: unknown): value is string {
  return typeof value === "string" && !!value.trim();
}

function optionalNumber(value: unknown) {
  return value == null || (typeof value === "number" && Number.isFinite(value));
}

function optionalSource(value: unknown) {
  return value == null || (record(value)
    && ["name", "sheetName", "cell", "fileHash", "unit", "profile"].every((key) => value[key] == null || typeof value[key] === "string"));
}

function referenceKeys(value: unknown): value is string[] {
  return Array.isArray(value) && value.length > 0 && value.every(text) && new Set(value).size === value.length;
}

function amount(value: unknown): value is StatementAmount {
  return record(value) && "amountWon" in value && optionalNumber(value.amountWon) && optionalNumber(value.ratio)
    && optionalNumber(value.differenceWon) && optionalSource(value.source) && (value.key == null || text(value.key))
    && (value.sumOf == null || referenceKeys(value.sumOf))
    && (value.subtractOf == null || (referenceKeys(value.subtractOf) && value.subtractOf.length === 2))
    && (value.sumOf == null || value.subtractOf == null);
}

function line(value: unknown): value is StatementLine {
  return record(value) && text(value.key) && text(value.label) && optionalNumber(value.quantity)
    && optionalNumber(value.unitPriceWon) && optionalNumber(value.areaPy)
    && ["quantityUnit", "unitPriceBasis", "basisCells", "unavailableReason"].every((key) => value[key] == null || text(value[key]))
    && (value.kind == null || value.kind === "detail" || value.kind === "subtotal" || value.kind === "reference") && amount(value);
}

function group(value: unknown): value is StatementGroup {
  return record(value) && text(value.key) && text(value.label) && amount(value.total)
    && (value.reconciled == null || typeof value.reconciled === "boolean")
    && (value.includeInSectionTotal == null || typeof value.includeInSectionTotal === "boolean") && (value.note == null || text(value.note))
    && Array.isArray(value.lines) && value.lines.every(line);
}

function section(value: unknown): value is StatementSection {
  return record(value) && (value.key === "revenue" || value.key === "cost" || value.key === "profit")
    && text(value.title) && amount(value.total) && Array.isArray(value.groups) && value.groups.every(group);
}

function hasAssumptions(value: unknown) {
  return value == null || (Array.isArray(value) && value.length <= 16 && value.every((item) =>
    record(item) && text(item.label) && (text(item.value) || (typeof item.value === "number" && Number.isFinite(item.value)))
    && (item.unit == null || typeof item.unit === "string")));
}

function hasCashFlow(value: unknown): value is IntegratedFeasibilityStatement["cashFlow"] {
  return record(value) && typeof value.periodCount === "number" && Number.isInteger(value.periodCount) && value.periodCount >= 0
    && ["baseMonth", "lastMonth"].every((key) => value[key] == null || text(value[key]))
    && ["totalReceiptsWon", "totalPaymentsWon", "totalDrawWon", "totalRepaymentWon", "endingCashWon", "peakFundingNeedWon"]
      .every((key) => optionalNumber(value[key]));
}

export function isIntegratedFeasibilityStatement(value: unknown): value is IntegratedFeasibilityStatement {
  if (!record(value) || value.schemaVersion !== "realytics-integrated-feasibility-v1" || value.unit !== "KRW"
    || !text(value.calculationRunId) || !text(value.financialInputHash) || !optionalSource(value.source) || !hasAssumptions(value.assumptions)
    || (value.basis !== "archived_plan" && value.basis !== "calculation_budget")) return false;
  if (!Array.isArray(value.sections) || value.sections.length !== 3 || !value.sections.every(section)
    || new Set(value.sections.map((item) => item.key)).size !== 3 || !hasCashFlow(value.cashFlow)) return false;
  const keys = value.sections.flatMap((item) => [
    item.total.key, ...item.groups.flatMap((group) => [group.total.key, ...group.lines.map((line) => line.key)]),
  ]).filter(text);
  return new Set(keys).size === keys.length;
}
