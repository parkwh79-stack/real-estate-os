"""Export the stored indicative PF plan with a formula-linked cash ledger."""

from io import BytesIO

from openpyxl import Workbook
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from use_cases.pf_sizing_term_sheet import COST_LABELS, PLAN_LABELS, source_location_text, source_term_rows


_SUMMARY = "PF 검토"
_MONTHLY = "월별 PF 검산"
_COMPARISON = "PF 인출 비교"
_CASE_SHEETS = ("일시 인출 월별", "분할 인출 월별")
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


def _period_ledger(sheet, sizing, *, comparison=False, reserve_routed=False):
    headers = (
        "기준월", "분석 기준 잔액", "PF 인출", "선취수수료", "월 이자", "원금 상환",
        "PF 순증감", "PF 누적 증감", "반영 후 월말 잔액", "최소보유액 대비 부족",
        "저장된 월말 잔액", "검산 차이", "원본 잔액 셀",
    )
    if comparison:
        headers += ("서버 저장 인출", "서버 저장 상환", "월말 원금잔액", "저장한 원금잔액", "원금 검산 차이")
    if reserve_routed:
        headers += ("기준 제한 예치금", "상환에 사용한 예치금", "운영 잔액 보정", "남은 제한 예치금",
                    "합산 월말 잔액", "저장한 합산 잔액", "합산 검산 차이")
    if comparison:
        headers += ("모형 상환 예정 원금", "모형 상환 미충족")
    sheet.append(headers)
    _banded_header(sheet, 1)
    summary = f"'{_COMPARISON if comparison else _SUMMARY}'!"
    for index, item in enumerate(sizing["monthly"], start=2):
        saved_draw = f"=N{index}" if comparison else f'=IF(A{index}={summary}$B$14,N({summary}$B$15),0)'
        saved_repayment = f"=O{index}" if comparison else f'=IF(AND(A{index}={summary}$B$10,{summary}$B$14<>""),N({summary}$B$15),0)'
        operating_close = f"=SUM(B{index},H{index},U{index})" if reserve_routed else f"=SUM(B{index},H{index})"
        fields = (
            item["month"], item["baseClosingCashWon"],
            saved_draw,
            item["feeWon"], item["interestWon"],
            saved_repayment,
            f'=C{index}-SUM(D{index}:F{index})', f'=SUM($G$2:G{index})',
            operating_close, f'=MAX(0,{summary}$B$13-I{index})',
            item["projectedClosingCashWon"], f'=I{index}-K{index}', item.get("sourceCell"),
        )
        if comparison:
            fields += (
                item["drawWon"], item["principalRepaidWon"], f"=SUM($C$2:C{index})-SUM($F$2:F{index})",
                item["closingPrincipalWon"], f"=P{index}-Q{index}",
            )
        if reserve_routed:
            fields += (
                item.get("baseRestrictedCashWon"), item.get("restrictedReservePaidWon"),
                f"=MIN(SUM($T$2:T{index}),S{index})", f"=MAX(0,S{index}-SUM($T$2:T{index}))",
                f"=SUM(I{index},V{index})", item.get("projectedCombinedCashWon"), f"=W{index}-X{index}",
            )
        if comparison:
            due_col = "Z" if reserve_routed else "S"
            fields += (item.get("scheduledPrincipalDueWon"), f"=MAX(0,{due_col}{index}-F{index})")
        for column, value in enumerate(fields, start=1):
            _put(sheet, index, column, value, formula=column in {3, 6, 7, 8, 9, 10, 12, 16, 18, 21, 22, 23, 25} or (comparison and column == len(fields)),
                 won=column not in {1, 13})
        sheet[f"I{index}"].fill = _BAND
    sheet.freeze_panes = "B2"
    sheet.auto_filter.ref = f"A1:{get_column_letter(sheet.max_column)}{sheet.max_row}"
    for index, width in enumerate((12, 20, 18, 17, 17, 18, 18, 20, 22, 23, 22, 18, 17), start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    checks = (("I", "lessThan"), ("J", "greaterThan"), ("L", "notEqual"))
    if comparison:
        checks += (("R", "notEqual"),)
        for column in ("N", "O", "P", "Q", "R"):
            sheet.column_dimensions[column].width = 22
    if reserve_routed:
        checks += (("Y", "notEqual"),)
        for column in ("S", "T", "U", "V", "W", "X", "Y"):
            sheet.column_dimensions[column].width = 22
    if comparison:
        for column in (("Z", "AA") if reserve_routed else ("S", "T")):
            sheet.column_dimensions[column].width = 22
    for column, operator in checks:
        sheet.conditional_formatting.add(
            f"{column}2:{column}{sheet.max_row}",
            CellIsRule(operator=operator, formula=["0"], fill=_ALERT),
        )


def _banded_header(sheet, row):
    for cell in sheet[row]:
        cell.fill = PatternFill("solid", fgColor=_BLUE)
        cell.font = Font(name="맑은 고딕", bold=True, color="FFFFFF")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    sheet.row_dimensions[row].height = 29


def _period_draw_comparison(sheet, comparison):
    sheet["A1"] = "PF 일시·분할 인출 비교"
    sheet["A1"].font = Font(name="맑은 고딕", bold=True, size=17, color=_BLUE)
    sheet.merge_cells("A1:C1")
    for column, label in enumerate(("항목", *(name for _, name in PLAN_LABELS)), 1):
        _put(sheet, 15, column, label)
    _banded_header(sheet, 15)
    labels = (
        "산정 상태", "최초 모형 인출월", "총 인출 원금", "인출 횟수", "최대 월말 원금잔액",
        "모형 현금 이자", "모형 취급수수료", "모형 금융비용 합계", "최저 월말 잔액",
        "최저 잔액 발생월", "첫 목표 미달월", "만기 부족액", "기간 말 미상환 원금",
        "가장 큰 목표 미달액", "월별 검산 불일치", "상환 원금 미충족 합계",
    )
    for row, label in enumerate(labels, 16):
        _put(sheet, row, 1, label).font = Font(name="맑은 고딕", bold=True, color=_BLUE)
    for column, ((key, _), name) in enumerate(zip(PLAN_LABELS, _CASE_SHEETS, strict=True), 2):
        case = comparison[key]
        last = len(case["monthly"]) + 1
        def span(letter):
            return f"'{name}'!{letter}2:{letter}{last}"
        monthly_sheet = sheet.parent.create_sheet(name)
        reserve_routed = comparison.get("restrictedReserveBasis") == "principal_only"
        _period_ledger(monthly_sheet, case, comparison=True, reserve_routed=reserve_routed)
        audit = f'=COUNTIF({span("L")},"<>0")+COUNTIF({span("R")},"<>0")'
        if reserve_routed:
            audit += f'+COUNTIF({span("Y")},"<>0")'
        fields = (
            (_STATUS[case["status"]], False, False),
            (case.get("drawMonth"), False, False),
            (f"=SUM({span('C')})" if case.get("principalWon") is not None else None, True, True),
            (f'=COUNTIF({span("C")},">0")', True, False),
            (f"=MAX({span('P')})", True, True),
            (f"=SUM({span('E')})", True, True),
            (f"=SUM({span('D')})", True, True),
            (f"=SUM({span('D')},{span('E')})", True, True),
            (f"=MIN({span('I')})", True, True),
            (f"=INDEX({span('A')},MATCH(MIN({span('I')}),{span('I')},0))", True, False),
            (case.get("firstUncoveredMonth"), False, False),
            (case.get("maturityShortfallWon"), False, True),
            (f"=SUM({span('C')})-SUM({span('F')})", True, True),
            (f"=MAX({span('J')})", True, True),
            (audit, True, False),
            (f"=SUM({span('AA' if reserve_routed else 'T')})", True, True),
        )
        for row, (value, formula, won) in enumerate(fields, 16):
            cell = _put(sheet, row, column, value, formula=formula, won=won)
            cell.alignment = Alignment(wrap_text=True, vertical="center")
            if row in {18, 23, 24, 28, 30}:
                cell.fill = _BAND
    sheet.row_dimensions[16].height = 32
    sheet.column_dimensions["A"].width = 31
    sheet.column_dimensions["B"].width = 43
    sheet.column_dimensions["C"].width = 43
    sheet.freeze_panes = "B16"


def _cost_evidence_sheet(workbook, cost_uses, source_terms, terms):
    sheet = workbook.create_sheet("사업비·원본 금융조건")
    sheet["A1"] = "필수사업비 분류와 원본 금융조건"
    sheet["A1"].font = Font(name="맑은 고딕", bold=True, color=_BLUE, size=17)
    sheet["A2"] = "원본 계획값과 별도로 표시한 분석 가정을 함께 확인하세요."
    for row in (1, 2):
        sheet.merge_cells(start_row=row, start_column=1, end_row=row, end_column=6)
    totals = cost_uses.get("categoryTotalsWon") or {}
    for row, (label, amount) in enumerate(
        (("현금 지출 기준 합계", cost_uses.get("totalPaymentsWon")),
         *((label, totals.get(key)) for key, label in COST_LABELS.items())),
        4,
    ):
        _put(sheet, row, 1, label)
        _put(sheet, row, 2, amount, won=True)
    row = 11
    for column, label in enumerate(("구분", "사업비 항목", "지급액", "환입액", "순지출", "근거 위치"), 1):
        _put(sheet, row, column, label)
    _banded_header(sheet, row)
    for item in cost_uses.get("items") or []:
        row += 1
        locator = item.get("sourceLocator") or {}
        fields = (
            COST_LABELS.get(item.get("category"), "필수 여부 미확인"), item.get("label"),
            item.get("grossPaymentsWon"), item.get("refundsWon"), item.get("netPaymentsWon"),
            source_location_text(locator) if locator else "미확인",
        )
        for column, value in enumerate(fields, 1):
            _put(sheet, row, column, value, won=3 <= column <= 5)
    row += 2
    for column, value in enumerate(("금융조건", "원본 계획값·확인 상태·근거"), 1):
        _put(sheet, row, column, value)
    _banded_header(sheet, row)
    sheet.merge_cells(start_row=row, start_column=2, end_row=row, end_column=6)
    source_rows = list(terms.get("sourceRows") or source_term_rows(source_terms))
    if not source_rows:
        source_rows.append({"label": "원본 계획 근거", "value": "미확인"})
    source_rows.extend({"label": "근거 유의사항", "value": note} for note in terms.get("notes", [])[1:])
    source_rows.extend({"label": "약정 확인 항목", "value": item} for item in terms.get("pendingClauses") or [])
    source_rows += [item for item in terms["rows"] if "근거와 적용 상태" in item["label"] or "예비" in item["label"]]
    for item in source_rows:
        row += 1
        _put(sheet, row, 1, item["label"])
        _put(sheet, row, 2, item["value"]).alignment = Alignment(wrap_text=True, vertical="center")
        sheet.merge_cells(start_row=row, start_column=2, end_row=row, end_column=6)
        sheet.row_dimensions[row].height = 32
    for column, width in zip(("A", "B", "C", "D", "E", "F"), (23, 44, 19, 19, 19, 49), strict=True):
        sheet.column_dimensions[column].width = width
    sheet.freeze_panes = "C12"


def _export_comparison(record, comparison) -> bytes:
    result, inputs = record["resultSnapshot"], record["inputSnapshot"]
    workbook = Workbook()
    workbook.calculation.calcMode = "auto"
    sheet = workbook.active
    sheet.title = _COMPARISON
    _period_draw_comparison(sheet, comparison)
    terms = result["termSheet"]
    assumptions = {row["label"]: row["value"] for row in terms["rows"]}
    source = (result["baseline"].get("sourceLocator") or {})
    _put(sheet, 3, 1, "잔액 비교 기준")
    _put(sheet, 3, 2, assumptions.get("잔액 비교 기준"))
    sheet.merge_cells("B3:C3")
    initial = (
        ("PF 검토 실행", record["calculationRunId"]),
        ("기준 현금흐름 실행", inputs["parentCalculationRunId"]),
        ("기준 입력 검증값", inputs["parentFinancialInputHash"]),
        ("검토 단계", _STAGES[inputs["stage"]]),
        ("모형 상환 방식", assumptions.get("모형 상환 방식")),
        ("모형 수수료 부과 기준", assumptions.get("모형 수수료 부과 기준")),
        ("연이율 가정", assumptions.get("연이율 가정")),
        ("수수료율 가정", assumptions.get("취급수수료율 가정")),
        ("만기월 가정", assumptions.get("만기월 가정")),
        ("목표 월말 잔액", result["sizing"]["minimumCashWon"]),
        ("원본 위치", source_location_text(source)),
    )
    for row, (label, value) in enumerate(initial, 4):
        _put(sheet, row, 1, label).font = Font(name="맑은 고딕", bold=True, color=_BLUE)
        _put(sheet, row, 2, value, won=row == 13).alignment = Alignment(wrap_text=True, vertical="center")
        sheet.merge_cells(start_row=row, start_column=2, end_row=row, end_column=3)
        if row in {4, 5, 6, 14}:
            sheet.row_dimensions[row].height = 31
    _put(sheet, 2, 1, "분석용 · 저장 결과 재현 · 조건 변경 후 새 계산으로 검토")
    sheet.merge_cells("A2:C2")
    _cost_evidence_sheet(
        workbook,
        result.get("costUses") or result.get("costBreakdown") or {},
        result.get("sourceTerms") or result.get("termEvidence") or {},
        terms,
    )
    return _save_workbook(workbook)


def _save_workbook(workbook) -> bytes:
    for page in workbook:
        page.sheet_view.showGridLines = False
        page.sheet_format.defaultRowHeight = 19
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def export_pf_sizing_workbook(record: dict) -> bytes:
    inputs = record["inputSnapshot"]
    result = record["resultSnapshot"]
    if comparison := result.get("comparison"):
        return _export_comparison(record, comparison)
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
    return _save_workbook(workbook)
