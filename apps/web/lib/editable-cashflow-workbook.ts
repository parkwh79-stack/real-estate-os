import type ExcelJS from "exceljs";
import { addBusinessPlanSheet, BUSINESS_PLAN_SHEET } from "./integrated-business-statement-workbook.ts";
import { isIntegratedFeasibilityStatement, type IntegratedFeasibilityStatement } from "./integrated-feasibility-statement.ts";

type CashflowBreakdownLine = {
  key: string;
  label: string;
  amountsWon: number[];
  sourceRow?: number;
};

export type EditableCashflowInputs = {
  openingWon: number;
  capturedWorkbook: boolean;
  integratedStatement?: IntegratedFeasibilityStatement | null;
  periodBasis?: { kind?: string } | null;
  archivedSource?: { name: string; sheetName: string; fileHash: string };
  archivedPlan?: {
    products?: { label: string; units: number; exclusiveAreaSqm?: number }[];
    declaredRevenueWon?: number;
    declaredCostWon?: number;
    declaredProfitWon?: number;
  };
  receiptBreakdown?: CashflowBreakdownLine[];
  costBreakdown?: CashflowBreakdownLine[];
  periods: {
    period: string;
    receiptsWon: number;
    costWon: number;
    financeCostWon: number | null;
    loanDrawWon: number;
    otherFundingInWon: number;
    principalWon: number;
    otherFundingOutWon: number;
    netWon: number;
    closingWon: number;
    preFundingWon: number;
    sourceLocator?: { sheetName?: string; cell?: string; sourceDocument?: string } | null;
  }[];
};

type Period = EditableCashflowInputs["periods"][number];
type EditBasis = { projectId: string; id: string; financialInputHash: string };
type MonthlyBreakdown = { label: string; row: number; total: number };
type MoneyField = "receiptsWon" | "costWon" | "financeCostWon" | "loanDrawWon" | "otherFundingInWon"
  | "principalWon" | "otherFundingOutWon" | "netWon" | "closingWon" | "preFundingWon";

const WON = "#,##0;[Red]-#,##0;0";
const NAVY = "FF172554";
const INPUT_TONE = "FF1D4ED8";
const INPUT_FILL = "FFEFF6FF";
const TOTAL_FILL = "FFF1F5F9";
const MONTH_SHEET = "월별 수지표";
const PERIOD_SHEET = "기간별 현금흐름";
const INTEGRATED_SHEET = "통합수지";
const MAX_PERIODS = 16_382; // Excel permits 16,384 columns, including the two label columns.

export function isEditableCashflowInputs(value: unknown): value is EditableCashflowInputs {
  if (!value || typeof value !== "object") return false;
  const candidate = value as Partial<EditableCashflowInputs>;
  return Number.isFinite(candidate.openingWon) && typeof candidate.capturedWorkbook === "boolean"
    && Array.isArray(candidate.periods) && candidate.periods.length > 0 && candidate.periods.length <= MAX_PERIODS
    && candidate.periods.every((row) => row && typeof row.period === "string" && row.period.trim().length > 0
      && (row.financeCostWon === null || Number.isFinite(row.financeCostWon))
      && [row.receiptsWon, row.costWon, row.loanDrawWon, row.otherFundingInWon, row.principalWon,
        row.otherFundingOutWon, row.netWon, row.closingWon, row.preFundingWon].every(Number.isFinite));
}

function checkedBreakdown(lines: unknown, periods: Period[], field: "receiptsWon" | "costWon"): CashflowBreakdownLine[] {
  if (!Array.isArray(lines) || !lines.length) return [];
  const seen = new Set<string>();
  for (const line of lines) {
    if (!line || typeof line.key !== "string" || !line.key.trim() || seen.has(line.key)
      || typeof line.label !== "string" || !line.label.trim()
      || !Array.isArray(line.amountsWon) || line.amountsWon.length !== periods.length
      || !line.amountsWon.every(Number.isFinite)) return [];
    seen.add(line.key);
  }
  const valid = periods.every((period, index) => {
    const total = lines.reduce((sum, line) => sum + line.amountsWon[index], 0);
    const expected = period[field];
    return Number.isFinite(total) && Math.abs(total - expected) <= Math.max(0.0001, Math.abs(expected) * 1e-12);
  });
  return valid ? lines : [];
}

