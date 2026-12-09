"""Import only the amount cells in a REALYTICS captured-cash-flow review workbook."""
from collections import defaultdict
from hashlib import sha256
from io import BytesIO
from math import isfinite
from zipfile import BadZipFile

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from core.calculations import calculate_cashflow_max_minus_details
from parsing_platform.adapters import inspect_office_container_safety
from use_cases.cash_flow_comparison import MAX_SAFE_WON, content_hash, run_issues
from use_cases.cashflow_editable_export import editable_cashflow_inputs

EDIT_KEY = "editableWorkbookReview"
MAX_EDIT_BYTES = 3 * 1024 * 1024
SOURCE_BASIS = "captured_workbook_cash_flow"
FORMAT = "realytics-cashflow-workbook-edit-v1"
ASSUMPTION = "editable_workbook_assumption"
OVERVIEW = "사업개요"
MONTHS = "월별 수지표"
FUNDING = (
    ("PF 인출", "loanDrawWon"),
    ("기타 조달 유입", "otherFundingInWon"),
    ("원금 상환", "principalWon"),
    ("기타 조달 유출", "otherFundingOutWon"),
)


def open_edit_workbook(content: bytes):
    if not 0 < len(content) <= MAX_EDIT_BYTES:
        raise ValueError("편집용 Excel은 3MB 이하여야 합니다.")
    safe, findings, _ = inspect_office_container_safety(content)
    if not safe or any(item.code in {"EXTERNAL_LINK_PRESENT", "EXTERNAL_RELATIONSHIP_PRESENT"} for item in findings):
        raise ValueError("매크로·외부 연결 없이 내려받은 편집용 Excel을 사용하세요.")
    try:
        workbook = load_workbook(BytesIO(content), read_only=True, data_only=False, keep_links=False)
    except (BadZipFile, OSError, ValueError, KeyError, TypeError, SyntaxError) as exc:
        raise ValueError("편집용 Excel을 읽을 수 없습니다.") from exc
    layout = {OVERVIEW, MONTHS, "사업수지", "기간별 현금흐름", "원본 대사"}
    if set(workbook.sheetnames) not in (layout, layout | {"통합수지"}):
        workbook.close()
        raise ValueError("다운로드한 편집용 사업수지 Excel의 시트 구성을 확인하세요.")
    return workbook


def workbook_identity(workbook) -> tuple[str, str, str]:
    rows = list(workbook[OVERVIEW].iter_rows(min_row=4, max_row=6, max_col=2, values_only=True))
    if [row[0] for row in rows] != ["프로젝트", "기준 계산", "입력 검증값"]:
        raise ValueError("사업개요의 기준 계산 정보를 확인하세요.")
    project, run, digest = (row[1] for row in rows)
    if not all(isinstance(value, str) and value and len(value) <= 200 for value in (project, run, digest)):
        raise ValueError("기준 계산 정보를 확인하세요.")
    return project, run, digest


def _read_amount(value, address: str, *, signed=False):
    # A formula or cached result cannot become an assumption. Excel dates,
    # errors, booleans, text and cleared values also need an explicit amount.
    if (type(value) not in {int, float} or not isfinite(value)
            or not -MAX_SAFE_WON <= value <= MAX_SAFE_WON or value != int(value)
            or (not signed and value < 0)):
        raise ValueError(f"{address}에 원 단위 숫자를 직접 입력하세요.")
    return int(value)


def _monthly_layout(inputs: dict) -> list[tuple[str, str | None, str | None, list | None]]:
    periods = inputs["periods"]
    def values(key):
        return [row[key] for row in periods]
    def operating(heading, label, name, field):
        lines = inputs.get(name) or []
        return [
            (heading, None, None, None),
            *[("  " + line["label"], field, line["key"], line["amountsWon"]) for line in lines],
            (label, None if lines else field, None, None if lines else values(field)),
        ]
    return [
        *operating("사업 현금 수입", "현금 수입 합계", "receiptBreakdown", "receiptsWon"),
        *operating("사업비 지급", "사업비 지급 합계", "costBreakdown", "costWon"),
        ("조달 전 누적", None, None, None),
        ("자금 조달 및 상환", None, None, None),
        *[(label, field, None, values(field)) for label, field in FUNDING],
        ("현금 잔액", None, None, None),
        ("순현금흐름", None, None, None),
        ("기말 잔액", None, None, None),
    ]


