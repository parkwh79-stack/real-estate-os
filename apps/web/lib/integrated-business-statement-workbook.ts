import type ExcelJS from "exceljs";
import type { IntegratedFeasibilityStatement, StatementAmount, StatementLine, StatementSection, StatementSource } from "./integrated-feasibility-statement.ts";

export const BUSINESS_PLAN_SHEET = "사업수지";

type TotalRef = { row: number; amountWon: number | null };
type PlanTotals = Record<StatementSection["key"], TotalRef>;
type StatementRefs = Map<string, { row: number; amountWon: number }>;

const NAVY = "FF172554";
const GROUP_BACKGROUND = "FFF1F5F9";
const TABLE_COLS = 36;
const WON = "#,##0;[Red]-#,##0;0";
const THOUSAND_WON = "#,##0,;[Red]-#,##0,;0";

function textBand(row: ExcelJS.Row) {
  row.font = { bold: true, color: { argb: "FFFFFFFF" } };
  row.fill = { type: "pattern", pattern: "solid", fgColor: { argb: NAVY } };
}

function subtotal(row: ExcelJS.Row) {
  row.font = { bold: true, color: { argb: NAVY } };
  row.fill = { type: "pattern", pattern: "solid", fgColor: { argb: GROUP_BACKGROUND } };
}

function fullRow(sheet: ExcelJS.Worksheet, value: string) {
  const row = sheet.addRow([]);
  sheet.mergeCells(row.number, 2, row.number, TABLE_COLS);
  row.getCell(2).value = value;
  row.alignment = { vertical: "middle", wrapText: true };
  return row;
}

export function statementSourceLabel(source?: StatementSource | null) {
  if (!source) return "";
  return [source.name, [source.sheetName, source.cell].filter(Boolean).join("!")].filter(Boolean).join(" · ");
}

function planNote(amount: StatementAmount, reference: boolean, reconciled?: boolean | null) {
  if (reference) return amount.amountWon === null ? "참고 · 금액 미확인" : "참고 · 합계 제외";
  if (amount.amountWon === null) return "금액 미확인";
  if (typeof amount.differenceWon === "number" && amount.differenceWon !== 0) {
    return "하위 합계 차이 " + amount.differenceWon.toLocaleString("ko-KR") + "원";
  }
  return reconciled === false ? "소계 차이 확인" : "";
}

function derivation(item: StatementLine) {
  const area = item.areaPy == null ? "" : "공급면적 " + item.areaPy.toLocaleString("ko-KR") + "평";
  const quantity = item.quantity == null ? "" : "수량 " + item.quantity.toLocaleString("ko-KR") + (item.quantityUnit ?? "");
  const unitPrice = item.unitPriceWon == null ? "" : (item.unitPriceBasis ?? "단가") + " " + item.unitPriceWon.toLocaleString("ko-KR") + "원";
  return [area, quantity, unitPrice, statementSourceLabel(item.source), item.basisCells].filter(Boolean).join(" · ");
}

function verifiedFormula(amount: StatementAmount, references: StatementRefs): ExcelJS.CellValue {
  const total = amount.amountWon;
  const members = amount.subtractOf ?? amount.sumOf;
  if (total === null || !Number.isSafeInteger(total) || !members?.length || members.length > 255 || (amount.differenceWon ?? 0) !== 0) return total;
  const known = members.flatMap((key) => {
    const entry = references.get(key);
    return entry ? [entry] : [];
  });
  if (known.length !== members.length) return total;
  const nums = known.map((entry) => BigInt(entry.amountWon));
  const [left, right] = nums;
  const expected = amount.subtractOf && left !== undefined && right !== undefined
    ? left - right : nums.reduce((sum, value) => sum + value, BigInt(0));
  if (expected !== BigInt(total)) return total;
  const cells = known.map((entry) => "K" + entry.row);
  const args = cells.join(",");
  const calculation = amount.subtractOf ? cells.join("-") : "SUM(" + args + ")";
  return { formula: 'IF(COUNT(' + args + ')=' + cells.length + ',' + calculation + ',"")', result: total };
}