function band(row: ExcelJS.Row) {
  row.font = { bold: true, color: { argb: "FFFFFFFF" } };
  row.fill = { type: "pattern", pattern: "solid", fgColor: { argb: NAVY } };
}

function subtotal(row: ExcelJS.Row) {
  row.font = { bold: true, color: { argb: NAVY } };
  row.fill = { type: "pattern", pattern: "solid", fgColor: { argb: TOTAL_FILL } };
}

function inputCell(cell: ExcelJS.Cell) {
  cell.font = { color: { argb: INPUT_TONE } };
  cell.fill = { type: "pattern", pattern: "solid", fgColor: { argb: INPUT_FILL } };
  cell.dataValidation = {
    type: "decimal", operator: "between", formulae: [Number.MIN_SAFE_INTEGER, Number.MAX_SAFE_INTEGER],
    allowBlank: false, showErrorMessage: true, errorStyle: "stop", errorTitle: "금액 입력", error: "원 단위 숫자를 입력하세요.",
  };
}

function heading(sheet: ExcelJS.Worksheet, title: string, subtitle: string, columns: number) {
  sheet.mergeCells(1, 1, 1, columns);
  sheet.mergeCells(2, 1, 2, columns);
  sheet.getCell("A1").value = title;
  sheet.getCell("A1").font = { size: 17, bold: true, color: { argb: NAVY } };
  sheet.getRow(1).height = 25;
  sheet.getCell("A2").value = subtitle;
  sheet.getCell("A2").alignment = { wrapText: true, vertical: "middle" };
  sheet.getRow(2).height = 30;
}

function sheetRef(sheet: string, address: string) {
  return "'" + sheet + "'!" + address;
}

function sourcePosition(source: Period["sourceLocator"]) {
  return source?.sheetName && source.cell ? source.sheetName + "!" + source.cell : null;
}