def inspect_workbook_edits(workbook, baseline: dict, digest: str) -> list[dict]:
    snapshot, result = baseline["inputSnapshot"], baseline["resultSnapshot"]
    if run_issues(baseline) or snapshot.get("financialInputHash") != digest:
        raise ValueError("다운로드 당시의 계산 검증값이 다릅니다. 선택한 계산에서 Excel을 다시 받으세요.")
    if result.get("sourceBasis") != SOURCE_BASIS or result.get("analysisOnly") is not True:
        raise ValueError("현재 이 기능은 보관 원본을 재현한 사업수지 계산에 적용할 수 있습니다.")
    inputs = editable_cashflow_inputs(baseline)
    periods = [row["period"] for row in inputs["periods"]]
    expected_header = ("항목", "합계 / 최종", *periods)
    layout = _monthly_layout(inputs)
    sheet = workbook[MONTHS]
    if sheet.max_row != len(layout) + 4 or sheet.max_column != len(expected_header):
        raise ValueError("월별 수지표의 행이나 기간 열이 바뀌었습니다.")
    rows = iter(sheet.iter_rows(min_row=4, max_row=len(layout) + 4, max_col=len(expected_header), values_only=True))
    if next(rows) != expected_header:
        raise ValueError("다운로드한 계산의 월별 수지표 기간과 순서를 유지하세요.")
    changes = []
    for row_index, ((label, field, key, values), row) in enumerate(zip(layout, rows, strict=True), start=5):
        if row[0] != label:
            raise ValueError(f"월별 수지표 {row_index}행의 항목이 바뀌었습니다.")
        if values is None:
            continue
        for index, (old, new) in enumerate(zip(values, row[2:], strict=True)):
            address = f"{MONTHS}!{get_column_letter(index + 3)}{row_index}"
            amount = _read_amount(new, address)
            if amount != old:
                changes.append({"field": field, "key": key, "monthIndex": index, "period": periods[index],
                                "label": label.strip(), "cell": address, "beforeWon": old, "afterWon": amount})

    name = "통합수지" if "통합수지" in workbook.sheetnames else "사업수지"
    summary = list(workbook[name].iter_rows(min_row=11, max_row=14, max_col=2, values_only=True))
    if [row[0] for row in summary] != ["기초 잔액", "프로젝트", "기준 계산", "입력 검증값"] or (
        tuple(row[1] for row in summary[1:]) != workbook_identity(workbook)
    ):
        raise ValueError("요약 시트의 기준 계산 정보를 확인하세요.")
    address = f"{name}!B11"
    amount = _read_amount(summary[0][1], address, signed=True)
    if amount != inputs["openingWon"]:
        changes.append({"field": "openingWon", "key": None, "monthIndex": None, "period": None,
                        "label": "기초 잔액", "cell": address, "beforeWon": inputs["openingWon"], "afterWon": amount})
    return changes


def make_edit_preview(baseline: dict, actor: str, content: bytes, changes: list[dict]) -> dict:
    state = {
        "schemaVersion": FORMAT, "baseCalculationRunId": baseline["calculationRunId"],
        "baseInputHash": content_hash(baseline["inputSnapshot"]),
        "baseResultHash": content_hash(baseline["resultSnapshot"]),
        "projectId": baseline["projectId"], "tenantId": baseline["tenantId"], "reviewedBy": actor,
        "changes": changes,
    }
    workbook_hash = sha256(content).hexdigest()
    patch_hash = content_hash(state)
    return {
        **state, "workbookHash": workbook_hash, "patchHash": patch_hash,
        "previewHash": content_hash({**state, "workbookHash": workbook_hash}),
        # Saving the same assumption patch is idempotent, even after an
        # equivalent workbook is reserialized under a new filename.
        "calculationRunId": "calc:cash_flow_engine:excel:" + patch_hash,
    }