function registerReference(references: StatementRefs, amount: StatementAmount, row: number) {
  if (amount.key && amount.amountWon !== null && Number.isSafeInteger(amount.amountWon)) {
    references.set(amount.key, { row, amountWon: amount.amountWon });
  }
}

function planColumns(sheet: ExcelJS.Worksheet) {
  sheet.columns = Array.from({ length: TABLE_COLS }, (_, index) => ({
    width: index === 0 ? 3 : index < 4 ? 6 : index < 10 ? 4 : index < 14 ? 5
      : index < 16 ? 5 : index < 33 ? 2.2 : 9,
  }));
}

function appendRow(
  sheet: ExcelJS.Worksheet,
  cells: { category?: string; item: string; amount: ExcelJS.CellValue; ratio?: ExcelJS.CellValue; source?: string; note?: string },
  format: string,
) {
  const row = sheet.addRow([]);
  for (const [from, to] of [[5, 10], [11, 14], [15, 16], [17, 33], [34, 36]] as const) {
    sheet.mergeCells(row.number, from, row.number, to);
  }
  row.getCell(2).value = cells.category ?? null;
  row.getCell(5).value = cells.item;
  row.getCell(11).value = cells.amount;
  row.getCell(15).value = cells.ratio ?? null;
  row.getCell(17).value = cells.source ?? null;
  row.getCell(34).value = cells.note ?? null;
  row.getCell(11).numFmt = format;
  row.getCell(15).numFmt = "0.00%";
  row.alignment = { wrapText: true, vertical: "middle" };
  const length = Math.max(cells.source?.length ?? 0, (cells.note?.length ?? 0) * 2);
  row.height = length > 92 ? 47 : length > 50 ? 34 : 26;
  return row;
}

