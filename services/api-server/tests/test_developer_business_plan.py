"""The developer plan reads and pins the same tenant-scoped calculation on export."""

from copy import deepcopy
from io import BytesIO
from xml.etree import ElementTree
from zipfile import ZipFile

import pytest

from routers import projects
from test_cash_flow_normalized_route import normalized_cash_flow  # noqa: F401
from test_feasibility_review_authorization import analysis_authority  # noqa: F401
from test_normalized_project_events import normalized_events  # noqa: F401
from use_cases.public_policy_scenarios import PolicyComparisonRequest, compare_public_policy_scenarios


ENDPOINT = "/projects/p/developer-business-plan"
ARCHIVE = "a" * 64


@pytest.fixture
def plan_case(normalized_cash_flow, monkeypatch):
    authority, _events, client, runs = normalized_cash_flow
    monkeypatch.setattr(projects.PostgresCalculationRunRepository, "get_run",
                        lambda _repository, project, key: next(
                            (deepcopy(row) for row in runs if row["projectId"] == project
                             and row["calculationRunId"] == key), None), raising=False)
    calculated = client.post("/projects/p/cash-flow/run", json={})
    assert calculated.status_code == 200, calculated.text
    opened = client.get(ENDPOINT)
    assert opened.status_code == 200, opened.text
    choices = opened.json()["calculationChoices"]
    assert len(choices) == 1
    choice = choices[0]
    basis = {key: choice[key] for key in ("calculationRunId", "inputHash", "resultHash")}
    run = next(row for row in runs if row["calculationRunId"] == basis["calculationRunId"])
    return authority, client, basis, run


def test_author_store_reopen_and_download_the_same_plan(plan_case):
    authority, client, basis, _run = plan_case
    before = deepcopy(authority.row)
    payload = {"expectedRevisionHash": None, "title": "검증 사업계획서", "sections": {
        "overview": "시행사 작성 & 검토", "funding": "자금조달 2안 검토",
    }, "calculationBasis": basis}
    saved = client.put(ENDPOINT, json=payload)
    assert saved.status_code == 200, saved.text
    draft = saved.json()
    assert client.get(ENDPOINT).json()["draft"] == draft
    assert client.put(ENDPOINT, json=payload).status_code == 409
    assert authority.row["feasibility_input"] == before["feasibility_input"]
    assert client.get(ENDPOINT + "/docx", params={"revision_hash": "b" * 64}).status_code == 409
    report = client.get(ENDPOINT + "/docx", params={"revision_hash": draft["revisionHash"]})
    assert report.status_code == 200, report.text
    assert report.headers["cache-control"] == "private, no-store"
    with ZipFile(BytesIO(report.content)) as package:
        tree = ElementTree.fromstring(package.read("word/document.xml"))
    text = " ".join(tree.itertext())
    for value in ("검증 사업계획서", "시행사 작성 & 검토", basis["calculationRunId"], basis["inputHash"],
                  "인허가와 금융 심사는 별도로 진행합니다"):
        assert value in text


def test_plan_refuses_foreign_write_and_forged_calculation(plan_case):
    authority, client, basis, _run = plan_case
    payload = {"expectedRevisionHash": None, "title": "사업계획", "sections": {}, "calculationBasis": basis}
    assert client.put(ENDPOINT, json=payload, headers={"x-test-role": "viewer"}).status_code == 403
    assert client.get(ENDPOINT, headers={"x-test-tenant": "tenant-b"}).status_code == 404
    assert client.put(ENDPOINT, json={**payload, "calculationBasis": {**basis, "inputHash": "b" * 64}}).status_code == 422
    assert client.put("/projects/p", json={"developerBusinessPlan": {"title": "우회"}}).status_code == 400
    assert "developerBusinessPlan" not in authority.row


def test_policy_preview_keeps_recognition_and_land_out_of_cash_costs(plan_case, monkeypatch):
    authority, client, basis, run = plan_case
    authority.row["source_documents"] = [{"archiveId": ARCHIVE, "originalFileName": "공공기여 대안.pdf"}]
    before = deepcopy(authority.row)
    monkeypatch.setattr(projects.UploadArchiveRepository, "resolve_view_metadata",
                        lambda _repository, _project_id, document: {"archiveId": document["archiveId"]})
    scenario = {"title": "시설과 토지", "archiveId": ARCHIVE, "location": "4쪽", "landCessionSqm": 20,
                "facilityCost": {"periodIndex": 0, "amountKrw": 100},
                "cashPayment": {"periodIndex": 1, "amountKrw": 250}, "recognizedValueKrw": 1000}
    payload = {"calculationBasis": basis, "additionalCostsConfirmed": True, "scenarios": [scenario]}
    endpoint = "/projects/p/public-policy/scenarios/preview"
    response = client.post(endpoint, json=payload)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["analysisOnly"] and not result["reportEligible"]
    option = result["scenarios"][0]
    assert option["totalProjectCostKrw"] == result["baselineTotalCostKrw"] + 350
    assert option["additionalCostKrw"] == 350
    assert option["landCessionSqm"] == 20
    assert option["recognizedValueKrw"] == 1000
    assert option["appliedPayments"] == [{"periodIndex": 0, "amountKrw": 100}, {"periodIndex": 1, "amountKrw": 250}]
    assert authority.row == before
    review = PolicyComparisonRequest.model_validate({**payload, "additionalCostsConfirmed": False})
    with pytest.raises(ValueError, match="중복"):
        compare_public_policy_scenarios(review, run, {ARCHIVE: {"archiveId": ARCHIVE}})
