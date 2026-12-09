"""Provenance-bound financial model review with optional local AI ordering."""

from __future__ import annotations

import json
from math import isclose, isfinite
from typing import Any

from agents.ai_connection import AIConnection, PROVIDER_ALIASES, resolve_ai_context
from use_cases.cash_flow_comparison import MAX_SAFE_WON, content_hash, run_issues, run_summary
from use_cases.cashflow_editable_export import editable_cashflow_inputs


VERSION = "realytics-ai-feasibility-model-review-v1"
_CAPTURED = "captured_workbook_cash_flow"
_PRIORITIES = {"critical": 0, "review": 1, "info": 2}
_LOCATOR_KEYS = ("sourceType", "sourceDocument", "sheetName", "cell", "archiveId")
_MODEL_STEPS = {
    "monthly_basis": ("기준월·현금흐름", "공정·수금의 달력 기준월과 기간별 입출금을 대사합니다."),
    "receipt_assumptions": ("분양가·수금", "주택형별 분양가와 계약금·중도금·잔금 일정을 근거에 맞춰 구성합니다."),
    "statutory_cost": ("사업비·부담금", "비용 소계와 고지액·납기를 대사하고 중복 반영 여부를 확인합니다."),
    "dated_financing": ("날짜별 금융", "약정, 인출 조건, 금리, 상환순서를 날짜별로 검토합니다."),
    "scenario_comparison": ("시나리오 비교", "확인된 기준과 사용자가 채택한 변경안을 각각 저장해 비교합니다."),
}
_AI_SYSTEM = (
    'Order the provided review IDs within each severity group. Preserve group order and every ID. '
    'Return only JSON with exactly one key, "findingIds", containing the ordered array. '
    'Do not add facts, explanations, recommendations, dates, or numbers.'
)


def ai_review_context(
    *, user_id: str, tenant_id: str, project_id: str, calculation_run_id: str,
) -> dict:
    """Build the context for an explicit local priority request using server configuration."""
    return resolve_ai_context({
        "provider": "local",
        "user_id": user_id,
        "tenant_id": tenant_id,
        "project_id": project_id,
        "run_id": calculation_run_id,
        "selection_source": "local_feasibility_model_review",
    })


def _number(value: Any) -> int | float | None:
    if type(value) is int and abs(value) <= MAX_SAFE_WON:
        return value
    if type(value) is float and isfinite(value) and abs(value) <= MAX_SAFE_WON:
        return value
    return None


def _evidence(label: str, value: Any, *, period: str | None = None, source: Any = None, unit: str | None = None) -> dict:
    datum = {"field": label, "label": label, "value": value}
    if period:
        datum["period"] = period
    if unit:
        datum["unit"] = unit
    if isinstance(source, dict):
        locator = {
            key: source[key] for key in _LOCATOR_KEYS
            if isinstance(source.get(key), str) and source[key].strip()
        }
        if locator:
            datum["sourceLocator"] = locator
    return datum


def _finding(identifier: str, severity: str, title: str, detail: str, action: str, *evidence: dict) -> dict:
    return {"id": identifier, "severity": severity, "title": title,
            "detail": detail, "action": action, "evidence": list(evidence)}


def _source_control_finding(result: dict, rows: list[dict]) -> dict | None:
    controls = result.get("sourceControls")
    if not isinstance(controls, list):
        return None
    failed = [row for row in controls if isinstance(row, dict) and row.get("passed") is not True]
    if not failed:
        return None
    locator = rows[0].get("sourceLocator")
    locator = locator if isinstance(locator, dict) else {}
    return _finding(
        "source_controls", "review", "원본 합계 대사",
        "저장된 원본 소계와 같은 행의 월별 합계 사이에 차이가 있거나 대사할 값이 부족합니다.",
        "아래 원본 셀에서 합산 범위와 월별 누락을 확인하세요.",
        _evidence("확인 필요 합계", len(failed), unit="count"),
        *(_evidence("원본과 기간 합계 차이", _number(row.get("differenceKrwBeforeRounding")),
                    source={**locator, "cell": row.get("cell")}, unit="KRW") for row in failed[:3]),
    )


def _recorded_bases(result: dict, captured: bool) -> list[dict]:
    schedule = result.get("scheduleProvenance")
    schedule = schedule if isinstance(schedule, dict) else {}
    gaps = []
    for key, label, action in (
        ("salesCollection", "분양 수금 근거", "주택형별 약정 금액과 계약금·중도금·잔금의 실제 지급월을 대조하세요."),
        ("costSchedule", "사업비 지급 근거", "공사비 지급 예정표와 부담금 고지액·납기를 월별로 대조하세요."),
    ):
        evidence = schedule.get(key)
        evidence = evidence if isinstance(evidence, dict) else {}
        allocation = schedule.get("collectionAllocation")
        missing_allocation = key == "salesCollection" and (
            not isinstance(allocation, dict) or allocation.get("reportEligible") is not True
        )
        if evidence.get("reportEligible") is not True or missing_allocation:
            gaps.append(_finding(
                key, "review", label,
                "보관 원본의 계획을 검토합니다." if captured else "저장 계산의 지급 또는 수금 근거에 검토가 남아 있습니다.",
                action, _evidence("근거 상태", "검토 필요", source=evidence.get("sourceLocator")),
            ))
    return gaps


