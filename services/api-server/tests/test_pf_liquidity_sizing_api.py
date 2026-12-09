from copy import deepcopy
from io import BytesIO
from zipfile import ZipFile

from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from routers import pf_liquidity_sizing as api
from test_integrated_feasibility_statement import _anchor, _workbook


def test_sizing_preserves_the_baseline_and_reopens_the_same_draft(monkeypatch):
    anchor = {**_anchor(_workbook("sale")), "projectId": "3"}
    monthly = anchor["resultSnapshot"]["monthlyCashFlow"]
    monthly[0]["cashIn"]["pfDraw"] = {"row_116_PF": 60.0, "row_97_bridge": 5.0}
    monthly[1]["loanRepayment"] = {"row_221_pf": 60.0}
    anchor["inputSnapshot"]["capturedWorkbookCashFlow"]["periodChecks"][0]["balanceCell"] = "M240"
    # Models the stored hash after the captured locator was included.
    from use_cases.cash_flow_dependencies import financial_input_hash
    input_snapshot = anchor["inputSnapshot"]
    digest = financial_input_hash({key: value for key, value in input_snapshot.items() if key != "financialInputHash"})
    anchor["financialInputHash"] = input_snapshot["financialInputHash"] = digest
    original = deepcopy(anchor)
    records = {anchor["calculationRunId"]: anchor}
    permissions = []

    def authorize(_req, permission):
        permissions.append(permission)

    def scoped(project, _request, run_id):
        return records.get(run_id) if project == "3" else None

    def save(project, payload):
        record = {"projectId": project, "status": "completed", **payload}
        records[payload["calculationRunId"]] = record
        return record

    monkeypatch.setattr(api, "authorize_request", authorize)
    monkeypatch.setattr(api, "enforce_project_tenant_scope", lambda *_: None)
    monkeypatch.setattr(api.projects, "authoritative_project", lambda project, _: {"name": project})
    monkeypatch.setattr(api.projects, "_scoped_calculation_run", scoped)
    monkeypatch.setattr(api, "upsert_calculation_run_record", save)
    monkeypatch.setattr(api.projects, "record_sensitive_project_event", lambda *_a, **_k: None)
    monkeypatch.setattr(api.projects, "list_project_calculation_runs",
                        lambda *_a, **_k: {"records": [r for r in records.values() if r["engineKey"] == api.ENGINE_KEY]})
    app = FastAPI()
    app.include_router(api.router)
    client = TestClient(app)

    path = "/projects/3/pf-liquidity-sizing"
    body = {"anchorCalculationRunId": anchor["calculationRunId"], "stage": "main_pf",
            "basisMode": "replace_planned_pf", "maturityMonth": "2025-02"}
    response = client.post(path, json=body)
    assert response.status_code == 200, response.text
    draft = response.json()
    assert client.post(path, json=body).json() == draft
    assert len(records) == 2
    assert anchor == original
    result = draft["resultSnapshot"]
    assert not result["reportEligible"] and result["analysisOnly"]
    assert result["sizing"]["drawMonth"] == "2025-01"
    assert result["sizing"]["principalWon"] == 45
    assert result["sizing"]["monthly"][0]["sourceCell"] == "M240"
    assert result["sizing"]["minimumProjectedCashWon"] == 0
    assert result["baseline"]["archivedPfDrawWon"] == 60

    saved = client.get(path, params={"anchor_calculation_run_id": anchor["calculationRunId"]}).json()["records"]
    assert [r["calculationRunId"] for r in saved] == [draft["calculationRunId"]]
    assert client.get(path, params={"anchor_calculation_run_id": "different"}).json()["records"] == []
    download = f"{path}/{draft['calculationRunId']}/download"
    md = client.get(download, params={"format": "markdown"})
    assert md.text == result["termSheet"]["markdown"]
    assert md.headers["cache-control"] == "private, no-store"
    docx = client.get(download, params={"format": "docx"})
    with ZipFile(BytesIO(docx.content)) as package:
        assert "45원".encode() in package.read("word/document.xml")
    with BytesIO(client.get(download, params={"format": "xlsx"}).content) as content:
        workbook = load_workbook(content)
        assert any(cell.data_type == "f" for sheet in workbook for cells in sheet for cell in cells)
        workbook.close()

    assert client.post(path.replace("/3/", "/4/"), json=body).status_code == 404
    assert client.get(download.replace("/3/", "/4/")).status_code == 404
    assert client.post(path, json={**body, "stage": "bridge"}).status_code == 422
    assert permissions[:2] == ["project:analyze", "project:analyze"]
    assert "report:export" in permissions

    # Workbook review can retain a total without identifying a lender stage.
    edited = deepcopy(anchor)
    edited["resultSnapshot"]["monthlyCashFlow"][0]["cashIn"]["pfDraw"] = {"editable_workbook_assumption": 65}
    records[anchor["calculationRunId"]] = edited
    assert client.post(path, json=body).status_code == 422
    ordinary = client.post(path, json={**body, "basisMode": "supplemental"}).json()
    assert ordinary["resultSnapshot"]["baseline"]["archivedPfDrawWon"] is None
