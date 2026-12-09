from copy import deepcopy
from io import BytesIO

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from openpyxl import Workbook
import pytest

from routers import cashflow_workbook_edits as api
from use_cases.cash_flow_comparison import run_issues
from use_cases.cashflow_editable_export import editable_cashflow_inputs
from use_cases.cashflow_workbook_edits import EDIT_KEY, MONTHS, _monthly_layout
from use_cases.integrated_feasibility_statement import build_integrated_feasibility_statement
from test_integrated_feasibility_statement import _anchor, _workbook


def edit_file(run, *, legacy=False, edits=None, title=None, project_id=None, period=None, stale=False):
    workbook = Workbook()
    overview = workbook.active
    overview.title = "사업개요"
    workbook.create_sheet("사업수지")
    summary = workbook["사업수지"] if legacy else workbook.create_sheet("통합수지")
    monthly = workbook.create_sheet(MONTHS)
    workbook.create_sheet("기간별 현금흐름")["B4"] = "=10^15"
    workbook.create_sheet("원본 대사")
    digest = "0" * 64 if stale else run["financialInputHash"]
    for sheet, first in ((overview, 4), (summary, 12)):
        for index, row in enumerate((
            ("프로젝트", project_id or run["projectId"]),
            ("기준 계산", run["calculationRunId"]),
            ("입력 검증값", digest),
        ), first):
            sheet.cell(index, 1, row[0])
            sheet.cell(index, 2, row[1])
    inputs = editable_cashflow_inputs(run)
    summary["A11"] = "기초 잔액"
    summary["B11"] = inputs["openingWon"]
    for col, label in enumerate(("항목", "합계 / 최종", *(row["period"] for row in inputs["periods"])), 1):
        monthly.cell(4, col, label)
    if period:
        monthly["C4"] = period
    for row, (label, _, __, data) in enumerate(_monthly_layout(inputs), 5):
        monthly.cell(row, 1, label)
        if data:
            for col, value in enumerate(data, 3):
                monthly.cell(row, col, value)
    # This month's editable data must come from the number cell, independent
    # of the displayed row subtotal and of spreadsheet output formulas.
    monthly["B6"] = "=10^15"
    for sheet_name, cell, value in edits or []:
        (summary if sheet_name == "summary" else monthly)[cell] = value
    if title:
        workbook.properties.title = title
    stream = BytesIO()
    workbook.save(stream)
    workbook.close()
    return stream.getvalue()


@pytest.fixture
def workbook_api(monkeypatch):
    source = _workbook("sale")
    baseline = _anchor(source)
    baseline.update(projectId="3", tenantId="test-tenant")
    records = {baseline["calculationRunId"]: baseline}
    saves = []
    def authorize(_request, permission):
        if permission != "project:analyze":
            raise HTTPException(403)
        return {"user": {"userId": "reviewer", "role": "analyst"}}
    def scoped(project_id, request, run_id):
        row = records.get(run_id)
        return row if row and row["projectId"] == project_id and row["tenantId"] == "test-tenant" else None
    def save(project_id, row):
        saves.append(row)
        row.update(projectId=project_id, status="completed", tenantId="test-tenant")
        records[row["calculationRunId"]] = row
        return row

    monkeypatch.setattr(api, "authorize_request", authorize)
    monkeypatch.setattr(api, "enforce_project_tenant_scope", lambda *_: None)
    monkeypatch.setattr(api.projects, "authoritative_project", lambda project_id, _: {"id": project_id})
    monkeypatch.setattr(api.projects, "verified_actor_id", lambda auth: auth["user"]["userId"])
    monkeypatch.setattr(api.projects, "_scoped_calculation_run", scoped)
    monkeypatch.setattr(api.projects, "record_sensitive_project_event", lambda *_, **__: None)
    monkeypatch.setattr(api, "upsert_calculation_run_record", save)
    app = FastAPI()
    app.include_router(api.router)
    return TestClient(app), baseline, source, records, saves


