"""Save and reopen analysis-only PF draw schedules and term sheets."""
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from core.authz import authorize_request, enforce_project_tenant_scope
from db.repositories.calculation_run_repository import CalculationRunRepositoryError
from routers import projects
from storage import upsert_calculation_run_record
from use_cases.cash_flow_comparison import content_hash
from use_cases.report_pf_funding import validate_funding_basis
from use_cases.pf_liquidity_sizing import ENGINE_KEY, PfSizingRequest, build_sizing_record
from use_cases.pf_sizing_term_sheet import export_pf_sizing_term_sheet
from use_cases.pf_sizing_workbook import export_pf_sizing_workbook


router = APIRouter(prefix="/projects", tags=["indicative PF sizing"])


def _scope(project_id: str, request: Request, permission: str) -> tuple[dict, dict]:
    authorization = authorize_request(request, permission) or {}
    project = projects.authoritative_project(project_id, request)
    enforce_project_tenant_scope(request, project)
    return project, authorization


def _record(project_id: str, request: Request, run_id: str, engine_key: str) -> dict:
    record = projects._scoped_calculation_run(project_id, request, run_id)
    if not record or record.get("engineKey") != engine_key or str(record.get("projectId")) != project_id:
        raise HTTPException(404, "이 프로젝트에서 선택한 계산을 찾을 수 없습니다.")
    return record


@router.get("/{project_id}/pf-liquidity-sizing")
def list_sizing(
    project_id: str, request: Request, response: Response,
    anchor_calculation_run_id: str = Query(min_length=1, max_length=200),
):
    payload = projects.list_project_calculation_runs(project_id, request, engine_key=ENGINE_KEY, limit=30)
    records = []
    for record in payload["records"]:
        inputs = record["inputSnapshot"]
        if inputs.get("parentCalculationRunId") == anchor_calculation_run_id:
            result = record["resultSnapshot"]["sizing"]
            records.append({"calculationRunId": record["calculationRunId"], "createdAt": record.get("createdAt"),
                "stage": inputs["stage"], "drawMonth": result["drawMonth"], "principalWon": result["principalWon"],
                "comparison": "comparison" in record["resultSnapshot"]})
    response.headers["Cache-Control"] = "private, no-store"
    return {"records": records}


@router.post("/{project_id}/pf-liquidity-sizing")
def run_pf_liquidity_sizing(project_id: str, request: Request, response: Response, inputs: PfSizingRequest):
    project, authorization = _scope(project_id, request, "project:analyze")
    anchor = _record(project_id, request, inputs.anchorCalculationRunId, "cash_flow_engine")
    try:
        archive = projects._archived_workbook_for_run(project_id, project, request, anchor,
            allow_archived_detail="evidence:read" in authorization.get("permissions", [])) if inputs.compareDrawStrategies else None
        draft = build_sizing_record(anchor, inputs, archived_workbook=archive,
                                    project_name=str(project.get("name") or project.get("project_name") or f"프로젝트 {project_id}"))
    except (IndexError, KeyError, TypeError, ValueError) as exc:
        message = str(exc) if isinstance(exc, ValueError) else "기준 잔액의 원 단위 금액을 확인해 주세요."
        raise HTTPException(422, message) from exc
    response.headers["Cache-Control"] = "private, no-store"
    run_id = draft["calculationRunId"]
    existing = projects._scoped_calculation_run(project_id, request, run_id)
    if existing:
        return existing
    try:
        saved = upsert_calculation_run_record(project_id, draft)
    except CalculationRunRepositoryError as exc:
        raise HTTPException(503, "조달 검토 결과를 저장하지 못했습니다. 다시 시도해 주세요.") from exc
    projects.record_sensitive_project_event(
        request, event_type="indicative_pf_sizing_created", project_id=project_id,
        metadata={"calculationRunId": run_id, "baseCalculationRunId": inputs.anchorCalculationRunId,
                  "stage": inputs.stage, "basisMode": inputs.basisMode},
    )
    return saved


class FundingReportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sourceReportId: str | None = Field(default=None, min_length=1, max_length=200)


def _basis_reference(record: dict) -> dict:
    return {
        "calculationRunId": record["calculationRunId"],
        "inputHash": content_hash(record["inputSnapshot"]),
        "resultHash": content_hash(record["resultSnapshot"]),
    }


@router.post("/{project_id}/pf-liquidity-sizing/{run_id}/report")
def create_funding_review_report(project_id: str, run_id: str, request: Request, inputs: FundingReportRequest):
    _scope(project_id, request, "report:export")
    run = _record(project_id, request, run_id, ENGINE_KEY)
    parent = _record(project_id, request, run["inputSnapshot"]["parentCalculationRunId"], "cash_flow_engine")
    existing_runs = {}
    try:
        validate_funding_basis(parent, run)
        if inputs.sourceReportId is not None:
            original = projects.report_repository(request).get(project_id, inputs.sourceReportId)
            if original is None:
                raise HTTPException(404, "참조할 PF 보고서를 찾지 못했습니다.")
            body = original["report"]
            validate_funding_basis(body.get("cashFlowCalculationSnapshot"), run)
            existing_runs = body.get("calculationSnapshots") or {}
            if (existing_runs.get(ENGINE_KEY) or {}).get("calculationRunId") == run_id:
                return {"report_id": original["report_id"], "status": original["status"]}
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(409, "같은 저장 현금흐름으로 작성한 PF 비교와 보고서를 선택해 주세요.") from exc
    return projects.generate_report(project_id, request, {
        "cashFlowBasis": _basis_reference(parent),
        "calculationBases": {
            **{key: _basis_reference(record) for key, record in existing_runs.items() if key != ENGINE_KEY},
            ENGINE_KEY: _basis_reference(run),
        },
    })



@router.get("/{project_id}/pf-liquidity-sizing/{run_id}/download")
def download_sizing(
    project_id: str, run_id: str, request: Request,
    format: Literal["xlsx", "pdf", "docx", "markdown"] = "docx",
):
    _scope(project_id, request, "report:export")
    record = _record(project_id, request, run_id, ENGINE_KEY)
    if format == "xlsx":
        content = export_pf_sizing_workbook(record)
        media = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        name = "PF 자금조달 검토.xlsx"
    else:
        content, media, name = export_pf_sizing_term_sheet(record["resultSnapshot"]["termSheet"], format)
    return Response(content=content, media_type=media, headers={
        "Cache-Control": "private, no-store",
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name, safe='')}",
    })
