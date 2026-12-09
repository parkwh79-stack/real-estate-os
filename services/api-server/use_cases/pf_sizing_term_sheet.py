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


def source_location_text(locator: dict) -> str:
    document = locator.get("documentName") or locator.get("sourceDocument")
    sheet = locator.get("sheetName") or locator.get("sheet")
    cell = locator.get("cell") or locator.get("cellReference") or locator.get("range") or locator.get("ref")
    position = "!".join(_inline(part) for part in (sheet, cell) if isinstance(part, str) and part)
    parts = [part for part in (document, position) if isinstance(part, str) and part]
    return " · ".join(_inline(part) for part in parts) or "기준 계산의 현금흐름 원본 참조"


def _markdown_value(value: str) -> str:
    return "".join(f"\\{character}" if character in "\\|[]*_`" else character
                   for character in escape(value, quote=False))


PLAN_LABELS = (("singleDraw", "일시 인출"), ("stagedDraw", "필요월 분할 인출"))
COST_LABELS = {
    "essential": "필수사업비",
    "deferrable": "집행 조정 가능 비용",
    "unclassified": "필수 여부 미확인",
    "financing": "금융비용",
    "contingency": "원본 예비비",
}
REPAYMENT_LABELS = {
    "maturity_bullet": "만기 일시상환 모형",
    "scheduled_fixed_won": "지정 월 고정 원금 상환과 만기 잔액 상환 모형",
}
CASH_BASIS_LABELS = {
    "operating_cash_excluding_restricted_reserve": "운영 가용 현금 · 제한 예치금 제외",
    "combined_cash_not_operating_liquidity": "원본 합산 잔액 · 운영 가용 현금 분리 미확인",
    "saved_available_operating_cash": "저장된 운영 가용 현금",
}
FEE_BASIS_LABELS = {
    "drawn_principal": "실제 인출 원금에 적용",
    "committed_principal": "약정 한도에 적용",
    "unknown": "부과 기준 미확인",
}


def _proof_status(status: str | None) -> str:
    return {
        "workbook_plan": "원본 계획값",
        "reviewed_inputs": "검토 입력",
        "missing": "미확인",
        "assumption": "분석 가정",
        "archived_workbook": "원본 계획값",
    }.get(status, "근거 상태 확인 필요")


def cost_use_rows(cost_uses: dict) -> list[dict]:
    totals = cost_uses.get("categoryTotalsWon") or {}
    return [{"label": label, "value": _won(totals.get(category))}
            for category, label in COST_LABELS.items()]


def source_term_rows(source_terms: dict) -> list[dict]:
    """Expose cited source facts as displayed strings across both formats."""
    rows = []
    source_status = source_terms.get("status")

    def add(label, value, item):
        location = item.get("sourceLocator")
        proof = _proof_status(item.get("status") or source_status)
        suffix = f" · {source_location_text(location)}" if location else ""
        rows.append({"label": label, "value": f"{value} · {proof}{suffix}"})

    interest = source_terms.get("annualInterestRatePct") or {}
    if interest.get("value") is not None:
        add("원본 연 금리", _pct(interest["value"]), interest)
        if calculation := interest.get("calculationLocator"):
            add("원본 월 이자 계산 위치", "현금흐름 기준", {**interest, "sourceLocator": calculation})
    tenor = source_terms.get("statedTenorMonths") or {}
    if tenor.get("value") is not None:
        add("원본 표기 대출기간", f"{tenor['value']}개월", tenor)
    if last := source_terms.get("lastRepaymentMonth"):
        add("원본 최종 상환월", last, {})
    for index, fee in enumerate(source_terms.get("feeItems") or [], 1):
        value = []
        if fee.get("ratePct") is not None:
            value.append(_pct(fee["ratePct"]))
        if fee.get("plannedAmountWon") is not None:
            value.append(_won(fee["plannedAmountWon"]))
        if fee.get("plannedPaymentMonth"):
            value.append(fee["plannedPaymentMonth"])
        if fee.get("basis"):
            value.append(FEE_BASIS_LABELS.get(fee["basis"], "부과 기준 검토"))
        if value:
            add(f"원본 수수료 {index} · {fee.get('label') or '명칭 미확인'}", " · ".join(value), fee)
        if fee.get("plannedBasisWon") is not None and fee.get("basisLocator"):
            add(f"원본 수수료 {index} 기준 금액", _won(fee["plannedBasisWon"]),
                {**fee, "sourceLocator": fee["basisLocator"]})
    for index, item in enumerate(source_terms.get("repaymentItems") or [], 1):
        if item.get("month") and item.get("amountWon") is not None:
            add(f"원본 상환 {index} · {item['month']}", _won(item["amountWon"]), item)
    return rows


