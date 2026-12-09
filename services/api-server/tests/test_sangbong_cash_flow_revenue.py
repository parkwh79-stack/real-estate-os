from copy import deepcopy

import pytest

from agents.cash_flow_mapper import build_cash_flow_run_request_from_feasibility_study, captured_study_financial_binding
from agents.cash_flow_engine import run_cash_flow_engine
from use_cases.cash_flow import build_cash_flow_request_use_case


def _request(items=None, total=999):
    study = {"project_name": "상봉 수익 매핑 검토", "metrics": {"total_revenue": total}}
    if items is not None:
        study["revenue_items"] = [
            {"key": key, "label": key, "category": category, "amount": amount}
            for key, category, amount in items
        ]
    original = deepcopy(study)
    request = build_cash_flow_run_request_from_feasibility_study(study)
    assert study == original
    return request


def test_sales_components_are_summed_once_without_adding_declared_total():
    request = _request([
        ("private", "sales_revenue", 180),
        ("public", "sales", 30),
        ("commercial", "sales_revenue", 20),
    ], total=230)
    assert request["sourcesAndUses"]["revenue"]["totalSalesRevenue"] == 230


def test_rental_income_is_separate_from_conversion_sales_and_deposits():
    request = _request([
        ("conversion", "sales_revenue", 288),
        ("public", "sales_revenue", 7),
        ("commercial", "sales_revenue", 14),
        ("rent", "rental_revenue", 37),
        ("deposit", "lease_deposit", 54),
    ], total=346)
    assert request["sourcesAndUses"]["revenue"] == {
        "totalSalesRevenue": 309, "otherRevenue": 37, "leaseDeposit": 54,
        "forwardSaleProceeds": 0, "refinancingProceeds": 0,
    }


def test_explicit_zero_sales_do_not_revert_to_declared_total():
    request = _request([("unsold", "sales_revenue", 0)], total=999)
    assert request["sourcesAndUses"]["revenue"]["totalSalesRevenue"] == 0
    assert "total_sales_revenue_missing" not in request["mappingDiagnostics"]["warnings"]


@pytest.mark.parametrize("category,bucket", [
    ("sales_revenue", "totalSalesRevenue"), ("rental_revenue", "otherRevenue"),
    ("lease_deposit", "leaseDeposit"), ("forward_sale", "forwardSaleProceeds"),
    ("refinancing", "refinancingProceeds"),
])
def test_incomplete_components_are_unknown_instead_of_silent_partial_sum(category, bucket):
    request = _request([("known", category, 10), ("missing", category, None)])
    assert request["sourcesAndUses"]["revenue"][bucket] is None
    assert request["mappingDiagnostics"]["missingRevenueItems"] == [
        {"key": "missing", "category": category, "bucket": bucket},
    ]
    assert "revenue_line_items_incomplete" in request["mappingDiagnostics"]["warnings"]


def test_declared_sales_fallback_is_used_when_no_sales_line_items_exist():
    assert _request(total=321)["sourcesAndUses"]["revenue"]["totalSalesRevenue"] == 321
    assert _request([("rent", "rental_revenue", 7)], total=321)["sourcesAndUses"]["revenue"]["totalSalesRevenue"] == 321


