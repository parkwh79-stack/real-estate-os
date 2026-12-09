import test from 'node:test';
import assert from 'node:assert/strict';
import ExcelJS from 'exceljs';
import { addEditableCashflowWorkbook, isEditableCashflowInputs } from '../../apps/web/lib/editable-cashflow-workbook.ts';

test('Excel export preserves numeric values, formulas and evidence links after dependency update', async () => {
  const workbook = new ExcelJS.Workbook();
  const sheet = workbook.addWorksheet('검토용 CF');
  sheet.addRow(['매출', '비용', '이익', '근거']);
  sheet.addRow([853951767703.25, 779350253545.2485,
    {formula: 'A2-B2', result: 74601514158.00154},
    {text: '원본 I24', hyperlink: 'https://example.com/evidence#I24'}]);
  const bytes = await workbook.xlsx.writeBuffer();
  assert.ok(bytes.byteLength > 1000);
  const restored = new ExcelJS.Workbook();
  await restored.xlsx.load(bytes);
  const result = restored.getWorksheet('검토용 CF');
  assert.equal(result.getCell('A2').value, 853951767703.25);
  assert.deepEqual(result.getCell('C2').value, {formula: 'A2-B2', result: 74601514158.00154});
  assert.equal(result.getCell('D2').value.hyperlink, 'https://example.com/evidence#I24');
});


test('editable project workbook references monthly inputs and carries the frozen run', async () => {
  const base = {
    period: "2025-03", receiptsWon: 20, costWon: 120, financeCostWon: null, loanDrawWon: 70, otherFundingInWon: 30,
    principalWon: 0, otherFundingOutWon: 0, netWon: 0, closingWon: 10, preFundingWon: -100,
    sourceLocator: { sheetName: "현금흐름", cell: "G187" },
  };
  const next = {
    ...base, period: "2025-04", receiptsWon: 160, costWon: 10, loanDrawWon: 0, otherFundingInWon: 0,
    principalWon: 70, otherFundingOutWon: 30, netWon: 50, closingWon: 60, preFundingWon: 50,
  };
  const inputs = { capturedWorkbook: true, openingWon: 10, periods: [base, next] };
  assert.ok(isEditableCashflowInputs(inputs));
  assert.equal(isEditableCashflowInputs({ ...inputs, periods: [{ ...base, receiptsWon: null }] }), false);
  const workbook = new ExcelJS.Workbook();
  workbook.calcProperties.fullCalcOnLoad = true;
  addEditableCashflowWorkbook(workbook, inputs, { projectId: "p", id: "saved-run", financialInputHash: "input-hash" });

  const restored = new ExcelJS.Workbook();
  await restored.xlsx.load(await workbook.xlsx.writeBuffer());
  const totals = restored.getWorksheet("사업수지");
  const periods = restored.getWorksheet("기간별 현금흐름");
  const monthly = restored.getWorksheet("월별 수지표");
  assert.equal(monthly.getCell("C4").value, "2025-03");
  assert.equal(monthly.getCell("C6").value, 20);
  assert.deepEqual(periods.getCell("B4").value, { formula: "'월별 수지표'!C6", result: 20 });
  assert.equal(totals.getCell("B13").value, "saved-run");
  assert.equal(totals.getCell("B14").value, "input-hash");
  assert.deepEqual(totals.getCell("B9").value, { formula: "MAX(0,-MIN('기간별 현금흐름'!K4:K5))", result: 100 });
  assert.equal(periods.getCell("L4").value, "현금흐름!G187");
  assert.deepEqual(periods.getCell("J4").value, { formula: "'사업수지'!B11+I4", result: 10 });
  assert.deepEqual(periods.getCell("J5").value, { formula: "J4+I5", result: 60 });
  assert.deepEqual(periods.getCell("K5").value, { formula: "K4+B5-C5-SUM(D5)", result: 50 });
  assert.equal(periods.getCell("D4").value, null);
});
