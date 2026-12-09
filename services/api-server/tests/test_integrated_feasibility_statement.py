from copy import deepcopy
from hashlib import sha256
from io import BytesIO

from openpyxl import Workbook

from agents.cash_flow_engine import run_cash_flow_engine
from agents.cash_flow_mapper import captured_cash_flow_binding, captured_cash_flow_content_hash
from use_cases.cash_flow import build_cash_flow_request_use_case
from use_cases.cash_flow_dependencies import financial_input_hash
from use_cases.integrated_feasibility_statement import build_integrated_feasibility_statement
from test_reviewed_monthly_financing import _request as _monthly_finance_request
from test_sangbong_cash_flow_revenue import _registered_project


def _workbook(variant):
    wb = Workbook()
    sheet = wb.active
    sheet.title = "1. 사업수지"
    sheet["AS3"] = "단위: 평, 천원"
    sheet["K22"] = "금 액"
    sheet["E23"] = "아파트 분양가" if variant == "sale" else "아파트 임대보증금"
    if variant == "sale":
        values = {23: 0.06, 24: 0.01, 28: 0.07, 35: 0, 38: 0, 41: 0, 45: 0, 46: 0.07,
                  47: 0.01, 53: 0.01, 54: 999, 60: 999, 61: 0.02, 67: 0.02, 68: 0.1,
                  69: 0.0315, 70: 0.0315, 75: 0.063, 76: 0.017, 77: 0.017, 84: 0, 92: 0,
                  104: 0, 113: 0, 122: 0, 145: 0, 146: 0.08, 147: 0.02, 148: 0.005, 149: 0.015}
        sheet["E115"] = "미확인 금액"
        sheet["K115"] = "#DIV/0!"
        sheet["E116"] = "확인할 부담금"
        sheet["Q23"], sheet["U23"], sheet["X23"] = 10, 2, 0.003
    else:
        values = {23: 0.01, 25: 0.01, 29: 0, 30: 0.02, 32: 0.02, 33: 0.04, 35: 0.04, 36: 0.07,
                  37: 0.01, 43: 0.01, 44: 0.02, 50: 0.02, 51: 0.1, 52: 0.08, 58: 0.08,
                  60: 0, 67: 0, 75: 0, 86: 0, 94: 0, 102: 0, 110: 0, 133: 0, 134: 0.08, 135: 0.02}
    for row, value in values.items():
        sheet[f"K{row}"] = value
    stream = BytesIO()
    wb.save(stream)
    wb.close()
    return stream.getvalue()


def _anchor(content, variant="sale"):
    request = build_cash_flow_request_use_case(_registered_project())
    capture = request["capturedWorkbookCashFlow"]
    capture.update(
        originalFileHash=sha256(content).hexdigest(),
        sourceProfile="sangbong-sale-feasibility" if variant == "sale" else "sangbong-private-rental-feasibility",
        businessDeclaredTotals={"total_revenue": 100, "total_cost": 80, "development_profit": 20},
    )
    capture["contentHash"] = captured_cash_flow_content_hash(capture)
    capture["bindingHash"] = captured_cash_flow_binding(request)
    digest = financial_input_hash(request)
    return {"calculationRunId": "calc:integrated", "engineKey": "cash_flow_engine", "status": "completed",
            "financialInputHash": digest, "inputSnapshot": {**request, "financialInputHash": digest},
            "resultSnapshot": run_cash_flow_engine(request)}


def test_archived_detail_follows_source_rows_and_keeps_cash_separate():
    content = _workbook("sale")
    anchor = _anchor(content)
    baseline = deepcopy(anchor)
    record = build_integrated_feasibility_statement(anchor, archived_workbook=content)
    assert record["detailStatus"] == "archived_verified"
    assert record["source"]["fileHash"] == sha256(content).hexdigest()
    revenue, costs, profit = record["sections"]
    assert revenue["total"]["sumOf"] == ["row_46", "row_53", "row_67"]
    assert revenue["groups"][2]["includeInSectionTotal"] is False
    assert revenue["groups"][2]["total"]["amountWon"] == 999000
    assert revenue["groups"][0]["lines"][0]["basisCells"] == "Q23, U23, X23"
    assert costs["groups"][0]["total"]["differenceWon"] == -1
    assert "sumOf" not in costs["groups"][0]["total"]
    dues = next(group for group in costs["groups"] if group["key"] == "dues")
    assert [(x["amountWon"], x.get("unavailableReason")) for x in dues["lines"]] == [(None, "original_error"), (None, None)]
    assert profit["total"]["subtractOf"] == ["row_68", "row_146"]
    assert [line["amountWon"] for line in profit["groups"][0]["lines"]] == [5, 15]
    assert record["cashFlow"]["totalReceiptsWon"] == 95
    assert record["cashFlow"]["endingCashWon"] == 25
    assert anchor == baseline


def test_rental_keeps_original_settlement_subtotals_without_treating_them_as_operating_cash():
    content = _workbook("rental")
    record = build_integrated_feasibility_statement(_anchor(content, "rental"), archived_workbook=content)
    assert record["detailStatus"] == "archived_verified"
    housing = record["sections"][0]["groups"][0]
    assert "보증금을 조달로 구분" in housing["note"]
    assert housing["total"]["sumOf"] == ["row_25", "row_29", "row_32", "row_35"]
    assert record["cashFlow"]["totalReceiptsWon"] == 95


def test_without_exact_archive_or_with_changed_snapshot_restricts_detail():
    content = _workbook("sale")
    anchor = _anchor(content)
    result = build_integrated_feasibility_statement(anchor, archived_workbook=_workbook("rental"))
    assert result["detailStatus"] == "saved_summary"
    assert result["sections"][0]["total"]["amountWon"] == 100
    assert "source" not in result
    anchor["inputSnapshot"]["sourcesAndUses"]["cost"]["totalProjectCost"] += 1
    assert build_integrated_feasibility_statement(anchor, archived_workbook=content) is None


def test_plan_keeps_budget_financing_cost_when_monthly_financing_recalculates_it():
    request = _monthly_finance_request()
    digest = financial_input_hash(request)
    run = {
        "calculationRunId": "calc:monthly-financing",
        "engineKey": "cash_flow_engine",
        "status": "completed",
        "financialInputHash": digest,
        "inputSnapshot": {**request, "financialInputHash": digest},
        "resultSnapshot": run_cash_flow_engine(request),
    }
    record = build_integrated_feasibility_statement(run)
    assert record["detailStatus"] == "saved_budget"
    assert [section["total"]["amountWon"] for section in record["sections"]] == [300, 109, 191]
    assert record["cashFlow"]["totalPaymentsWon"] == 104