function addOverview(
  sheet: ExcelJS.Worksheet, input: EditableCashflowInputs, run: EditBasis,
  receiptLines: CashflowBreakdownLine[], costLines: CashflowBreakdownLine[], summarySheet: string,
) {
  sheet.columns = [{ width: 25 }, { width: 38 }, { width: 85 }];
  heading(sheet, "사업개요 · 편집용 사업수지",
    "저장된 계산의 수금·지급·조달 현금으로 시작하는 검토용 파일입니다. 모든 금액은 원 단위입니다.", 3);
  band(sheet.addRow(["항목", "기준", "확인 사항"]));
  const sourceNames = [...new Set(input.periods.map((row) => row.sourceLocator?.sourceDocument).filter(Boolean))];
  const archive = input.archivedSource;
  const sourceName = archive?.name || sourceNames.join(", ");
  sheet.addRows([
    ["프로젝트", run.projectId, "프로젝트 ID"],
    ["기준 계산", run.id, "저장된 계산 실행"],
    ["입력 검증값", run.financialInputHash, "다운로드 당시의 계산 입력 검증값"],
    ["근거 원본", sourceName || "확인 필요", archive?.sheetName || "원본 위치는 기간별 현금흐름과 원본 대사에서 확인"],
    ...(archive?.fileHash ? [["원본 SHA-256", archive.fileHash, "보관된 원본 파일 검증값"]] : []),
    ["기간", input.periods.length, (input.periods[0]?.period ?? "") + " ~ " + (input.periods.at(-1)?.period ?? "")],
    ["자료 유형", input.capturedWorkbook ? "보관 원본의 저장값" : "REALYTICS 저장 계산",
      input.capturedWorkbook ? "원본 수식 오류는 이 파일에 복사하지 않습니다. 원본 전체의 재계산과 수식 점검은 문서 검토에서 확인하세요." : "확정된 저장 실행의 월별 값이 검토 기준입니다."],
    ["수입 세부 구분", receiptLines.length ? receiptLines.length + "개 항목" : "합계", "저장 실행에서 월별 합계와 대사된 구분만 사용"],
    ["비용 세부 구분", costLines.length ? costLines.length + "개 항목" : "합계", "별도 금융비는 확인된 금액만 반영"],
    ["수금 범위", "확인된 월별 수금", "계약금·중도금·잔금과 주택형별 배분은 각각의 월별 근거가 있는 범위에서 확인하세요."],
    ["편집", "월별 수지표의 파란색 셀", "기초 잔액은 " + summarySheet + "에서 편집합니다. 합계·현금흐름·검산 수식이 함께 바뀝니다."],
    ["원본 대사", "최초 저장값과 수정 후 비교", "차이는 저장 실행 대비 변경을 뜻합니다. 수식 간 불일치는 검산 오류로 표시합니다."],
    ["별도 검토", "금리·대출 한도·상환순위·스트레스", "확정 금액이나 약정을 새로 계산할 때는 서버의 해당 검토 기능을 사용하세요."],
  ]);
  const plan = input.archivedPlan;
  if (plan) {
    const budgetRows = [
      { label: "총사업수입", amount: plan.declaredRevenueWon },
      { label: "총사업비", amount: plan.declaredCostWon },
      { label: "사업이익", amount: plan.declaredProfitWon },
    ].filter(({ amount }) => typeof amount === "number" && Number.isFinite(amount));
    if (summarySheet !== INTEGRATED_SHEET && budgetRows.length) {
      band(sheet.addRow(["원본 사업계획", "원본 기재액 (원)", "원본의 사업계획 금액"]));
      for (const { label, amount } of budgetRows) {
        const row = sheet.addRow([label, amount, "월별 지급·수금과 별도 확인"]);
        row.getCell(2).numFmt = WON;
      }
    }
    const products = (Array.isArray(plan.products) ? plan.products : []).filter((product) => product
      && typeof product.label === "string" && product.label.trim()
      && Number.isSafeInteger(product.units) && product.units >= 0);
    if (products.length) {
      band(sheet.addRow(["원본 상품 구성", "세대·실 수", "전용면적 (㎡)"]));
      for (const product of products) {
        const area = typeof product.exclusiveAreaSqm === "number" && Number.isFinite(product.exclusiveAreaSqm)
          && product.exclusiveAreaSqm > 0 ? product.exclusiveAreaSqm : null;
        const row = sheet.addRow([product.label, product.units, area]);
        row.getCell(2).numFmt = "#,##0";
        row.getCell(3).numFmt = "#,##0";
      }
    }
  }
  for (let row = 4; row <= sheet.rowCount; row++) {
    sheet.getRow(row).height = 28;
    sheet.getRow(row).alignment = { vertical: "middle", wrapText: true };
  }
}

