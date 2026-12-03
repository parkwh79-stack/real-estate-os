from copy import deepcopy

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest

from integrations import site_access
from routers import project_site_access

PNU = "1126010300101070006"
BOUNDARY = {
    "type": "Polygon",
    "coordinates": [[[127.0859, 37.596], [127.0861, 37.596], [127.0861, 37.5962],
                     [127.0859, 37.5962], [127.0859, 37.596]]],
}
CENTER = (37.6, 127.08)


def _kakao(identifier, title, category, *, lat=37.6001, lng=127.0801, label=""):
    return {"id": identifier, "place_name": title, "category_group_code": category,
            "category_name": label, "x": lng, "y": lat}


def _kakao_result(rows, *, total=None, complete=True):
    return {"documents": rows, "meta": {"total_count": len(rows) if total is None else total,
                                        "is_end": complete}}


def test_site_access_reports_sources_partial_and_directional_stops(monkeypatch):
    monkeypatch.setenv("REALYTICS_SITE_ACCESS_KAKAO_FREE_KEY", "fixture-kakao")
    monkeypatch.setenv("REALYTICS_SITE_ACCESS_TAGO_KEY", "fixture-tago")
    kakao_rows = {
        "SW8": [
            _kakao("1", "상봉역 7호선", "SW8"),
            _kakao("2", "상봉역 경춘선", "SW8", lng=127.0802),
            _kakao("3", "또다른역", "SW8", lng=127.088),
            _kakao("4", "검색 반경 밖", "SW8", lat=37.7),
        ],
        "공원": [
            _kakao("5", "어린이공원", "", label="여행 > 공원 > 어린이공원"),
            _kakao("6", "공원약국", "", label="의료 > 약국"),
        ],
        "CS2": [_kakao("7", "편의점 A", "CS2")],
        "MT1": [],
        "SC4": [],
        "CT1": [],
        "PO3": [],
    }

    def provider(url, params, *, kakao_key=""):
        if url == site_access._TAGO_URL:
            assert params["serviceKey"] == "fixture-tago"
            assert (params["gpsLati"], params["gpsLong"]) == CENTER
            return {"response": {"header": {"resultCode": "00"},
                                 "body": {"totalCount": 4, "items": {"item": [
                                     {"nodeid": "1", "nodenm": "같은명칭", "gpslati": 37.6002, "gpslong": 127.08},
                                     {"nodeid": "1", "nodenm": "같은명칭", "gpslati": 37.6002, "gpslong": 127.08},
                                     {"nodeid": "2", "nodenm": "같은명칭", "gpslati": 37.6003, "gpslong": 127.08},
                                     {"nodeid": "3", "nodenm": "500m 밖", "gpslati": 37.605, "gpslong": 127.08},
                                 ]}}}}
        assert kakao_key == "fixture-kakao"
        assert params["radius"] == 1000
        query = params.get("category_group_code") or params["query"]
        if query == "CS2":
            return _kakao_result(kakao_rows[query], total=25, complete=False)
        return _kakao_result(kakao_rows[query])

    monkeypatch.setattr(site_access, "_download_json", provider)
    data = site_access.query_site_access(CENTER, 1000)
    assert data["status"] == "partial"
    cases = {row["id"]: row for row in data["categories"]}
    assert cases["rail_station"]["count"] == 2
    assert cases["rail_station"]["examples"][0]["sourceUrl"] == "https://place.map.kakao.com/1"
    assert cases["bus_stop"]["count"] == 2
    assert cases["bus_stop"]["radiusM"] == 500
    assert cases["bus_stop"]["source"] == site_access.TAGO_SOURCE
    assert cases["park"]["status"] == "partial"
    assert cases["park"]["count"] == 1
    assert cases["daily_amenity"]["count"] == 1
    assert cases["daily_amenity"]["status"] == "partial"
    assert cases["community_facility"]["status"] == "available"
    assert cases["community_facility"]["count"] == 0
    assert data["observedAt"] is not None


def test_public_providers_are_opt_in_and_bad_payload_does_not_show_zero(monkeypatch):
    monkeypatch.delenv("REALYTICS_SITE_ACCESS_KAKAO_FREE_KEY", raising=False)
    monkeypatch.delenv("REALYTICS_SITE_ACCESS_TAGO_KEY", raising=False)
    monkeypatch.setenv("KAKAO_REST_API_KEY", "unrelated-provider-key")
    monkeypatch.setenv("DATA_GO_KR_API_KEY", "unrelated-public-data-key")

    def forbidden(*args, **kwargs):
        pytest.fail("unrelated credentials must not be reused")

    monkeypatch.setattr(site_access, "_download_json", forbidden)
    result = site_access.query_site_access(CENTER, 500)
    assert result["status"] == "not_configured"
    assert all(row["count"] is None for row in result["categories"])

    monkeypatch.setenv("REALYTICS_SITE_ACCESS_TAGO_KEY", "tag-fixture")
    monkeypatch.setattr(site_access, "_download_json", lambda *args, **kwargs: {"response": {"header": {"resultCode": "30"}}})
    result = site_access.query_site_access(CENTER, 500)
    bus = next(row for row in result["categories"] if row["id"] == "bus_stop")
    assert bus["status"] == "provider_unavailable"
    assert bus["count"] is None


