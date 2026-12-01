from copy import deepcopy
from io import BytesIO

from openpyxl import load_workbook
import pytest

from routers import projects
from use_cases.cash_flow_comparison import content_hash
from test_feasibility_model_review_api import (
    MODEL_REVIEW,
    _permit_schedule_payload,
    analysis_authority,  # noqa: F401
    draw_review_project,  # noqa: F401
    normalized_cash_flow,  # noqa: F401
    normalized_events,  # noqa: F401
)
from test_postgres_report_publication import _postgres_repository


@pytest.fixture
def permit_reports(draw_review_project, monkeypatch):
    authority, events, client, saved = draw_review_project
    repository, database, _ = _postgres_repository()
    database.projects.add(("tenant-a", "p"))
    monkeypatch.setattr(projects, "report_repository", lambda *_: repository)
    monkeypatch.setattr("use_cases.report_generation.list_deal_state_records", lambda *_args, **_kwargs: [])
    monkeypatch.setattr("use_cases.report_generation.list_pod_ai_review_records", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(projects, "list_calculation_run_records", lambda _pid, **query: [
        deepcopy(row) for row in reversed(saved)
        if row["tenantId"] == query["tenant_id"]
        and row["engineKey"] == query.get("engine_key", row["engineKey"])
        and row["calculationRunId"] == query.get("calculation_run_id", row["calculationRunId"])
    ][:query["limit"]])
    return authority, events, client, saved, database


def selection(run):
    return {"calculationRunId": run["calculationRunId"], "inputHash": content_hash(run["inputSnapshot"]),
            "resultHash": content_hash(run["resultSnapshot"])}


def test_permit_comparison_survives_reopen_and_excel_export(permit_reports, monkeypatch):
    authority, events, client, saved, _database = permit_reports
    payload = _permit_schedule_payload()
    payload["assumptions"]["tranches"][0]["drawAvailableThrough"] = "2024-03-02"
    # Include literal evidence that starts with an Excel formula marker and a fractional interest rate.
    payload["permitScheduleReview"]["operatingCashMovements"][0]["label"] = "=1+1"
    payload["assumptions"]["tranches"][0]["rateSchedule"][0]["annualRate"] = 0.04001
    response = client.post(MODEL_REVIEW, json=payload)
    assert response.status_code == 200, response.text
    run = saved[0]
    original_comparison = run["resultSnapshot"]["permitScheduleReview"]
    plain = client.post(MODEL_REVIEW, json={key: val for key, val in payload.items() if key != "permitScheduleReview"})
    assert plain.status_code == 200, plain.text
    endpoint = "/projects/p/reports"
    choices = client.get(f"{endpoint}/calculation-bases").json()["records"]
    assert {row["calculationRunId"]: row["eligible"] for row in choices} == {
        run["calculationRunId"]: True, plain.json()["calculationRunId"]: False,
    }
    created = client.post(f"{endpoint}/generate", json={"calculationBases": {"permit_schedule": selection(run)}})
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["status"] == "draft" and body["metadata"]["report_eligible"] is False
    report = body["report"]
    assert len(report["sectionOrder"]) == 20
    assert "financingBasis" not in report and "timingBasis" not in report
    assert report["calculationSnapshots"]["permit_schedule"] == run
    assert report["sections"]["permitScheduleComparison"]["지연안"]["최대 운영자금 부족액"] == 34000
    assert "인허가 지연과 자금 부족 비교" in body["report_markdown"]
    assert "fulfillment.pdf" in body["report_markdown"]
    assert "2024-03-01" in body["report_markdown"]
    report_path = f"{endpoint}/{body['report_id']}"

    # Existing drafts use the captured run even after new analysis or source removal.
    payload["permitScheduleReview"]["revisedPermitDate"] = "2024-03-05"
    newer = client.post(MODEL_REVIEW, json=payload)
    assert newer.status_code == 200, newer.text
    assert newer.json()["permitScheduleReview"] != original_comparison
    authority.row["source_documents"] = []
    monkeypatch.setattr(projects, "list_calculation_run_records", lambda *_a, **_kw: pytest.fail("Do not rebind"))
    assert client.get(report_path).json()["report"] == report
    exported = client.post(f"{report_path}/exports", json={"format": "xlsx"})
    assert exported.status_code == 200, exported.text
    downloaded = client.get(f"{report_path}/exports/{exported.json()['export_id']}/download")
    assert downloaded.status_code == 200
    assert downloaded.headers["cache-control"] == "private, no-store"
    workbook = load_workbook(BytesIO(downloaded.content))
    rows = list(workbook.worksheets[0].values)
    assert any(run["calculationRunId"] in row for row in rows)
    assert any(content_hash(run["resultSnapshot"]) in row for row in rows)
    assert any("2024-03-04" in row for row in rows)
    assert any("2024-03-01" in row for row in rows)
    assert any(34000 in row for row in rows)
    cells = (cell for sheet in workbook.worksheets for row in sheet for cell in row)
    assert any(cell.value == "=1+1" and cell.data_type == "s" for cell in cells)
    assert any(params[1] == "report_export_created" for _, params in events)
    assert client.get(report_path, headers={"x-test-tenant": "tenant-b"}).status_code == 404


def test_permit_slot_rejects_changed_input_and_non_comparison(permit_reports):
    _authority, _, client, saved, database = permit_reports
    created = client.post(MODEL_REVIEW, json=_permit_schedule_payload())
    assert created.status_code == 200, created.text
    run = saved[0]
    endpoint = "/projects/p/reports"
    stale = {**selection(run), "resultHash": "f" * 64}
    assert client.post(f"{endpoint}/generate", json={"calculationBases": {"permit_schedule": stale}}).status_code == 409
    run["inputSnapshot"]["permitScheduleSelection"]["openingOperatingCash"] += 1
    assert client.post(f"{endpoint}/generate", json={"calculationBases": {"permit_schedule": selection(run)}}).status_code == 409
    assert database.reports == {}
