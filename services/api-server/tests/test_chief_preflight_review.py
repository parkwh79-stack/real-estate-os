from copy import deepcopy

import pytest

from agents.ai_connection import AIConnection
from agents.legal_review_agent import LegalReviewAgent
from use_cases import chief_preflight_review as review

PNU = "1111010100100010000"


def project():
    return {
        "project": {"id": "deal", "type": "apartment", "name": "부분 검토"},
        "source_documents": [{"archiveId": "source-1", "originalFileName": "사업수지.xlsx", "documentType": "feasibility"}],
        "land": {"pnu": PNU, "area_sqm": 1000},
        "landEvidence": {"records": [{"pnu": PNU, "evidenceType": "cadastral", "sourcePnuVerified": True}]},
        "feasibility_input": {"total_revenue": 100_000_000, "total_cost": 70_000_000, "construction_cost": 40_000_000},
        "schedule": {"construction_months": 12},
        "pf_structure": [{"amount": 30_000_000, "interest_rate": 0.05}],
    }


def offline(source, **kwargs):
    return review.run_chief_preflight_review("deal", source, allow_public_lookups=False, **kwargs)


def record_pods(monkeypatch):
    called = []
    execute = review._execute_agents

    def wrapper(project_id, pod_key, source, **kwargs):
        called.append(pod_key)
        return execute(project_id, pod_key, source, **kwargs)

    monkeypatch.setattr(review, "_execute_agents", wrapper)
    return called


