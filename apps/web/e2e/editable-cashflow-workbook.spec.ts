import { expect, test } from "@playwright/test";
import ExcelJS from "exceljs";
import { addEditableCashflowWorkbook, isEditableCashflowInputs, type EditableCashflowInputs } from "../lib/editable-cashflow-workbook";

const archiveHash = "a".repeat(64);
const run = { projectId: "test-project", id: "test-saved-cashflow", financialInputHash: "b".repeat(64) };

const captured: EditableCashflowInputs = {
  openingWon: 300,
  capturedWorkbook: true,
  archivedSource: { name: "검증 원본.xlsx", sheetName: "2. 캐쉬_분양률100%", fileHash: archiveHash },
  archivedPlan: {
    products: [{ label: "59A", units: 24, exclusiveAreaSqm: 59.958 }, { label: "근린생활시설", units: 3 }],
    declaredRevenueWon: 420, declaredCostWon: 270, declaredProfitWon: 150,
  },
  periodBasis: { kind: "calendar" },
  receiptBreakdown: [
    { key: "sale", label: "공동주택 수입", amountsWon: [100, 240], sourceRow: 123 },
    { key: "retail", label: "상업시설 수입", amountsWon: [0, 60], sourceRow: 130 },
  ],
  costBreakdown: [
    { key: "land", label: "토지비", amountsWon: [100, 117], sourceRow: 128 },
    { key: "other", label: "기타 계획 비용", amountsWon: [20, 33], sourceRow: 162 },
  ],
  periods: [
    { period: "2025-03", receiptsWon: 100, costWon: 120, financeCostWon: null, loanDrawWon: 50,
      otherFundingInWon: 22, principalWon: 10, otherFundingOutWon: 3, netWon: 39, closingWon: 339, preFundingWon: -20,
      sourceLocator: { sheetName: "2. 캐쉬_분양률100%", cell: "G8" } },
    { period: "2025-04", receiptsWon: 300, costWon: 150, financeCostWon: null, loanDrawWon: 0,
      otherFundingInWon: 0, principalWon: 70, otherFundingOutWon: 6, netWon: 74, closingWon: 413, preFundingWon: 130,
      sourceLocator: { sheetName: "2. 캐쉬_분양률100%", cell: "H8" } },
  ],
};

async function generated(input: EditableCashflowInputs) {
  expect(isEditableCashflowInputs(input)).toBe(true);
  const workbook = new ExcelJS.Workbook();
  addEditableCashflowWorkbook(workbook, input, run);
  const reopened = new ExcelJS.Workbook();
  await reopened.xlsx.load(await workbook.xlsx.writeBuffer());
  return reopened;
}

