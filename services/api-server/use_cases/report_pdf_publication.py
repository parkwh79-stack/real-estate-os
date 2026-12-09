"""Authorize formal publication against the saved PDF and its reviewed layout."""

from copy import deepcopy
from hashlib import sha256
import json
from typing import Any

from db.repositories.report_repository import (
    ReportPublicationConflict,
    has_calculation_bases,
    has_cash_flow_basis,
    is_cash_flow_comparison_report,
)
from use_cases.formal_pf_cash_flow import verify_selected_cash_flow_recalculation
from use_cases.report_integrated_feasibility import (
    INTEGRATED_STATEMENT, INTEGRATED_STATEMENT_HASH, verify_integrated_statement,
)
from use_cases.report_pdf_candidate import (
    render_report_pdf_candidate,
    verify_report_pdf_candidate,
)


def supports_publication_pdf(report: dict) -> bool:
    return bool(report.get("run_id")) and not (
        is_cash_flow_comparison_report(report)
        or has_cash_flow_basis(report)
        or has_calculation_bases(report)
    )


def check_report_run_lineage(report: dict, run: dict) -> None:
    if not supports_publication_pdf(report):
        raise ReportPublicationConflict("정식 PF 실행에서 저장된 보고서에만 발행용 PDF를 준비할 수 있습니다.")
    artifacts = run.get("artifacts") or {}
    phase_report = artifacts.get("phase11Report") or {}
    run_report = artifacts.get("reportRecord") or {}
    if (
        report.get("run_id") != run.get("run_id")
        or report.get("report_id") != run_report.get("report_id")
        or report.get("version") != run_report.get("version")
        or report.get("report") != phase_report.get("report")
        or report.get("report_markdown") != phase_report.get("report_markdown")
    ):
        raise ReportPublicationConflict("보고서 본문 또는 버전이 승인 대상 PF 실행과 일치하지 않습니다.")
    basis = artifacts.get("formalCashFlowBasis")
    body = phase_report.get("report") or {}
    if basis is not None or body.get("formalCashFlowBasis") is not None:
        section = (body.get("sections") or {}).get("summaryCashFlow") or {}
        cash_flow = artifacts.get("cashFlowRunResult") or {}
        if (
            not isinstance(basis, dict) or body.get("formalCashFlowBasis") != basis
            or section.get("calculationRunId") != basis.get("calculationRunId")
            or section.get("summary") != cash_flow.get("summary")
            or section.get("rows") != cash_flow.get("monthlyCashFlow")
            or section.get("periodBasis") != cash_flow.get("periodBasis")
        ):
            raise ReportPublicationConflict("보고서의 현금흐름이 선택한 저장 계산과 일치하지 않습니다.")
        try:
            verify_selected_cash_flow_recalculation(basis, artifacts.get("cashFlowRunRequest"), cash_flow)
        except (TypeError, ValueError) as exc:
            raise ReportPublicationConflict("선택한 저장 계산의 입력과 결과를 확인할 수 없습니다.") from exc
    from use_cases.report_discount_stress import SECTION, discount_stress_section

    sections = body.get("sections") or {}
    if SECTION in sections:
        sensitivity = discount_stress_section(
            artifacts.get("stressTest") or {}, parent_id=basis["calculationRunId"],
            financial_hash=basis["effectiveInputHash"],
        ) if isinstance(basis, dict) and basis.get("calculationRunId") and basis.get("effectiveInputHash") else None
        if sensitivity is None or sections[SECTION] != sensitivity:
            raise ReportPublicationConflict("할인 민감도와 최소 EXIT가 승인 대상 현금흐름 계산과 일치하지 않습니다.")
    if INTEGRATED_STATEMENT in body or INTEGRATED_STATEMENT_HASH in body or INTEGRATED_STATEMENT in artifacts:
        try:
            if not basis or body.get(INTEGRATED_STATEMENT) != artifacts.get(INTEGRATED_STATEMENT):
                raise ValueError("Integrated feasibility report lineage differs")
            verify_integrated_statement(body, calculation_run_id=basis["calculationRunId"],
                                        request=artifacts["cashFlowRunRequest"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ReportPublicationConflict("통합 사업수지가 선택한 저장 계산과 일치하지 않습니다.") from exc


def run_for_report(orchestrations: Any, report: dict) -> dict:
    run = orchestrations.get(report["project_id"], report["run_id"])
    if run is None:
        raise ReportPublicationConflict("보고서의 PF 심사 실행을 찾을 수 없습니다.")
    check_report_run_lineage(report, run)
    return run


def _canonical_digest(value: dict | list) -> str:
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return sha256(data).hexdigest()


def _layout_key(report: dict, layout: dict) -> str:
    metadata = report.get("metadata") or {}
    return _canonical_digest([
        report.get("template"), metadata.get("applied_template_id"),
        metadata.get("applied_template_version"), layout["baselineId"],
    ])


def _comparison_layout(layout: dict) -> dict:
    return {key: layout[key] for key in (
        "schemaVersion", "rendererVersion", "baselineId",
        "pageCount", "pageHashes", "normalizedSha256",
    )}


def _candidate(record: dict, export_id: str | None = None) -> tuple[dict, dict] | None:
    for exported in reversed(record.get("exports") or []):
        if export_id is not None and exported.get("export_id") != export_id:
            continue
        if exported.get("pdf_layout") is not None:
            try:
                return exported, verify_report_pdf_candidate(record, exported)
            except ValueError as exc:
                raise ReportPublicationConflict("저장된 발행용 PDF의 파일 또는 검증값이 일치하지 않습니다.") from exc
    return None


def prepare_publication_pdf(reports: Any, report: dict, run: dict) -> None:
    check_report_run_lineage(report, run)
    if report.get("status") == "published" or _candidate(report):
        return
    if (run.get("executionStatus") or run.get("status")) not in {"completed", "completed_with_warnings"}:
        raise ReportPublicationConflict("PF 실행이 완료되면 발행용 PDF를 준비할 수 있습니다.")
    reports.add_export(report, render_report_pdf_candidate(report))


def register_publication_pdf_reference(
    references: Any, tenant_id: str, report: dict, run: dict, *,
    export_id: str, pdf_sha256: str, reviewer: str, reviewed_at: str, reason: str,
) -> None:
    check_report_run_lineage(report, run)
    if report.get("status") == "published":
        raise ReportPublicationConflict("발행된 보고서는 새로운 PDF 기준으로 등록할 수 없습니다.")
    candidate = _candidate(report, export_id)
    if candidate is None or candidate[1]["pdfSha256"] != pdf_sha256:
        raise ReportPublicationConflict("화면에서 검토한 PDF를 다시 열고 파일 검증값을 확인하세요.")
    exported, layout = candidate
    if not reviewer or not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 1000:
        raise ReportPublicationConflict("검토 사유를 1~1,000자로 입력하세요.")
    scope_key = _layout_key(report, layout)
    receipt = {
        "schemaVersion": "realytics-report-pdf-reference-v1",
        "tenantId": tenant_id,
        "projectId": report["project_id"],
        "scopeKey": scope_key,
        "sourceReportId": report["report_id"],
        "sourceExportId": exported["export_id"],
        "sourcePdfSha256": layout["pdfSha256"],
        "layout": _comparison_layout(layout),
        "reviewedBy": reviewer,
        "reviewedAt": reviewed_at,
        "reason": reason.strip(),
    }
    existing = references.get(tenant_id, report["project_id"], scope_key)
    if existing is None:
        references.register(tenant_id, report["project_id"], scope_key, receipt)
    elif not (
        all(existing.get(key) == value for key, value in receipt.items() if key != "reviewedAt")
        and existing.get("reviewedAt")
    ):
        raise ReportPublicationConflict("이 PDF 지면의 검토 기준이 이미 등록됐습니다. 상태를 다시 불러오세요.")


def _check_reference(reports: Any, tenant_id: str, report: dict, layout: dict, receipt: dict) -> None:
    project_id = report["project_id"]
    if (
        receipt.get("schemaVersion") != "realytics-report-pdf-reference-v1"
        or receipt.get("tenantId") != tenant_id
        or receipt.get("projectId") != project_id
        or receipt.get("scopeKey") != _layout_key(report, layout)
        or receipt.get("layout") != _comparison_layout(layout)
        or not all(isinstance(receipt.get(key), str) and receipt[key].strip() for key in (
            "sourceReportId", "sourceExportId", "sourcePdfSha256", "reviewedBy", "reviewedAt", "reason",
        ))
    ):
        raise ReportPublicationConflict("등록된 PDF 검토 기준을 검증할 수 없습니다.")
    source = report if receipt["sourceReportId"] == report["report_id"] else reports.get(
        project_id, receipt["sourceReportId"],
    )
    archived = _candidate(source, receipt["sourceExportId"]) if source else None
    if (
        archived is None
        or _comparison_layout(archived[1]) != receipt["layout"]
        or archived[1]["pdfSha256"] != receipt["sourcePdfSha256"]
        or _layout_key(source, archived[1]) != receipt["scopeKey"]
    ):
        raise ReportPublicationConflict("검토 기준의 원본 PDF 또는 파일 검증값을 확인할 수 없습니다.")


def publication_pdf_state(reports: Any, references: Any, tenant_id: str, report: dict) -> dict:
    if report.get("status") == "published":
        package = (report.get("publication") or {}).get("decisionPackage") or {}
        proof = package.get("publicationPdf")
        if proof is None and package.get("schemaVersion") != "realytics-decision-package-manifest-v2":
            return {"status": "legacy_published"}
        verify_bound_publication_pdf(report, proof, required=True)
        return {"status": "published", **proof}
    if not supports_publication_pdf(report):
        return {"status": "not_applicable"}
    candidate = _candidate(report)
    if candidate is None:
        return {"status": "not_prepared"}
    exported, layout = candidate
    state = {"exportId": exported["export_id"], **{
        key: layout[key] for key in ("pdfSha256", "baselineId", "pageCount", "rendererVersion")
    }}
    receipt = references.get(tenant_id, report["project_id"], _layout_key(report, layout))
    if receipt is None:
        return {"status": "reference_required", **state}
    _check_reference(reports, tenant_id, report, layout, receipt)
    return {"status": "verified", **state, "referenceReceiptSha256": _canonical_digest(receipt)}


def publication_pdf_proof(reports: Any, references: Any, tenant_id: str, report: dict) -> dict:
    if references is None:
        raise ReportPublicationConflict("발행용 PDF 검토 기준 저장소를 사용할 수 없습니다.")
    state = publication_pdf_state(reports, references, tenant_id, report)
    if state.pop("status") != "verified":
        raise ReportPublicationConflict("정식 발행 전에 저장된 PDF를 확인하고 검토 기준을 등록하세요.")
    return state


def verify_bound_publication_pdf(record: dict, proof: dict | None, *, required: bool) -> dict | None:
    if proof is None and not required:
        return None  # existing publications created under the previous contract
    candidate = _candidate(record, proof.get("exportId")) if isinstance(proof, dict) and proof.get("exportId") else None
    if candidate is None or any(proof.get(key) != candidate[1][key] for key in (
        "pdfSha256", "baselineId", "pageCount", "rendererVersion",
    )):
        raise ReportPublicationConflict("정식 발행 기록이 지정한 PDF의 파일 검증값이 일치하지 않습니다.")
    receipt_hash = proof.get("referenceReceiptSha256")
    if not isinstance(receipt_hash, str) or len(receipt_hash) != 64 or any(
        ch not in "0123456789abcdef" for ch in receipt_hash
    ):
        raise ReportPublicationConflict("정식 발행 기록의 PDF 기준 검토 검증값이 없습니다.")
    return candidate[0]


def apply_verified_pdf_quality(run: dict, proof: dict) -> None:
    from agents.orchestration_agent import OrchestrationAgent

    quality = OrchestrationAgent()._quality_check(
        run, {"status": "passed", "total_pages": proof["pageCount"]},
        {
            "status": "passed", "baseline_reviewed": True,
            "pages_compared": proof["pageCount"], "baseline_id": proof["baselineId"],
            "pdf_sha256": proof["pdfSha256"], "export_id": proof["exportId"],
        },
    )
    run["artifacts"]["qualityCheck"] = quality


def readiness_with_pdf_proof(run: dict, proof: dict) -> dict:
    from use_cases.orchestration_approval import refresh_approval_readiness_gate

    assessed = deepcopy(run)
    apply_verified_pdf_quality(assessed, proof)
    return refresh_approval_readiness_gate(assessed)