def apply_edit_overlay(result: dict, review: dict) -> None:
    """Recompute cash from reviewed inputs without substituting a financing model."""
    rows = result["monthlyCashFlow"]
    by_period = defaultdict(list)
    funded = rows[0]["beginningCash"]
    for change in review["changes"]:
        index = change["monthIndex"]
        if index is None:
            if funded != change["beforeWon"]:
                raise ValueError("수정안의 기초 잔액과 서버 기준이 일치하지 않습니다.")
            funded = change["afterWon"]
        else:
            by_period[index].append(change)

    total_in = total_out = total_drawn = total_repaid = 0
    total_equity_in = total_equity_out = other_in = other_out = accumulated_operating = 0
    operating_flows = []
    for index, row in enumerate(rows):
        income, expense = row["cashIn"], row["cashOut"]
        # Equity/deposit and loan movements are positive amounts with direction
        # implied by the ledger row. A reviewed total cannot imply a split.
        mapping = {
            "receiptsWon": (income, "salesCollection", None, None),
            "costWon": (expense, "sourceBreakdown", None, None),
            "loanDrawWon": (income, "pfDraw", None, None),
            "principalWon": (row, "loanRepayment", None, None),
            "otherFundingInWon": (row, "otherFinancingInflow", row, "equityContribution"),
            "otherFundingOutWon": (row, "otherFinancingOutflow", row, "equityRecovery"),
        }
        for change in by_period[index]:
            container, bucket, secondary, secondary_bucket = mapping[change["field"]]
            values = container[bucket]
            key = change["key"]
            previous = values.get(key, 0) if key else sum(values.values())
            if secondary is not None:
                previous += sum(secondary[secondary_bucket].values())
            if row["period"] != change["period"] or previous != change["beforeWon"]:
                raise ValueError("수정안의 월별 금액과 서버 기준이 일치하지 않습니다.")
            if key:
                values[key] = change["afterWon"]
            else:
                container[bucket] = {ASSUMPTION: change["afterWon"]}
                if secondary is not None:
                    secondary[secondary_bucket] = {}
        receipts, cost = sum(income["salesCollection"].values()), sum(expense["sourceBreakdown"].values())
        pf, principal = sum(income["pfDraw"].values()), sum(row["loanRepayment"].values())
        equity_in, equity_out = sum(row["equityContribution"].values()), sum(row["equityRecovery"].values())
        funding_in = sum(row["otherFinancingInflow"].values())
        funding_out = sum(row["otherFinancingOutflow"].values())
        operating = receipts - cost
        all_in, all_out = receipts + pf + equity_in + funding_in, cost + principal + equity_out + funding_out
        net = all_in - all_out
        accumulated_operating += operating
        income.update(totalPfDraw=pf, totalCashIn=all_in)
        expense.update(otherCost=cost, totalCashOut=cost)
        row.update(beginningCash=funded, endingCash=funded + net, netCashFlow=net,
                   netCashFlowBeforePfDraw=operating, netCashFlowBeforeAllFinancing=operating,
                   cumulativeCashFlowBeforePfDraw=accumulated_operating,
                   cumulativeCashFlowBeforeAllFinancing=accumulated_operating)
        funded += net
        operating_flows.append(operating)
        total_in += receipts
        total_out += cost
        total_drawn += pf
        total_repaid += principal
        total_equity_in += equity_in
        total_equity_out += equity_out
        other_in += funding_in
        other_out += funding_out
        if any(abs(value) > MAX_SAFE_WON for value in (funded, accumulated_operating, all_in, all_out, net,
            total_in, total_out, total_drawn, total_repaid, total_equity_in, total_equity_out, other_in, other_out)):
            raise ValueError("수정된 금액의 월별 합계 또는 누적 잔액이 지원 범위를 넘었습니다.")
    peak = calculate_cashflow_max_minus_details(operating_flows)
    original = result["summary"].get("sourceFundedEndBalanceKrw")
    result["summary"].update(
        totalRevenue=total_in, totalProjectCost=total_out, endingCash=funded, totalPfDraw=total_drawn,
        totalPrincipalRepaid=total_repaid, totalEquityContribution=total_equity_in, totalEquityRecovery=total_equity_out,
        totalOtherFinancingInflow=other_in, totalOtherFinancingOutflow=other_out,
        maxMinus=peak["max_minus"], maxMinusMonth=peak["max_minus_month"],
        peakUnfinancedOperatingRequirement=abs(peak["max_minus"]),
        status="reviewed_workbook_edit_analysis", revenueBasis="reviewed_workbook_receipts",
        costBasis="reviewed_workbook_payments", pfLimit=None,
    )
    if isinstance(original, (float, int)) and not isinstance(original, bool):
        result["summary"]["differenceFromSourceFundedEndBalanceKrw"] = funded - original
    result["summary"].pop("sourceFundedRoundingDifferenceKrw", None)
    result["riskFlags"].append({"code": "WORKBOOK_EDIT_ANALYSIS_ONLY", "severity": "warning",
                                "message": "Excel의 수금·지급·조달 가정으로 계산했습니다. 금융 약정에 따른 이자·인출 한도·상환순위는 별도 검토가 필요합니다."})
    result["workbookEditReview"] = review
    result["scheduleProvenance"][EDIT_KEY] = {
        "baseCalculationRunId": review["baseCalculationRunId"], "patchHash": review["patchHash"],
        "assumptionCount": len(review["changes"]), "reportEligible": False,
    }
    result["salesCollectionSchedule"] = [row["cashIn"]["salesCollection"] for row in rows]
    result["pfDrawSchedule"] = [{"monthIndex": row["monthIndex"], "period": row["period"],
                                 "pfDraw": row["cashIn"]["pfDraw"], "totalPfDraw": row["cashIn"]["totalPfDraw"],
                                 "remainingPfLimit": None} for row in rows if row["cashIn"]["totalPfDraw"] > 0]