def _client(monkeypatch, project, *, deny_tenant=False):
    def check_auth(_request, permission):
        assert permission == "project:read"

    def check_scope(_request, data):
        assert data is project
        if deny_tenant:
            raise HTTPException(status_code=403, detail="tenant mismatch")

    def source(project_id, _request):
        if project_id != "p":
            raise HTTPException(status_code=404)
        return project

    monkeypatch.setattr(project_site_access, "authorize_request", check_auth)
    monkeypatch.setattr(project_site_access, "authoritative_project", source)
    monkeypatch.setattr(project_site_access, "enforce_project_tenant_scope", check_scope)
    monkeypatch.setattr(project_site_access, "attach_persisted_land_evidence", lambda _id, row: row)
    app = FastAPI()
    app.include_router(project_site_access.router)
    return TestClient(app)


def test_confirmed_parcel_scope_is_read_only_and_no_store(monkeypatch):
    project = {"land_ledger": {"parcels": [{"pnu": PNU, "geometry": BOUNDARY}]}}
    before = deepcopy(project)
    client = _client(monkeypatch, project)
    calls = []

    def lookup(center, radius):
        calls.append((center, radius))
        return {"status": "not_configured", "categories": [], "observedAt": None}

    monkeypatch.setattr(project_site_access, "query_site_access", lookup)
    response = client.get(f"/projects/p/site-access?radius_m=1000&focus_pnu={PNU}")
    assert response.status_code == 200
    assert "no-store" in response.headers["cache-control"]
    data = response.json()
    assert data["schemaVersion"] == "realytics-site-access-v1"
    assert data["locationBasis"] == "stored_parcel_boundaries"
    assert data["analysisOnly"] is True
    assert calls == [(pytest.approx((37.5961, 127.0860)), 1000)]
    assert project == before
    assert client.get("/projects/p/site-access?radius_m=5000").status_code == 422
    assert client.get("/projects/other/site-access").status_code == 404


@pytest.mark.parametrize("project,params,deny_tenant", [
    ({"land": {"address": "서울특별시 중랑구"}}, "", False),
    ({"land_ledger": {"parcels": [{"pnu": PNU, "geometry": BOUNDARY}]}},
     "?focus_pnu=1126010300101080000", False),
    ({"land_ledger": {"parcels": [{"pnu": PNU, "geometry": BOUNDARY, "includedInProject": False}]}}, "", False),
    ({"land_ledger": {"parcels": [{"pnu": PNU, "geometry": BOUNDARY}]}}, "", True),
])
def test_no_external_lookup_without_confirmed_scope(monkeypatch, project, params, deny_tenant):
    def forbid(*args, **kwargs):
        pytest.fail("scope is missing; no provider should be called")

    monkeypatch.setattr(project_site_access, "query_site_access", forbid)
    monkeypatch.setattr(project_site_access, "fetch_parcel_geometry_by_pnu", forbid)
    result = _client(monkeypatch, project, deny_tenant=deny_tenant).get("/projects/p/site-access" + params)
    if deny_tenant:
        assert result.status_code == 403
    else:
        assert result.status_code == 200
        assert result.json()["status"] == "location_required"
        assert result.json()["categories"] == []


def test_focused_pnu_verifies_live_boundary_when_only_point_is_saved(monkeypatch):
    project = {"land_ledger": {"parcels": [
        {"pnu": PNU, "center": [8, 8]},
        {"pnu": "1126010300101080000"},
    ]}}
    client = _client(monkeypatch, project)
    called = []

    def cadastral(pnu, *, timeout):
        assert timeout <= 4
        called.append(pnu)
        return BOUNDARY, {"status": "resolved"}

    monkeypatch.setattr(project_site_access, "fetch_parcel_geometry_by_pnu", cadastral)
    monkeypatch.setattr(project_site_access, "query_site_access", lambda *_: {"status": "available", "categories": []})
    assert client.get("/projects/p/site-access").json()["status"] == "location_required"
    assert called == []
    response = client.get(f"/projects/p/site-access?focus_pnu={PNU}").json()
    assert response["locationBasis"] == "vworld_parcel_boundary"
    assert called == [PNU]