def _captured_study():
    # Income and cost are intentionally on a different basis from the business
    # headline; deposits and PF are financing, never extra project revenue.
    study = {"project_id": "3", "project_name": "원본 계획", "metrics": {"total_revenue": 100, "total_cost": 80},
             "revenue_items": [{"key": "sales", "label": "sales", "category": "sales_revenue", "amount": 100}],
             "financing": [{"tranche_id": "pf", "name": "initial", "priority": "senior", "amount": 60}],
             "monthly_cash_flow": [
                 {"month_index": 0, "period": "2025-01", "cash_in": {"refund": 5}, "cash_out": {"build": 80},
                  "pf_draw": {"pf": 60}, "equity_contribution": {"equity": 20},
                  "other_financing_inflow": {"deposit": 10}, "net_cash_flow": 15, "cumulative_cash_flow": 15},
                 {"month_index": 1, "period": "2025-02", "cash_in": {"net_sale": 90}, "cash_out": {},
                  "loan_repayment": {"pf": 60}, "equity_recovery": {"equity": 20},
                  "net_cash_flow": 10, "cumulative_cash_flow": 25},
             ], "raw_import": {"profile": "sangbong-sale-feasibility", "sourceWorkbook": "source.xlsx",
                 "sourceDocument": {"originalFileHash": "a" * 64},
                 "cashFlowPeriodBasis": {"schemaVersion": "cash-flow-period-basis-v1", "kind": "calendar_monthly",
                     "periods": [{"sourcePeriodIndex": i, "label": date, "periodKind": "monthly"}
                                 for i, date in enumerate(("2025-01", "2025-02"))]},
                 "cashFlowReview": {"transactionMappingComplete": True, "calendarVerified": True, "periodControlsMatched": True,
                     "periodChecks": [{"sourcePeriodIndex": i, "passed": True, "cumulativePassed": True,
                         "sourceNetKrw": net, "sourceBalanceKrw": cumulative, "roundingBoundKrw": 0,
                         "cumulativeRoundingBoundKrw": 0} for i, (net, cumulative) in enumerate(((15, 15), (10, 25)))],
                     "sourceControls": [{"passed": False, "differenceKrwBeforeRounding": 1}]}}}
    for i, row in enumerate(study["monthly_cash_flow"]):
        row["source_locator"] = {"complete": True, "sheetName": "2. 캐쉬_분양률100%", "cell": f"{i}:transactions",
                                 "transactionRowPolicy": "sangbong-cash-flow-map-v1"}
    study["raw_import"]["sourceFinancialInputHash"] = captured_study_financial_binding(study)
    return study


def _registered_project(study=None):
    from use_cases.workbook_import_approval import feasibility_study_draft_hash
    study = study or _captured_study()
    draft_hash = feasibility_study_draft_hash(study)
    study["raw_import"]["candidateImport"] = {"importId": "import-3", "status": "candidate", "draftHash": draft_hash}
    return {"id": "3", "name": "운영 프로젝트", "feasibilityStudyV2Draft": study,
            "_meta": {"latestFeasibilityWorkbookCandidateId": "import-3", "feasibilityWorkbookCandidates": [
                {"importId": "import-3", "status": "candidate", "draftHash": draft_hash, "sourceDocumentHashes": ["a" * 64]}]},
            "source_documents": [{"documentType": "feasibility_workbook", "originalFileHash": "a" * 64,
                                  "feasibilityStudyV2DraftHash": draft_hash}]}


def test_source_plan_preserves_financing_and_business_basis_without_pricing_products():
    request = build_cash_flow_request_use_case(_registered_project())
    original = deepcopy(request)
    result = run_cash_flow_engine(request)
    assert request == original
    assert result["sourceBasis"] == "captured_workbook_cash_flow"
    assert result["analysisOnly"] is True and result["reportEligible"] is False
    assert result["summary"]["totalRevenue"] == 95
    assert result["summary"]["businessDeclaredTotals"]["total_revenue"] == 100
    assert result["summary"]["totalOtherFinancingInflow"] == 10
    assert result["summary"]["totalPfDraw"] == result["summary"]["totalPrincipalRepaid"] == 60
    assert result["summary"]["endingCash"] == 25
    assert result["summary"]["maxMinus"] == -75
    assert result["summary"]["requiredPfLimit"] is None
    assert result["summary"]["peakUnfinancedOperatingRequirement"] == 75
    assert result["monthlyCashFlow"][1]["equityRecovery"] == {"equity": 20}
    assert "source_declared_total_differs_from_monthly_source_cells" in result["scheduleProvenance"]["costSchedule"]["warnings"]


@pytest.mark.parametrize("section,key", [("sourcesAndUses", "revenue"), ("productMix", None), ("schedule", None)])
def test_source_plan_cannot_replay_after_mapped_financial_input_changes(section, key):
    request = build_cash_flow_run_request_from_feasibility_study(_captured_study())
    if section == "sourcesAndUses":
        request[section][key]["totalSalesRevenue"] += 1
    elif section == "productMix":
        request[section][0]["totalSalesRevenue"] = 101
    else:
        request[section]["completion"] = {"monthIndex": 12}
    with pytest.raises(ValueError, match="입력이 원본 현금흐름 이후 변경"):
        run_cash_flow_engine(request)


