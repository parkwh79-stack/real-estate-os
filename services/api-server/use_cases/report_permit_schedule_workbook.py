"""Render a PF draft's frozen permit schedule comparison without recalculation."""

from io import BytesIO

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from use_cases.cash_flow_comparison import content_hash
from use_cases.report_permit_schedule import PERMIT_SCHEDULE_NOTE, PERMIT_SUMMARY_FIELDS


_XLSX_INTEGER_LIMIT = 10**15
_WON_FORMAT = '#,##0;[Red](#,##0);0'
_HEADER_FILL = PatternFill("solid", fgColor="173455")
_HEADER_FONT = Font(name="Arial", bold=True, color="FFFFFF")
_TITLE_FONT = Font(name="Arial", bold=True, size=14, color="173455")
_TEXT_FONT = Font(name="Arial", size=10, color="172638")
_REASONS = {
    "outside_draw_window": "약정 인출 기간 밖",
    "conditions_not_met": "인출 선행조건 미충족",
    "commitment_exceeded": "인출 가능 한도 초과",
}
_EVIDENCE_STATUSES = {
    "met": "인출일까지 증빙 충족",
    "fulfillment_missing": "이행 증빙 필요",
    "lender_confirmation_missing": "대주 확인 필요",
    "fulfilled_after_draw": "이행일이 인출일 이후",
    "confirmed_after_draw": "대주 확인일이 인출일 이후",
}
_LEDGER_FIELDS = (
    ("date", "날짜"),
    ("openingCash", "기초 순자금"),
    ("receipts", "운영 입금"),
    ("operatingDrawn", "PF 유입"),
    ("constructionPayments", "공사비 지급"),
    ("otherPayments", "기타 지급"),
    ("closingCash", "기말 순자금"),
    ("shortfall", "부족액"),
)
_CASES = (("baseline", "기준안"), ("revised", "변경안"))


def _xml_text(value: str) -> str:
    # Represent controls explicitly where an uploaded filename or user input
    # contains characters that XML 1.0 cannot encode.
    return "".join(
        char if char in "\t\n\r" or (
            "\x20" <= char <= "\ud7ff" or "\ue000" <= char <= "\ufffd" or char >= "\U00010000"
        ) else f"\\u{ord(char):04x}"
        for char in value
    )


def _row(sheet, values):
    sheet.append([None] * len(values))
    row = sheet[sheet.max_row]
    for cell, value in zip(row, values):
        cell.font = _TEXT_FONT
        cell.alignment = Alignment(vertical="center")
        if isinstance(value, (int, float)):
            if isinstance(value, int) and abs(value) >= _XLSX_INTEGER_LIMIT:
                # Excel rounds integer numbers beyond 15 digits. Preserve each
                # digit as text when the stored operating total exceeds it.
                cell.value = f"{value:,}"
                cell.data_type = "s"
                cell.alignment = Alignment(horizontal="right", vertical="center")
            else:
                cell.value = value
                cell.number_format = _WON_FORMAT
                if isinstance(value, float) and not value.is_integer():
                    cell.comment = Comment(f"저장 원값 {value}", "REALYTICS")
        elif isinstance(value, str):
            cell.value = _xml_text(value)
            # Text beginning with '=' and Excel error tokens also remain text.
            cell.data_type = "s"
            cell.alignment = Alignment(vertical="center", wrap_text=True)
    return row


def _set_widths(sheet, widths):
    sheet.sheet_view.showGridLines = False
    sheet.sheet_format.defaultRowHeight = 18
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width


def _header(sheet, labels):
    row = _row(sheet, labels)
    for cell in row[:len(labels)]:
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    sheet.row_dimensions[row[0].row].height = 27


def _source_columns(source):
    source = source or {}
    return (source.get("fileName"), source.get("location"), source.get("archiveId"))


