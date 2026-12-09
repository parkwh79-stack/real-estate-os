"""Lock an indicative draw comparison to the report's frozen cash-flow run."""
from use_cases.cash_flow_comparison import content_hash
from use_cases.pf_sizing_term_sheet import pf_comparison_document


SLOT = "pf_liquidity_sizing"
SECTION = "pfFundingComparison"
TITLE = "PF 일시·분할 인출과 필수사업비"


def funding_reference(run: dict) -> dict:
    inputs, result = run["inputSnapshot"], run["resultSnapshot"]
    comparison = result["comparison"]
    term_sheet = result["termSheet"]
    if (result["analysisOnly"] is not True or result["reportEligible"] is not False
            or not isinstance(comparison, dict) or not term_sheet.get("comparisonRows")
            or any(not isinstance(comparison.get(key), dict) or not comparison[key].get("monthly")
                   for key in ("singleDraw", "stagedDraw"))
            or term_sheet["basis"]["calculationRunId"] != inputs["parentCalculationRunId"]):
        raise ValueError("두 인출안이 저장된 분석 계산을 선택해 주세요.")
    return {"parentCalculationRunId": inputs["parentCalculationRunId"],
            "financialInputHash": inputs["parentFinancialInputHash"]}


def validate_funding_basis(cash_flow_run: dict | None, funding_run: dict | None) -> None:
    if funding_run is None:
        return
    ref = funding_reference(funding_run)
    if (cash_flow_run is None or ref["parentCalculationRunId"] != cash_flow_run["calculationRunId"]
            or ref["financialInputHash"] != cash_flow_run["financialInputHash"]
            or funding_run["inputSnapshot"]["parentResultHash"] != content_hash(cash_flow_run["resultSnapshot"])):
        raise ValueError("PF 인출 비교와 보고서에 선택한 현금흐름 기준이 일치해야 합니다.")


def funding_section(run: dict) -> dict:
    ref = funding_reference(run)
    return {
        "기준 현금흐름 계산": ref["parentCalculationRunId"],
        "PF 조달 비교 계산": run["calculationRunId"],
        **pf_comparison_document(run["resultSnapshot"]["termSheet"]),
    }