def test_source_plan_cannot_rebind_modified_study_before_request_mapping():
    study = _captured_study()
    study["financing"][0]["amount"] = 500
    request = build_cash_flow_run_request_from_feasibility_study(study)
    assert "capturedWorkbookCashFlow" not in request
    with pytest.raises(ValueError, match="원본 이후 변경된 입력"):
        run_cash_flow_engine(request)


def test_source_transaction_mutation_fails_arithmetic_and_cache_controls():
    request = build_cash_flow_run_request_from_feasibility_study(_captured_study())
    request["capturedWorkbookCashFlow"]["rows"][0]["cash_in"]["refund"] += 1
    with pytest.raises(ValueError, match="보관된 원본 거래"):
        run_cash_flow_engine(request)


@pytest.mark.parametrize("key,value", [
    ("originalFileHash", "b" * 64), ("businessDeclaredTotals", {"total_revenue": 999}),
    ("sourceControls", [{"passed": True}]), ("periodChecks", []),
])
def test_source_capture_content_is_bound_including_provenance_and_controls(key, value):
    request = build_cash_flow_run_request_from_feasibility_study(_captured_study())
    request["capturedWorkbookCashFlow"][key] = value
    with pytest.raises(ValueError, match="보관된 원본 거래"):
        run_cash_flow_engine(request)