def upload(client, action, content, preview_hash=None, project_id="3"):
    return client.post(f"/projects/{project_id}/cashflow-workbook-edits/{action}",
        files={"file": ("worksheet.xlsx", content, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        data={"expectedPreviewHash": preview_hash} if preview_hash is not None else {})


@pytest.mark.parametrize("legacy", [False, True])
def test_excel_review_changes_only_cash_and_repeat_returns_same_run(workbook_api, legacy):
    client, baseline, source, records, saves = workbook_api
    original = deepcopy(baseline)
    edits = [(MONTHS, "C6", 10), (MONTHS, "C8", 82), (MONTHS, "C11", 65), (MONTHS, "C12", 32),
             (MONTHS, "D13", 58), (MONTHS, "D14", 17), ("summary", "B11", -1)]
    content = edit_file(baseline, legacy=legacy, edits=edits)
    response = upload(client, "preview", content)
    assert response.status_code == 200, response.text
    change = response.json()
    assert change["changeCount"] == 7 and not saves
    assert change["summary"] == {"totalRevenue": 100, "totalProjectCost": 82, "maxMinus": -72, "endingCash": 39}
    stale = upload(client, "apply", content, "0" * 64)
    assert stale.status_code == 409 and not saves
    saved = upload(client, "apply", content, change["previewHash"])
    assert saved.status_code == 200, saved.text
    run_id = saved.json()["calculationRunId"]
    revised = records[run_id]
    assert not run_issues(revised)
    assert revised["resultSnapshot"]["analysisOnly"] is True
    assert revised["resultSnapshot"]["reportEligible"] is False
    assert revised["inputSnapshot"]["capturedWorkbookCashFlow"] == original["inputSnapshot"]["capturedWorkbookCashFlow"]
    assert baseline == original
    assert revised["inputSnapshot"][EDIT_KEY][-1]["baseCalculationRunId"] == baseline["calculationRunId"]
    assert revised["resultSnapshot"]["summary"]["totalPrincipalRepaid"] == 58
    assert revised["resultSnapshot"]["summary"]["totalOtherFinancingInflow"] == 32
    statement = build_integrated_feasibility_statement(revised, archived_workbook=source)
    assert statement["cashFlow"]["endingCashWon"] == saved.json()["summary"]["endingCash"]
    assert statement["detailStatus"] == "archived_verified"
    assert upload(client, "apply", content, change["previewHash"]).json()["calculationRunId"] == run_id
    equivalent = edit_file(baseline, legacy=legacy, edits=edits, title="same financial edits")
    equivalent_preview = upload(client, "preview", equivalent).json()
    assert equivalent_preview["previewHash"] != change["previewHash"]
    assert upload(client, "apply", equivalent, equivalent_preview["previewHash"]).json()["calculationRunId"] == run_id
    assert len(saves) == 1


@pytest.mark.parametrize("edit", [
    {"edits": [(MONTHS, "C6", "=4")]},
    {"edits": [(MONTHS, "C6", -1)]},
    {"edits": [(MONTHS, "C6", 4.5)]},
    {"period": "2026-01"},
    {"stale": True},
])
def test_amount_formulas_and_incompatible_base_are_rejected(workbook_api, edit):
    client, baseline, _, _, saves = workbook_api
    response = upload(client, "preview", edit_file(baseline, **edit))
    assert response.status_code == 422 and not saves


def test_unedited_and_foreign_projects_do_not_save(workbook_api):
    client, baseline, _, records, saves = workbook_api
    workbook = edit_file(baseline)
    unchanged = upload(client, "preview", workbook)
    assert unchanged.status_code == 200 and unchanged.json()["changeCount"] == 0
    assert upload(client, "apply", workbook, unchanged.json()["previewHash"]).status_code == 422
    assert upload(client, "preview", workbook, project_id="9").status_code == 404
    records[baseline["calculationRunId"]]["tenantId"] = "foreign"
    assert upload(client, "preview", workbook).status_code == 404
    assert not saves
