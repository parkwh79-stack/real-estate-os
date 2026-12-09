from __future__ import annotations

from base64 import b64decode
from decimal import Decimal
from html import escape

from agents.report_export_agent import ReportExportAgent
from agents.term_sheet_templates import TERM_SHEET_STAGE_BRIDGE, TERM_SHEET_STAGE_MAIN_PF

SCHEMA_VERSION = "realytics-pf-sizing-term-sheet-v1"
_STAGE_LABELS = {TERM_SHEET_STAGE_BRIDGE: "브리지", TERM_SHEET_STAGE_MAIN_PF: "본PF"}
_STATUS_LABELS = {
    "not_needed": "현재 입력 기준 추가 조달 불필요",
    "covered_through_horizon": "모형 종료월까지 월말 목표 충족 · 만기 검토 필요",
    "covered_through_maturity": "가정 만기 상환을 포함해 모든 월말 목표 충족",
    "infeasible": "이 조건으로 전체 월말 목표를 충족할 수 없음",
}
_COMMON_PENDING = (
    "차주·대주 및 대출 실행 가능일 확인",
    "확정 금리·수수료·만기 및 기한이익상실 조건 협의",
)
_STAGE_PENDING = {
    TERM_SHEET_STAGE_BRIDGE: (
        "토지 매매대금 지급일·담보 범위와 우선순위 확인",
        "담보 감정가·인정 한도 및 본PF 대환 조건 확인",
    ),
    TERM_SHEET_STAGE_MAIN_PF: (
        "인허가·착공 및 인출 선행조건 확인",
        "신탁·담보 및 책임준공 조건 확인",
        "분양수금 배분과 대주별 상환순위 확인",
    ),
}
_FORMATS = {"markdown": "md", "pdf": "pdf", "docx": "docx"}


def _won(value: int | None) -> str:
    return f"{value:,}원" if value is not None else "미산정"


def _pct(value: str | float | int | None) -> str:
    if value is None:
        return "미입력 · 해당 비용 미반영"
    number = format(Decimal(str(value)), "f")
    return f"{number.rstrip('0').rstrip('.') if '.' in number else number}%"


def _inline(value: str) -> str:
    return " ".join(value.split())


def _source_text(locator: dict) -> str:
    document = locator.get("documentName") or locator.get("sourceDocument")
    sheet = locator.get("sheetName") or locator.get("sheet")
    cell = locator.get("cell") or locator.get("cellReference") or locator.get("ref")
    position = "!".join(_inline(part) for part in (sheet, cell) if isinstance(part, str) and part)
    parts = [part for part in (document, position) if isinstance(part, str) and part]
    return " · ".join(_inline(part) for part in parts) or "기준 계산의 현금흐름 원본 참조"


def _markdown_value(value: str) -> str:
    return "".join(f"\\{character}" if character in "\\|[]*_`" else character
                   for character in escape(value, quote=False))


