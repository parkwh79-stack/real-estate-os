from copy import deepcopy
import json

import pytest

from agents.ai_connection import AIExtractionResult
from agents.cash_flow_engine import run_cash_flow_engine
from use_cases.ai_feasibility_model_review import ai_review_context, review_feasibility_model
from use_cases.cash_flow import build_cash_flow_request_use_case
from use_cases.cash_flow_dependencies import financial_input_hash

from test_sangbong_cash_flow_revenue import _registered_project


@pytest.fixture
def archived_run():
    request = build_cash_flow_request_use_case(_registered_project())
    digest = financial_input_hash(request)
    return {
        "calculationRunId": "calc:confidential-anchor",
        "projectId": "project-private",
        "tenantId": "tenant-private",
        "status": "completed",
        "engineKey": "cash_flow_engine",
        "financialInputHash": digest,
        "inputSnapshot": {**request, "financialInputHash": digest},
        "resultSnapshot": run_cash_flow_engine(request),
    }


@pytest.fixture
def local_context(monkeypatch):
    monkeypatch.setenv("REALYTICS_LLM_BASE_URL", "http://127.0.0.1:11434/v1")
    return ai_review_context(user_id="caller", tenant_id="tenant-private", project_id="project-private",
                             calculation_run_id="calc:confidential-anchor")


def test_saved_plan_keeps_cash_and_declared_business_basis_separate(archived_run):
    original = deepcopy(archived_run)
    result = review_feasibility_model(archived_run)
    assert result["calculationRunId"] == archived_run["calculationRunId"]
    assert result["financialInputHash"] == archived_run["financialInputHash"]
    assert result["basis"]["sourceBasis"] == "captured_workbook_cash_flow"
    assert result["basis"]["periodCount"] == 2
    assert result["summary"] == {
        "status": "reconciled",
        "totalReceiptsWon": 95, "totalPaymentsWon": 80,
        "totalPfDrawWon": 60, "totalPrincipalRepaidWon": 60,
        "endingCashWon": 25, "firstFundedDeficitPeriod": None,
        "peakFundingNeedWon": 75, "peakFundingPeriod": "2025-01",
    }
    findings = {row["id"]: row for row in result["findings"]}
    archived_evidence = findings["archived_plan"]["evidence"]
    assert [row["value"] for row in archived_evidence] == [100, 80, 95, 80]
    assert findings["peak_funding_need"]["evidence"][0]["sourceLocator"]["cell"] == "0:transactions"
    assert findings["source_controls"]["evidence"][1]["value"] == 1
    assert "dated_financing" in [row["id"] for row in result["nextModels"]]
    assert result["mode"] == "deterministic" and result["aiStatus"] == "not_requested"
    assert result["analysisOnly"] is True and result["reportEligible"] is False
    assert archived_run == original


def test_bad_period_rollforward_disables_numeric_summary(archived_run):
    archived_run["resultSnapshot"]["monthlyCashFlow"][1]["endingCash"] += 1
    result = review_feasibility_model(archived_run)
    assert result["summary"] == {"status": "reconciliation_required"}
    assert result["findings"][0]["id"] == "cash_flow_reconciliation"


def test_completed_engine_and_exact_saved_input_hash_required(archived_run):
    invalid = deepcopy(archived_run)
    invalid["inputSnapshot"]["currency"] = "USD"
    with pytest.raises(ValueError):
        review_feasibility_model(invalid)
    invalid = deepcopy(archived_run)
    invalid["inputSnapshot"]["sourceMetadata"]["reportEligible"] = True
    with pytest.raises(ValueError):
        review_feasibility_model(invalid)
    with pytest.raises(ValueError):
        review_feasibility_model({**archived_run, "engineKey": "discount_stress"})


def test_local_ai_only_reranks_fixed_findings_without_project_payload(archived_run, local_context, monkeypatch):
    original = review_feasibility_model(archived_run)
    calls = []

    def order(_self, prompt, *, system, ai_context):
        assert all(term not in prompt for term in ("tenant-private", "project-private", "confidential-anchor",
                                                  "2025-", "source.xlsx", "KRW", "75", "transactions"))
        assert ai_context["local_only"] is True
        assert ai_context["max_cost_usd"] == 0
        assert "openai" in ai_context["prohibited_providers"] and "local" not in ai_context["prohibited_providers"]
        payload = json.loads(prompt)
        assert all(row.keys() == {"id", "severity"} for row in payload)
        calls.append(prompt)
        return AIExtractionResult(data={"findingIds": [row["id"] for row in reversed(payload)]}, meta={})

    monkeypatch.setattr("agents.ai_connection.AIConnection.extract_json", order)
    result = review_feasibility_model(archived_run, ai_context=local_context)
    assert len(calls) == 1
    assert result["mode"] == "local_ai" and result["aiStatus"] == "used"
    assert result["findings"] == list(reversed(original["findings"]))
    assert result["summary"] == original["summary"]
    assert result["basis"] == original["basis"]
    assert result["nextModels"] == original["nextModels"]
    assert not result["reportEligible"]


@pytest.mark.parametrize("response", [{"findingIds": "invalid"}, {"findingIds": [{}]},
                                      {"findingIds": ["invented"]}])
def test_invalid_ai_json_leaves_deterministic_findings(archived_run, local_context, monkeypatch, response):
    monkeypatch.setattr("agents.ai_connection.AIConnection.extract_json",
                        lambda *_args, **_kwargs: AIExtractionResult(data=response, meta={}))
    result = review_feasibility_model(archived_run, ai_context=local_context)
    assert result["mode"] == "deterministic" and result["aiStatus"] == "invalid_output"
    assert result["findings"] == review_feasibility_model(archived_run)["findings"]


def test_ai_order_never_lowers_critical_findings(archived_run, local_context, monkeypatch):
    archived_run["resultSnapshot"]["summary"]["endingCash"] += 1
    original = review_feasibility_model(archived_run)
    assert original["findings"][0]["id"] == "summary_cash_balance"
    assert original["summary"]["status"] == "reconciliation_required"
    monkeypatch.setattr(
        "agents.ai_connection.AIConnection.extract_json",
        lambda *_args, **_kwargs: AIExtractionResult(
            data={"findingIds": [row["id"] for row in reversed(original["findings"])]}, meta={},
        ),
    )
    result = review_feasibility_model(archived_run, ai_context=local_context)
    assert result["findings"] == original["findings"]
    assert result["aiStatus"] == "invalid_output"


def test_remote_or_unconfigured_ai_is_never_contacted(archived_run, monkeypatch):
    def reject(*args, **kwargs):
        pytest.fail("AI connection must not be consulted")

    monkeypatch.delenv("REALYTICS_LLM_BASE_URL", raising=False)
    monkeypatch.setattr("agents.ai_connection.AIConnection.extract_json", reject)
    context = ai_review_context(user_id="caller", tenant_id="tenant-private", project_id="project-private",
                                calculation_run_id="calc:confidential-anchor")
    assert review_feasibility_model(archived_run, ai_context=context)["aiStatus"] == "local_unavailable"
    cloud_context = {"provider": "openai", "is_local": False, "direct_model_call": True, "base_url": "https://example.org"}
    assert review_feasibility_model(archived_run, ai_context=cloud_context)["aiStatus"] == "local_unavailable"
