"""Tenant-aware durable PF review job API.

The router is built with project-domain callbacks so async execution does not
reach into the monolithic projects router through a circular import.
"""

from __future__ import annotations

from typing import Any, Callable, Dict

from fastapi import APIRouter, HTTPException, Request

from core.authz import authorize_request
from storage import storage_backend
from use_cases.async_jobs import (
    cancel_pf_review_job,
    get_job_store,
    recover_interrupted_jobs,
    submit_pf_review_job,
)


ProjectLookup = Callable[[str, str], Dict[str, Any] | None]
ProjectSourceBuilder = Callable[
    [str, Dict[str, Any], Dict[str, Any]], Dict[str, Any]
]
RepositoryFactory = Callable[[str], Any]


def verified_pf_review_options(identity: Dict[str, Any], supplied_options: Any) -> Dict[str, Any]:
    """Bind the persisted PF maker and worker role to the authenticated principal."""
    user = identity.get("user") or {}
    actor_id = str(user.get("userId") or "").strip()
    tenant_id = str(user.get("tenantId") or "").strip()
    if identity.get("authenticated") is not True or not actor_id:
        raise HTTPException(status_code=401, detail={"error": "authentication_required", "scope": "pf_review_orchestration"})
    if not tenant_id:
        raise HTTPException(status_code=401, detail={"error": "tenant_required"})
    if supplied_options is not None and not isinstance(supplied_options, dict):
        raise HTTPException(status_code=422, detail={"error": "invalid_pf_review_options"})
    role = identity.get("role") or user.get("role")
    options = dict(supplied_options or {})
    options.pop("actor_roles", None)
    options.pop("role", None)
    options.update(
        user_id=actor_id, requestedBy=actor_id, requested_by=actor_id,
        tenantId=tenant_id, tenant_id=tenant_id, actorRoles=[role] if role else [],
    )
    return options


def build_project_jobs_router(
    *,
    project_lookup: ProjectLookup,
    source_builder: ProjectSourceBuilder,
    orchestration_repository_factory: RepositoryFactory,
) -> APIRouter:
    router = APIRouter(prefix="/projects", tags=["project-jobs"])

    def require_tenant(identity: Dict[str, Any]) -> str:
        tenant_id = str(((identity.get("user") or {}).get("tenantId")) or "").strip()
        if not tenant_id:
            raise HTTPException(
                status_code=401,
                detail={"error": "tenant_required"},
            )
        return tenant_id

    def require_project(project_id: str, tenant_id: str) -> Dict[str, Any]:
        project = project_lookup(project_id, tenant_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        return project

    @router.post("/{project_id}/orchestrations/pf-review/async")
    def start_pf_review_job(
        project_id: str,
        request: Request,
        input_data: Dict[str, Any] | None = None,
    ):
        identity = authorize_request(request, "project:analyze")
        input_data = input_data or {}
        options = verified_pf_review_options(identity, input_data.get("options"))
        tenant_id = options["tenantId"]
        project = require_project(project_id, tenant_id)
        source_data = source_builder(project_id, input_data, project)
        job = submit_pf_review_job(
            orchestration_repository_factory(tenant_id),
            project_id,
            source_data,
            options,
            background=True,
        )
        return {"job": job}

    @router.get("/{project_id}/jobs")
    def list_jobs(project_id: str, request: Request, limit: int = 50):
        identity = authorize_request(request, "project:read")
        require_project(project_id, require_tenant(identity))
        return {"jobs": get_job_store().list(project_id=project_id, limit=limit)}

    @router.get("/{project_id}/jobs/{job_id}")
    def get_job(project_id: str, job_id: str, request: Request):
        identity = authorize_request(request, "project:read")
        require_project(project_id, require_tenant(identity))
        job = get_job_store().get(job_id)
        if job is None or job.get("projectId") != project_id:
            raise HTTPException(status_code=404, detail="Job not found")
        return job

    @router.delete("/{project_id}/jobs/{job_id}")
    def cancel_job(project_id: str, job_id: str, request: Request):
        identity = authorize_request(request, "project:analyze")
        require_project(project_id, require_tenant(identity))
        job = get_job_store().get(job_id)
        if job is None or job.get("projectId") != project_id:
            raise HTTPException(status_code=404, detail="Job not found")
        user = identity.get("user") or {}
        return {
            "job": cancel_pf_review_job(
                job_id,
                reason=f"Cancelled by {user.get('userId') or 'unknown'}",
            )
        }

    def resubmit(old_job: Dict[str, Any]) -> Dict[str, Any] | None:
        project_id = str(old_job.get("projectId") or "")
        payload = (old_job.get("params") or {}).get("inputData") or {}
        options = payload.get("options", {})
        tenant_id = str(
            options.get("tenantId") or options.get("tenant_id") or ""
        ).strip()
        if not project_id or not tenant_id:
            return None
        project = project_lookup(project_id, tenant_id)
        if project is None:
            return None
        source_data = source_builder(project_id, payload, project)
        return submit_pf_review_job(
            orchestration_repository_factory(tenant_id),
            project_id,
            source_data,
            options,
            background=True,
            resume_payload=payload,
            recovered_from=old_job.get("jobId"),
        )

    @router.post("/{project_id}/jobs/recover")
    def recover_jobs(project_id: str, request: Request):
        identity = authorize_request(request, "project:analyze")
        require_project(project_id, require_tenant(identity))
        if storage_backend() == "postgres":
            raise HTTPException(
                status_code=409,
                detail={
                    "error": "pf_review_worker_manages_recovery",
                    "message": "작업 서버가 중단된 PF 심사를 자동 복구합니다. 실행 상태를 다시 확인하세요.",
                },
            )
        return recover_interrupted_jobs(resubmit, project_id=project_id)

    return router
