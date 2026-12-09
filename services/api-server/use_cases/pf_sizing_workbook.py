"""Export the stored indicative PF plan with a formula-linked cash ledger."""

from io import BytesIO

from openpyxl import Workbook
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


_SUMMARY = "PF 검토"
_MONTHLY = "월별 PF 검산"
_WON_FORMAT = "#,##0;[Red](#,##0);0"
_BLUE = "173455"
_BAND = PatternFill("solid", fgColor="E7EFF8")
_ALERT = PatternFill("solid", fgColor="FDE8E7")
_STAGES = {"bridge": "브리지", "main_pf": "본PF"}
_BASIS = {
    "supplemental": "원본 조달 유지 · 추가 조달 검토",
    "replace_planned_pf": "원본 본PF 인출·상환 대체 검토",
}
_STATUS = {
    "not_needed": "추가 인출 필요 없음",
    "covered_through_maturity": "가정 만기까지 잔액 기준 충족",
    "covered_through_horizon": "계산 기간 잔액 기준 충족 · 기간 내 상환 미검증",
    "infeasible": "현금 부족 또는 상환 검토 필요",
}


def _put(sheet, row: int, column: int, value, *, formula: bool = False, won: bool = False):
    cell = sheet.cell(row=row, column=column, value=value)
    if isinstance(value, str) and not formula:
        # Keep stored identifiers, source names and locations inert in Excel.
        cell.data_type = "s"
    if won:
        cell.number_format = _WON_FORMAT
    return cell


def _label_values(sheet, rows):
    for row, (label, value, formula, won) in enumerate(rows, start=4):
        title = _put(sheet, row, 1, label)
        title.font = Font(name="맑은 고딕", bold=True, color=_BLUE)
        result = _put(sheet, row, 2, value, formula=formula, won=won)
        result.alignment = Alignment(wrap_text=True, vertical="center")
        if row in {14, 15, 17, 18, 21, 22}:
            title.fill = _BAND
            result.fill = _BAND