def _operating_summary(run: dict) -> tuple[dict, list[dict]]:
    result = run["resultSnapshot"]
    rows = result["monthlyCashFlow"]
    try:
        validated = editable_cashflow_inputs(run)
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
        return {"status": "reconciliation_required"}, [_finding(
            "cash_flow_reconciliation", "critical", "기간별 현금흐름 검산",
            "입출금과 자금조달 및 기말 잔액의 연결을 확인할 수 없습니다.",
            "같은 원본의 거래 구분과 잔액을 대조한 후 기준 계산을 다시 실행하세요.",
            _evidence("저장 기간 수", len(rows), unit="count"),
        )]
    periods = validated["periods"]
    low = min(periods, key=lambda period: period["preFundingWon"])
    first_deficit = next((period for period in periods if period["closingWon"] < 0), None)
    totals = {
        "totalReceiptsWon": sum(row["receiptsWon"] for row in periods),
        "totalPaymentsWon": sum(row["costWon"] + (row["financeCostWon"] or 0) for row in periods),
        "totalPfDrawWon": sum(row["loanDrawWon"] for row in periods),
        "totalPrincipalRepaidWon": sum(row["principalWon"] for row in periods),
        "endingCashWon": periods[-1]["closingWon"],
        "peakFundingNeedWon": max(0, -low["preFundingWon"]),
    }
    if any(_number(amount) is None for amount in totals.values()):
        raise ValueError("저장 계산의 금액이 사업수지 검토 범위를 벗어났습니다.")
    findings = []
    ending_reconciled = isclose(totals["endingCashWon"], result["summary"]["endingCash"], rel_tol=1e-12, abs_tol=1e-4)
    if not ending_reconciled:
        findings.append(_finding(
            "summary_cash_balance", "critical", "요약과 마지막 기말 잔액 불일치",
            "저장 요약의 기말 잔액과 기간별 마지막 기말 잔액을 대조했습니다.",
            "원본 마지막 열과 저장 요약을 대사하세요.",
            _evidence("요약 기말 잔액", result["summary"]["endingCash"], unit="KRW"),
            _evidence("기간별 기말 잔액", totals["endingCashWon"], period=periods[-1]["period"],
                      source=periods[-1]["sourceLocator"], unit="KRW"),
        ))
    if first_deficit:
        findings.append(_finding(
            "funded_cash_deficit", "critical", "기말 잔액 최초 부족",
            "저장된 조달·상환을 반영한 기간별 기말 잔액에서 처음 음수가 발생하는 기간입니다.",
            "해당 기간의 입금·지급·인출·상환 일정을 대조하세요.",
            _evidence("최초 음수 기말 잔액", first_deficit["closingWon"], period=first_deficit["period"],
                      source=first_deficit["sourceLocator"], unit="KRW"),
        ))
    if totals["peakFundingNeedWon"]:
        findings.append(_finding(
            "peak_funding_need", "review", "조달 전 최대 자금 부족",
            "사업 현금수입과 지급을 누적하여 자금조달 전 부족이 가장 큰 기간을 계산했습니다.",
            "사업비 지급과 분양수금 일정을 놓고 필요한 자금조달 시점을 검토하세요.",
            _evidence("조달 전 최대 부족액", totals["peakFundingNeedWon"], period=low["period"],
                      source=low["sourceLocator"], unit="KRW"),
        ))
    return {
        **totals, "status": "reconciled" if ending_reconciled else "reconciliation_required",
        "peakFundingPeriod": low["period"] if totals["peakFundingNeedWon"] else None,
        "firstFundedDeficitPeriod": first_deficit["period"] if first_deficit else None,
    }, findings


def _local_order(findings: list[dict], context: dict | None) -> tuple[list[dict], str]:
    if context is None:
        return findings, "not_requested"
    if not (context.get("provider") == "local" and context.get("is_local") is True
            and context.get("direct_model_call") is True and context.get("base_url")):
        return findings, "local_unavailable"
    # Fixed IDs and priority flags contain no project details, dates, amounts or locators.
    allowed = {row["id"]: row for row in findings}
    prompt = json.dumps([{"id": row["id"], "severity": row["severity"]} for row in findings])
    context = {
        **context, "local_only": True, "max_cost_usd": 0, "risk_level": "high",
        "task_type": "pod_ai_review", "data_classification": "internal",
        "prohibited_providers": sorted(set(PROVIDER_ALIASES.values()) - {"local"}),
    }
    try:
        completion = AIConnection().extract_json(prompt, system=_AI_SYSTEM, ai_context=context)
    except Exception:
        return findings, "local_unavailable"
    if completion.error:
        return findings, "local_unavailable"
    response = completion.data
    if not isinstance(response, dict) or response.keys() != {"findingIds"}:
        return findings, "invalid_output"
    order = response["findingIds"]
    if not isinstance(order, list) or not all(isinstance(key, str) for key in order):
        return findings, "invalid_output"
    if len(order) != len(allowed) or set(order) != set(allowed):
        return findings, "invalid_output"
    priorities = [_PRIORITIES[allowed[key]["severity"]] for key in order]
    if priorities != sorted(priorities):
        return findings, "invalid_output"
    return [allowed[key] for key in order], "used"