def test_partial_source_runs_actual_agents_without_llm_or_writes(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("No provider, approval, or durable runtime may be called")
    monkeypatch.setattr(AIConnection, "extract_json", forbidden)
    monkeypatch.setattr(AIConnection, "embed_text", forbidden)
    from agent_platform.runtime import DurableAgentRuntime
    monkeypatch.setattr(DurableAgentRuntime, "execute_sync", forbidden)
    from use_cases import legal_pod
    monkeypatch.setattr(legal_pod, "upsert_legal_review_record", forbidden)
    monkeypatch.setattr(legal_pod, "upsert_land_evidence_record", forbidden)
    source = {"project": {"type": "apartment"}, "source_documents": project()["source_documents"]}
    before = deepcopy(source)
    result = offline(source)
    assert source == before
    assert result["reviewLoop"]["executedCount"] == 6
    assert result["reviewLoop"]["materialRequestsFinal"] is True
    agents = {row["agentId"] for row in result["reviewLoop"]["agents"]}
    assert {"LegalReviewAgent", "MarketEvidenceAgent", "MarketabilityAgent", "MarketProductDepthAgent",
            "DevelopmentFeasibilityAgent", "RiskRegisterAgent", "CreditReviewAgent",
            "DevelopabilityScoreAgent", "PodAIReviewerAgent"} <= agents
    assert result["analysisOnly"] is True
    assert result["reviewLoop"]["status"] == "needs_material"
    assert {row["itemId"] for row in result["materialRequests"]} >= {"cost_assumption_missing", "revenue_assumption_missing"}
    state = result["resumeState"]["pods"]
    assert state["cost_schedule"]["status"] == "needs_material"
    assert "feasibility_input" not in state["cost_schedule"]["patch"]
    assert "cashFlowRunResult" not in state["feasibility_cashflow"]["patch"]
    assert state["public_policy"]["result"]["unsupportedTasks"]


def test_same_source_reuses_all_actual_agent_results(monkeypatch):
    calls = record_pods(monkeypatch)
    source = project()
    first = offline(source)
    calls.clear()
    second = offline(source, previous_state=first["resumeState"])
    assert calls == []
    assert second["reviewLoop"]["executedCount"] == 0
    assert second["reviewLoop"]["reusedCount"] == 6
    assert second["reviewLoop"]["totalExecutedCount"] == 6
    assert second["reviewLoop"]["canContinue"] is False


def test_cost_edit_replays_only_cost_cashflow_and_credit_chain(monkeypatch):
    calls = record_pods(monkeypatch)
    source = project()
    first = offline(source)
    calls.clear()
    source["feasibility_input"]["total_cost"] += 1_000_000
    second = offline(source, previous_state=first["resumeState"])
    assert calls == ["cost_schedule", "feasibility_cashflow", "pf_credit"]
    assert second["reviewLoop"]["executedCount"] == 3
    assert second["reviewLoop"]["reusedCount"] == 3


def test_failure_needs_explicit_retry_and_does_not_skip_other_agents(monkeypatch):
    real = review.MarketEvidenceAgent.review
    failing = True
    calls = []

    def maybe_fail(self, source):
        calls.append("evidence")
        if failing:
            raise TypeError("programming error must not be labelled missing material")
        return real(self, source)

    monkeypatch.setattr(review.MarketEvidenceAgent, "review", maybe_fail)
    first = offline(project())
    assert first["reviewLoop"]["status"] == "retry_needed"
    assert first["resumeState"]["pods"]["market_product"]["status"] == "failed"
    assert any(row["agentId"] == "MarketabilityAgent" and row["status"] in {"completed", "needs_material"}
               for row in first["reviewLoop"]["agents"])
    second = offline(project(), previous_state=first["resumeState"])
    assert calls == ["evidence"]
    assert second["reviewLoop"]["executedCount"] == 0
    failing = False
    third = offline(project(), previous_state=second["resumeState"], retry_failed=True)
    assert calls == ["evidence", "evidence"]
    assert third["reviewLoop"]["status"] != "retry_needed"
    assert third["reviewLoop"]["executedCount"] <= 3
    assert all(row["podKey"] not in {"land_legal", "cost_schedule", "public_policy"}
               for row in third["reviewLoop"]["agents"] if not row["reused"])


def test_time_budget_continuation_keeps_cumulative_work_bound(monkeypatch):
    clock = {"now": 0.0}
    monkeypatch.setattr(review, "monotonic", lambda: clock["now"])
    execute = review._execute_agents

    def advances(*args, **kwargs):
        output = execute(*args, **kwargs)
        clock["now"] += 1
        return output

    monkeypatch.setattr(review, "_execute_agents", advances)
    first = offline(project(), time_budget_seconds=2.1)
    assert first["reviewLoop"]["status"] == "limit_reached"
    assert first["reviewLoop"]["stopReason"] == "time_budget"
    assert first["reviewLoop"]["canContinue"] is True
    assert first["reviewLoop"]["materialRequestsFinal"] is False
    second = offline(project(), previous_state=first["resumeState"], time_budget_seconds=2.1)
    assert second["reviewLoop"]["executedCount"] == 3
    assert second["reviewLoop"]["totalExecutedCount"] == 6
    assert second["reviewLoop"]["totalRounds"] == 1
    assert second["reviewLoop"]["canContinue"] is False


def test_execution_cap_does_not_reset_on_another_request():
    first = offline(project(), max_executions=2)
    assert first["reviewLoop"]["stopReason"] == "execution_limit"
    assert first["reviewLoop"]["totalExecutedCount"] == 2
    assert first["reviewLoop"]["canContinue"] is False
    second = offline(project(), previous_state=first["resumeState"], max_executions=2)
    assert second["reviewLoop"]["executedCount"] == 0
    assert second["reviewLoop"]["pendingPodKeys"] == first["reviewLoop"]["pendingPodKeys"]


def test_cyclic_requests_with_no_new_semantic_input_are_not_executed_twice(monkeypatch):
    execute = review._execute_agents
    def cycle(*args, **kwargs):
        output = execute(*args, **kwargs)
        output["workOrders"] = [{"podKey": "land_legal", "action": "rerun_pod"}]
        return output
    monkeypatch.setattr(review, "_execute_agents", cycle)
    result = offline(project())
    assert result["reviewLoop"]["executedCount"] == 6
    assert result["reviewLoop"]["pendingPodKeys"] == []
    assert result["reviewLoop"]["canContinue"] is False


def test_semantic_revision_ignores_runtime_but_preserves_source_dates_and_versions():
    source = project()
    before = review.source_revision(source, "development")
    same = deepcopy(source)
    same["workflowTrack"] = "development"
    same["_meta"] = {"stateVersion": 99, "updatedAt": "tomorrow"}
    same["chief_orchestration_state"] = {"podRuns": {"market_product": {"status": "completed"}}}
    same["marketabilityAnalysis"] = {"score": 99}
    assert review.source_revision(same, "development") == before
    source["pf_structure"][0]["maturity_date"] = "2030-01-01"
    assert review.source_revision(source, "development") != before
    source["inputVersion"] = 2
    changed = review.source_revision(source, "development")
    source["inputVersion"] = 3
    assert review.source_revision(source, "development") != changed


def test_bound_workbook_draft_is_reviewed_without_promoting_candidate_numbers():
    source = {"project": project()["project"], "source_documents": project()["source_documents"],
              "feasibilityStudyV2Draft": {"metrics": {"total_revenue": 1_000_000_000, "total_cost": 500_000_000},
                                         "raw_import": {"sourceDocument": {"archiveId": "source-1"}}}}
    result = offline(source)
    requests = {row["itemId"]: row for row in result["materialRequests"]}
    for item_id in ("cost_assumption_missing", "revenue_assumption_missing"):
        assert requests[item_id]["action"] == "review_document"
        assert requests[item_id]["sourceLocators"][0]["archiveId"] == "source-1"
    assert "cashFlowRunResult" not in result["resumeState"]["pods"]["feasibility_cashflow"]["patch"]
    other = deepcopy(source)
    other["feasibilityStudyV2Draft"]["raw_import"]["sourceDocument"]["archiveId"] = "other-project"
    unbound = offline(other)
    assert next(row for row in unbound["materialRequests"] if row["itemId"] == "cost_assumption_missing")["action"] == "provide_material"


def test_replayed_workbook_links_the_exact_cells_for_remaining_review():
    source = {
        "source_documents": [{"archiveId": "book", "originalFileName": "source.xlsx"}],
        "feasibilityStudyV2Draft": {"raw_import": {
            "sourceDocument": {"archiveId": "book"},
            "financialMapping": {"sourceFields": {
                "total_revenue": {"sourceCell": "Budget!K71"},
                "total_cost": {"sourceCell": "Budget!K91"},
                "pf_amount": {"sourceCell": "Loans!D2"},
            }},
        }},
    }
    requests = [{"itemId": key} for key in (
        "revenue_assumption_missing", "cost_assumption_missing", "pf_structure_missing",
    )]
    review._draft_review_links(source, requests, {"sourceDocument": {"archiveId": "book"}})
    assert [row["sourceLocators"][0]["cell"] for row in requests] == ["Budget!K71", "Budget!K91", "Loans!D2"]
    assert all(row["action"] == "review_document" for row in requests)
    assert "예산 한도" in requests[2]["description"]


def test_preflight_agents_reuse_scoped_permits_and_market_records(monkeypatch):
    saved = {"archiveId": "source-1", "evidenceStage": "approved"}
    market = [{"recordKey": "case-checked", "reviewStatus": "approved"}]
    called = {}

    def legal(pid, source, options, persist):
        assert persist is False
        called["permit"] = options.get("parsedDocuments")
        return {"legalReview": LegalReviewAgent().review(source)}

    def market_depth(self, source, marketability, *, options, reviewed_market_evidence):
        called["market"] = list(reviewed_market_evidence)
        return {"priceBenchmark": {"status": "available", "subjects": []}}

    monkeypatch.setattr(review, "run_legal_pod_use_case", legal)
    monkeypatch.setattr(review.MarketProductDepthAgent, "analyze", market_depth)
    review._execute_agents("deal", "land_legal", {
        **project(), "_chiefPermitOptions": {"parsedDocuments": [saved]},
    }, allow_public_lookups=True)
    review._execute_agents("deal", "market_product", {
        **project(), "_chiefReviewedMarketEvidence": market,
    }, allow_public_lookups=False)
    assert called == {"permit": [saved], "market": market}


def test_public_rows_reach_actual_market_agents_before_requests_are_collected(monkeypatch):
    source = project()
    looked_up = []
    monkeypatch.setattr(review, "_confirmed_parcels", lambda *args, **kwargs: (
        {PNU}, {"key": "parcels", "label": "VWorld", "status": "checked", "message": "matched"},
    ))
    class Connector:
        def __init__(self, **kwargs):
            pass
        def configured(self):
            return True
    monkeypatch.setattr(review, "MolitRtmsConnector", Connector)
    def fetch(*args, **kwargs):
        looked_up.append(kwargs)
        return [{"source": "molit_rtms", "pricePerPy": 50_000_000, "dealKind": "trade", "address": "공식 사례"}], {"status": "ok"}
    monkeypatch.setattr(review, "fetch_project_market_comparables", fetch)
    def legal_preview(project_id, source, options, *, persist):
        assert persist is False and options["autoEnrichLand"] is False
        return {"legalReview": LegalReviewAgent().review(source), "buildableEnvelope": None}
    monkeypatch.setattr(review, "run_legal_pod_use_case", legal_preview)
    seen = []
    execute = review._execute_agents
    def spy(project_id, key, current, **kwargs):
        seen.append((key, deepcopy(current)))
        return execute(project_id, key, current, **kwargs)
    monkeypatch.setattr(review, "_execute_agents", spy)
    first = review.run_chief_preflight_review("deal", source)
    market = dict(seen)["market_product"]
    assert len(market["market"]["transactionComparables"]) == 1
    credit = dict(seen)["pf_credit"]
    assert credit["marketabilityAnalysis"]["normalizedComparables"][0]["sourceName"] == "molit_rtms"
    assert "legalPermitReview" in dict(seen)["feasibility_cashflow"]
    assert len(looked_up) == 1
    assert looked_up[0]["lawd_cd"] == "11110" and looked_up[0]["max_records"] == 12
    assert "market_evidence_missing" not in {row["itemId"] for row in first["materialRequests"]}
    assert "transactionComparables" not in source.get("market", {})
    seen.clear()
    second = review.run_chief_preflight_review("deal", source, previous_state=first["resumeState"])
    assert len(looked_up) == 1
    assert second["reviewLoop"]["executedCount"] == 0
    assert second["resumeState"]["publicState"]["patch"]["market"]["transactionComparables"]


def test_public_failure_is_a_connection_retry_not_a_final_document_request(monkeypatch):
    monkeypatch.setattr(review, "_confirmed_parcels", lambda *args, **kwargs: (
        set(), {"key": "parcels", "label": "VWorld", "status": "failed", "message": "timeout"},
    ))
    monkeypatch.setattr(review, "run_legal_pod_use_case", lambda project_id, source, options, persist:
                        {"legalReview": LegalReviewAgent().review(source)})
    result = review.run_chief_preflight_review("deal", project())
    assert result["reviewLoop"]["status"] == "retry_needed"
    assert result["reviewLoop"]["materialRequestsFinal"] is False
    assert result["reviewLoop"]["failedPodKeys"] == ["land_legal"]
    assert result["reviewLoop"]["canRunAvailablePods"] is True




def test_explicit_failed_retries_stop_at_cumulative_round_budget(monkeypatch):
    def fail(self, source):
        raise TypeError("a real implementation failure")
    monkeypatch.setattr(review.MarketEvidenceAgent, "review", fail)
    result = offline(project())
    for _ in range(2):
        result = offline(project(), previous_state=result["resumeState"], retry_failed=True)
    assert result["reviewLoop"]["totalRounds"] == 3
    assert result["reviewLoop"]["canRetryFailed"] is False
    assert result["reviewLoop"]["canRunAvailablePods"] is False
    capped = offline(project(), previous_state=result["resumeState"], retry_failed=True)
    assert capped["reviewLoop"]["executedCount"] == 0
    assert capped["reviewLoop"]["stopReason"] == "round_limit"
    assert capped["reviewLoop"]["canContinue"] is False



def test_verified_parcel_batches_are_reused_before_market_lookup(monkeypatch):
    from use_cases import chief_pod_preflight as checks
    source = project()
    source["land"] = {"area_sqm": 1000}
    source["landEvidence"] = {"records": []}
    source["landLedger"] = {"parcels": [
        {"pnu": f"11110101001000{lot}0000", "lotNumber": str(lot)} for lot in (1, 2, 3)
    ]}
    parcels = []
    monkeypatch.setattr(checks, "vworld_configured", lambda: True)
    def parcel(pnu, *, timeout):
        parcels.append(pnu)
        return {"pnu": pnu}, {"status": "resolved"}
    monkeypatch.setattr(checks, "fetch_parcel_by_pnu", parcel)
    class Connector:
        def __init__(self, **kwargs):
            pass
        def configured(self):
            return True
    monkeypatch.setattr(review, "MolitRtmsConnector", Connector)
    trades = []
    def market(*args, **kwargs):
        trades.append(kwargs)
        return [{"source": "molit_rtms", "pricePerPy": 50_000_000}], {"status": "ok"}
    monkeypatch.setattr(review, "fetch_project_market_comparables", market)
    monkeypatch.setattr(review, "run_legal_pod_use_case", lambda project_id, current, options, persist:
                        {"legalReview": LegalReviewAgent().review(current)})
    result = review.run_chief_preflight_review("deal", source)
    assert len(parcels) == len(set(parcels)) == 3
    assert len(trades) == 1
    assert len(result["resumeState"]["publicState"]["patch"]["landEvidence"]["records"]) == 3
    assert result["reviewLoop"]["pendingPodKeys"] == []


def test_zero_progress_time_budget_never_autocontinues():
    result = offline(project(), time_budget_seconds=0)
    assert result["reviewLoop"]["executedCount"] == 0
    assert result["reviewLoop"]["stopReason"] == "time_budget"
    assert result["reviewLoop"]["canContinue"] is False


def _no_market_connection(monkeypatch):
    class Connector:
        def __init__(self, **kwargs):
            pass

        def configured(self):
            return False

    monkeypatch.setattr(review, "MolitRtmsConnector", Connector)


@pytest.mark.parametrize("method", ["address_geocode", "pnu_construction"])
def test_saved_pnu_identification_never_becomes_cadastral_evidence(monkeypatch, method):
    from use_cases import chief_pod_preflight as checks
    source = project()
    actual_locator = {"sourceType": "api_row", "sourceName": "VWorld 주소 검색", "apiRowId": PNU}
    record = {
        "pnu": PNU, "evidenceType": "pnu_resolution", "verificationStatus": "resolved",
        "matchMethod": method, "sourceLocator": actual_locator,
    }
    source["landEvidence"] = {"records": [record]}
    before = deepcopy(source)
    _no_market_connection(monkeypatch)

    def forbidden(*args, **kwargs):
        raise AssertionError("A saved PNU identification must not invent a new public lookup")

    monkeypatch.setattr(checks, "fetch_parcel_by_pnu", forbidden)
    state = review._collect_public("deal", source, None, retry_failed=False, deadline=review.monotonic() + 10)
    assert state["lookups"][0]["status"] == "available"
    assert "landEvidence" not in state["patch"]
    confirmed, _ = checks._confirmed_parcels("deal", source, allow_live=False)
    assert confirmed == {PNU}
    assert checks._pnu_source_locators(source, confirmed, []) == [actual_locator]
    assert source == before


@pytest.mark.parametrize("response_pnu", [PNU, "1111010100100020000"])
def test_only_actual_matching_cadastral_response_creates_cadastral_record(monkeypatch, response_pnu):
    from use_cases import chief_pod_preflight as checks
    source = project()
    source["landEvidence"] = {"records": []}
    before = deepcopy(source)
    monkeypatch.setattr(checks, "vworld_configured", lambda: True)
    monkeypatch.setattr(checks, "fetch_parcel_by_pnu", lambda pnu, timeout: (
        {"pnu": response_pnu, "addr": "서울특별시 종로구 청운동 1", "jibun": "1"},
        {"status": "resolved"},
    ))
    _no_market_connection(monkeypatch)
    state = review._collect_public("deal", source, None, retry_failed=False, deadline=review.monotonic() + 10)
    records = state["patch"].get("landEvidence", {}).get("records", [])
    if response_pnu == PNU:
        assert len(records) == 1
        record = records[0]
        assert record["pnu"] == response_pnu and record["sourcePnuVerified"] is True
        assert record["evidenceType"] == "cadastral"
        assert record["cadastralAddress"] == "서울특별시 종로구 청운동 1"
        assert record["lotNumber"] == "1"
        assert record["sourceName"] == "VWorld cadastral properties"
        assert "sourceUrl" not in record["sourceLocator"]
        assert record["sourceLocator"]["apiRowId"] == response_pnu
        assert record["sourceLocator"]["reference"] == f"vworld:{PNU}:{checks.CADASTRAL_LAYER}"
        assert not {"geometry", "boundary", "zoning"} & record.keys()
    else:
        assert records == []
        assert state["lookups"][0]["status"] == "failed"
    assert source == before


@pytest.mark.parametrize("confirmed_parcel", [False, True])
def test_unconfigured_public_lookup_is_visible_limitation_and_allows_remaining_review(monkeypatch, confirmed_parcel):
    from use_cases import chief_pod_preflight as checks
    source = project()
    source["landEvidence"] = {"records": []}
    if confirmed_parcel:
        source["landEvidence"]["records"] = [{
            "pnu": PNU, "evidenceType": "pnu_resolution", "verificationStatus": "resolved",
            "matchMethod": "address_geocode", "sourceLocator": {"sourceName": "VWorld 주소 검색"},
        }]
    source["feasibility_input"].pop("total_cost")
    source["feasibility_input"].pop("construction_cost")
    monkeypatch.setattr(checks, "vworld_configured", lambda: False)
    _no_market_connection(monkeypatch)
    monkeypatch.setattr(review, "run_legal_pod_use_case", lambda project_id, current, options, persist:
                        {"legalReview": LegalReviewAgent().review(current)})
    before = deepcopy(source)
    result = review.run_chief_preflight_review("deal", source)
    lookups = {row["key"]: row for row in result["publicLookups"]}
    assert lookups["market" if confirmed_parcel else "parcels"]["status"] == "unavailable"
    assert result["reviewLoop"]["executedCount"] == 6
    assert result["reviewLoop"]["status"] == "needs_material"
    assert result["reviewLoop"]["failedPodKeys"] == []
    assert result["reviewLoop"]["publicLookupFailures"] == []
    assert result["reviewLoop"]["materialRequestsFinal"] is True
    assert result["reviewLoop"]["canRetryFailed"] is False
    assert result["reviewLoop"]["canRunAvailablePods"] is False
    assert "cost_assumption_missing" in {row["itemId"] for row in result["materialRequests"]}
    assert source == before


def test_previous_runner_version_cannot_reuse_old_public_provenance():
    source = project()
    first = offline(source)
    previous = deepcopy(first["resumeState"])
    previous["runnerVersion"] = "realytics-chief-preflight-review-v5"
    previous["publicState"] = {"patch": {"landEvidence": {"records": [{
        "pnu": PNU, "evidenceType": "cadastral", "sourceName": "old synthetic record",
    }]}}}
    result = offline(source, previous_state=previous)
    assert result["reviewLoop"]["executedCount"] == 6
    assert result["reviewLoop"]["reusedCount"] == 0
    assert result["resumeState"]["publicState"] is None
    assert result["reviewLoop"]["runnerVersion"] == review.RUNNER_VERSION


def test_pnu_identification_does_not_borrow_unverified_same_pnu_document_locator():
    from use_cases import chief_pod_preflight as checks
    source = project()
    source["land"] = {
        "pnu": PNU, "pnuMatchMethod": "address_geocode",
        "pnuResolution": {"lotVerification": "verified", "source": "VWorld address API"},
    }
    source["landEvidence"] = {"records": [{
        "pnu": PNU, "evidenceType": "registry", "sourcePnuVerified": False,
        "sourceLocator": {"sourceName": "미확인 등기 문서", "archiveId": "unverified-source"},
    }]}
    confirmed, _ = checks._confirmed_parcels("deal", source, allow_live=False)
    assert confirmed == {PNU}
    assert checks._pnu_source_locators(source, confirmed, []) == [{
        "sourceType": "pnu_resolution", "sourceName": "VWorld address API", "reference": PNU,
    }]


def _registered_market_workbook():
    from use_cases.workbook_import_approval import feasibility_study_draft_hash

    source = project()
    source["project"]["type"] = "unknown"
    archive = {"archiveId": "market-source", "originalFileHash": "a" * 64, "objectVersion": "version-1"}
    draft = {
        "project_id": "deal", "asset_type": "mixed_use",
        "raw_import": {"sourceDocument": archive},
        "product_mix": [
            {"key": "apt-1", "product_name": "Apartments", "asset_type": "apartment"},
            {"key": "apt-2", "product_name": "Apartments", "asset_type": "apartment"},
            {"key": "stores", "product_name": "Stores", "asset_type": "commercial"},
        ],
    }
    saved = {"importId": "import-1", "status": "candidate", "draftHash": feasibility_study_draft_hash(draft),
             "sourceDocumentHashes": [archive["originalFileHash"]]}
    draft["raw_import"]["candidateImport"] = deepcopy(saved)
    source["feasibilityStudyV2Draft"] = draft
    source["_meta"] = {"latestFeasibilityWorkbookCandidateId": saved["importId"], "feasibilityWorkbookCandidates": [saved]}
    source["source_documents"] = [{**archive, "feasibilityStudyV2DraftHash": saved["draftHash"],
                                   "documentType": "feasibility_workbook"}]
    return source


def _market_collection(monkeypatch, confirmed=None):
    if confirmed is None:
        confirmed = {PNU}
    monkeypatch.setattr(review, "_confirmed_parcels", lambda *args, **kwargs: (
        confirmed, {"key": "parcels", "status": "checked", "message": ""},
    ))
    monkeypatch.setattr(review, "collect_land_evidence", lambda *args, **kwargs: ([], {}))

    class AvailableConnector:
        def __init__(self, **kwargs):
            pass
        def configured(self):
            return True

    monkeypatch.setattr(review, "MolitRtmsConnector", AvailableConnector)


def _collect_market_preview(source, previous=None, *, retry_failed=False):
    result = review._collect_public(
        "deal", source, previous, retry_failed=retry_failed, deadline=review.monotonic() + 20,
    )
    market = next(row for row in result["lookups"] if row["key"] == "market")
    return result, market


def _market_row(asset):
    return {"source": "molit_rtms", "dealKind": "trade", "lawdCd": "11110", "productType": asset,
            "sourceUrlOrEvidenceId": f"molit_rtms:{asset}:test-1", "pricePerPy": 1_000_000}


def test_registered_mixed_workbook_queries_two_bounded_comparison_segments_without_pooling(monkeypatch):
    _market_collection(monkeypatch)
    source = _registered_market_workbook()
    original = deepcopy(source)
    called = []

    def fetch(*args, **kwargs):
        called.append(kwargs)
        return [_market_row(kwargs["asset_type"]), {**_market_row("officetel")}, {
            **_market_row(kwargs["asset_type"]), "lawdCd": "26110",
        }], {"status": "ok"}

    monkeypatch.setattr(review, "fetch_project_market_comparables", fetch)
    result, lookup = _collect_market_preview(source)
    assert source == original
    assert lookup["status"] == "checked" and lookup["comparisonBasis"] == "registered_workbook"
    assert lookup["previewOnly"] and lookup["comparisonScope"] == "district"
    assert lookup["segmentResults"] == [
        {"assetType": asset, "status": "checked", "resultCount": 1}
        for asset in ("apartment", "commercial")
    ]
    assert {row["asset_type"] for row in called} == {"apartment", "commercial"}
    assert sum(len(row["deal_yms"]) for row in called) == 4
    assert sum(row["max_records"] for row in called) == 12
    market = result["patch"]["market"]
    assert "transactionComparables" not in market
    preview = market["publicComparisonPreview"]
    assert preview["analysisOnly"] and not preview["reportEligible"]
    assert set(preview["recordsByAssetType"]) == {"apartment", "commercial"}
    assert all(len(rows) == 1 for rows in preview["recordsByAssetType"].values())

    _, reused = _collect_market_preview(source, result)
    assert len(called) == 2 and reused == lookup


@pytest.mark.parametrize("condition", [
    "wrong_archive", "changed_draft", "no_verified_parcel", "two_districts", "conflicting_explicit_type",
])
def test_public_lookup_requires_workbook_binding_and_unambiguous_verified_district(monkeypatch, condition):
    source = _registered_market_workbook()
    confirmed = {PNU}
    if condition == "wrong_archive":
        source["source_documents"][0]["objectVersion"] = "wrong-version"
    if condition == "changed_draft":
        source["feasibilityStudyV2Draft"]["product_mix"].pop()
    if condition == "conflicting_explicit_type":
        source["project"]["type"] = "officetel"
    if condition == "no_verified_parcel":
        confirmed.clear()
    if condition == "two_districts":
        other_pnu = "2611010100100020000"
        source["landLedger"] = {"parcels": [{"pnu": PNU}, {"pnu": other_pnu}]}
        confirmed.add(other_pnu)
    _market_collection(monkeypatch, confirmed)

    def forbidden(*args, **kwargs):
        pytest.fail("unverified inputs must not drive public lookup")

    monkeypatch.setattr(review, "fetch_project_market_comparables", forbidden)
    result, lookup = _collect_market_preview(source)
    assert lookup["status"] == "needs_input"
    assert "market" not in result["patch"]


@pytest.mark.parametrize("registered", [True, False])
def test_display_key_collects_only_transient_market_preview(monkeypatch, registered):
    from urllib.parse import parse_qs, urlsplit

    _market_collection(monkeypatch)
    from integrations.market_data import MolitRtmsConnector

    monkeypatch.setattr(review, "MolitRtmsConnector", MolitRtmsConnector)
    for key in ("DATA_GO_KR_API_KEY", "REALYTICS_PUBLIC_DATA_API_KEY", "MOLIT_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("REALYTICS_MOLIT_DISPLAY_API_KEY", "display-fixture")
    source = _registered_market_workbook() if registered else project()
    if not registered:
        source["project"]["type"] = "apartment"
    assert not MolitRtmsConnector().configured()
    calls = []

    def get(url, timeout):
        params = parse_qs(urlsplit(url).query)
        assert params["serviceKey"] == ["display-fixture"]
        assert params["LAWD_CD"] == ["11110"]
        assert 0 < timeout <= 2
        calls.append(urlsplit(url).path)
        return "<response><header><resultCode>000</resultCode></header><body><totalCount>0</totalCount></body></response>"

    def fetch(*args, connector, asset_type, lawd_cd, deal_yms, **kwargs):
        connector.fetch(lawd_cd=lawd_cd, deal_ym=deal_yms[0], asset_type=asset_type)
        return [_market_row(asset_type)], {"status": "ok"}

    monkeypatch.setattr(review, "_http_get", get)
    monkeypatch.setattr(review, "fetch_project_market_comparables", fetch)
    result, lookup = _collect_market_preview(source)
    expected = {"apartment", "commercial"} if registered else {"apartment"}
    assert len(calls) == len(expected)
    assert lookup["status"] == "checked" and lookup["previewOnly"] is True
    assert "transactionComparables" not in result["patch"]["market"]
    assert set(result["patch"]["market"]["publicComparisonPreview"]["recordsByAssetType"]) == expected
    assert "display-fixture" not in repr(result)


def test_public_lookup_retries_only_failed_market_segment(monkeypatch):
    _market_collection(monkeypatch)
    source = _registered_market_workbook()
    called = []

    def fetch(*args, **kwargs):
        asset = kwargs["asset_type"]
        called.append(asset)
        if asset == "commercial" and called.count(asset) == 1:
            return [], {"status": "empty", "perMonth": [{"status": "empty"}, {"status": "error"}]}
        return [_market_row(asset)], {"status": "ok"}

    monkeypatch.setattr(review, "fetch_project_market_comparables", fetch)
    first, lookup = _collect_market_preview(source)
    assert lookup["status"] == "failed"
    assert lookup["segmentResults"] == [
        {"assetType": "apartment", "status": "checked", "resultCount": 1},
        {"assetType": "commercial", "status": "failed", "resultCount": 0},
    ]
    second, retried = _collect_market_preview(source, first, retry_failed=True)
    assert called == ["apartment", "commercial", "commercial"]
    assert retried["status"] == "checked"
    assert set(second["patch"]["market"]["publicComparisonPreview"]["recordsByAssetType"]) == {"apartment", "commercial"}


def test_verified_market_prices_reach_feasibility_review_without_changing_cash_flow():
    from datetime import datetime, timedelta, timezone

    today = datetime.now(timezone(timedelta(hours=9))).date().isoformat()
    source = {
        **project(),
        "source_documents": [{"archiveId": "verified-price-document", "documentType": "business_plan"}],
        "schedule": {"construction_start": "2026-01-01", "completion": "2026-03-01"},
        "feasibility_input": {"total_revenue": 1000, "total_cost": 600, "land_cost": 100,
                              "construction_cost": 400, "finance_cost": 50, "other_cost": 50},
        "pf_structure": [{"tranche": "Senior", "priority": 1, "amount": 900}],
        "product_mix": [{"type": "apartment", "productType": "apartment", "units": 10, "totalRevenue": 1000,
                         "pricePerPy": 60_000_000, "areaSqm": 112, "areaBasis": "supply", "baseDate": today}],
    }
    baseline = offline(source)["resumeState"]["pods"]["feasibility_cashflow"]["patch"]["cashFlowRunResult"]
    price_cases = []
    for group, price in (("presale_contract", 50_000_000), ("official_presale_offer", 63_000_000)):
        for index in range(3):
            key = f"case-{group}-{index}"
            price_cases.append({
                "recordKey": key, "evidenceType": "sale_comparable", "reviewStatus": "approved",
                "reviewedAt": today + "T00:00:00+09:00", "reviewedBy": "reviewer",
                "sourceDocument": {"archiveId": "verified-price-document"}, "sourceLocator": {"pageNumber": index + 1},
                "baseDate": today, "comparableCategory": "presale",
                "extractedFields": {"name": key, "productType": "apartment", "distanceM": 550,
                                    "pricePerPy": price, "areaSqm": 112, "areaBasis": "supply", "priceType": group},
            })
    source["_chiefPreflightEvidence"] = {"_reviewedMarketEvidence": price_cases}
    original = deepcopy(source)
    preflight = offline(source)
    pods = {pod["podKey"]: pod for pod in preflight["pods"]}
    state = preflight["resumeState"]["pods"]
    benchmark = pods["feasibility_cashflow"]["marketPriceBenchmarkReview"]
    assert benchmark == state["market_product"]["patch"]["marketPriceBenchmarkReview"]
    assert benchmark["analysisOnly"] is True and benchmark["reportEligible"] is False
    assert benchmark["sourceAgent"] == "MarketProductDepthAgent"
    subject, = benchmark["subjects"]
    assert subject["productType"] == "apartment"
    assert subject["areaBasis"] == "supply" and subject["baseDate"] == today
    assert "pricePerPy" not in subject and "deltaPct" not in subject
    groups = {row["kind"]: row for row in subject["referencePrices"]}
    assert {name: group["medianPerPy"] for name, group in groups.items()} == {
        "presales": 50_000_000, "presaleOffers": 63_000_000,
    }
    assert all(group["sourceLocators"] == [
        {"archiveId": "verified-price-document", "pageNumber": i} for i in range(1, 4)
    ] for group in groups.values())
    assert any(row["fromAgent"] == "market_product" and row["toAgent"] == "feasibility_cashflow"
               and "marketPriceBenchmarkReview" in row["payload"]["acceptedResultKeys"] for row in preflight["handoffs"])

    actual = state["feasibility_cashflow"]["patch"]["cashFlowRunResult"]
    assert actual["summary"] == baseline["summary"]
    assert actual["monthlyCashFlow"] == baseline["monthlyCashFlow"]
    assert "statutoryCostSelection" not in actual and "marketSaleAssumption" not in actual
    assert source == original

    source["_chiefPreflightEvidence"]["_reviewedMarketEvidence"] = [
        {**row, "reviewStatus": "needs_revision"} for row in price_cases
    ]
    incomplete = offline(source, previous_state=preflight["resumeState"])
    incomplete_feasibility = next(pod for pod in incomplete["pods"] if pod["podKey"] == "feasibility_cashflow")
    assert "marketPriceBenchmarkReview" not in incomplete_feasibility


@pytest.mark.parametrize(("terms", "expected"), [
    ({"interestRate": 0.05}, 0.05),
    ({"interestRate": 0.0}, 0.0),
    ({"interest_rate": 0, "interestRate": 0.08}, 0.0),
    ({"interestRate": "invalid"}, None),
    ({"interestRate": False}, None),
    ({"interestRate": -0.01}, None),
])
def test_preflight_pf_recognizes_saved_interest_rate_aliases_and_explicit_zero(terms, expected):
    source = project()
    source["pf_structure"] = [{"tranche": "Senior", "priority": 1, "amount": 30_000_000, **terms}]
    data = review._execute_agents("deal", "pf_credit", source, allow_public_lookups=False)
    execution = next(row for row in data["agentExecutions"] if row["agentId"] == "PFStructuringAgent")
    if expected is None:
        assert execution["status"] == "needs_material"
        assert "pfStructureAnalysis" not in data["patch"]
    else:
        assert execution["status"] == "completed"
        assert data["result"]["pfStructure"]["tranches"][0]["interest_rate"] == expected