def _comparison_details(comparison: dict) -> tuple[list[dict], list[dict]]:
    plans = [comparison[key] for key, _ in PLAN_LABELS]
    lines = (
        ("산정 상태", lambda case: _STATUS_LABELS[case["status"]]),
        ("최초 모형 인출월", lambda case: case.get("drawMonth") or "해당 없음"),
        ("총 인출 원금", lambda case: _won(case.get("totalDrawnWon") if case.get("principalWon") is not None else None)),
        ("최대 월말 원금잔액", lambda case: _won(case.get("peakOutstandingPrincipalWon"))),
        ("인출 횟수", lambda case: f"{case['drawCount']:,}회"),
        ("모형 현금 이자", lambda case: _won(case.get("totalCashInterestWon"))),
        ("모형 취급수수료", lambda case: _won(case.get("upfrontFeeWon"))),
        ("모형 금융비용 합계", lambda case: _won(case.get("totalFinancingCostWon"))),
        ("최저 월말 잔액", lambda case: _won(case.get("minimumProjectedCashWon"))),
        ("최저 잔액 발생월", lambda case: case.get("minimumProjectedCashMonth") or "미산정"),
        ("첫 목표 미달월", lambda case: case.get("firstUncoveredMonth") or "확인된 부족 없음"),
        ("만기 부족액", lambda case: _won(case.get("maturityShortfallWon"))),
        ("약정 가정 대비 원금 상환 미충족", lambda case: _won(case.get("scheduledPrincipalShortfallWon"))),
        ("기간 말 미상환 원금", lambda case: _won(case.get("endingOutstandingPrincipalWon"))),
        ("상환에 사용한 제한 예치금", lambda case: _won(case.get("totalRestrictedReserveUsedWon"))),
    )
    rows = [{"label": label, "singleDraw": display(plans[0]), "stagedDraw": display(plans[1])}
            for label, display in lines]
    schedule = [
        {"plan": label, "month": period["month"], "draw": _won(period["drawWon"]),
         "principal": _won(period["principalRepaidWon"]), "closingCash": _won(period["projectedClosingCashWon"]),
         "due": _won(period.get("scheduledPrincipalDueWon")), "repaymentGap": _won(period.get("principalRepaymentGapWon"))}
        for (_, label), case in zip(PLAN_LABELS, plans, strict=True)
        for period in case["monthly"] if period["drawWon"] or period["principalRepaidWon"] or period.get("scheduledPrincipalDueWon")
    ]
    return rows, schedule


def pf_comparison_document(draft: dict) -> dict:
    """Use saved display rows without inferring or recomputing the terms."""
    if not draft.get("comparisonRows"):
        return {}
    return {
        "검토 성격": draft["notes"][0],
        "분석 조건": [f"{row['label']} · {row['value']}" for row in draft["rows"]],
        "인출안 비교": [
            f"{row['label']} · 일시 {row['singleDraw']} · 분할 {row['stagedDraw']}"
            for row in draft["comparisonRows"]
        ],
        "사업비 분류": [f"{row['label']} · {row['value']}" for row in draft["costRows"]],
        "필수사업비 집행용도와 근거": [f"{row['label']} · {row['value']}" for row in draft.get("essentialRows", [])],
        "인출·상환 일정": [
            f"{row['plan']} · {row['month']} · 인출 {row['draw']} · 상환 예정 {row['due']} · 반영 {row['principal']} · 미충족 {row['repaymentGap']} · 월말 {row['closingCash']}"
            for row in draft["scheduleRows"]
        ],
        "원본 계획 근거": [f"{row['label']} · {row['value']}" for row in draft["sourceRows"]],
        "약정 확인 항목": draft["pendingClauses"],
        "산정 범위": draft["notes"][1:],
    }