def test_saved_general_sale_discount_only_scales_verified_housing_receipts(monkeypatch):
    from fastapi.testclient import TestClient

    from main import app
    from routers import projects
    from storage import upsert_calculation_run_record
    from use_cases.cash_flow_comparison import content_hash
    from use_cases.cash_flow_dependencies import financial_input_hash

    monkeypatch.setattr(projects, "verified_actor_id", lambda _: "synthetic-reviewer")
    client = TestClient(app)
    created = client.post("/projects/", json={"project": {"name": "Synthetic captured sale discount"}})
    pid = created.json()["id"]
    study = _captured_study()
    study["project_id"] = pid
    for row, column in zip(study["monthly_cash_flow"], ("J", "K"), strict=True):
        row["source_locator"]["cell"] = f"{column}115:{column}239"
    days = study["monthly_cash_flow"]
    days[0]["cash_in"] = {"row_132_환입금": 5}
    days[1]["cash_in"] = {"row_123_공동주택": 90}
    study["raw_import"]["sourceFinancialInputHash"] = captured_study_financial_binding(study)
    base = build_cash_flow_run_request_from_feasibility_study(study)
    assert "capturedWorkbookCashFlow" in base
    snapshot = run_cash_flow_engine(base)
    digest = financial_input_hash(base)
    cash_flow_id = "captured-sale-discount-anchor"
    saved = upsert_calculation_run_record(pid, {
        "calculationRunId": cash_flow_id, "engineKey": "cash_flow_engine", "financialInputHash": digest,
        "status": "completed", "inputSnapshot": {**base, "financialInputHash": digest}, "resultSnapshot": snapshot,
    })
    endpoint = f"/projects/{pid}/stress-test/run"
    payload = {"anchorCalculationRunId": cash_flow_id}
    try:
        assert client.post(endpoint, json={**payload, "totalRevenue": 1}).status_code == 422
        response = client.post(endpoint, json=payload)
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["parentCalculationRunId"] == cash_flow_id and result["financialInputHash"] == digest
        assert result["analysisOnly"] is True and result["reportEligible"] is False
        scenarios = result["scenarios"]
        assert [row["receiptReductionWon"] for row in scenarios] == [0, 9, 18]
        assert [row["endingCashWon"] for row in scenarios] == [25, 16, 7]
        assert [row["peakFundingNeedWon"] for row in scenarios] == [75, 75, 75]
        assert scenarios[1]["monthlyResults"][0]["netCashFlowBeforeAllFinancingWon"] == -75
        assert scenarios[1]["monthlyResults"][1]["sourceLocator"]["cell"] == "K123"
        assert all(row["exitThreshold"] == {"status": "unavailable", "reason": "confirmed_repayment_basis_required"}
                   for row in scenarios)
        assert client.get(f"/projects/{pid}/calculation-runs/{cash_flow_id}").json()["resultSnapshot"] == snapshot
        choices = client.get(f"/projects/{pid}/reports/calculation-bases").json()["records"]
        child = next(row for row in choices if row["calculationRunId"] == result["calculationRunId"])
        assert child["eligible"] and child["parentCalculationRunId"] == cash_flow_id
        choose = {key: child[key] for key in ("calculationRunId", "inputHash", "resultHash")}
        report = client.post(f"/projects/{pid}/reports/generate", json={
            "cashFlowBasis": {"calculationRunId": cash_flow_id, "inputHash": content_hash(saved["inputSnapshot"]),
                              "resultHash": content_hash(snapshot)},
            "calculationBases": {"discount_stress": choose},
        })
        assert report.status_code == 200, report.text
        section = report.json()["report"]["sections"]["discountStressSensitivity"]
        assert section["민감도 결과"][1]["수금 감소(원)"] == 9
        assert "대출 약정" in section["민감도 결과"][1]["최소 EXIT 상태"]

        from test_cashflow_workbook_edits import edit_file, upload
        from use_cases.cashflow_editable_export import editable_cashflow_inputs
        from use_cases.cashflow_workbook_edits import MONTHS, _monthly_layout

        edited_file = edit_file(saved, edits=[("summary", "B11", 11)])
        preview = upload(client, "preview", edited_file, project_id=pid)
        assert preview.status_code == 200, preview.text
        applied = upload(client, "apply", edited_file, preview.json()["previewHash"], project_id=pid)
        assert applied.status_code == 200, applied.text
        edited = applied.json()
        edited_stress = client.post(endpoint, json={"anchorCalculationRunId": edited["calculationRunId"]})
        assert edited_stress.status_code == 200, edited_stress.text
        edited_result = edited_stress.json()
        assert edited_result["parentCalculationRunId"] == edited["calculationRunId"]
        edited_saved = client.get(f"/projects/{pid}/calculation-runs/{edited['calculationRunId']}").json()
        assert edited_result["financialInputHash"] == edited_saved["financialInputHash"]
        assert [row["endingCashWon"] for row in edited_result["scenarios"]] == [36, 27, 18]
        assert [row["receiptReductionWon"] for row in edited_result["scenarios"]] == [0, 9, 18]
        child = next(row for row in client.get(f"/projects/{pid}/reports/calculation-bases").json()["records"]
                     if row["calculationRunId"] == edited_result["calculationRunId"])
        edited_report = client.post(f"/projects/{pid}/reports/generate", json={
            "cashFlowBasis": {"calculationRunId": edited_saved["calculationRunId"],
                              "inputHash": content_hash(edited_saved["inputSnapshot"]),
                              "resultHash": content_hash(edited_saved["resultSnapshot"])},
            "calculationBases": {"discount_stress": {key: child[key] for key in choose}},
        })
        assert edited_report.status_code == 200, edited_report.text
        edited_section = edited_report.json()["report"]["sections"]["discountStressSensitivity"]
        assert edited_section["기준 현금흐름 계산"] == edited_saved["calculationRunId"]
        assert edited_section["민감도 결과"][1]["기말 잔액(원)"] == 27
        row_index = next(index for index, (_, field, key, _) in enumerate(
            _monthly_layout(editable_cashflow_inputs(saved)), start=5)
            if field == "receiptsWon" and key and key.startswith("row_123_"))
        changed_income = edit_file(saved, edits=[(MONTHS, f"D{row_index}", 80)])
        preview = upload(client, "preview", changed_income, project_id=pid)
        assert preview.status_code == 200, preview.text
        applied = upload(client, "apply", changed_income, preview.json()["previewHash"], project_id=pid)
        assert applied.status_code == 200, applied.text
        unavailable = client.post(endpoint, json={"anchorCalculationRunId": applied.json()["calculationRunId"]})
        assert unavailable.status_code == 409
        assert unavailable.json()["detail"]["error"] == "captured_sale_discount_basis_unavailable"
    finally:
        assert client.delete(f"/projects/{pid}").status_code == 200


def test_incomplete_revenue_cannot_be_calculated_as_zero():
    request = _request([("sales", "sales_revenue", None)])
    with pytest.raises(ValueError, match="미확인 금액"):
        run_cash_flow_engine(request)


def test_external_payload_cannot_self_attest_captured_source():
    forged = build_cash_flow_run_request_from_feasibility_study(_captured_study())
    with pytest.raises(ValueError, match="서버에 등록된 동일 원본"):
        build_cash_flow_request_use_case({"id": "3"}, forged)