export function addBusinessPlanSheet(sheet: ExcelJS.Worksheet, statement: IntegratedFeasibilityStatement): PlanTotals {
  const thousand = statement.basis === "archived_plan" && statement.source?.unit === "KRW_THOUSAND";
  const amountFormat = thousand ? THOUSAND_WON : WON;
  const basisTitle = statement.basis === "calculation_budget" ? "저장 계산 입력의 사업계획 · 검토용"
    : statement.detailStatus === "saved_summary" ? "보관 원본의 저장 총계 · 세부 근거 미연결 · 검토용" : "보관 원본의 사업계획 · 검토용";
  planColumns(sheet);
  const title = fullRow(sheet, "사업수지");
  title.font = { size: 18, bold: true, color: { argb: NAVY } };
  title.height = 31;
  const premise = fullRow(sheet, "사업성 분석 전제 조건");
  textBand(premise);
  premise.height = 22;
  for (const text of [
    basisTitle,
    "원본 및 위치  " + (statementSourceLabel(statement.source) || "저장 계산 입력"),
    "기준 계산  " + statement.calculationRunId,
    "금액 표시 단위  " + (thousand ? "천원 · 셀 값은 원 단위" : "원"),
    ...(thousand ? ["원본 비율  매출 대비 비율 · 확인한 셀만 표시"] : []),
    "월별 수금·지급·조달은 통합수지와 월별 수지표에서 확인합니다.",
  ]) {
    fullRow(sheet, text).height = 22;
  }
  const assumptions = statement.assumptions ?? [];
  for (let index = 0; index < assumptions.length; index += 2) {
    const row = sheet.addRow([]);
    const entries = assumptions.slice(index, index + 2);
    entries.forEach(({ label, value, unit }, offset) => {
      const column = offset === 0 ? 2 : 17;
      sheet.mergeCells(row.number, column, row.number, offset === 0 ? 16 : TABLE_COLS);
      const formatted = typeof value === "number" ? value.toLocaleString("ko-KR") : value;
      row.getCell(column).value = label + "  " + formatted + (unit ? " " + unit : "");
    });
    row.alignment = { vertical: "middle", wrapText: true };
    row.height = 24;
  }
  const review = fullRow(sheet, "사업성 검토");
  textBand(review);
  review.height = 22;
  const header = appendRow(sheet, { category: "구분", item: "항목", amount: "금액", ratio: "비율", source: "산출근거", note: "비고" }, amountFormat);
  sheet.mergeCells(header.number, 2, header.number, 4);
  textBand(header);
  sheet.views = [{ state: "frozen", ySplit: header.number, xSplit: 0 }];
  sheet.pageSetup = {
    orientation: "landscape", paperSize: 9, fitToPage: true, fitToWidth: 1, fitToHeight: 0,
    printTitlesRow: "1:" + header.number,
  };

  const totals: PlanTotals = { revenue: { row: 0, amountWon: null }, cost: { row: 0, amountWon: null }, profit: { row: 0, amountWon: null } };
  const references: StatementRefs = new Map();
  function writeSectionTotal(section: StatementSection) {
    const total = section.total;
    const totalLabels = { revenue: "수입 총계", cost: "지출 총계", profit: section.title };
    const totalRow = appendRow(sheet, {
      category: "총계", item: totalLabels[section.key],
      amount: verifiedFormula(total, references), ratio: total.source?.cell ? total.ratio : null,
      source: statementSourceLabel(total.source), note: planNote(total, false),
    }, amountFormat);
    sheet.mergeCells(totalRow.number, 2, totalRow.number, 4);
    subtotal(totalRow);
    totals[section.key] = { row: totalRow.number, amountWon: total.amountWon };
    registerReference(references, total, totalRow.number);
  }

  for (const key of ["revenue", "cost", "profit"] as const) {
    const section = statement.sections.find((item) => item.key === key)!;
    const titleRow = fullRow(sheet, key === "profit" ? "손익" : section.title);
    titleRow.height = 23;
    textBand(titleRow);
    if (key === "profit") writeSectionTotal(section);
    for (const group of section.groups) {
      const first = sheet.rowCount + 1;
      const groupReference = group.includeInSectionTotal === false;
      for (const line of group.lines) {
        const reference = groupReference || line.kind === "reference";
        const issue = line.unavailableReason === "original_error" ? "원본 수식 오류" : "";
        const row = appendRow(sheet, {
          item: line.label, amount: reference ? line.amountWon : verifiedFormula(line, references),
          ratio: line.source?.cell ? line.ratio : null, source: derivation(line),
          note: [planNote(line, reference), issue].filter(Boolean).join(" · "),
        }, amountFormat);
        if (line.kind === "subtotal") subtotal(row);
        if (!reference) registerReference(references, line, row.number);
      }
      const total = group.total;
      const showTotal = !groupReference || group.lines.length === 0 || total.amountWon !== null || !!total.source;
      if (showTotal) {
        const totalRow = appendRow(sheet, {
          item: group.lines.length > 0 && !/(?:소계|합계|총계)$/.test(group.label) ? group.label + " 소계" : group.label,
          amount: groupReference || group.reconciled === false ? total.amountWon : verifiedFormula(total, references),
          ratio: total.source?.cell ? total.ratio : null,
          source: statementSourceLabel(total.source),
          note: [planNote(total, groupReference, group.reconciled), group.note].filter(Boolean).join(" · "),
        }, amountFormat);
        subtotal(totalRow);
        if (!groupReference) registerReference(references, total, totalRow.number);
      }
      sheet.mergeCells(first, 2, sheet.rowCount, 4);
      sheet.getCell(first, 2).value = group.label;
      sheet.getCell(first, 2).alignment = { vertical: "middle", wrapText: true };
    }
    if (key !== "profit") writeSectionTotal(section);
  }
  return totals;
}
