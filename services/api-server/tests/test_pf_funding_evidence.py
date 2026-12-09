from hashlib import sha256
from io import BytesIO

from openpyxl import Workbook

from agents.sangbong_workbook_cash_flow import PROFILE_VERSION, SHEET_NAME
from use_cases.cashflow_workbook_edits import EDIT_KEY
from use_cases.pf_funding_evidence import build_pf_funding_evidence


def _fixture():
    workbook = Workbook()
    model = workbook.active
    model.title = "1. 사업수지"
    flow = workbook.create_sheet(SHEET_NAME)
    model["AM7"], model["AM14"], model["K19"] = 0.045, 0.09, 48
    model["X126"], model["Q126"], model["K126"] = 0.01, 100_000, 1000
    model["X132"], model["Q132"], model["K132"] = 0.01, 100_000, 1000
    model["X134"], model["Q134"] = 0.05, 0
    flow["F229"], flow["F107"], flow["F138"] = 0.045, 0.09, 0.50
    flow["J116"], flow["L221"] = 100, 100
    flow["J194"], flow["K197"], flow["K203"] = 0.3, 1, 1
    from datetime import date
    months = [(f"2026-0{i}", column) for i, column in enumerate("JKL", 1)]
    for i, (month, column) in enumerate(months, 1):
        flow[f"{column}8"] = date(2026, i, 1)
        flow[f"{column}220"] = -i
        flow[f"{column}240"] = -i
        flow[f"{column}138"] = 0
        if column != "K":
            flow[f"{column}226"] = 0
    raw = BytesIO()
    workbook.save(raw)
    content = raw.getvalue()
    workbook.close()
    outflow = {"row_141_토지": 9_000_000, "row_183_인허가 예비비": 100_000, "row_194_PF 이자": 300_000, "row_156_브랜드": 40_000}
    expenses = [outflow, {"row_197_PF 취급": 1_000_000, "row_203_PF 주선": 1_000_000}, {"row_177_신탁": 600_000}]
    receipts = [{"row_163_매입 세액 공제액": 100_000}, {}, {}]
    anchor = {
        "calculationRunId": "saved",
        "inputSnapshot": {"capturedWorkbookCashFlow": {
            "sourceProfile": "sangbong-sale-feasibility", "sourceName": "일반분양.xlsx",
            "originalFileHash": sha256(content).hexdigest(),
            "periodChecks": [{"balanceCell": column + "240", "passed": True, "cumulativePassed": True} for _, column in months],
        }},
        "resultSnapshot": {"sourceBasis": "captured_workbook_cash_flow", "monthlyCashFlow": [
            {"period": month, "cashIn": {"salesCollection": receipt},
             "cashOut": {"sourceBreakdown": expense, "totalCashOut": sum(expense.values())},
             "sourceLocator": {"transactionRowPolicy": PROFILE_VERSION, "sheetName": SHEET_NAME}}
            for (month, _), expense, receipt in zip(months, expenses, receipts, strict=True)
        ]},
    }
    return anchor, content


def test_sangbong_source_terms_costs_and_reserve_are_derived_from_bound_workbook():
    anchor, content = _fixture()
    actual = build_pf_funding_evidence(
        anchor, stage="main_pf", basis_mode="replace_planned_pf", archived_workbook=content,
    )
    terms = actual["sourceTerms"]
    assert terms["status"] == "workbook_plan"
    assert terms["annualInterestRatePct"]["value"] == "4.5"
    assert terms["annualInterestRatePct"]["sourceLocator"]["cell"] == "AM7"
    assert [fee["ratePct"] for fee in terms["feeItems"]] == ["1", "1"]
    assert all(fee["plannedPaymentMonth"] == "2026-02" for fee in terms["feeItems"])
    assert all(fee["basis"] == "committed_principal" and fee["plannedBasisWon"] == 100_000_000 for fee in terms["feeItems"])
    assert terms["statedTenorMonths"]["value"] == 48
    assert terms["lastRepaymentMonth"] == "2026-03"
    assert terms["repaymentItems"][0]["sourceLocator"]["cell"] == "L221"
    assert actual["plannedPfRepaymentByMonth"]["2026-03"] == 100_000_000
    assert actual["replaceableFinanceCostsByMonth"]["2026-01"] == {"interestWon": 300_000, "feeWon": 0}
    assert actual["replaceableFinanceCostsByMonth"]["2026-02"] == {"interestWon": 0, "feeWon": 2_000_000}
    assert actual["sourceOperatingLiquidity"]["minimumOperatingCashWon"] == -3_000_000
    assert actual["debtReserveClosingByMonth"] == {"2026-01": 0, "2026-02": 0, "2026-03": 0}
    assert actual["sourceOperatingLiquidity"]["reserveReconstructionItems"][0]["month"] == "2026-02"
    uses = actual["costUses"]
    assert uses["categoryTotalsWon"] == {
        "essential": 9_000_000, "deferrable": 40_000, "unclassified": 600_000, "financing": 2_300_000, "contingency": 100_000,
    }
    assert sum(item["grossPaymentsWon"] for item in uses["items"]) == uses["totalPaymentsWon"]
    assert uses["refundsWon"] == 100_000
    land = next(x for x in uses["items"] if x["label"] == "토지")
    assert land["sourceLocator"]["cell"] == "J141:L141"


def test_unverified_archive_or_payment_edits_cannot_replace_archived_accounts_and_costs():
    anchor, content = _fixture()
    previous = build_pf_funding_evidence(anchor, stage="main_pf", basis_mode="replace_planned_pf", archived_workbook=content+b"changed")
    assert previous["sourceTerms"]["annualInterestRatePct"] is None
    assert not previous["debtReserveClosingByMonth"]
    anchor["inputSnapshot"][EDIT_KEY] = [{"changes": [{"field": "costWon"}]}]
    blocked = build_pf_funding_evidence(anchor, stage="main_pf", basis_mode="replace_planned_pf", archived_workbook=content)
    # Historical evidence remains visible but cannot be adopted silently.
    assert blocked["sourceTerms"]["annualInterestRatePct"]["value"] == "4.5"
    assert not blocked["replaceableFinanceCostsByMonth"]
    assert not blocked["debtReserveClosingByMonth"]


def test_generic_saved_typed_costs_and_single_stage_terms_without_workbook():
    anchor = {"calculationRunId": "new-sample",
        "resultSnapshot": {"monthlyCashFlow": [{"cashOut": {
            "totalCashOut": 125, "landCost": 70, "constructionCost": 30,
            "financialCost": 10, "otherCost": 15,
        }}]}, "inputSnapshot": {"pfStructure": [
            {"trancheId": "bridge", "name": "bridge", "interestRate": 0.075},
            {"trancheId": "senior", "name": "senior", "interestRate": 0.041, "feeRate": 0.01, "maturityMonths": 36},
        ], "monthlyFinancing": {"feeBasis": "committed_limit_first_draw"}}}
    evidence = build_pf_funding_evidence(anchor, stage="main_pf", basis_mode="supplemental")
    assert evidence["sourceTerms"]["annualInterestRatePct"]["value"] == "4.1"
    assert evidence["sourceTerms"]["annualInterestRatePct"]["sourceLocator"]["trancheId"] == "senior"
    assert evidence["sourceTerms"]["feeItems"][0]["usableForModel"]
    assert evidence["sourceTerms"]["lastRepaymentMonth"] is None
    assert evidence["costUses"]["categoryTotalsWon"]["essential"] == 100
    assert evidence["costUses"]["totalPaymentsWon"] == 125
    assert not evidence["replaceableFinanceCostsByMonth"]