def build_pf_sizing_term_sheet(
    *,
    calculation_run_id: str,
    project_name: str,
    stage: str,
    terms: dict,
    source_locator: dict | None = None,
) -> dict:
    """Make an analysis-only draft from the cash sizing result; all amounts come from the calculation."""
    if stage not in _STAGE_LABELS:
        raise ValueError("대출 단계를 브리지 또는 본PF로 선택해 주세요.")
    if terms["status"] not in _STATUS_LABELS:
        raise ValueError("저장된 추가 대출 계산 상태를 확인해 주세요.")

    mode = terms.get("basisMode", "supplemental")
    if mode not in {"supplemental", "replace_planned_pf"}:
        raise ValueError("대출 산정 기준을 확인해 주세요.")
    replacing = mode == "replace_planned_pf"
    model_label = "조달 계획 재산정" if replacing else "추가 대출"
    source = dict(source_locator or {})
    title = f"{_STAGE_LABELS[stage]} {model_label} 거래조건서 초안"
    project = _inline(project_name) or "프로젝트"
    basis = {
        "calculationRunId": calculation_run_id,
        "mode": mode,
        "sourceLocator": source,
        "sourceDisplay": _source_text(source),
    }
    principal = terms.get("principalWon")
    outstanding = terms.get("endingOutstandingPrincipalWon")
    repaid = principal - outstanding if principal is not None and outstanding is not None else None
    minimum_projected_cash = terms.get("minimumProjectedCashWon")
    first_uncovered_month = terms.get("firstUncoveredMonth")
    state_label = ("현재 입력 기준 재산정 대출 불필요" if replacing and terms["status"] == "not_needed"
                   else _STATUS_LABELS[terms["status"]])
    if terms["status"] == "infeasible":
        principal_label = "검토한 대출 원금"
    else:
        principal_label = "재산정 대출 필요액" if replacing else "추가 대출 필요액"
    fields = [
        ("산정 상태", state_label),
        (principal_label, _won(principal)),
        ("기준 최초 부족월", terms.get("firstShortfallMonth") or "부족 없음"),
        ("인출 가능 시작월 가정", terms.get("availableFromMonth") or "별도 제한 미입력"),
        ("모형 인출월", terms.get("drawMonth") or "해당 없음"),
        ("목표 월말 잔액", _won(terms.get("minimumCashWon"))),
        ("기준 최저 월말 잔액", _won(terms.get("minimumBaseCashWon"))),
        ("조달 후 최저 월말 잔액", _won(minimum_projected_cash)),
        ("반영 후 최초 목표 미달월", first_uncovered_month or
         ("미산정" if minimum_projected_cash is None else "확인된 부족 없음")),
        ("연이율 가정", _pct(terms.get("annualInterestRatePct"))),
        ("취급수수료율 가정", _pct(terms.get("upfrontFeeRatePct"))),
        ("모형 현금 이자", _won(terms.get("totalCashInterestWon"))),
        ("모형 취급수수료", _won(terms.get("upfrontFeeWon"))),
        ("만기월 가정", terms.get("maturityMonth") or "미입력 · 원금 상환 미반영"),
        ("모형 상환 원금", _won(repaid)),
        ("모형 종료 시 미상환 원금", _won(outstanding)),
    ]
    if replacing:
        fields.extend([
            ("원본 계획 최저 월말 잔액", _won(terms.get("recordedPlanMinCashWon"))),
            ("기준에서 제외한 원본 PF 인출", _won(terms.get("archivedPfDrawWon"))),
            ("기준에서 제외한 원본 PF 원금 상환", _won(terms.get("archivedPrincipalRepaidWon"))),
        ])
        basis_note = (
            "원본 계획 PF의 인출과 원금 상환을 걷어낸 현금흐름에 필요한 대출을 추정했습니다. "
            "원본 이자 등 나머지 항목을 유지하고 입력한 금융비용을 추가 반영했습니다. "
            "금융비용을 확정하려면 원본 이자와 새 약정의 이자를 대사해야 합니다."
        )
    else:
        basis_note = "저장 기준안에 포함된 기존 조달을 유지하고, 월말 잔액 목표에 필요한 추가 대출을 계산합니다."
    notes = [
        "분석용 초안입니다. 대주 제안, 약정 또는 인출 승인으로 사용할 수 없습니다.",
        basis_note,
        "일 단위 지급일·인출 가능일과 계약상 상환 순위는 원본 약정으로 확인해야 합니다.",
    ]
    if terms["status"] == "covered_through_horizon":
        notes.append("만기월이 없는 모형은 미상환 원금의 실제 회수 가능성을 판단하지 않습니다.")
    pending = [*_COMMON_PENDING, *_STAGE_PENDING[stage]]
    lines = [
        f"# {title}",
        "",
        f"> {notes[0]}",
        "",
        f"- 사업명 {_markdown_value(project)}",
        f"- 기준 계산 {_markdown_value(calculation_run_id)}",
        f"- 원본 위치 {_markdown_value(basis['sourceDisplay'])}",
        "",
        "## 분석 조건과 결과",
        "",
        "| 항목 | 값 |",
        "| --- | --- |",
        *(f"| {label} | {_markdown_value(value)} |" for label, value in fields),
        "",
        "## 약정 확인 항목",
        "",
        *(f"- {item}" for item in pending),
        "",
        "## 산정 범위",
        "",
        *(f"- {note}" for note in notes[1:]),
    ]
    return {
        "schemaVersion": SCHEMA_VERSION,
        "documentType": "거래조건서",
        "status": "draft",
        "analysisOnly": True,
        "reportEligible": False,
        "stage": stage,
        "sizingStatus": terms["status"],
        "title": title,
        "projectName": project,
        "basis": basis,
        "rows": [{"label": label, "value": value} for label, value in fields],
        "pendingClauses": pending,
        "notes": notes,
        "markdown": "\n".join(lines) + "\n",
    }


def export_pf_sizing_term_sheet(draft: dict, fmt: str) -> tuple[bytes, str, str]:
    """Export the stored draft without reading new project data or recalculating its terms."""
    export_format = fmt.strip().lower()
    if export_format == "md":
        export_format = "markdown"
    if export_format not in _FORMATS:
        raise ValueError("거래조건서 초안은 PDF, Word 또는 Markdown으로 내려받을 수 있습니다.")
    if draft.get("schemaVersion") != SCHEMA_VERSION or draft.get("stage") not in _STAGE_LABELS:
        raise ValueError("저장된 분석용 거래조건서 초안을 확인해 주세요.")

    entries = {
        "기준 계산과 원본": {
            "문서의 성격": draft["notes"][0],
            "사업명": draft["projectName"],
            "기준 계산": draft["basis"]["calculationRunId"],
            "원본 위치": draft["basis"]["sourceDisplay"],
        },
        "분석 조건과 결과": {row["label"]: row["value"] for row in draft["rows"]},
        "약정 확인 항목": draft["pendingClauses"],
        "산정 범위": draft["notes"][1:],
    }
    record = {
        "report_id": draft["basis"]["calculationRunId"],
        "title": draft["title"],
        "version": 1,
        "report_markdown": draft["markdown"],
        "report": {} if export_format == "markdown" else {
            "sectionOrder": [{"index": index, "key": heading, "title": heading}
                             for index, heading in enumerate(entries, 1)],
            "sections": entries,
        },
    }
    rendered = ReportExportAgent().export(record, export_format)
    content = (b64decode(rendered["content"]) if rendered.get("content_encoding") == "base64"
               else rendered["content"].encode("utf-8"))
    stage = draft["stage"].replace("_", "-")
    return content, rendered["content_type"], f"pf-funding-draft-{stage}.{_FORMATS[export_format]}"