test("editable cash-flow workbook uses verified detail with linked horizontal and vertical schedules", async () => {
  const workbook = await generated(captured);
  expect(workbook.worksheets.map((sheet) => sheet.name))
    .toEqual(["사업개요", "사업수지", "월별 수지표", "기간별 현금흐름", "원본 대사"]);

  const overview = workbook.getWorksheet("사업개요")!;
  expect(overview.getCell("B7").value).toBe("검증 원본.xlsx");
  expect(overview.getCell("B8").value).toBe(archiveHash);
  const summaryRows = overview.getColumn(1).values as string[];
  expect(overview.getRow(summaryRows.indexOf("총사업수입")).getCell(2).value).toBe(420);
  expect(overview.getRow(summaryRows.indexOf("59A")).getCell(2).value).toBe(24);
  expect(overview.getRow(summaryRows.indexOf("59A")).getCell(3).value).toBe(59.958);
  expect(overview.getRow(summaryRows.indexOf("59A")).getCell(3).numFmt).toBe("#,##0");
  expect(overview.getRow(summaryRows.indexOf("근린생활시설")).getCell(3).value).toBe(null);

  const monthly = workbook.getWorksheet("월별 수지표")!;
  expect(monthly.getCell("C4").value).toBe("2025-03");
  expect(monthly.getCell("D4").value).toBe("2025-04");
  expect(monthly.getCell("C6").value).toBe(100);
  expect(monthly.getCell("C6").dataValidation).toMatchObject({ type: "decimal", showErrorMessage: true });
  expect(monthly.getCell("C7").value).toBe(0);
  expect(monthly.getCell("A6").note).toBe("보관 원본 2. 캐쉬_분양률100% 123행");
  expect(monthly.getCell("C8").value).toEqual({ formula: "SUM(C6:C7)", result: 100 });
  expect(monthly.getCell("D13").value).toEqual({ formula: "C13+D8-D12", result: 130 });
  expect(monthly.getCell("D21").value).toEqual({ formula: "C21+D20", result: 413 });

  const vertical = workbook.getWorksheet("기간별 현금흐름")!;
  expect(vertical.getCell("B4").value).toEqual({ formula: "'월별 수지표'!C8", result: 100 });
  expect(vertical.getCell("D4").value).toBe(null);
  expect(vertical.getCell("J5").value).toEqual({ formula: "J4+I5", result: 413 });
  expect(vertical.getCell("L4").value).toBe("2. 캐쉬_분양률100%!G8");

  const summary = workbook.getWorksheet("사업수지")!;
  expect(summary.getCell("B10").value).toEqual({ formula: "'기간별 현금흐름'!J5", result: 413 });
  expect(summary.getCell("B13").value).toBe(run.id);
  expect(summary.getCell("B14").value).toBe(run.financialInputHash);
  expect(summary.getCell("B18").value).toEqual({ formula: "'월별 수지표'!B6", result: 340 });

  const audit = workbook.getWorksheet("원본 대사")!;
  expect(audit.getCell("C4").value).toBe(339);
  expect(audit.getCell("F4").value).toEqual({ formula: "'기간별 현금흐름'!J4", result: 339 });
  expect(audit.getCell("K4").formula).toContain("'월별 수지표'!C21");
  expect(audit.getCell("K4").result).toBe("저장값 일치");
});

test("unreconciled detail falls back to aggregate and covers separate cash finance amounts", async () => {
  const workbook = await generated({
    ...captured, capturedWorkbook: false, archivedSource: undefined,
    receiptBreakdown: [{ key: "unverified", label: "대사 불가", amountsWon: [1, 2] }],
    costBreakdown: undefined,
    periods: [captured.periods[0]!, { ...captured.periods[1]!, financeCostWon: 10, netWon: 64, closingWon: 403, preFundingWon: 120 }],
  });
  const monthly = workbook.getWorksheet("월별 수지표")!;
  expect(monthly.getColumn(1).values).not.toContain("  대사 불가");
  expect(monthly.getCell("C6").value).toBe(100);
  expect(monthly.getCell("D9").value).toBe(10);
  const vertical = workbook.getWorksheet("기간별 현금흐름")!;
  expect(vertical.getCell("D4").formula).toContain("ISBLANK");
  expect(vertical.getCell("D5").value).toEqual({ formula: "'월별 수지표'!D9", result: 10 });
  expect(workbook.getWorksheet("사업수지")!.getCell("B5").result).toBe(280);
});

test("a 185-period export retains the complete monthly range and formula caches", async () => {
  const template = captured.periods[0]!;
  const periods = Array.from({ length: 185 }, (_, index) => ({
    ...template,
    period: new Date(Date.UTC(2025, 2 + index, 1)).toISOString().slice(0, 7),
    closingWon: 300 + 39 * (index + 1),
    preFundingWon: -20 * (index + 1),
  }));
  const workbook = await generated({ ...captured, periods, receiptBreakdown: undefined, costBreakdown: undefined });
  const monthly = workbook.getWorksheet("월별 수지표")!;
  expect(monthly.getCell(4, 187).value).toBe(periods.at(-1)?.period);
  expect(workbook.getWorksheet("기간별 현금흐름")!.getCell("J188").result).toBe(7_515);
  expect(workbook.getWorksheet("사업수지")!.getCell("B9").result).toBe(3_700);
  const brokenReferences: string[] = [];
  workbook.eachSheet((sheet) => sheet.eachRow((row) => row.eachCell((cell) => {
    if (cell.type === ExcelJS.ValueType.Error || /#REF!|#DIV\/0!|\[[^\]]+\.xlsx\]/.test(cell.formula ?? "")) {
      brokenReferences.push(sheet.name + "!" + cell.address);
    }
  })));
  expect(brokenReferences).toEqual([]);
});