def test_exact_registered_server_request_may_be_replayed_as_candidate():
    project = _registered_project()
    request = build_cash_flow_request_use_case(project)
    assert build_cash_flow_request_use_case(project, deepcopy(request)) == request
    assert request["authorityStatus"] == "candidate" and request["reportEligible"] is False


@pytest.mark.parametrize("mutation", ["draft", "archive_hash", "registration", "source_draft_hash"])
def test_invalid_server_registration_does_not_fall_back_to_healthy_zero(mutation):
    project = _registered_project()
    if mutation == "draft":
        project["feasibilityStudyV2Draft"]["metrics"]["total_revenue"] = 900
    elif mutation == "archive_hash":
        project["source_documents"][0]["originalFileHash"] = "b" * 64
    elif mutation == "source_draft_hash":
        project["source_documents"][0]["feasibilityStudyV2DraftHash"] = "b" * 64
    else:
        project["_meta"]["feasibilityWorkbookCandidates"] = []
    with pytest.raises(ValueError, match="원본 후보의 등록 기록"):
        build_cash_flow_request_use_case(project)


def test_working_input_changes_do_not_reuse_older_registered_source_plan():
    project = _registered_project()
    original_request = build_cash_flow_request_use_case(project)
    project["feasibility_input"] = {"total_revenue": 200, "total_cost": 100}
    request = build_cash_flow_request_use_case(project)
    assert "capturedWorkbookCashFlow" not in request
    assert request["sourcesAndUses"]["revenue"]["totalSalesRevenue"] == 200
    with pytest.raises(ValueError, match="서버에 등록된 동일 원본"):
        build_cash_flow_request_use_case(project, original_request)



def _statutory_cost_workbook_snapshot(school_label="제세공과금 · 학교용지부담금"):
    from agents.sangbong_workbook_cash_flow import PROFILE_VERSION, SHEET_NAME

    study = _captured_study()
    first, second = study["monthly_cash_flow"]
    first["cash_out"] = {f"row_187_{school_label}": 13, "row_151_공사비 계": 67}
    second["cash_in"] = {f"row_187_{school_label}": 1, "net_sale": 89}
    basis = study["raw_import"]["cashFlowPeriodBasis"]
    basis["calendarStart"] = "2025-01"
    for column, period in zip(("J", "K"), basis["periods"], strict=True):
        period["sourceLocator"] = {"sheet": SHEET_NAME, "cell": f"{column}8"}
    review = study["raw_import"]["cashFlowReview"]
    review.update(schemaVersion=PROFILE_VERSION, sourceSheet=SHEET_NAME, variant="sale", sourceUnit="KRW_MILLION")
    review["rowDefinitions"] = [
        {"kind": "cash_out", "row": row, "label": label, "sourceCell": f"B{row}:G{row}",
         "declaredTotal": {"cell": f"G{row}", "rawValue": amount}}
        for row, label, amount in ((151, "공사비 계", 0.000067), (187, school_label, 0.000012), (191, "과밀부담금", 0))
    ]
    study["raw_import"]["sourceFinancialInputHash"] = captured_study_financial_binding(study)
    return build_cash_flow_run_request_from_feasibility_study(study), review


def test_captured_school_charge_displays_payment_and_reversal_at_exact_source_cells():
    from use_cases.statutory_cost_selection import captured_statutory_cost_reconciliation

    request, source_review = _statutory_cost_workbook_snapshot()
    original = deepcopy((request, source_review))
    reconciliation = captured_statutory_cost_reconciliation(request, source_review)
    assert (request, source_review) == original
    assert reconciliation["analysisOnly"] is True and reconciliation["reportEligible"] is False
    assert reconciliation["calendarBaseMonth"] == "2025-01" and reconciliation["periodCount"] == 2
    items = {item["key"]: item for item in reconciliation["items"]}
    school_charge, = items["school_site_charge"]["rows"]
    assert items["school_site_charge"]["status"] == "scheduled"
    assert school_charge["declaredTotalKrw"] == school_charge["netScheduledKrw"] == 12
    assert school_charge["scheduledPaymentKrw"] == 13 and school_charge["scheduledRefundKrw"] == 1
    assert school_charge["declaredTotalLocator"]["cell"] == "G187"
    assert school_charge["reconciliationStatus"] == "matched"
    assert [(transaction["calendarMonth"], transaction["kind"], transaction["sourceLocator"]["cell"])
            for transaction in school_charge["transactions"]] == [
        ("2025-01", "scheduled_payment", "J187"), ("2025-02", "scheduled_refund", "K187"),
    ]
    assert items["overcrowding_charge"]["status"] == "no_scheduled_payment"
    assert items["overcrowding_charge"]["rows"][0]["declaredTotalKrw"] == 0
    assert len(items["overcrowding_charge"]["rows"][0]["transactions"]) == 0
    assert items["building_artwork"]["status"] == "not_identified"


