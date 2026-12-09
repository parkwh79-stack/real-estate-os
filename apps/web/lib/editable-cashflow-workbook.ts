import type ExcelJS from "exceljs";

export type EditableCashflowInputs = {
  openingWon: number;
  capturedWorkbook: boolean;
  periodBasis?: { kind?: string } | null;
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

export function isEditableCashflowInputs(value: unknown): value is EditableCashflowInputs {
  if (!value || typeof value !== "object") return false;
  const candidate = value as Partial<EditableCashflowInputs>;
  return Number.isFinite(candidate.openingWon) && typeof candidate.capturedWorkbook === "boolean"
    && Array.isArray(candidate.periods) && candidate.periods.length > 0 && candidate.periods.every((row) =>
      row && typeof row.period === "string"
      && (row.financeCostWon === null || Number.isFinite(row.financeCostWon))
      && [row.receiptsWon, row.costWon, row.loanDrawWon, row.otherFundingInWon, row.principalWon,
        row.otherFundingOutWon, row.netWon, row.closingWon, row.preFundingWon].every(Number.isFinite));
}

const WON = "#,##0;[Red]-#,##0;0";
const NAVY = "FF172554";
const INPUT_TONE = "FF1D4ED8";

export function addEditableCashflowWorkbook(
  workbook: ExcelJS.Workbook,
  input: EditableCashflowInputs,
  run: { projectId: string; id: string; financialInputHash: string },
) {
  const summary = workbook.addWorksheet("사업수지");
  const periods = workbook.addWorksheet("기간별 현금흐름", {
    views: [{ state: "frozen", ySplit: 3, xSplit: 1 }],
  });

  summary.columns = [{ width: 33 }, { width: 38 }, { width: 80 }];
  summary.mergeCells("A1:C1");
  summary.getCell("A1").value = "REALYTICS 편집용 사업수지";
  summary.getCell("A1").font = { size: 17, bold: true, color: { argb: NAVY } };
  summary.mergeCells("A2:C2");
  summary.getCell("A2").value = input.capturedWorkbook
    ? "검토용 · 보관 원본의 저장값으로 시작합니다. 원본 파일의 수식·금융 약정을 복원하지 않습니다."
    : "검토용 · 선택한 저장 계산의 사업비와 금융 계획으로 시작합니다.";
  summary.addRow(["항목", "금액 (원)", "근거"]);
  summary.getRow(3).font = { bold: true, color: { argb: NAVY } };

  const lastRow = input.periods.length + 3;
  const range = (key: string) => `'기간별 현금흐름'!${key}4:${key}${lastRow}`;
  const total = (field: "receiptsWon" | "costWon" | "financeCostWon" | "loanDrawWon" | "principalWon") =>
    input.periods.reduce((amount, row) => amount + (row[field] ?? 0), 0);
  const final = input.periods.at(-1);
  if (!final) throw new RangeError("Editable cash flow requires at least one period.");
  summary.addRows([
    ["현금 수입 합계", { formula: `SUM(${range("B")})`, result: total("receiptsWon") }, "수금 및 저장된 영업 현금 수입"],
    ["사업비 합계", { formula: `SUM(${range("C")},${range("D")})`, result: total("costWon") + total("financeCostWon") }, "기간별 사업비 및 구분된 금융비"],
    ["수입·사업비 차이", { formula: "B4-B5", result: total("receiptsWon") - total("costWon") - total("financeCostWon") }, "수입과 해당 기간의 사업비 차이"],
    ["PF 인출 합계", { formula: `SUM(${range("E")})`, result: total("loanDrawWon") }, "사용자가 조정할 수 있는 계획"],
    ["원금 상환 합계", { formula: `SUM(${range("G")})`, result: total("principalWon") }, "사용자가 조정할 수 있는 계획"],
    ["조달 전 최대 부족액", { formula: `MAX(0,-MIN(${range("K")}))`, result: Math.max(0, ...input.periods.map((row) => -row.preFundingWon)) }, "기초 잔액·자금조달 송금 제외"],
    ["최종 잔액", { formula: `'기간별 현금흐름'!J${lastRow}`, result: final.closingWon }, "기초 잔액 및 자금조달 송금 포함"],
    ["기초 잔액", input.openingWon, "첫 행에 보관된 기초 잔액"],
    ["프로젝트", run.projectId, "프로젝트 ID"],
    ["기준 계산", run.id, "CalculationRun"],
    ["입력 검증값", run.financialInputHash, "저장된 초기값의 검증값"],
    ["편집 범위", null, "파란 숫자인 기간별 수입·지출·대출·기타 조달을 편집합니다."],
    ["재계산 범위", null, "금리·대출 한도·상환순위 및 정식 PF 스트레스는 서버에서 검토합니다."],
  ]);
  for (let row = 4; row <= 11; row++) summary.getCell(`B${row}`).numFmt = WON;
  summary.getCell("B11").font = { color: { argb: INPUT_TONE } };

  periods.columns = [
    { width: 22 }, ...Array.from({ length: 10 }, () => ({ width: 19 })), { width: 35 },
  ];
  periods.mergeCells("A1:L1");
  periods.getCell("A1").value = input.periodBasis?.kind === "source_sequence" ? "원본 순서별 현금흐름" : "기간별 현금흐름";
  periods.getCell("A1").font = { size: 16, bold: true, color: { argb: NAVY } };
  periods.mergeCells("A2:L2");
  periods.getCell("A2").value = input.capturedWorkbook
    ? "단위 원 · 원본에서 금융비의 월별 구분을 확인하지 못한 값은 사업비에 포함했습니다."
    : "단위 원 · 별도 금융비는 기준 계산에서 사업비의 일부로 구분한 금액입니다.";
  periods.addRow(["기간", "현금 수입", "사업비", "금융비", "PF 인출", "기타 조달 유입", "원금 상환",
    "기타 조달 유출", "순현금흐름", "기말 잔액", "조달 전 누적", "원본 위치"]);
  const headers = periods.getRow(3);
  headers.font = { bold: true, color: { argb: "FFFFFFFF" } };
  headers.fill = { type: "pattern", pattern: "solid", fgColor: { argb: NAVY } };

  input.periods.forEach((period, index) => {
    const rowNo = index + 4;
    const previousClosing = index ? `J${rowNo - 1}` : "'사업수지'!B11";
    const preFundingFormula = `${index ? `K${rowNo - 1}+` : ""}B${rowNo}-C${rowNo}-D${rowNo}`;
    const source = period.sourceLocator;
    const location = source?.sheetName && source.cell ? `${source.sheetName}!${source.cell}` : null;
    const row = periods.addRow([
      period.period, period.receiptsWon, period.costWon, period.financeCostWon, period.loanDrawWon,
      period.otherFundingInWon, period.principalWon, period.otherFundingOutWon,
      { formula: `B${rowNo}+E${rowNo}+F${rowNo}-C${rowNo}-D${rowNo}-G${rowNo}-H${rowNo}`, result: period.netWon },
      { formula: `${previousClosing}+I${rowNo}`, result: period.closingWon },
      { formula: preFundingFormula, result: period.preFundingWon },
      location,
    ]);
    for (let col = 2; col <= 11; col++) {
      row.getCell(col).numFmt = WON;
      if (col <= 8) row.getCell(col).font = { color: { argb: INPUT_TONE } };
    }
  });
}