function addMonthlySheet(
  sheet: ExcelJS.Worksheet, input: EditableCashflowInputs, receiptLines: CashflowBreakdownLine[], costLines: CashflowBreakdownLine[],
  summarySheet: string,
) {
  const { periods } = input;
  sheet.columns = [{ width: 34 }, ...Array.from({ length: periods.length + 1 }, () => ({ width: 18 }))];
  heading(sheet, input.periodBasis?.kind === "source_sequence" ? "원본 순서별 수지표" : "월별 수지표",
    "단위 원 · 파란색 금액을 편집하면 수지 및 잔액이 함께 재계산됩니다.", Math.min(5, periods.length + 2));
  sheet.getRow(3).height = 8;
  band(sheet.addRow(["항목", "합계 / 최종", ...periods.map((period) => period.period)]));
  const monthColumn = (index: number) => sheet.getColumn(index + 3).letter;
  const monthRange = (row: number) => "C" + row + ":" + monthColumn(periods.length - 1) + row;

  const inputLine = (label: string, amounts: (number | null)[]) => {
    const row = sheet.addRow([label, null, ...amounts]);
    row.getCell(2).value = { formula: "SUM(" + monthRange(row.number) + ")", result: amounts.reduce<number>((sum, n) => sum + (n ?? 0), 0) };
    row.getCell(2).numFmt = WON;
    amounts.forEach((amount, index) => {
      const cell = row.getCell(index + 3);
      cell.numFmt = WON;
      if (amount !== null) inputCell(cell);
    });
    return row.number;
  };

  const calculatedLine = (label: string, calculate: (column: string, index: number, targetRow: number) => string,
    values: number[], finalOnly = false) => {
    const row = sheet.addRow([label]);
    const result = finalOnly ? values[values.length - 1] : values.reduce((sum, n) => sum + n, 0);
    const formula = finalOnly ? monthColumn(periods.length - 1) + row.number : "SUM(" + monthRange(row.number) + ")";
    row.getCell(2).value = { formula, result };
    row.getCell(2).numFmt = WON;
    for (let index = 0; index < values.length; index++) {
      const cell = row.getCell(index + 3);
      cell.value = { formula: calculate(monthColumn(index), index, row.number), result: values[index] };
      cell.numFmt = WON;
    }
    subtotal(row);
    return row.number;
  };

  const operatingLine = (label: string, lines: CashflowBreakdownLine[], amounts: number[]) => {
    if (!lines.length) return { totalRow: inputLine(label, amounts), detail: [] as MonthlyBreakdown[] };
    const detail = lines.map((line) => {
      const row = inputLine("  " + line.label, line.amountsWon);
      if (typeof line.sourceRow === "number" && Number.isSafeInteger(line.sourceRow) && line.sourceRow > 0) {
        const sheetName = input.archivedSource?.sheetName;
        sheet.getCell(row, 1).note = "보관 원본 " + (sheetName ? sheetName + " " : "") + line.sourceRow + "행";
      }
      return { label: line.label, row, total: line.amountsWon.reduce((sum, amount) => sum + amount, 0) };
    });
    const first = detail[0]?.row;
    const last = detail.at(-1)?.row;
    const totalRow = calculatedLine(label, (column) => "SUM(" + column + first + ":" + column + last + ")", amounts);
    return { totalRow, detail };
  };

  subtotal(sheet.addRow(["사업 현금 수입"]));
  const { totalRow: receiptsWon, detail: receiptDetail } = operatingLine("현금 수입 합계", receiptLines, periods.map((period) => period.receiptsWon));
  subtotal(sheet.addRow(["사업비 지급"]));
  const { totalRow: costWon, detail: costDetail } = operatingLine("사업비 지급 합계", costLines, periods.map((period) => period.costWon));
  const financeCostWon = periods.some((period) => period.financeCostWon !== null)
    ? inputLine("별도 금융비", periods.map((period) => period.financeCostWon))
    : null;
  const preFundingWon = calculatedLine("조달 전 누적", (column, index, targetRow) => {
    const prior = index ? monthColumn(index - 1) + targetRow + "+" : "";
    return prior + column + receiptsWon + "-" + column + costWon + (financeCostWon ? "-" + column + financeCostWon : "");
  }, periods.map((period) => period.preFundingWon), true);

  subtotal(sheet.addRow(["자금 조달 및 상환"]));
  const loanDrawWon = inputLine("PF 인출", periods.map((period) => period.loanDrawWon));
  const otherFundingInWon = inputLine("기타 조달 유입", periods.map((period) => period.otherFundingInWon));
  const principalWon = inputLine("원금 상환", periods.map((period) => period.principalWon));
  const otherFundingOutWon = inputLine("기타 조달 유출", periods.map((period) => period.otherFundingOutWon));
  subtotal(sheet.addRow(["현금 잔액"]));
  const netWon = calculatedLine("순현금흐름", (column) => column + receiptsWon + "+" + column + loanDrawWon + "+" + column + otherFundingInWon
    + "-" + column + costWon + (financeCostWon ? "-" + column + financeCostWon : "") + "-" + column + principalWon + "-" + column + otherFundingOutWon,
  periods.map((period) => period.netWon));
  const closingWon = calculatedLine("기말 잔액", (column, index, targetRow) => {
    const opening = index ? monthColumn(index - 1) + targetRow : sheetRef(summarySheet, "B11");
    return opening + "+" + column + netWon;
  }, periods.map((period) => period.closingWon), true);

  const totals = { receiptsWon, costWon, financeCostWon, loanDrawWon, otherFundingInWon, principalWon, otherFundingOutWon, netWon, closingWon, preFundingWon };
  return { totals, receiptDetail, costDetail };
}

