"""The formal review accepts one immutable, approved calendar calculation."""

from copy import deepcopy

import pytest

from agents.cash_flow_engine import run_cash_flow_engine
from agents.orchestration_agent import OrchestrationAgent
from core.calculations import calculate_pf_metrics
from db.repositories.report_repository import ReportPublicationConflict
from schemas.orchestration import PF_REVIEW_STEPS
from test_consensus_agent_reexecution import _OPTIONS, _source
from use_cases.approved_workbook_authority import GOVERNED_WORKBOOK_CORE_FIELDS
from use_cases.cash_flow_dependencies import financial_input_hash
from use_cases.formal_pf_cash_flow import (
    FORMAL_PF_CASH_FLOW_BASIS_KEY, FORMAL_PF_INTEGRATED_STATEMENT_KEY,
    approved_cash_flow_basis,
    cash_flow_choice,
    freeze_formal_cash_flow_basis,
)
from use_cases.integrated_feasibility_statement import build_integrated_feasibility_statement
from use_cases.report_pdf_publication import check_report_run_lineage


@pytest.fixture
def selected_calculation():
    project = _source()
    project_id = project["project"]["id"]
    source = {"sheetName": "현금흐름", "cell": "K12"}
    project["canonicalFeasibilityStudyV2"] = {
        "project_id": project_id,
        "project_name": project["project"]["name"],
        "asset_type": "apartment",
        "metrics": {"total_revenue": 1000, "total_cost": 900},
        "product_mix": [
            {"key": "84m2", "asset_type": "apartment", "product_name": "84m2", "unit_count": 10, "revenue": 1000},
        ],
        "cost_items": [
            {"key": "land", "label": "토지비", "category": "land", "amount": 200},
            {"key": "construction", "label": "공사비", "category": "construction", "amount": 500},
            {"key": "finance", "label": "금융비용", "category": "finance", "amount": 100},
            {"key": "school", "label": "학교용지부담금", "category": "other", "amount": 100},
        ],
        "financing": [{"tranche_id": "senior", "name": "Senior", "priority": "senior", "amount": 800,
                       "interest_rate": 0.05, "fee_rate": 0.01, "term_months": 2}],
        "monthly_cash_flow": [
            {"month_index": 0, "period": "M0", "cash_out": {"land_cost": 200}, "source_locator": source},
            {"month_index": 1, "period": "M1", "cash_out": {"construction_cost": 500, "학교용지부담금": 100}, "source_locator": source},
            {"month_index": 2, "period": "M2", "cash_out": {"financial_cost": 100}, "source_locator": source},
        ],
        "schedule": [
            {"key": "construction_start", "label": "착공", "planned_date": "2027-01-01", "month_index": 0},
            {"key": "completion", "label": "준공", "planned_date": "2027-03-01", "month_index": 2},
        ],
        "input_references": {"approved_input_snapshot_id": "approved-snapshot", "approved_input_snapshot_hash": "a" * 64},
        "raw_import": {
            "canonicalStatus": "approved",
            "parserV2Bridge": {
                "status": "approved", "approvedInputSnapshotId": "approved-snapshot",
                "approvedInputSnapshotHash": "a" * 64, "approvedFields": list(GOVERNED_WORKBOOK_CORE_FIELDS),
            },
            "collectionAllocationSourceLocator": source,
            "collectionAllocationRules": [{"allSalesProceedsToRepayment": 0.25}],
            "productMonthlySalesRateScenarios": [{"products": [{
                "productType": "84m2", "assetType": "apartment", "productName": "84m2", "provenance": source,
                "collectionSteps": [
                    {"stage": "contract", "monthlyCollectionAmounts": [200, 0, 0]},
                    {"stage": "interim", "monthlyCollectionAmounts": [0, 600, 0]},
                    {"stage": "balance", "monthlyCollectionAmounts": [0, 0, 200]},
                ],
            }]}],
        },
    }
    request = approved_cash_flow_basis(project)
    assert request
    digest = financial_input_hash(request)
    record = {
        "projectId": project_id, "tenantId": _OPTIONS["tenantId"], "calculationRunId": "approved-cf-run",
        "status": "completed", "engineKey": "cash_flow_engine", "financialInputHash": digest,
        "inputSnapshot": {**request, "financialInputHash": digest},
        "resultSnapshot": run_cash_flow_engine(request),
        "inputDigest": {"capturePolicy": "effective_request_v1"},
    }
    choice = cash_flow_choice(record, request)
    assert choice["eligible"], choice
    selection = {key: choice[key] for key in ("calculationRunId", "inputHash", "resultHash")}
    return project, request, record, selection