def build_pf_sizing_term_sheet(
    *,
    calculation_run_id: str,
    project_name: str,
    stage: str,
    terms: dict,
    source_locator: dict | None = None,
    comparison: dict | None = None,
    cost_breakdown: dict | None = None,
    term_evidence: dict | None = None,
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
    if comparison:
        title = f"{_STAGE_LABELS[stage]} 일시·분할 인출 비교 거래조건서 초안"
    project = _inline(project_name) or "프로젝트"
    basis = {
        "calculationRunId": calculation_run_id,
        "mode": mode,
        "sourceLocator": source,
        "sourceDisplay": source_location_text(source),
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
    comparison_fields = {}
    if comparison:
        comparison_rows, schedule = _comparison_details(comparison)
        cash_basis = comparison.get("cashBasis")
        if cash_basis == "combined_cash_not_operating_liquidity":
            notes.append("합산 잔액을 사용했습니다. 운영에 쓸 수 있는 자금이 전 기간 충분했는지는 별도 계정 대사가 필요합니다.")
        if cash_basis == "operating_cash_excluding_restricted_reserve":
            notes.append("제한 예치금은 운영 가용 현금에서 제외했습니다. 해당 예치금은 모형에 기록된 원금 상환에 한해 적용했습니다.")
        if replacing and comparison.get("sourceFinanceCostsReplacedWon"):
            notes[1] = "원본 본PF 인출·원금 상환과 유형을 확인한 금융비용을 걷어냈습니다. 그 외 원본 거래는 유지했습니다."
        # These rows apply to both cases; case-specific outcomes stay side by side.
        shared = {"목표 월말 잔액", "연이율 가정", "취급수수료율 가정", "만기월 가정",
                  "인출 가능 시작월 가정", "기준 최초 부족월", "기준 최저 월말 잔액",
                  "원본 계획 최저 월말 잔액", "기준에서 제외한 원본 PF 인출", "기준에서 제외한 원본 PF 원금 상환"}
        fields = [(label, value) for label, value in fields if label in shared]
        fields.extend([
            ("잔액 비교 기준", CASH_BASIS_LABELS.get(cash_basis, "기준 확인 필요")),
            ("모형 상환 방식", REPAYMENT_LABELS.get(comparison.get("repaymentMode"), "가정 미기록")),
            ("모형 월 이자 가정", {"opening": "월초 원금에 적용", "closing": "인출·상환 후 월말 원금에 적용"}.get(
                comparison.get("interestTiming"), "가정 미기록")),
            ("모형 수수료 부과 기준", FEE_BASIS_LABELS.get(comparison.get("feeBasis"), "가정 미기록")),
        ])
        if reserve := comparison.get("reserve"):
            fields.extend([
                ("고정 최소 보유 현금 가정", _won(reserve.get("fixedMinimumCashWon"))),
                ("예비비 기준 필수사업비", _won(reserve.get("essentialCostWon"))),
                ("필수사업비 대비 예비율 가정", _pct(reserve.get("percentOfEssentialCost"))),
                ("필수사업비 기준 예비 유동성", _won(reserve.get("essentialCostReserveWon"))),
                ("적용한 월말 예비 유동성", _won(reserve.get("requiredReserveWon"))),
            ])
        modeled = (term_evidence or {}).get("modeledTerms") or {}
        fields.extend((label, modeled[key]) for key, label in (
            ("interestBasis", "금리 근거와 적용 상태"), ("feeBasis", "수수료 근거와 적용 상태"),
            ("maturityBasis", "만기 근거와 적용 상태"), ("repaymentBasis", "원금 상환 근거와 적용 상태"),
        ) if modeled.get(key))
        if comparison.get("sourceFinanceCostsReplacedWon") is not None:
            fields.append(("원본에서 대체한 본PF 금융비용", _won(comparison["sourceFinanceCostsReplacedWon"])))
        cost_rows = cost_use_rows(cost_breakdown or {})
        if (cost_breakdown or {}).get("totalPaymentsWon") is not None:
            cost_rows.insert(0, {"label": "현금 지출 기준 합계", "value": _won(cost_breakdown["totalPaymentsWon"])})
        essential_rows = []
        for item in (cost_breakdown or {}).get("items", []):
            if item.get("category") != "essential":
                continue
            locator = item.get("sourceLocator")
            amount = _won(item.get("netPaymentsWon"))
            essential_rows.append({"label": item.get("label") or "원본 항목",
                                   "value": f"{amount} · {source_location_text(locator) if locator else '근거 위치 미확인'}"})
        source_rows = source_term_rows(term_evidence or {})
        if accounts := comparison.get("sourceOperatingLiquidity"):
            source_rows.extend([
                {"label": "원본 운영 현금 최저월", "value": accounts.get("minimumOperatingMonth") or "미확인"},
                {"label": "원본 운영 현금 월말 최저액",
                 "value": f"{_won(accounts.get('minimumOperatingCashWon'))} · {source_location_text(accounts.get('minimumSourceLocator') or {})}"},
            ])
            if accounts.get("reserveCollectionAllocationPct") is not None:
                source_rows.append({"label": "원본 수금 중 상환 예치 배분율",
                                    "value": f"{_pct(accounts['reserveCollectionAllocationPct'])} · "
                                             f"{source_location_text(accounts.get('reserveAllocationLocator') or {})}"})
        comparison_fields = {"comparisonRows": comparison_rows, "scheduleRows": schedule, "costRows": cost_rows,
                             "sourceRows": source_rows, "essentialRows": essential_rows}
        notes.extend([
            "예비 유동성은 월말 보유 목표로 반영하는 자금입니다.",
            "모형의 분할 인출은 필요한 월의 추가 금액을 검토합니다. 대주로부터 한도·기성·인출 가능일을 확인해야 합니다.",
        ])
        if term_evidence:
            notes.extend(term_evidence.get("notes") or [])
    pending = [*_COMMON_PENDING, *_STAGE_PENDING[stage]]
    if comparison:
        pending.append("필수사업비의 실제 집행증빙과 각 비용의 인출 적격성을 대주와 확인")
        pending.extend((term_evidence or {}).get("missing") or [])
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
    if comparison_fields:
        for heading, key in (
            ("인출안 비교", "comparisonRows"), ("사업비 분류", "costRows"),
            ("필수사업비 집행용도와 근거", "essentialRows"),
            ("원본 계획 근거", "sourceRows"), ("인출·상환 일정", "scheduleRows"),
        ):
            rows_for_section = comparison_fields[key]
            if not rows_for_section:
                continue
            lines.extend(["", f"## {heading}", ""])
            if key == "comparisonRows":
                lines.extend(["| 항목 | 일시 인출 | 필요월 분할 인출 |", "| --- | --- | --- |"])
                lines.extend(
                    f"| {row['label']} | {_markdown_value(row['singleDraw'])} | {_markdown_value(row['stagedDraw'])} |"
                    for row in rows_for_section
                )
            elif key == "scheduleRows":
                lines.extend(["| 인출안 | 월 | 인출 | 상환 예정 | 반영 | 미충족 | 월말 잔액 |", "| --- | --- | --- | --- | --- | --- | --- |"])
                lines.extend(
                    "| " + " | ".join(_markdown_value(row[field]) for field in ("plan", "month", "draw", "due", "principal", "repaymentGap", "closingCash")) + " |"
                    for row in rows_for_section
                )
            else:
                lines.extend(f"- {_markdown_value(row['label'])} · {_markdown_value(row['value'])}" for row in rows_for_section)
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
        **comparison_fields,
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
    if comparison := pf_comparison_document(draft):
        entries = {"기준 계산과 원본": entries["기준 계산과 원본"],
                   **{heading: values for heading, values in comparison.items() if heading != "검토 성격" and values}}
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
