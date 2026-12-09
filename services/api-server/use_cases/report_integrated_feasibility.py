"""Bind the common feasibility statement to the exact saved PF calculation."""

from copy import deepcopy

from use_cases.cash_flow_comparison import content_hash
from use_cases.cash_flow_dependencies import financial_input_hash


INTEGRATED_STATEMENT = "integratedFeasibilityStatement"
INTEGRATED_STATEMENT_HASH = "integratedFeasibilityStatementHash"
STATEMENT_VERSION = "realytics-integrated-feasibility-v1"
STATEMENT_TITLE = "통합 사업수지"
CASH_FLOW_LABELS = (
    ("totalReceiptsWon", "현금 수입 합계"),
    ("totalPaymentsWon", "현금 지급 합계"),
    ("totalDrawWon", "PF 인출 합계"),
    ("totalRepaymentWon", "대출 원금 상환 합계"),
    ("endingCashWon", "기말 현금 잔액"),
    ("peakFundingNeedWon", "조달 전 최대 자금부족"),
)


def _verify_statement(statement: dict, calculation_run_id: str, request: dict) -> None:
    if not isinstance(request, dict):
        raise ValueError("Missing captured financial request")
    expected_hash = financial_input_hash({
        key: value for key, value in request.items() if key != "financialInputHash"
    })
    if (not isinstance(statement, dict)
            or statement.get("schemaVersion") != STATEMENT_VERSION
            or statement.get("unit") != "KRW"
            or statement.get("calculationRunId") != calculation_run_id
            or statement.get("financialInputHash") != expected_hash):
        raise ValueError("Integrated feasibility statement does not match the captured calculation")


def attach_integrated_statement(report: dict, statement: dict, *, calculation_run_id: str, request: dict) -> None:
    _verify_statement(statement, calculation_run_id, request)
    report[INTEGRATED_STATEMENT] = deepcopy(statement)
    report[INTEGRATED_STATEMENT_HASH] = content_hash(statement)


def verify_integrated_statement(report: dict, *, calculation_run_id: str, request: dict) -> None:
    if INTEGRATED_STATEMENT not in report and INTEGRATED_STATEMENT_HASH not in report:
        return
    statement = report.get(INTEGRATED_STATEMENT)
    _verify_statement(statement, calculation_run_id, request)
    if report.get(INTEGRATED_STATEMENT_HASH) != content_hash(statement):
        raise ValueError("Integrated feasibility statement seal differs")


def _reference(source: dict | None) -> str:
    source = source or {}
    return "!".join(str(source[key]) for key in ("sheetName", "cell") if source.get(key))


def integrated_statement_document(statement: dict) -> dict:
    """Keep totals and provenance in the report, with detail in the same-run workbook."""
    amounts = []
    for section in statement["sections"]:
        for group in section["groups"]:
            reference_only = group.get("includeInSectionTotal") is False
            total = group["total"]
            entries = (
                group["lines"] if reference_only and total["amountWon"] is None and group["lines"]
                else [{"label": group["label"], **total}]
            )
            for entry in entries:
                amounts.append({
                    "구분": section["title"],
                    "항목": entry["label"] + (" · 원본 참고, 총계 제외" if reference_only else ""),
                    "금액(원)": entry["amountWon"],
                    "원본 위치": _reference(entry.get("source")),
                })
        amounts.append({
            "구분": section["title"],
            "항목": "합계",
            "금액(원)": section["total"]["amountWon"],
            "원본 위치": _reference(section["total"].get("source")),
        })
    source = statement.get("source") or {}
    cash_flow = statement["cashFlow"]
    months = " ~ ".join(value for key in ("baseMonth", "lastMonth") if (value := cash_flow.get(key)))
    return {
        "계산 기록": statement["calculationRunId"],
        "사업수지 기준": "보관 원본의 사업계획" if statement["basis"] == "archived_plan" else "저장 계산의 사업 예산",
        **({"원본 파일": source["name"]} if source.get("name") else {}),
        "검토 범위": "사업수지 소계와 기간별 현금흐름은 각 기준의 금액입니다. 항목별 내역은 같은 계산의 사업수지 Excel에서 확인하세요.",
        "사업수지 소계": amounts,
        "현금흐름 기준 기간": f"{months} · {cash_flow['periodCount']}개 기간" if months else f"{cash_flow['periodCount']}개 기간",
        "저장 계산 현금흐름": [{"항목": label, "금액(원)": cash_flow.get(key)} for key, label in CASH_FLOW_LABELS],
    }