def test_rejects_unapproved_scenarios_stale_hashes_and_cross_tenant(selected_calculation):
    project, request, record, selection = selected_calculation
    scope = {"project_id": project["project"]["id"], "tenant_id": _OPTIONS["tenantId"]}
    altered = deepcopy(record)
    altered["resultSnapshot"]["analysisOnly"] = True
    assert not cash_flow_choice(altered, request)["eligible"]
    with pytest.raises(ValueError, match="분석용"):
        freeze_formal_cash_flow_basis(project, altered, selection, **scope)
    with pytest.raises(ValueError, match="검증값"):
        freeze_formal_cash_flow_basis(project, record, {**selection, "resultHash": "b" * 64}, **scope)
    with pytest.raises(LookupError):
        freeze_formal_cash_flow_basis(project, record, selection, **{**scope, "tenant_id": "another-tenant"})
    no_approval = deepcopy(project)
    no_approval.pop("canonicalFeasibilityStudyV2")
    with pytest.raises(ValueError, match="승인된 사업수지"):
        freeze_formal_cash_flow_basis(no_approval, record, selection, **scope)


def test_formal_pf_route_only_loads_tenant_scoped_records(selected_calculation, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from routers import projects

    project, _, record, selection = selected_calculation
    identity = {
        "authenticated": True, "role": "analyst",
        "user": {"userId": _OPTIONS["userId"], "tenantId": _OPTIONS["tenantId"]},
    }
    source_calls = []
    monkeypatch.setattr(projects, "storage_backend", lambda: "postgres")
    monkeypatch.setattr(projects, "authoritative_project", lambda *_: project)
    monkeypatch.setattr(projects, "authorize_request", lambda *_: identity)
    monkeypatch.setattr(projects, "enforce_project_tenant_scope", lambda *_: None)
    monkeypatch.setattr(projects, "_project_tenant_id", lambda _: _OPTIONS["tenantId"])
    monkeypatch.setattr(projects, "tenant_id_from_request", lambda _: _OPTIONS["tenantId"])
    monkeypatch.setattr(projects, "_hydrated_project_source", lambda *_: project)
    monkeypatch.setattr(projects, "orchestration_repository", lambda *_: object())

    def list_records(project_id, *, tenant_id, calculation_run_id=None, **_kwargs):
        assert project_id == project["project"]["id"] and tenant_id == _OPTIONS["tenantId"]
        return [record] if calculation_run_id in (None, record["calculationRunId"]) else []

    def capture(_repository, _project_id, source, _options):
        source_calls.append(source[FORMAL_PF_CASH_FLOW_BASIS_KEY])
        return {"status": "completed"}

    monkeypatch.setattr(projects, "list_calculation_run_records", list_records)
    monkeypatch.setattr(projects, "run_and_save_pf_review_use_case", capture)
    app = FastAPI()
    app.include_router(projects.router)
    endpoint = "/projects/" + project["project"]["id"] + "/orchestrations/pf-review"
    client = TestClient(app)
    listed = client.get(f"{endpoint}/cash-flow-bases")
    assert listed.status_code == 200 and listed.headers["Cache-Control"] == "private, no-store"
    choice = listed.json()["choices"][0]
    assert choice["eligible"] is True and choice["inputHash"] == selection["inputHash"]
    assert client.post(endpoint, json={"cashFlowBasis": {**selection, "calculationRunId": "unknown"}}).status_code == 404
    assert client.post(endpoint, json={"cashFlowBasis": {**selection, "resultHash": "f" * 64}}).status_code == 409
    assert not source_calls
    assert client.post(endpoint, json={"cashFlowBasis": selection}).status_code == 200
    assert source_calls[0]["effectiveInputHash"] == record["financialInputHash"]
    assert FORMAL_PF_CASH_FLOW_BASIS_KEY not in project


def test_formal_review_recalculates_and_exports_on_one_basis(selected_calculation, monkeypatch):
    project, request, record, selection = selected_calculation
    from use_cases import legal_intelligence

    monkeypatch.setattr(legal_intelligence, "resolve_project_legal_context", lambda *_args, **_kwargs: {})
    basis = freeze_formal_cash_flow_basis(
        project, record, selection, project_id=project["project"]["id"], tenant_id=_OPTIONS["tenantId"],
    )
    project[FORMAL_PF_CASH_FLOW_BASIS_KEY] = basis
    statement = build_integrated_feasibility_statement(record)
    assert statement is not None
    assert statement["financialInputHash"] == basis["effectiveInputHash"]
    project[FORMAL_PF_INTEGRATED_STATEMENT_KEY] = statement
    run = OrchestrationAgent().run_pf_review(project["project"]["id"], project, _OPTIONS)
    assert not run["errors"], run["errors"]
    assert len(run["steps"]) == len(PF_REVIEW_STEPS)
    artifacts = run["artifacts"]
    assert artifacts["formalCashFlowBasis"] == basis
    assert artifacts["cashFlowRunRequest"] == request
    assert artifacts["cashFlowRunResult"] == record["resultSnapshot"]
    assert artifacts["feasibility"]["total_revenue"] == 1000
    assert artifacts["feasibility"]["total_cost"] == 900
    expected_pf = calculate_pf_metrics({
        "tranches": request["pfStructure"], "total_revenue": 1000, "total_cost": 900, "finance_cost": 100,
    })
    assert artifacts["pfStructure"]["metrics"]["ltv"] == expected_pf["metrics"]["ltv"]
    assert artifacts["scenarioEngineReadiness"]["executed"] is True
    assert artifacts["returnMetrics"]["sourceBasis"] == "selected_calendar_cash_flow"
    assert artifacts["returnMetrics"]["metrics"]["equityMultiple"]["value"] is None
    # Working totals deliberately differ. A verified link does not approve them.
    assert artifacts["cashFlowBasisReview"]["status"] == "blocking"
    assert artifacts["approvalReadinessGate"]["pass"] is False
    blocker_codes = {row["code"] for row in artifacts["approvalReadinessGate"]["blockers"]}
    assert "LEGAL_EVIDENCE_TRUSTED" in blocker_codes
    assert "FORMAL_CASH_FLOW_BASIS_BOUND" not in blocker_codes

    from use_cases.report_pdf_publication import readiness_with_pdf_proof

    # Even successful PDF checks do not qualify a new unbound review. Reading
    # older saved reports retains its previous semantics.
    unbound = deepcopy(run)
    unbound["artifacts"].pop("formalCashFlowBasis")
    pdf_proof = {"pageCount": 1, "baselineId": "layout", "pdfSha256": "a" * 64, "exportId": "export"}
    result = readiness_with_pdf_proof(unbound, pdf_proof)
    assert "FORMAL_CASH_FLOW_BASIS_BOUND" in {row["code"] for row in result["blockers"]}
    unbound["artifacts"].pop("formalCashFlowBasisRequired")
    legacy_result = readiness_with_pdf_proof(unbound, pdf_proof)
    assert "FORMAL_CASH_FLOW_BASIS_BOUND" not in {row["code"] for row in legacy_result["blockers"]}

    run["artifacts"]["reportRecord"] = {"report_id": "pf-report", "version": 1}
    stored_report = {
        **run["artifacts"]["phase11Report"], "report_id": "pf-report", "version": 1, "run_id": run["run_id"],
    }
    assert stored_report["report"]["sections"]["summaryCashFlow"]["calculationRunId"] == record["calculationRunId"]
    assert artifacts["integratedFeasibilityStatement"] == statement
    assert stored_report["report"]["integratedFeasibilityStatement"] == statement
    assert "통합 사업수지" in stored_report["report_markdown"]
    stress = stored_report["report"]["sections"]["discountStressSensitivity"]
    assert stress["기준 현금흐름 계산"] == record["calculationRunId"]
    assert stress["민감도 결과"][0]["최소 EXIT 분양률(소수)"] == pytest.approx(0.9)
    assert stress["민감도 결과"][2]["가정 분양률(소수)"] == 0.6
    assert "할인 민감도와 최소 EXIT 분양률" in stored_report["report_markdown"]
    check_report_run_lineage(stored_report, run)
    changed_run = deepcopy(run)
    changed_report = {**stored_report, **changed_run["artifacts"]["phase11Report"]}
    changed_report["report"]["integratedFeasibilityStatement"]["sections"][0]["total"]["amountWon"] = 1
    with pytest.raises(ReportPublicationConflict, match="통합 사업수지"):
        check_report_run_lineage(changed_report, changed_run)
    # Even matching copies of a changed PDF source cannot hide a cash-flow mismatch.
    stored_report["report"]["sections"]["summaryCashFlow"]["rows"][0]["endingCash"] += 1
    with pytest.raises(ReportPublicationConflict, match="현금흐름"):
        check_report_run_lineage(stored_report, run)