def _period_ledger(sheet, sizing):
    headers = (
        "기준월", "분석 기준 잔액", "PF 인출", "선취수수료", "월 이자", "원금 상환",
        "PF 순증감", "PF 누적 증감", "반영 후 월말 잔액", "최소보유액 대비 부족",
        "저장된 월말 잔액", "검산 차이", "원본 잔액 셀",
    )
    sheet.append(headers)
    for cell in sheet[1]:
        cell.fill = PatternFill("solid", fgColor=_BLUE)
        cell.font = Font(name="맑은 고딕", bold=True, color="FFFFFF")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    sheet.row_dimensions[1].height = 29
    summary = f"'{_SUMMARY}'!"
    for index, item in enumerate(sizing["monthly"], start=2):
        fields = (
            item["month"], item["baseClosingCashWon"],
            f'=IF(A{index}={summary}$B$14,N({summary}$B$15),0)',
            item["feeWon"], item["interestWon"],
            f'=IF(AND(A{index}={summary}$B$10,{summary}$B$14<>""),N({summary}$B$15),0)',
            f'=C{index}-SUM(D{index}:F{index})', f'=SUM($G$2:G{index})',
            f'=SUM(B{index},H{index})', f'=MAX(0,{summary}$B$13-I{index})',
            item["projectedClosingCashWon"], f'=I{index}-K{index}', item.get("sourceCell"),
        )
        for column, value in enumerate(fields, start=1):
            _put(sheet, index, column, value, formula=column in {3, 6, 7, 8, 9, 10, 12}, won=2 <= column <= 12)
        sheet[f"I{index}"].fill = _BAND
    sheet.freeze_panes = "B2"
    sheet.auto_filter.ref = f"A1:M{sheet.max_row}"
    for index, width in enumerate((12, 20, 18, 17, 17, 18, 18, 20, 22, 23, 22, 18, 17), start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    for column, operator in (("I", "lessThan"), ("J", "greaterThan"), ("L", "notEqual")):
        sheet.conditional_formatting.add(
            f"{column}2:{column}{sheet.max_row}",
            CellIsRule(operator=operator, formula=["0"], fill=_ALERT),
        )


def export_pf_sizing_workbook(record: dict) -> bytes:
    inputs = record["inputSnapshot"]
    result = record["resultSnapshot"]
    sizing = result["sizing"]
    baseline = result["baseline"]
    locator = baseline.get("sourceLocator") or {}
    locations = " · ".join(str(locator[key]) for key in (
        "documentName", "sourceDocument", "sourceName", "sheetName", "sheet", "cell", "sourceDateCell",
    ) if locator.get(key))
    workbook = Workbook()
    workbook.calculation.calcMode = "auto"
    sheet = workbook.active
    sheet.title = _SUMMARY
    monthly_sheet = workbook.create_sheet(_MONTHLY)
    _period_ledger(monthly_sheet, sizing)
    monthly = f"'{_MONTHLY}'!"
    last = monthly_sheet.max_row

    _put(sheet, 1, 1, "PF 실행월·한도 검토").font = Font(name="맑은 고딕", bold=True, color=_BLUE, size=18)
    _put(sheet, 2, 1, "분석용 · 대주 약정과 별도")
    sheet.merge_cells("A1:B1")
    sheet.merge_cells("A2:B2")
    _label_values(sheet, (
        ("PF 검토 실행", record["calculationRunId"], False, False),                         # 4
        ("기준 현금흐름 실행", inputs["parentCalculationRunId"], False, False),               # 5
        ("기준 입력 검증값", inputs["parentFinancialInputHash"], False, False),                # 6
        ("금융 단계", _STAGES[inputs["stage"]], False, False),                                # 7
        ("조달 기준", _BASIS[inputs["basisMode"]], False, False),                             # 8
        ("대출 요청 가능월 · 가정", sizing.get("availableFromMonth"), False, False),           # 9
        ("만기 · 가정", sizing.get("maturityMonth"), False, False),                           # 10
        ("연 금리(%) · 사용자 가정", inputs.get("annualInterestRatePct"), False, False),      # 11
        ("선취수수료율(%) · 사용자 가정", inputs.get("upfrontFeeRatePct"), False, False),      # 12
        ("최소 보유 현금", sizing["minimumCashWon"], False, True),                           # 13
        ("산정 인출월", sizing.get("drawMonth"), False, False),                               # 14
        ("산정 원금", sizing.get("principalWon"), False, True),                               # 15
        ("검토 상태", _STATUS[sizing["status"]], False, False),                               # 16
        ("검토 기준 월말 잔액 최저", f"=MIN({monthly}B2:B{last})", True, True),                  # 17
        ("조달 후 월말 잔액 최저", f"=MIN({monthly}I2:I{last})", True, True),                  # 18
        ("월별 최대 부족액", f"=MAX({monthly}J2:J{last})", True, True),                        # 19
        ("월별 검산 불일치", f'=COUNTIF({monthly}L2:L{last},"<>0")', True, False),             # 20
        ("원본 계획 월말 잔액 최저", baseline.get("recordedPlanMinCashWon"), False, True),      # 21
        ("원본 계획 PF 인출 합계", baseline.get("archivedPfDrawWon"), False, True),             # 22
        ("원본 계획 PF 상환 합계", baseline.get("archivedPrincipalRepaidWon"), False, True),    # 23
        ("기간 말 미상환 원금", f"=SUM({monthly}C2:C{last})-SUM({monthly}F2:F{last})", True, True), # 24
        ("분석에 반영한 금융비용", f"=SUM({monthly}D2:E{last})", True, True),                   # 25
        ("만기 부족액", sizing.get("maturityShortfallWon"), False, True),                      # 26
        ("저장 원본 위치", locations or None, False, False),                                 # 27
        ("검토 방법", "선택한 저장 계산의 산정 원금과 월별 금융비용을 사용합니다. 산정 기준을 바꿀 때는 REALYTICS에서 새 검토를 실행하세요.", False, False),
    ))
    sheet.column_dimensions["A"].width = 32
    sheet.column_dimensions["B"].width = 78
    sheet.row_dimensions[1].height = 32
    for row in (4, 5, 6, 16, 27, 28):
        sheet.row_dimensions[row].height = 31
    sheet.freeze_panes = "B4"
    for page in workbook:
        page.sheet_view.showGridLines = False
        page.sheet_format.defaultRowHeight = 19
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()
