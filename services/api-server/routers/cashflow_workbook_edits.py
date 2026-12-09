"""Review and save explicit cash amounts from an exported workbook."""
from copy import deepcopy
from hmac import compare_digest
from pathlib import PurePath

from fastapi import APIRouter, File, Form, HTTPException, Request, Response, UploadFile

from core.authz import authorize_request, enforce_project_tenant_scope
from db.malware_scanner import get_malware_scanner
from db.repositories.calculation_run_repository import CalculationRunRepositoryError
from routers import projects
from storage import upsert_calculation_run_record
from use_cases.cash_flow import execute_cash_flow_request_use_case
from use_cases.cash_flow_dependencies import financial_input_hash
from use_cases.cashflow_workbook_edits import (
    EDIT_KEY, MAX_EDIT_BYTES, inspect_workbook_edits, make_edit_preview, open_edit_workbook, workbook_identity,
)

router = APIRouter(prefix="/projects", tags=["reviewed Excel cash flow"])


def _review(project_id: str, request: Request, file: UploadFile) -> tuple[dict, dict, dict]:
    # This endpoint only creates a separate analysis run. Use the same scope
    # as reviewed workbook inputs and leave approval to the existing gates.
    authorization = authorize_request(request, "project:analyze")
    project = projects.authoritative_project(project_id, request)
    enforce_project_tenant_scope(request, project)
    actor = projects.verified_actor_id(authorization)
    if PurePath(file.filename or "").suffix.lower() != ".xlsx":
        raise HTTPException(422, "편집용 .xlsx 파일을 선택하세요.")
    try:
        content = file.file.read(MAX_EDIT_BYTES + 1)
        if not 0 < len(content) <= MAX_EDIT_BYTES:
            raise ValueError("편집용 Excel은 3MB 이하여야 합니다.")
        try:
            scan = get_malware_scanner().scan(content, filename=file.filename, content_type=file.content_type)
        except RuntimeError as exc:
            raise HTTPException(503, "파일 검사기가 준비되지 않았습니다. 다시 시도하세요.") from exc
        if scan.status not in {"clean", "skipped"}:
            raise HTTPException(422, "파일 검사에 통과한 편집용 Excel을 선택하세요.")
        workbook = open_edit_workbook(content)
        try:
            source_project, baseline_id, digest = workbook_identity(workbook)
            if source_project != project_id:
                raise HTTPException(404, "이 프로젝트의 기준 계산을 찾을 수 없습니다.")
            baseline = projects._scoped_calculation_run(project_id, request, baseline_id)
            if baseline is None or str(baseline.get("projectId")) != project_id:
                raise HTTPException(404, "이 프로젝트의 기준 계산을 찾을 수 없습니다.")
            changes = inspect_workbook_edits(workbook, baseline, digest)
        finally:
            workbook.close()
        preview = make_edit_preview(baseline, actor, content, changes)
        snapshot = deepcopy(baseline["inputSnapshot"])
        snapshot.pop("financialInputHash", None)
        review = {key: preview[key] for key in (
            "baseCalculationRunId", "baseInputHash", "baseResultHash", "reviewedBy", "patchHash", "changes",
        )}
        snapshot.setdefault(EDIT_KEY, []).append(review)
        result = execute_cash_flow_request_use_case(snapshot) if changes else baseline["resultSnapshot"]
        if result.get("analysisOnly") is not True or result.get("reportEligible") is not False:
            raise ValueError("편집용 Excel은 승인과 분리된 분석 계산에서만 사용할 수 있습니다.")
        return preview, snapshot, result
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except CalculationRunRepositoryError as exc:
        raise HTTPException(503, "계산 저장소를 확인하지 못했습니다. 다시 시도하세요.") from exc


def _response(preview: dict, result: dict) -> dict:
    return {
        "baseCalculationRunId": preview["baseCalculationRunId"], "previewHash": preview["previewHash"],
        "changeCount": len(preview["changes"]), "changes": preview["changes"],
        "summary": {key: result["summary"][key] for key in (
            "totalRevenue", "totalProjectCost", "maxMinus", "endingCash",
        )},
    }


@router.post("/{project_id}/cashflow-workbook-edits/preview")
def preview_workbook_edit(project_id: str, request: Request, response: Response, file: UploadFile = File(...)):
    response.headers["Cache-Control"] = "private, no-store"
    preview, _, result = _review(project_id, request, file)
    return _response(preview, result)


@router.post("/{project_id}/cashflow-workbook-edits/apply")
def save_workbook_edit(
    project_id: str, request: Request, response: Response, file: UploadFile = File(...),
    expectedPreviewHash: str = Form(..., pattern=r"^[a-f0-9]{64}$"),
):
    response.headers["Cache-Control"] = "private, no-store"
    preview, snapshot, result = _review(project_id, request, file)
    if not compare_digest(expectedPreviewHash, preview["previewHash"]):
        raise HTTPException(409, "검토한 파일이나 기준 계산이 달라졌습니다. 변경 내용을 다시 확인하세요.")
    if not preview["changes"]:
        raise HTTPException(422, "적용할 금액 변경이 없습니다.")
    calculation_id = preview["calculationRunId"]
    previous = projects._scoped_calculation_run(project_id, request, calculation_id)
    if previous is not None:
        return {**_response(preview, previous["resultSnapshot"]), "calculationRunId": calculation_id}
    digest = financial_input_hash(snapshot)
    try:
        run = upsert_calculation_run_record(project_id, {
            "calculationRunId": calculation_id, "engineKey": "cash_flow_engine",
            "engineVersion": result["engineVersion"], "financialInputHash": digest,
            "inputSnapshot": {**snapshot, "financialInputHash": digest}, "resultSnapshot": result,
            "createdAt": projects.now_iso(),
            "inputEvidenceIds": snapshot.get("inputEvidenceIds") or snapshot.get("evidenceIds") or [],
            "assumptionIds": snapshot.get("assumptionIds") or [],
            "inputDigest": {"capturePolicy": "effective_request_v1", "source": EDIT_KEY},
            "sourceLocator": result["scheduleProvenance"][EDIT_KEY],
            "outputMetrics": projects._metric_rows_from_result(result, prefix="cash_flow_engine.")
            + projects._monthly_cashflow_metric_rows(result, "cash_flow_engine"),
        })
    except CalculationRunRepositoryError as exc:
        raise HTTPException(503, "수정 계산을 저장하지 못했습니다. 다시 시도하세요.") from exc
    projects.record_sensitive_project_event(
        request, event_type="excel_cashflow_review_calculated", project_id=project_id,
        metadata={"calculationRunId": calculation_id, "baseCalculationRunId": preview["baseCalculationRunId"],
                  "workbookHash": preview["workbookHash"], "changeCount": len(preview["changes"])},
    )
    return {**_response(preview, result), "calculationRunId": run["calculationRunId"]}