def _summary(sheet, report_id, run, review):
    sheet.title = "01_인허가비교"
    sheet.sheet_properties.tabColor = "173455"
    _set_widths(sheet, (33, 37, 37))
    sheet.merge_cells("A2:C2")
    title = sheet["A2"]
    title.value = "인허가 지연과 운영자금 비교"
    title.font = _TITLE_FONT
    sheet.row_dimensions[2].height = 23
    sheet.merge_cells("A3:C3")
    sheet["A3"] = "PF 검토 초안 · 분석용 · 여신 승인과 실제 인출은 별도 확인"
    sheet["A3"].font = Font(name="Arial", italic=True, color="475569")
    _row(sheet, ("분석 기준일", review["asOfDate"]))
    _row(sheet, ("인허가 지연 일수", review["delayDays"]))
    _row(sheet, ("기초 운영자금 (원)", run["inputSnapshot"]["permitScheduleSelection"]["openingOperatingCash"]))
    _header(sheet, ("검토 항목", "기준안", "변경안"))
    _row(sheet, ("인허가일", review["baselinePermitDate"], review["revisedPermitDate"]))
    for key, label in PERMIT_SUMMARY_FIELDS:
        values = [review[case]["summary"][key] for case, _ in _CASES]
        if key == "firstOperatingShortfallDate":
            values = [value if value is not None else "기간 내 부족 없음" for value in values]
        if key == "peakMaturityShortfall":
            values = [value if value is not None else "기준일까지 도래한 만기 없음" for value in values]
        _row(sheet, (label, *values))

    _header(sheet, ("저장 기준", "값", ""))
    sheet.merge_cells(start_row=sheet.max_row, start_column=2, end_row=sheet.max_row, end_column=3)
    source = _source_columns(review.get("permitSource"))
    for label, value in (
        ("보고서 ID", report_id),
        ("CalculationRun ID", run["calculationRunId"]),
        ("저장 입력 해시", run["financialInputHash"]),
        ("결과 스냅샷 해시", content_hash(run["resultSnapshot"])),
        ("검토 사유", run["inputSnapshot"].get("reason")),
        ("인허가 근거 원본", source[0] or "가정 · 연결한 원본 없음"),
        ("근거 위치", source[1]),
        ("원본 보관 ID", source[2]),
    ):
        row = _row(sheet, (label, value))
        sheet.merge_cells(start_row=row[0].row, start_column=2, end_row=row[0].row, end_column=3)
        if isinstance(value, str) and len(value) > 68:
            sheet.row_dimensions[row[0].row].height = min(280, 18 * (1 + len(value) // 58))
    for message in (
        "금액은 원 단위로 표시합니다. Excel 정밀도를 넘는 정수는 텍스트로 보존합니다.",
        PERMIT_SCHEDULE_NOTE,
    ):
        note = _row(sheet, (message,))
        sheet.merge_cells(start_row=note[0].row, start_column=1, end_row=note[0].row, end_column=3)
        sheet.row_dimensions[note[0].row].height = 34


def _table(workbook, name, labels, widths):
    sheet = workbook.create_sheet(name)
    _set_widths(sheet, widths)
    _header(sheet, labels)
    sheet.freeze_panes = "B2"
    return sheet


def _write_ledger(workbook, review):
    sheet = _table(workbook, "02_운영계정", ("검토안", *(label for _, label in _LEDGER_FIELDS)),
                   (13, 15, 24, 22, 22, 22, 22, 24, 22))
    for key, label in _CASES:
        for record in review[key]["operatingLedger"]:
            _row(sheet, (label, *(record[field] for field, _ in _LEDGER_FIELDS)))
    sheet.auto_filter.ref = sheet.dimensions


def _write_payments(workbook, review):
    sheet = _table(
        workbook, "03_변경 지급일",
        ("지급 항목", "기준 지급일", "변경 지급일", "금액 (원)", "변경안 상태", "원본 파일", "근거 위치", "보관 ID"),
        (28, 16, 16, 23, 23, 40, 40, 68),
    )
    for item in review["movedPayments"]:
        row = _row(sheet, (
            item["label"], item["baselineDate"], item["revisedDate"], item["amount"],
            "기준일 이후 · 미계산" if item["revisedDate"] > review["asOfDate"] else "계산 반영",
            *_source_columns(item.get("source")),
        ))
        sheet.row_dimensions[row[0].row].height = 54
    sheet.auto_filter.ref = sheet.dimensions


def _condition_text(decision):
    condition = decision.get("conditionReview") or {}
    parts = [
        f"{item['label']} · {_EVIDENCE_STATUSES.get(item['status'], '확인 필요')}"
        for item in condition.get("conditions", [])
    ]
    if condition.get("otherConditionsMet") is False:
        parts.append("검토 입력의 다른 조건 미충족")
    return "\n".join(parts) or None


def _draw_evidence(binding):
    items = []
    for condition in binding.get("conditions", []):
        for key, label in (("agreement", "약정"), ("permitCondition", "인허가 조건")):
            source = condition[key]
            items.append(f"{label} · {source['fileName']} · {source['location']}")
        for key, label in (("fulfillment", "이행 증빙"), ("lenderConfirmation", "대주 확인")):
            evidence = condition.get(key)
            if evidence:
                source = evidence["source"]
                items.append(f"{label} · {evidence['date']} · {source['fileName']} · {source['location']}")
    return "\n".join(items) or None


def _write_draws(workbook, review, snapshot):
    sheet = _table(
        workbook, "04_PF 인출 판단",
        ("검토안", "트랜치", "인출일", "인허가 연동", "요청액 (원)", "인출액 (원)", "판단", "조건 검토", "문서 · 근거 위치"),
        (14, 26, 16, 15, 23, 23, 25, 48, 64),
    )
    selected = snapshot["permitScheduleSelection"]["operatingDraws"]
    planned_amounts = {
        (tranche["trancheId"], draw["date"]): draw["amount"]
        for tranche in snapshot["assumptions"]["tranches"]
        for draw in tranche["draws"]
    }
    shifted = {(item["trancheId"], item["baselineDate"]): item for item in review["movedDraws"]}
    bindings = {
        (item["trancheId"], item["drawDate"]): item
        for item in (snapshot.get("drawConditionReview") or {}).get("bindings", [])
    }
    for case, label in _CASES:
        decisions = {(item["trancheId"], item["date"]): item for item in review[case]["draws"]}
        for item in selected:
            tranche = item["trancheId"]
            baseline_date = item["drawDate"]
            move = shifted.get((tranche, baseline_date))
            actual_date = move["revisedDate"] if move and case == "revised" else baseline_date
            decision = decisions.get((tranche, actual_date), {})
            if actual_date > review["asOfDate"]:
                judgement = "기준일 이후 · 미계산"
            elif not decision:
                judgement = "인출 결과 없음"
            elif decision["reason"]:
                judgement = _REASONS.get(decision["reason"], "확인 필요")
            else:
                judgement = "인출 반영"
            evidence = _draw_evidence(bindings.get((tranche, baseline_date), {}))
            row = _row(sheet, (
                label, tranche, actual_date, "연동" if move else "고정",
                decision.get("requested", planned_amounts.get((tranche, baseline_date))),
                decision.get("drawn"),
                judgement, _condition_text(decision), evidence,
            ))
            lines = max(
                sum(1 + len(line) // 30 for line in (row[7].value or "").splitlines()),
                sum(1 + len(line) // 38 for line in (evidence or "").splitlines()),
            )
            sheet.row_dimensions[row[0].row].height = min(360, max(30, 16 * lines))
    sheet.auto_filter.ref = sheet.dimensions


def render_permit_schedule_workbook(report_id: str, run: dict) -> bytes:
    """Export only values from the verified run embedded in the stored report."""
    review = run["resultSnapshot"]["permitScheduleReview"]
    workbook = Workbook()
    workbook.properties.creator = "REALYTICS"
    _summary(workbook.active, report_id, run, review)
    _write_ledger(workbook, review)
    _write_payments(workbook, review)
    _write_draws(workbook, review, run["inputSnapshot"])
    stream = BytesIO()
    workbook.save(stream)
    return stream.getvalue()
