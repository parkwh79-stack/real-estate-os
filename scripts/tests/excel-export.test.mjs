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

const integrated = {
  schemaVersion: "realytics-integrated-feasibility-v1",
  calculationRunId: "saved-run",
  financialInputHash: "input-hash",
  basis: "archived_plan",
  unit: "KRW",
  source: { sheetName: "1. 사업수지", unit: "KRW_THOUSAND", profile: "sangbong-sale-feasibility", fileHash: "a".repeat(64) },
  assumptions: [{ label: "사업기간", value: 1, unit: "개월" }, { label: "기준월", value: "2025-03" }],
  sections: [
    {
      key: "revenue", title: "수입",
      groups: [
        {
          key: "home", label: "공동주택", reconciled: true,
          lines: [
            { key: "r25", label: "84A", amountWon: 150_000, ratio: .75, quantity: 2, quantityUnit: "세대", unitPriceWon: 75_000,
              source: { sheetName: "1. 사업수지", cell: "K25" } },
            { key: "r34", label: "확장비", amountWon: 50_000, source: { sheetName: "1. 사업수지", cell: "K34" } },
          ],
          total: { key: "r46", amountWon: 200_000, sumOf: ["r25", "r34"], source: { sheetName: "1. 사업수지", cell: "K46" } },
        },
        {
          key: "office", label: "섹션오피스", includeInSectionTotal: false,
          lines: [{ key: "r54", label: "참고 면적", amountWon: null, kind: "reference", source: { sheetName: "1. 사업수지", cell: "K54" } }],
          total: { key: "r60", amountWon: 0, source: { sheetName: "1. 사업수지", cell: "K60" } },
        },
      ],
      total: { key: "r68", amountWon: 200_000, sumOf: ["r46"], source: { sheetName: "1. 사업수지", cell: "K68" } },
    },
    {
      key: "cost", title: "지출",
      groups: [{
        key: "land", label: "토지비 및 부대비", reconciled: false,
        lines: [{ key: "r69", label: "토지비", amountWon: 99_997, source: { sheetName: "1. 사업수지", cell: "K69" } }],
        total: { key: "r75", amountWon: 100_000, differenceWon: 3, sumOf: ["r69"], source: { sheetName: "1. 사업수지", cell: "K75" } },
      }],
      total: { key: "r146", amountWon: 100_000, sumOf: ["r75"], source: { sheetName: "1. 사업수지", cell: "K146" } },
    },
    {
      key: "profit", title: "경상이익(세전)",
      groups: [],
      total: { key: "r147", amountWon: 100_000, subtractOf: ["r68", "r146"], source: { sheetName: "1. 사업수지", cell: "K147" } },
    },
  ],
  cashFlow: { periodCount: 1, totalReceiptsWon: 20, totalPaymentsWon: 120 },
};
const integratedInputs = {
  openingWon: 10,
  capturedWorkbook: true,
  archivedSource: { sheetName: "현금흐름", name: "원본.xlsx", fileHash: "a".repeat(64) },
  integratedStatement: integrated,
  periods: [{
    period: "2025-03", receiptsWon: 20, costWon: 120, financeCostWon: null, loanDrawWon: 70,
    otherFundingInWon: 30, principalWon: 0, otherFundingOutWon: 0, netWon: 0, closingWon: 10, preFundingWon: -100,
  }],
};

function findItem(sheet, label) {
  let found;
  sheet.eachRow((row) => {
    if (row.getCell(5).value === label) found = row;
  });
  assert.ok(found, "missing " + label);
  return found;
}

async function integratedWorkbook(inputs) {
  const workbook = new ExcelJS.Workbook();
  addEditableCashflowWorkbook(workbook, inputs, { projectId: "p", id: "saved-run", financialInputHash: "input-hash" });
  const reopened = new ExcelJS.Workbook();
  await reopened.xlsx.load(await workbook.xlsx.writeBuffer());
  return reopened;
}

test('integrated export keeps original headings and the same stored plan and cash-flow calculation', async () => {
  const reopened = await integratedWorkbook(integratedInputs);
  assert.deepEqual(reopened.worksheets.map(({ name }) => name), ["사업개요", "사업수지", "통합수지", "월별 수지표", "기간별 현금흐름", "원본 대사"]);
  const plan = reopened.getWorksheet("사업수지");
  assert.ok(plan.getColumn(2).values.includes("사업기간  1 개월"));
  assert.ok(plan.getColumn(17).values.includes("기준월  2025-03"));
  const header = findItem(plan, "항목");
  assert.deepEqual([2, 5, 11, 15, 17, 34].map((column) => header.getCell(column).value), ["구분", "항목", "금액", "비율", "산출근거", "비고"]);
  const detail = findItem(plan, "84A");
  assert.equal(detail.getCell(11).value, 150_000);
  assert.match(detail.getCell(11).numFmt, /^#,##0,/);
  assert.equal(detail.getCell(15).value, .75);
  assert.match(detail.getCell(17).value, /2세대.+75,000원.+K25/);
  const missing = findItem(plan, "참고 면적");
  assert.equal(missing.getCell(11).value, null);
  assert.match(missing.getCell(34).value, /미확인/);
  const reference = findItem(plan, "섹션오피스 소계");
  assert.equal(reference.getCell(11).value, 0);
  assert.match(reference.getCell(34).value, /합계 제외/);
  const land = findItem(plan, "토지비 및 부대비 소계");
  assert.equal(land.getCell(11).value, 100_000);
  assert.match(land.getCell(34).value, /3원/);
  const revenue = findItem(plan, "수입 총계");
  const cost = findItem(plan, "지출 총계");
  const profit = findItem(plan, "경상이익(세전)");
  assert.equal(revenue.getCell(11).result, 200_000);
  assert.equal(cost.getCell(11).result, 100_000);
  assert.match(profit.getCell(11).formula, new RegExp("K" + revenue.number + "-K" + cost.number));
  assert.equal(profit.getCell(11).result, 100_000);

  const summary = reopened.getWorksheet("통합수지");
  assert.equal(summary.getCell("B4").result, 20);
  assert.equal(summary.getCell("B5").result, 120);
  assert.equal(summary.getCell("B13").value, "saved-run");
  assert.equal(summary.getCell("B14").value, "input-hash");
  assert.match(summary.getCell("B18").formula, new RegExp("'사업수지'!K" + revenue.number + "(?![0-9])"));
  assert.equal(summary.getCell("B18").result, 200_000);
  assert.equal(reopened.getWorksheet("기간별 현금흐름").getCell("J4").formula, "'통합수지'!B11+I4");
});

test('integrated export rejects mismatched run evidence and ignores attempted reference subtotal inclusion', async () => {
  const stale = await integratedWorkbook({
    ...integratedInputs, integratedStatement: { ...integrated, financialInputHash: "different-hash" },
  });
  assert.equal(stale.getWorksheet("통합수지"), undefined);
  assert.equal(stale.getWorksheet("사업수지").getCell("B13").value, "saved-run");

  const invalidSum = structuredClone(integrated);
  invalidSum.sections[0].total.sumOf.push("r60");
  const safe = await integratedWorkbook({ ...integratedInputs, integratedStatement: invalidSum });
  const revenue = findItem(safe.getWorksheet("사업수지"), "수입 총계");
  assert.equal(revenue.getCell(11).value, 200_000);
});