function addOriginalReconciliation(
  sheet: ExcelJS.Worksheet, periods: Period[], monthlyRows: Record<MoneyField, number | null>, monthly: ExcelJS.Worksheet,
) {
  sheet.columns = [{ width: 18 }, ...Array.from({ length: 9 }, () => ({ width: 19 })), { width: 22 }, { width: 46 }];
  heading(sheet, "원본 대사",
    "저장 실행과 편집 후 현금흐름을 비교합니다. 단위 원 · 수정 여부는 저장값 대비 세 가지 결과 지표를 기준으로 표시합니다.", 12);
  band(sheet.addRow(["기간", "저장 순현금", "저장 기말", "저장 조달 전 누적",
    "현재 순현금", "현재 기말", "현재 조달 전 누적", "순현금 차이", "기말 차이", "조달 전 차이", "검산 결과", "원본 위치"]));
  const equal = (left: string, right: string) => "ABS(" + left + "-" + right + ")<=MAX(0.0001,MAX(ABS(" + left + "),ABS(" + right + "))*1E-12)";
  periods.forEach((period, index) => {
    const n = index + 4;
    const c = monthly.getColumn(index + 3).letter;
    const vertical = (col: string) => sheetRef(PERIOD_SHEET, col + n);
    const horizontal = (key: MoneyField) => sheetRef(MONTH_SHEET, c + monthlyRows[key]);
    const snapshot = [period.netWon, period.closingWon, period.preFundingWon];
    const agrees = "AND(" + [
      equal("E" + n, horizontal("netWon")), equal("F" + n, horizontal("closingWon")), equal("G" + n, horizontal("preFundingWon")),
    ].join(",") + ")";
    const unchanged = "AND(" + [equal("E" + n, "B" + n), equal("F" + n, "C" + n), equal("G" + n, "D" + n)].join(",") + ")";
    const row = sheet.addRow([period.period, ...snapshot,
      { formula: vertical("I"), result: period.netWon }, { formula: vertical("J"), result: period.closingWon },
      { formula: vertical("K"), result: period.preFundingWon },
      { formula: "E" + n + "-B" + n, result: 0 }, { formula: "F" + n + "-C" + n, result: 0 }, { formula: "G" + n + "-D" + n, result: 0 },
      { formula: 'IFERROR(IF(' + agrees + ',IF(' + unchanged + ',"저장값 일치","저장값 대비 변경"),"검산 불일치"),"검산 오류")', result: "저장값 일치" },
      sourcePosition(period.sourceLocator),
    ]);
    for (let col = 2; col <= 10; col++) row.getCell(col).numFmt = WON;
  });
}