def test_captured_bundled_charge_keeps_proof_without_assigning_a_standalone_amount():
    from use_cases.statutory_cost_selection import captured_statutory_cost_reconciliation

    request, source_review = _statutory_cost_workbook_snapshot("제세공과금 · 학교용지부담금 포함 기타부담금")
    result = captured_statutory_cost_reconciliation(request, source_review, replay_result=run_cash_flow_engine(request))
    school = next(item for item in result["items"] if item["key"] == "school_site_charge")
    assert school["status"] == "bundled_or_ambiguous"
    assert school["rows"][0]["scheduledPaymentKrw"] == 13


def test_malformed_or_mutated_capture_never_produces_a_cost_reconciliation():
    from use_cases.statutory_cost_selection import captured_statutory_cost_reconciliation

    request, source_review = _statutory_cost_workbook_snapshot()
    assert captured_statutory_cost_reconciliation(request, {**source_review, "rowDefinitions": [{}]}) is None
    request["capturedWorkbookCashFlow"]["rows"][0]["cash_out"]["row_151_공사비 계"] += 1
    assert captured_statutory_cost_reconciliation(request, source_review) is None


def test_captured_statutory_split_notice_moves_costs_without_rebuilding_source_financing():
    from agents.sangbong_workbook_cash_flow import SHEET_NAME
    from use_cases.cash_flow_dependencies import financial_input_hash
    from use_cases.statutory_cost_selection import (
        StatutoryCostBasisConflict, StatutoryCostSelection, replaceable_statutory_costs, review_statutory_cost_cash_flow,
    )

    study = _captured_study()
    first, second = study["monthly_cash_flow"]
    first["cash_out"] = {"row_187_학교용지부담금": 13, "row_151_공사비": 67}
    second["cash_out"] = {"row_187_학교용지부담금": 4}
    second["cash_in"]["net_sale"] += 4
    for row, column in zip((first, second), ("J", "K"), strict=True):
        row["source_locator"].update(sheetName=SHEET_NAME, sourceDateCell=f"{column}8", sourceDocument="원본.xlsx")
    study["raw_import"]["sourceFinancialInputHash"] = captured_study_financial_binding(study)
    project = _registered_project(study)
    request = build_cash_flow_request_use_case(project)
    before = run_cash_flow_engine(request)
    digest = financial_input_hash(request)
    baseline = {"calculationRunId": "base", "engineKey": "cash_flow_engine", "status": "completed",
                "financialInputHash": digest, "inputSnapshot": {**request, "financialInputHash": digest}}
    rows = replaceable_statutory_costs(request, 1)["school_site_charge"]
    assert [(row["previousMonthIndex"], row["sourceLocator"]["location"]) for row in rows] == [
        (0, f"{SHEET_NAME}!J187"), (1, f"{SHEET_NAME}!K187"),
    ]
    archive_id = "b" * 64
    payload = {
        "baseCalculationRunId": "base", "expectedFinancialInputHash": digest,
        "items": [{
            "key": "school_site_charge", "amountKrw": 24, "amountKind": "notified", "inclusion": "replace_existing",
            "archiveId": archive_id, "location": "고지 총액 1쪽", "reason": "원본 비용을 확인된 고지액으로 변경",
            "replaceExistingSchedule": [{
                "sourceRowIndex": row["sourceRowIndex"], "expectedAmountKrw": row["previousAmountKrw"],
                "expectedMonthIndex": row["previousMonthIndex"],
            } for row in rows],
            "noticeSchedule": {"issuedOn": "2025-01-02", "installments": [
                {"amountKrw": 9, "dueOn": "2025-01-25", "location": "1쪽 1회"},
                {"amountKrw": 15, "dueOn": "2025-02-10", "location": "1쪽 2회"},
            ]},
        }],
    }
    sources = {archive_id: {"archiveId": archive_id, "fileName": "고지서.pdf"}}
    partial = deepcopy(payload)
    partial["items"][0]["replaceExistingSchedule"].pop()
    with pytest.raises(StatutoryCostBasisConflict, match="행 전체"):
        review_statutory_cost_cash_flow(project, baseline, StatutoryCostSelection.model_validate(partial), sources)
    pristine = deepcopy(baseline)
    changed = review_statutory_cost_cash_flow(project, baseline, StatutoryCostSelection.model_validate(payload), sources)
    assert baseline == pristine
    assert changed["capturedWorkbookCashFlow"] == request["capturedWorkbookCashFlow"]
    after = run_cash_flow_engine(changed)
    assert after["analysisOnly"] and after["reportEligible"] is False
    assert after["summary"]["totalProjectCost"] == before["summary"]["totalProjectCost"] + 7
    assert after["summary"]["endingCash"] == before["summary"]["endingCash"] - 7
    assert [row["cashOut"]["totalCashOut"] for row in after["monthlyCashFlow"]] == [76, 15]
    assert [row["endingCash"] for row in after["monthlyCashFlow"]] == [19, 18]
    assert [row["loanRepayment"] for row in after["monthlyCashFlow"]] == [
        row["loanRepayment"] for row in before["monthlyCashFlow"]
    ]
    item = changed["statutoryCostSelection"]["items"][0]
    assert item["replacement"]["deltaKrw"] == 7
    assert [row["sourceLocator"]["location"] for row in item["noticeSchedule"]["installments"]] == ["1쪽 1회", "1쪽 2회"]


