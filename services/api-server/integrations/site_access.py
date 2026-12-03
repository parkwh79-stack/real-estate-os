"""Read-only site accessibility lookup from configured production providers."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from math import asin, cos, radians, sin, sqrt
import os
import re
from threading import BoundedSemaphore
from typing import Any
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from legal_intelligence.resilience import TokenBucketProviderRateLimiter

KAKAO_SOURCE = {
    "name": "카카오맵 장소 검색",
    "url": "https://developers.kakao.com/docs/ko/kakaomap/rest-api",
}
TAGO_SOURCE = {
    "name": "국토교통부 TAGO 버스정류소",
    "url": "https://www.data.go.kr/data/15096280/standard.do",
}
_KAKAO_ORIGIN = "https://dapi.kakao.com/v2/local/search/"
_TAGO_URL = "https://apis.data.go.kr/1613000/BusSttnInfoInqireService/getCrdntPrxmtSttnList"
_TAGO_RADIUS_M = 500
_RESPONSE_LIMIT = 512 * 1024
_TIMEOUT_SECONDS = 4
# At most two interactive lookups per process. No background prefetch or retries.
_LOOKUP_SLOTS = BoundedSemaphore(value=2)
_LOOKUP_RATE = TokenBucketProviderRateLimiter(capacity=2, refill_tokens_per_second=1 / 15)
_CATEGORY_SEARCHES = {
    "rail_station": ("SW8",),
    "park": ("공원",),
    "daily_amenity": ("CS2", "MT1"),
    "community_facility": ("SC4", "CT1", "PO3"),
    "bus_stop": ("TAGO",),
}
_PARK_TYPES = {
    "공원", "근린공원", "도시공원", "도시근린공원", "어린이공원",
    "생활권공원", "소공원", "체육공원", "수변공원", "문화공원",
}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        return None


@dataclass(frozen=True)
class SearchResult:
    status: str
    items: tuple[dict, ...] = ()


class ResponseUnavailable(ValueError):
    """Missing, refused or invalid response from a provider."""


def _download_json(url: str, params: dict, *, kakao_key: str = "") -> dict:
    headers = {"Accept": "application/json"}
    if kakao_key:
        headers["Authorization"] = f"KakaoAK {kakao_key}"
    request = Request(f"{url}?{urlencode(params)}", headers=headers)
    with build_opener(NoRedirect()).open(request, timeout=_TIMEOUT_SECONDS) as response:
        raw = response.read(_RESPONSE_LIMIT + 1)
    if len(raw) > _RESPONSE_LIMIT:
        raise ResponseUnavailable("response size")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ResponseUnavailable("response object")
    return data


def _coordinate(value: Any, lower: float, upper: float) -> float:
    if isinstance(value, bool):
        raise ValueError("invalid coordinate")
    numeric = float(value)
    if not lower <= numeric <= upper:
        raise ValueError("coordinate range")
    return numeric


def _distance_m(lat: float, lng: float, place_lat: float, place_lng: float) -> float:
    d_lat = radians(place_lat - lat)
    d_lng = radians(place_lng - lng)
    a = sin(d_lat / 2) ** 2 + cos(radians(lat)) * cos(radians(place_lat)) * sin(d_lng / 2) ** 2
    return 2 * 6_371_008.8 * asin(sqrt(min(1, a)))


def _place_id(value: Any) -> str:
    if isinstance(value, (int, str)) and not isinstance(value, bool):
        identifier = str(value).strip()
        if re.fullmatch(r"[A-Za-z0-9_-]{1,50}", identifier):
            return identifier
    raise ValueError("invalid place identifier")


def _place_name(value: Any) -> str:
    if isinstance(value, str) and value.strip():
        return " ".join(value.split())[:160]
    raise ValueError("place name missing")


def _kakao_search(
    key: str, category: str, query: str, center: tuple[float, float], radius_m: int,
) -> SearchResult:
    if not key:
        return SearchResult("not_configured")
    lat, lng = center
    params: dict[str, int | float | str] = {"x": lng, "y": lat, "radius": radius_m, "sort": "distance", "size": 15}
    if category == "park":
        params["query"] = query
        path = "keyword.json"
    else:
        params["category_group_code"] = query
        path = "category.json"
    try:
        data = _download_json(_KAKAO_ORIGIN + path, params, kakao_key=key)
        documents = data.get("documents")
        metadata = data.get("meta")
        if not isinstance(documents, list) or not isinstance(metadata, dict):
            raise ResponseUnavailable("invalid kakao response")
        total = metadata.get("total_count")
        if not isinstance(total, int) or isinstance(total, bool) or total < len(documents):
            raise ResponseUnavailable("invalid kakao count")
        incomplete = category == "park" or metadata.get("is_end") is not True or total > len(documents)
        items = []
        for doc in documents[:15]:
            try:
                if category == "park":
                    labels = [value.strip() for value in str(doc.get("category_name", "")).split(">")]
                    if not _PARK_TYPES.intersection(labels):
                        continue
                elif doc.get("category_group_code") != query:
                    incomplete = True
                    continue
                place_lat = _coordinate(doc["y"], -90, 90)
                place_lng = _coordinate(doc["x"], -180, 180)
                distance = _distance_m(lat, lng, place_lat, place_lng)
                if distance > radius_m:
                    continue
                identifier = _place_id(doc["id"])
                items.append({
                    "id": f"kakao:{identifier}",
                    "name": _place_name(doc["place_name"]),
                    "distanceM": round(distance),
                    "lat": place_lat,
                    "lng": place_lng,
                    "sourceUrl": f"https://place.map.kakao.com/{identifier}",
                })
            except (AttributeError, KeyError, ValueError, TypeError):
                incomplete = True
    except (OSError, ValueError, TypeError):
        return SearchResult("provider_unavailable")
    return SearchResult("partial" if incomplete else "available", tuple(items))


def _tago_search(key: str, center: tuple[float, float], radius_m: int) -> SearchResult:
    if not key:
        return SearchResult("not_configured")
    lat, lng = center
    try:
        data = _download_json(_TAGO_URL, {
            "serviceKey": key, "gpsLati": lat, "gpsLong": lng,
            "_type": "json", "pageNo": 1, "numOfRows": 100,
        })
        wrapper = data.get("response")
        if not isinstance(wrapper, dict) or str(wrapper.get("header", {}).get("resultCode")) not in {"00", "0"}:
            raise ResponseUnavailable("tago request failed")
        body = wrapper.get("body")
        if not isinstance(body, dict):
            raise ResponseUnavailable("invalid tago body")
        total = int(body["totalCount"])
        if total < 0:
            raise ResponseUnavailable("invalid tago count")
        container = body.get("items")
        if isinstance(container, dict):
            raw = container.get("item", [])
            if isinstance(raw, dict):
                raw = [raw]
        elif total == 0 and container in (None, "", []):
            raw = []
        else:
            raise ResponseUnavailable("invalid tago items")
        if not isinstance(raw, list) or len(raw) > total or (total and not raw):
            raise ResponseUnavailable("inconsistent tago items")
        incomplete = total > min(len(raw), 100)
        items = []
        for item in raw[:100]:
            try:
                place_lat = _coordinate(item["gpslati"], -90, 90)
                place_lng = _coordinate(item["gpslong"], -180, 180)
                distance = _distance_m(lat, lng, place_lat, place_lng)
                if distance > radius_m:
                    continue
                identifier = _place_id(item["nodeid"])
                items.append({
                    "id": f"tago:{identifier}",
                    "name": _place_name(item["nodenm"]),
                    "distanceM": round(distance),
                    "lat": place_lat,
                    "lng": place_lng,
                    "sourceUrl": TAGO_SOURCE["url"],
                })
            except (KeyError, ValueError, TypeError):
                incomplete = True
    except (AttributeError, KeyError, OSError, ValueError, TypeError):
        return SearchResult("provider_unavailable")
    return SearchResult("partial" if incomplete else "available", tuple(items))


def _deduplicate(items: list[dict], category: str) -> list[dict]:
    ordered = sorted(items, key=lambda item: (item["distanceM"], item["id"]))
    unique = []
    ids = set()
    station_names: dict[str, list[dict]] = {}
    for item in ordered:
        if item["id"] in ids:
            continue
        ids.add(item["id"])
        if category == "rail_station":
            # Nearby line-specific records of one transfer station count once.
            # Use the station name without the feed's trailing line label.
            name = re.split(r"(?<=역)\s*(?:[0-9]+호선|[가-힣][가-힣0-9 ]*선)\s*$", item["name"], maxsplit=1)[0]
            same_name = station_names.setdefault(name, [])
            if any(_distance_m(item["lat"], item["lng"], x["lat"], x["lng"]) <= 180 for x in same_name):
                continue
            same_name.append(item)
        unique.append(item)
    return unique


def _category_payload(category: str, searches: list[SearchResult], radius_m: int) -> dict:
    statuses = {search.status for search in searches}
    successful = statuses.intersection({"available", "partial"})
    if successful:
        status = "available" if statuses == {"available"} else "partial"
    else:
        status = "not_configured" if statuses == {"not_configured"} else "provider_unavailable"
    candidates = _deduplicate([item for search in searches for item in search.items], category)
    return {
        "id": category,
        "status": status,
        "radiusM": radius_m,
        "count": len(candidates) if successful else None,
        "examples": candidates[:5],
        "source": TAGO_SOURCE if category == "bus_stop" else KAKAO_SOURCE,
    }


def query_site_access(center: tuple[float, float], radius_m: int) -> dict:
    """Bounded point searches. Only explicit free-quota provider configurations."""
    bus_radius = min(radius_m, _TAGO_RADIUS_M)
    kakao_key = os.environ.get("REALYTICS_SITE_ACCESS_KAKAO_FREE_KEY", "").strip()
    tago_key = os.environ.get("REALYTICS_SITE_ACCESS_TAGO_KEY", "").strip()
    if not (kakao_key or tago_key):
        return {
            "status": "not_configured",
            "categories": [
                _category_payload(category, [SearchResult("not_configured")],
                                  bus_radius if category == "bus_stop" else radius_m)
                for category in _CATEGORY_SEARCHES
            ],
            "observedAt": None,
        }
    if not _LOOKUP_RATE.acquire("site-access").allowed or not _LOOKUP_SLOTS.acquire(blocking=False):
        return {"status": "busy", "categories": [], "observedAt": None}
    try:
        with ThreadPoolExecutor(max_workers=5) as pool:
            tasks = {}
            for category, searches in _CATEGORY_SEARCHES.items():
                if category == "bus_stop":
                    tasks[category] = [pool.submit(_tago_search, tago_key, center, bus_radius)]
                else:
                    tasks[category] = [
                        pool.submit(_kakao_search, kakao_key, category, query, center, radius_m)
                        for query in searches
                    ]
            categories = [
                _category_payload(category, [task.result() for task in searches],
                                  bus_radius if category == "bus_stop" else radius_m)
                for category, searches in tasks.items()
            ]
    finally:
        _LOOKUP_SLOTS.release()
    states = {category["status"] for category in categories}
    status = "available" if states == {"available"} else "partial"
    if not states.intersection({"available", "partial"}):
        status = "not_configured" if states == {"not_configured"} else "provider_unavailable"
    return {"status": status, "categories": categories, "observedAt": datetime.now(timezone.utc).isoformat()}