export function addEditableCashflowWorkbook(workbook: ExcelJS.Workbook, input: EditableCashflowInputs, run: EditBasis) {
  const final = input.periods.at(-1);
  if (!final) throw new RangeError("Editable cash flow requires at least one period.");
  const receiptLines = checkedBreakdown(input.receiptBreakdown, input.periods, "receiptsWon");
  const costLines = checkedBreakdown(input.costBreakdown, input.periods, "costWon");
  const supplied = input.integratedStatement;
  const statement = isIntegratedFeasibilityStatement(supplied) && supplied.calculationRunId === run.id
    && supplied.financialInputHash === run.financialInputHash && supplied.cashFlow.periodCount === input.periods.length
    && (!supplied.source?.fileHash || !input.archivedSource?.fileHash || supplied.source.fileHash === input.archivedSource.fileHash)
    ? supplied : null;
  const summarySheet = statement ? INTEGRATED_SHEET : BUSINESS_PLAN_SHEET;
  const overview = workbook.addWorksheet("사업개요");
  const planTotals = statement ? addBusinessPlanSheet(workbook.addWorksheet(BUSINESS_PLAN_SHEET), statement) : null;
  const summary = workbook.addWorksheet(summarySheet);
  const monthly = workbook.addWorksheet(MONTH_SHEET, {
    views: [{ state: "frozen", ySplit: 4, xSplit: 2 }],
    pageSetup: { orientation: "landscape", printTitlesRow: "1:4", printTitlesColumn: "A:B" },
  });
  const periods = workbook.addWorksheet(PERIOD_SHEET, { views: [{ state: "frozen", ySplit: 3, xSplit: 1 }] });
  const reconciliation = workbook.addWorksheet("원본 대사", { views: [{ state: "frozen", ySplit: 3, xSplit: 1 }] });
  addOverview(overview, input, run, receiptLines, costLines, summarySheet);
  const { totals: monthlyRows, receiptDetail, costDetail } = addMonthlySheet(monthly, input, receiptLines, costLines, summarySheet);
  addOriginalReconciliation(reconciliation, input.periods, monthlyRows, monthly);

  summary.columns = [{ width: 34 }, { width: 38 }, { width: 80 }];
  const summaryNote = statement
    ? "검토용 · 사업계획과 월별 수금·지급·조달을 같은 저장 실행에서 확인합니다."
    : input.capturedWorkbook
      ? "검토용 · 보관 원본의 저장값을 새 계산식에 연결했습니다. 원본 위치는 문서 검토에서 확인하세요."
      : "검토용 · 선택한 저장 계산의 사업비와 금융 계획으로 시작합니다.";
  heading(summary, statement ? "REALYTICS 통합수지" : "REALYTICS 편집용 사업수지", summaryNote, 3);
  band(summary.addRow(["항목", "금액 (원)", "근거"]));

  const lastRow = input.periods.length + 3;
  const range = (key: string) => sheetRef(PERIOD_SHEET, key + "4:" + key + lastRow);
  const total = (field: MoneyField) => input.periods.reduce((amount, row) => amount + (row[field] ?? 0), 0);
  summary.addRows([
    ["현금 수입 합계", { formula: "SUM(" + range("B") + ")", result: total("receiptsWon") }, "수금 및 저장된 영업 현금 수입"],
    [statement ? "현금 지급 합계" : "사업비 합계", { formula: "SUM(" + range("C") + "," + range("D") + ")", result: total("costWon") + total("financeCostWon") }, "기간별 사업비 및 구분된 금융비"],
    [statement ? "현금 수입·지급 차이" : "수입·사업비 차이", { formula: "B4-B5", result: total("receiptsWon") - total("costWon") - total("financeCostWon") }, "수입과 해당 기간의 사업비 차이"],
    ["PF 인출 합계", { formula: "SUM(" + range("E") + ")", result: total("loanDrawWon") }, "월별 수지표의 PF 인출 합계"],
    ["원금 상환 합계", { formula: "SUM(" + range("G") + ")", result: total("principalWon") }, "월별 수지표의 원금 상환 합계"],
    ["조달 전 최대 부족액", { formula: "MAX(0,-MIN(" + range("K") + "))",
      result: input.periods.reduce((gap, period) => Math.max(gap, -period.preFundingWon), 0) }, "기초 잔액과 자금조달 제외"],
    ["최종 잔액", { formula: sheetRef(PERIOD_SHEET, "J" + lastRow), result: final.closingWon }, "기초 잔액 및 자금조달 포함"],
    ["기초 잔액", input.openingWon, "최초 저장 실행의 기초 잔액 · 수정 가능"],
    ["프로젝트", run.projectId, "프로젝트 ID"],
    ["기준 계산", run.id, "CalculationRun"],
    ["입력 검증값", run.financialInputHash, "저장된 초기값의 검증값"],
    ["편집 범위", null, "월별 수지표의 파란색 금액을 편집합니다."],
    ["재계산 범위", null, "금리·대출 한도·상환순위 및 정식 PF 스트레스는 서버에서 검토합니다."],
  ]);
  for (let row = 4; row <= 11; row++) summary.getCell("B" + row).numFmt = WON;
  subtotal(summary.getRow(6));
  subtotal(summary.getRow(10));
  inputCell(summary.getCell("B11"));
  if (planTotals) {
    subtotal(summary.addRow(["사업계획 합계", "금액 (원)", "사업수지 탭 근거"]));
    const profitLabel = statement?.basis === "calculation_budget" ? "계획 수입·사업비 차이" : "계획 경상이익(세전)";
    for (const [key, label] of [["revenue", "계획 수입"], ["cost", "계획 지출"], ["profit", profitLabel]] as const) {
      const { row, amountWon } = planTotals[key];
      const reference = sheetRef(BUSINESS_PLAN_SHEET, "K" + row);
      const amount = { formula: 'IF(ISNUMBER(' + reference + '),' + reference + ',"")', result: amountWon ?? "" };
      const line = summary.addRow([label, amount, BUSINESS_PLAN_SHEET + "!K" + row]);
      line.getCell(2).numFmt = WON;
    }
  }
  for (const { heading: label, detail } of [
    { heading: "현금 수입 세부 합계", detail: receiptDetail },
    { heading: "사업비 지급 세부 합계", detail: costDetail },
  ]) {
    if (!detail.length) continue;
    subtotal(summary.addRow([label]));
    for (const line of detail) {
      const row = summary.addRow([line.label, { formula: sheetRef(MONTH_SHEET, "B" + line.row), result: line.total }, "월별 수지표 합계"]);
      row.getCell(2).numFmt = WON;
    }
  }

  periods.columns = [{ width: 22 }, ...Array.from({ length: 10 }, () => ({ width: 19 })), { width: 35 }];
  heading(periods, input.periodBasis?.kind === "source_sequence" ? "원본 순서별 현금흐름" : "기간별 현금흐름",
    input.capturedWorkbook ? "단위 원 · 월별로 구분하지 못한 금융비는 원본의 사업비에 포함되어 있습니다." : "단위 원 · 월별 수지표와 수식으로 연결한 조회표입니다.", 12);
  band(periods.addRow(["기간", "현금 수입", "사업비", "금융비", "PF 인출", "기타 조달 유입", "원금 상환",
    "기타 조달 유출", "순현금흐름", "기말 잔액", "조달 전 누적", "원본 위치"]));
  input.periods.forEach((period, index) => {
    const n = index + 4;
    const column = monthly.getColumn(index + 3).letter;
    const linked = (field: MoneyField) => {
      const row = monthlyRows[field];
      const result = period[field];
      if (row === null) return null;
      const reference = sheetRef(MONTH_SHEET, column + row);
      return result === null ? { formula: 'IF(ISBLANK(' + reference + '),"",' + reference + ')', result: "" }
        : { formula: reference, result };
    };
    const opening = index ? "J" + (n - 1) : sheetRef(summarySheet, "B11");
    const preFunding = (index ? "K" + (n - 1) + "+" : "") + "B" + n + "-C" + n + "-SUM(D" + n + ")";
    const row = periods.addRow([
      period.period, linked("receiptsWon"), linked("costWon"), linked("financeCostWon"), linked("loanDrawWon"),
      linked("otherFundingInWon"), linked("principalWon"), linked("otherFundingOutWon"),
      { formula: "B" + n + "+E" + n + "+F" + n + "-C" + n + "-SUM(D" + n + ")-G" + n + "-H" + n, result: period.netWon },
      { formula: opening + "+I" + n, result: period.closingWon },
      { formula: preFunding, result: period.preFundingWon },
      sourcePosition(period.sourceLocator),
    ]);
    for (let col = 2; col <= 11; col++) row.getCell(col).numFmt = WON;
  });
}