def review_feasibility_model(run: dict, *, ai_context: dict | None = None) -> dict:
    """Review one server-scoped snapshot without changing project or financial authority."""
    run_id = run.get("calculationRunId")
    if not isinstance(run_id, str) or not run_id or run_issues(run):
        raise ValueError("저장된 현금흐름 계산의 입력과 결과를 확인할 수 없습니다.")
    inputs, result = run["inputSnapshot"], run["resultSnapshot"]
    digest = run.get("financialInputHash") or inputs.get("financialInputHash")
    if not digest:
        raise ValueError("저장 계산의 입력 검증값을 확인할 수 없습니다.")
    period = run_summary(run)["period"]
    rows = result["monthlyCashFlow"]
    captured = result.get("sourceBasis") == _CAPTURED
    summary, findings = _operating_summary(run)
    steps = ["monthly_basis"]
    control = _source_control_finding(result, rows)
    if control:
        findings.append(control)
    if captured:
        declared = result["summary"].get("businessDeclaredTotals")
        declared = declared if isinstance(declared, dict) else {}
        findings.append(_finding(
            "archived_plan", "review", "보관 사업수지와 기간별 현금 구분",
            "원본 사업수지의 선언 금액과 월별 거래를 서로 다른 기준으로 검토합니다.",
            "매출·발생 사업비와 실제 수금·지급의 차이를 구성 항목과 함께 확인하세요.",
            _evidence("원본 사업수지 선언 매출", _number(declared.get("total_revenue")), unit="KRW"),
            _evidence("원본 사업수지 선언 사업비", _number(declared.get("total_cost")), unit="KRW"),
            _evidence("저장 월별 현금수입 합계", summary.get("totalReceiptsWon"), unit="KRW"),
            _evidence("저장 월별 현금지급 합계", summary.get("totalPaymentsWon"), unit="KRW"),
        ))
    if period["axis"] != "calendar":
        findings.append(_finding(
            "calendar_basis", "review", "기준월 확인",
            "기간 순서는 확인됐으며 달력 기준월은 확인되지 않았습니다.",
            "사업 일정과 월별 수금·지급의 기준월을 확인하세요.",
            _evidence("저장 기간 수", period["rowCount"], unit="count"),
        ))
    evidence_gaps = _recorded_bases(result, captured)
    findings.extend(evidence_gaps)
    if any(row["id"] == "salesCollection" for row in evidence_gaps):
        steps.append("receipt_assumptions")
    if any(row["id"] == "costSchedule" for row in evidence_gaps) or control:
        steps.append("statutory_cost")
    if captured or (summary.get("totalPfDrawWon") and not result.get("monthlyFinancing")):
        findings.append(_finding(
            "funding_policy", "review", "약정과 날짜별 금융 검토",
            "저장된 인출·상환 현금흐름을 기준으로 약정 금리와 지급 조건을 별도로 대조해야 합니다.",
            "서명된 약정과 인출 조건을 연결해 날짜별 금융을 검토하세요.",
            _evidence("저장 PF 인출 합계", summary.get("totalPfDrawWon"), unit="KRW"),
            _evidence("저장 상환 합계", summary.get("totalPrincipalRepaidWon"), unit="KRW"),
        ))
        steps.append("dated_financing")
    steps.append("scenario_comparison")
    if not findings:
        findings.append(_finding(
            "saved_model_basis", "info", "저장 계산 검산",
            "기간별 입출금과 기말 잔액을 대조했습니다.",
            "검토할 조건을 바꿀 때마다 별도 시나리오로 비교하세요.",
            _evidence("검산 기간 수", period["rowCount"], unit="count"),
        ))
    findings, ai_status = _local_order(sorted(findings, key=lambda row: _PRIORITIES[row["severity"]]), ai_context)
    return {
        "schemaVersion": VERSION, "calculationRunId": run_id, "financialInputHash": digest,
        "mode": "local_ai" if ai_status == "used" else "deterministic", "aiStatus": ai_status,
        "analysisOnly": True, "reportEligible": False,
        "basis": {"sourceBasis": _CAPTURED if captured else "saved_cash_flow",
                  "periodAxis": period["axis"], "baseMonth": period["baseMonth"], "periodCount": period["rowCount"],
                  "inputHash": content_hash(inputs), "resultHash": content_hash(result)},
        "summary": summary, "findings": findings,
        "nextModels": [{"id": key, "title": _MODEL_STEPS[key][0], "description": _MODEL_STEPS[key][1]} for key in steps],
    }