def test_editable_cashflow_reconciles_captured_financing_and_rejects_mixed_basis():
    from use_cases.cashflow_editable_export import editable_cashflow_inputs

    request = build_cash_flow_request_use_case(_registered_project())
    result = run_cash_flow_engine(request)
    run = {"inputSnapshot": request, "resultSnapshot": result}
    editable = editable_cashflow_inputs(run)
    assert editable["capturedWorkbook"] is True
    assert editable["archivedPlan"]["declaredRevenueWon"] == 100
    assert editable["archivedPlan"]["declaredCostWon"] == 80
    assert editable["openingWon"] == 0
    assert editable["periods"][0]["loanDrawWon"] == 60
    assert editable["periods"][0]["otherFundingInWon"] == 30
    assert editable["periods"][0]["financeCostWon"] is None
    assert editable["periods"][0]["preFundingWon"] == -75
    assert editable["periods"][1]["principalWon"] == 60
    assert editable["periods"][1]["otherFundingOutWon"] == 20
    assert editable["periods"][1]["closingWon"] == 25

    first, second = result["monthlyCashFlow"]
    first["cashOut"]["sourceBreakdown"] = {"row_151_공사비": 70, "row_187_학교용지부담금": 10}
    first["cashIn"]["salesCollection"] = {"row_163_세액 환급": 5}
    second["cashIn"]["salesCollection"] = {"row_123_공동주택": 85, "row_124_옵션": 5}
    editable = editable_cashflow_inputs(run)
    assert editable["archivedSource"]["fileHash"] == request["capturedWorkbookCashFlow"]["originalFileHash"]
    assert [(row["sourceRow"], row["amountsWon"]) for row in editable["costBreakdown"]] == [(151, [70, 0]), (187, [10, 0])]
    assert [(row["label"], row["amountsWon"]) for row in editable["receiptBreakdown"]] == [("공동주택", [0, 85]), ("옵션", [0, 5]), ("세액 환급", [5, 0])]
    first["cashOut"]["sourceBreakdown"]["row_151_공사비"] -= 1
    assert "costBreakdown" not in editable_cashflow_inputs(run)

    result["monthlyCashFlow"][1]["endingCash"] += 1
    with pytest.raises(ValueError, match="editable_cashflow_reconciliation_failed"):
        editable_cashflow_inputs(run)



