from __future__ import annotations

from fastapi import APIRouter, Query, Request, Response

from core.authz import authorize_request, enforce_project_tenant_scope
from integrations.site_access import query_site_access
from integrations.vworld import fetch_parcel_geometry_by_pnu
from routers.projects import attach_persisted_land_evidence, authoritative_project
from use_cases.map_intelligence import build_project_map_intelligence, project_map_parcels
from use_cases.parcel_pnu_resolution import parcel_pnu

router = APIRouter(prefix="/projects", tags=["market"])
SCHEMA_VERSION = "realytics-site-access-v1"


def _site_center(project: dict, focus_pnu: str | None) -> tuple[dict | None, str | None]:
    parcels = [
        row for row in project_map_parcels(project)
        if row.get("excludedFromProject") is not True and row.get("includedInProject") is not False
    ]
    if focus_pnu:
        parcels = [row for row in parcels if parcel_pnu(row) == focus_pnu]
    # A representative point is permitted only for selected, identified parcel
    # geometry. Do not average a partially located footprint or use map defaults.
    valid = build_project_map_intelligence(project, parcels=parcels)
    features = valid["parcelGeoJson"]["features"]
    if not features or any(not f["properties"]["pnu"] for f in features):
        return None, None
    if all(f["properties"]["geometryStatus"] == "boundary" for f in features):
        return valid["center"], "stored_parcel_boundaries"
    if len(features) == 1:
        pnu = features[0]["properties"]["pnu"]
        # This connector verifies the response contains the exact requested PNU.
        geometry, diagnostic = fetch_parcel_geometry_by_pnu(pnu, timeout=4)
        if geometry is not None and diagnostic.get("status") == "resolved":
            located = build_project_map_intelligence(project, parcels=[{**parcels[0], "geometry": geometry}])
            if located["summary"]["boundaryParcelCount"] == 1:
                return located["center"], "vworld_parcel_boundary"
    return None, None


@router.get("/{project_id}/site-access")
def get_site_access(
    project_id: str,
    request: Request,
    response: Response,
    radius_m: int = Query(500, ge=500, le=1000),
    focus_pnu: str | None = Query(None, pattern=r"^[0-9]{10}[12][0-9]{8}$"),
):
    authorize_request(request, "project:read")
    project = authoritative_project(project_id, request)
    enforce_project_tenant_scope(request, project)
    source = attach_persisted_land_evidence(project_id, project)
    center, location_basis = _site_center(source, focus_pnu)
    response.headers["Cache-Control"] = "private, no-store, max-age=0"
    payload = {
        "schemaVersion": SCHEMA_VERSION,
        "projectId": project_id,
        "center": center,
        "locationBasis": location_basis,
        "focusPnu": focus_pnu,
        "radiusM": radius_m,
        "distanceBasis": "straight_line_from_parcel_boundary_extent_center",
        "analysisOnly": True,
    }
    # Public source endpoints have Korean coverage. Do not send unrelated points.
    if center is None or not (32 <= center["lat"] <= 39 and 124 <= center["lng"] <= 132):
        return {**payload, "center": None, "locationBasis": None,
                "status": "location_required", "categories": [], "observedAt": None}
    return {**payload, **query_site_access((center["lat"], center["lng"]), radius_m)}