def test_archival_approved_sale_review_preserves_non_housing_cash_and_composes_statutory_notice():
    from use_cases.approved_sale_price_adoption import (
        ApprovedSalePriceAdoption, approved_sale_price_basis, review_approved_sale_price_cash_flow,
        verify_approved_sale_price_reconciliation,
    )
    from use_cases.cash_flow_dependencies import financial_input_hash

    study = _captured_study()
    study["product_mix"] = [
        {"key": f"source_product_{index}", "product_name": f"주택 {index}", "asset_type": "apartment",
         "unit_count": 2, "contract_area_sqm": 100 + index, "revenue": 10}
        for index in range(25, 30)
    ]
    study["monthly_cash_flow"][1]["cash_in"] = {"row_123_공동주택": 50, "row_124_옵션": 10, "row_130_상가": 30}
    study["monthly_cash_flow"][0]["cash_out"] = {"row_187_학교용지부담금": 20, "build": 60}
    study["raw_import"]["sourceFinancialInputHash"] = captured_study_financial_binding(study)
    project = _registered_project(study)
    baseline = build_cash_flow_request_use_case(project)
    result = run_cash_flow_engine(baseline)
    academic_notice = {
        "sourceFileHash": "a" * 64, "netChangeKrw": 5,
        "removals": [{"monthIndex": 0, "transactionKey": "row_187_학교용지부담금", "amountKrw": 20}],
        "insertions": [{"monthIndex": 1, "otherCost": 25, "sourceBreakdown": {"학교용지부담금": 25}}],
    }
    baseline["statutoryCostSelection"] = {"capturedWorkbookOverlay": academic_notice}
    result_with_notice = run_cash_flow_engine(baseline)
    digest = financial_input_hash(baseline)
    record = {"engineKey": "cash_flow_engine", "status": "completed", "calculationRunId": "source-with-notice",
              "inputSnapshot": {**baseline, "financialInputHash": digest}, "resultSnapshot": result_with_notice,
              "financialInputHash": digest}
    basis, reason = approved_sale_price_basis(record)
    assert reason is None and basis["basisKind"] == "captured_workbook"
    assert basis["baselineHousingReceiptsKrw"] == 50
    price_archive, plan_archive = "b" * 64, "c" * 64
    docs = {entry: {"archiveId": entry, "fileName": name}
            for entry, name in ((price_archive, "공급승인 원본.pdf"), (plan_archive, "수금계획.xlsx"))}
    products = [
        {"productId": item["productId"], "housingType": f"공급 {i}형", "unitCount": item["unitCount"],
         "contractAreaPy": item["contractAreaPy"], "approvedUnitPriceKrw": 7,
         "priceEvidence": {"archiveId": price_archive, "location": f"p.{i + 1}"},
         "collectionEvidence": {"archiveId": plan_archive, "location": f"A{i + 1}"},
         "collections": [{"monthIndex": 0, "contractKrw": 4, "interimKrw": 0, "balanceKrw": 0},
                         {"monthIndex": 1, "contractKrw": 0, "interimKrw": 5, "balanceKrw": 5}]}
        for i, item in enumerate(basis["products"])
    ]
    payload = {"baseCalculationRunId": "source-with-notice", "expectedFinancialInputHash": digest,
               "confirmedApprovedEvidence": True, "products": products}
    selection = ApprovedSalePriceAdoption.model_validate(payload)
    reviewed = review_approved_sale_price_cash_flow(project, record, selection, docs)
    stored = run_cash_flow_engine(reviewed)
    verify_approved_sale_price_reconciliation(reviewed, stored, record)
    assert baseline["capturedWorkbookCashFlow"] == reviewed["capturedWorkbookCashFlow"]
    assert baseline["statutoryCostSelection"] == reviewed["statutoryCostSelection"]
    assert stored["analysisOnly"] is True and stored["reportEligible"] is False
    assert stored["summary"]["totalRevenue"] == 115
    assert stored["summary"]["totalProjectCost"] == 85
    assert stored["summary"]["endingCash"] == 40
    assert stored["summary"]["totalPfDraw"] == result["summary"]["totalPfDraw"]
    cash = stored["monthlyCashFlow"][1]["cashIn"]["salesCollection"]
    assert "row_123_공동주택" not in cash and cash["row_124_옵션"] == 10 and cash["row_130_상가"] == 30
    assert cash["reviewed_housing:source_product_25:interim"] == 5
    assert len(stored["monthlyCashFlow"]) == len(result["monthlyCashFlow"])

    wrong = deepcopy(payload)
    wrong["products"][0]["priceEvidence"]["archiveId"] = "a" * 64
    with pytest.raises(ValueError, match="주택형별 승인·수금 원본"):
        review_approved_sale_price_cash_flow(project, record, ApprovedSalePriceAdoption.model_validate(wrong), docs)
