"""Market-Product Pod depth (P1-04).

Adds, on top of the deterministic Marketability analysis:

1. **자료 제공주체 분류** — every market document / comparable is labelled by who
   provided it: 시행사(developer) / 매각 주관사(sales agent) / 공공데이터(public) /
   제휴(partner) / AI 자동보강(auto-supplement). An explicit ``dataProvider`` field
   wins; otherwise the source remains unattributed.
2. **시행사 vs 매각 주관사 비교분석** — proposed 분양가/흡수 가정을 제공주체별로 나란히
   비교하고, 검증된 인근 분양 사례와 기존 매매를 별도 기준으로 본다.
3. **상품유형별 분양성 Score** — 동일한 기준의 검증된 분양 계약 사례가 있을 때 예비 등급 산출.
4. **흡수율 모델** — 월별 흡수 곡선 + 완판 예상 개월.
5. **AI 추가필요작업 판단** — 결정론 gap 목록 + LLM(근거검토자) 우선순위 판단(폴백 결정론).

Invariants: deterministic numbers; the LLM only *judges what else is needed*, never
produces 분양가/흡수/score. Missing values are surfaced, never invented.
"""

from __future__ import annotations

import json
import math
import statistics
from typing import Any, Dict, Iterable, List, Optional

from agents.ai_connection import AIConnection, resolve_ai_context, safe_ai_context
from agents.market_price_benchmark import analyze_price_benchmark

MARKET_PRODUCT_DEPTH_SCHEMA_VERSION = "realytics-market-product-depth-v1"
_MOLIT_SOURCES = {"molit", "molit_rtms", "국토부 실거래가", "국토교통부 실거래가"}

PROVIDER_LABELS = {
    "developer": "시행사 제공 자료",
    "sales_agent": "매각 주관사 제공 자료",
    "public_data": "공공데이터(국토부 실거래가)",
    "partner_api": "제휴 데이터",
    "auto_supplement": "AI 자동보강",
    "unspecified": "제공주체 미상",
}


# Indicative monthly absorption benchmark (units/month share of total) by asset type.
_ABSORPTION_BENCHMARK = {
    "apartment": 0.06,
    "officetel": 0.045,
    "commercial": 0.03,
    "knowledge_industry_center": 0.035,
    "mixed_use": 0.05,
    "lodging": 0.04,
}


def _num(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        n = float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return n if math.isfinite(n) else None


def _norm_provider(raw: Any) -> Optional[str]:
    v = str(raw or "").strip().lower()
    if not v:
        return None
    if v in PROVIDER_LABELS:
        return v
    if v in {"developer", "시행사", "sponsor"}:
        return "developer"
    if v in {"sales_agent", "매각주관사", "매각 주관사", "broker", "underwriter", "주관사"}:
        return "sales_agent"
    if v in {"public", "public_data", "molit", "국토부"}:
        return "public_data"
    if v in {"partner", "partner_api", "valuemap"}:
        return "partner_api"
    if v in {"auto", "auto_supplement", "ai"}:
        return "auto_supplement"
    return None


def _infer_document_provider(doc: Dict[str, Any]) -> str:
    return _norm_provider(doc.get("dataProvider") or doc.get("provider") or doc.get("제공주체") or doc.get("sourceParty")) or "unspecified"


def _infer_comparable_provider(comp: Dict[str, Any]) -> str:
    explicit = _norm_provider(comp.get("dataProvider") or comp.get("제공주체"))
    if explicit:
        return explicit
    if comp.get("factOrigin") == "auto_supplement" or comp.get("sourceAuthority") == "benchmark_proxy":
        return "auto_supplement"
    source = str(comp.get("source") or comp.get("sourceName") or "").lower()
    if source.strip() in _MOLIT_SOURCES:
        return "public_data"
    if source.strip() == "valuemap":
        return "partner_api"
    return "unspecified"


class MarketProductDepthAgent:
    def __init__(self, ai: Optional[AIConnection] = None) -> None:
        self.ai = ai or AIConnection()

    def analyze(
        self,
        project_data: Dict[str, Any],
        marketability: Optional[Dict[str, Any]] = None,
        *,
        options: Optional[Dict[str, Any]] = None,
        reviewed_market_evidence: Iterable[dict] = (),
    ) -> Dict[str, Any]:
        if marketability is None:
            marketability = project_data.get("marketabilityAnalysis") or project_data.get("marketability") or {}
        options = options or {}

        provenance = self._classify_sources(project_data, marketability)
        public_median = self._public_median(project_data, marketability)
        price_benchmark = analyze_price_benchmark(project_data, reviewed_market_evidence=reviewed_market_evidence)
        comparison = self._compare_providers(project_data, public_median, price_benchmark)
        product_scores = self._product_scores(price_benchmark)
        absorption = self._absorption_model(
            project_data, marketability, allow_benchmark=options.get("allowPlanningBenchmark") is True,
        )
        next_actions = self._recommend_next_actions(
            project_data, marketability, provenance, comparison, absorption, price_benchmark, options,
        )

        return {
            "schemaVersion": MARKET_PRODUCT_DEPTH_SCHEMA_VERSION,
            "sourceProvenance": provenance,
            "providerComparison": comparison,
            "priceBenchmark": price_benchmark,
            "productMarketabilityScores": product_scores,
            "absorptionModel": absorption,
            "aiRecommendedNextActions": next_actions,
            "publicTransactionMedianPerPy": public_median,
            "notes": (
                "제공주체(시행사/매각주관사/공공/AI자동보강)별로 시장자료를 명명·비교합니다. "
                "검증된 분양 계약가·모집공고가·기존 매매는 별도로 비교하며 저장된 공공 실거래 중위값은 참고값으로 표시합니다."
            ),
        }

    # --- 1. provenance classification -------------------------------------
    def _classify_sources(self, project_data: Dict[str, Any], marketability: Dict[str, Any]) -> Dict[str, Any]:
        buckets: Dict[str, List[Dict[str, Any]]] = {k: [] for k in PROVIDER_LABELS}
        documents = project_data.get("source_documents") or project_data.get("sourceDocuments") or []
        archives = set()
        for doc in documents:
            if not isinstance(doc, dict):
                continue
            archive_id = doc.get("archiveId") or doc.get("originalFileHash")
            if archive_id:
                if archive_id in archives:
                    continue
                archives.add(archive_id)
            provider = _infer_document_provider(doc)
            buckets[provider].append({
                "kind": "document",
                "name": doc.get("originalFileName") or doc.get("fileName") or doc.get("documentType") or "문서",
                "documentType": doc.get("documentType") or doc.get("document_type"),
                "archiveId": archive_id,
            })
        comparables = self._comparables(project_data, marketability)
        for comp in comparables:
            provider = _infer_comparable_provider(comp)
            buckets[provider].append({
                "kind": "comparable",
                "name": comp.get("address") or comp.get("sourceName") or comp.get("source") or "비교사례",
                "pricePerPy": _num(comp.get("pricePerPy") or comp.get("rawPricePerPy")),
            })
        summary = {
            provider: {
                "label": PROVIDER_LABELS[provider],
                "count": len(items),
                "items": items[:20],
            }
            for provider, items in buckets.items()
            if items
        }
        return {
            "byProvider": summary,
            "archivedDocumentCount": len(archives),
            "partnerProvided": len(buckets["partner_api"]),
            "developerProvided": len(buckets["developer"]),
            "salesAgentProvided": len(buckets["sales_agent"]),
            "publicData": len(buckets["public_data"]),
            "autoSupplemented": len(buckets["auto_supplement"]),
            "unspecified": len(buckets["unspecified"]),
        }

    # --- 2. provider comparison -------------------------------------------
    def _compare_providers(
        self,
        project_data: Dict[str, Any],
        public_median: Optional[float],
        benchmark: Dict[str, Any],
    ) -> Dict[str, Any]:
        proposals = self._provider_proposed_prices(project_data)
        rows = []
        scoped = {}
        for provider in ("developer", "sales_agent"):
            subjects = [subject for subject in benchmark["subjects"] if subject["provider"] == provider]
            price = (subjects[0]["pricePerPy"] if len(subjects) == 1 else None) if subjects else proposals.get(provider)
            if len(subjects) == 1 and subjects[0]["baseDate"] and subjects[0]["areaSqm"] and subjects[0]["areaBasis"]:
                scoped[provider] = subjects[0]
            rows.append({
                "provider": provider,
                "label": PROVIDER_LABELS[provider],
                "proposedPricePerPy": price,
                "status": "submitted" if price or subjects else "not_submitted",
                "deltaVsPublicMedian": None,
                "assessment": "상품별 가격 비교는 동일 기준의 검증 자료에서 확인하세요." if price or subjects else "제안 분양가 미제출",
            })

        dev, sales = scoped.get("developer"), scoped.get("sales_agent")
        same_basis = (
            dev and sales and dev["productType"] and dev["productType"] == sales["productType"]
            and dev["areaBasis"] == sales["areaBasis"] and abs(dev["areaSqm"] - sales["areaSqm"]) <= 0.05
            and dev["baseDate"][:7] == sales["baseDate"][:7] and dev["priceTerms"] == sales["priceTerms"]
        )
        if same_basis and sales["pricePerPy"] > 0:
            developer_vs_sales = {
                "deltaPct": round((dev["pricePerPy"] - sales["pricePerPy"]) / sales["pricePerPy"], 4),
                "note": "같은 상품·면적·기준월의 두 제안가 차이입니다.",
            }
        elif any(row["status"] == "submitted" for row in rows):
            developer_vs_sales = {
                "deltaPct": None, "note": "두 제안가의 상품·면적·기준월을 맞춰야 차이를 비교할 수 있습니다.",
            }
        else:
            developer_vs_sales = None
        return {
            "publicMedianPerPy": public_median,
            "rows": rows,
            "developerVsSalesAgent": developer_vs_sales,
        }

    def _provider_proposed_prices(self, project_data: Dict[str, Any]) -> Dict[str, Optional[float]]:
        """Attribute a price to an identified stored provider, with no last-value-wins."""
        proposals: Dict[str, set[float]] = {"developer": set(), "sales_agent": set()}
        documents = project_data.get("source_documents") or project_data.get("sourceDocuments") or []
        by_archive = {
            str(doc.get("archiveId") or doc.get("originalFileHash")): doc
            for doc in documents if isinstance(doc, dict) and (doc.get("archiveId") or doc.get("originalFileHash"))
        }

        def add(provider: str | None, value: Any) -> None:
            price = _num(value)
            if provider in proposals and price is not None and price > 0:
                proposals[provider].add(price)

        for fact in project_data.get("parsedFacts") or project_data.get("parsed_facts") or []:
            if not isinstance(fact, dict) or fact.get("validationStatus") not in {"pod_validated", "approved", "verified"}:
                continue
            if str(fact.get("canonicalField") or "").lower() != "market.proposedpriceperpy":
                continue
            source = fact.get("sourceDocument") or {}
            locator = fact.get("sourceLocator") or {}
            if not isinstance(source, dict) or not isinstance(locator, dict):
                continue
            document = by_archive.get(str(source.get("archiveId") or locator.get("documentId") or ""))
            if document and fact.get("locatorStatus") == "located":
                add(_infer_document_provider(document), fact.get("normalizedValue", fact.get("value")))

        for key in ("document_market_evidence", "documentMarketEvidence", "market_evidence",
                    "marketEvidence", "documentParsedMarketFacts", "market"):
            values = project_data.get(key)
            if not isinstance(values, dict):
                continue
            source = values.get("sourceDocument") or {}
            archive = str(source.get("archiveId") or "") if isinstance(source, dict) else ""
            if archive and archive not in by_archive:
                continue
            provider = _infer_document_provider(by_archive[archive]) if archive else _norm_provider(values.get("dataProvider"))
            add(provider, values.get("proposedPricePerPy") or values.get("proposed_price_per_py"))

        return {provider: next(iter(values)) if len(values) == 1 else None for provider, values in proposals.items()}

    # --- 3. product marketability scores ----------------------------------
    def _product_scores(self, benchmark: Dict[str, Any]) -> List[Dict[str, Any]]:
        scores = []
        for subject in benchmark["subjects"]:
            # Existing resale and announced prices are useful references, but
            # only verified presale contract prices enter the legacy score.
            comparable = subject["presales"]
            delta = comparable["deltaPct"]
            closeness = round(max(0.0, 1.0 - abs(delta)), 2) if delta is not None else None
            minimum = benchmark["policy"]["minCaseCount"]
            coverage = min(1.0, comparable["count"] / minimum)
            score = round((closeness + coverage) / 2, 2) if closeness is not None else None
            scores.append({
                "productType": subject["productType"] or subject["productName"] or "기타",
                "pricePerPy": subject["pricePerPy"],
                "priceAdequacy": closeness,
                "comparableSufficiency": round(coverage, 2) if comparable["count"] else None,
                "score": score,
                "grade": self._grade(score),
                "basis": "verified_presale_contract" if score is not None else "insufficient_verified_presale_contracts",
            })
        return scores

    @staticmethod
    def _grade(score: Optional[float]) -> str:
        if score is None:
            return "N/A"
        if score >= 0.85:
            return "A"
        if score >= 0.7:
            return "B"
        if score >= 0.55:
            return "C"
        if score >= 0.4:
            return "D"
        return "E"

    # --- 4. absorption model ----------------------------------------------
    def _absorption_model(
        self, project_data: Dict[str, Any], marketability: Dict[str, Any], *, allow_benchmark: bool = False,
    ) -> Dict[str, Any]:
        forecast = marketability.get("absorptionForecast") if isinstance(marketability, dict) else {}
        forecast = forecast if isinstance(forecast, dict) else {}
        total_units = _num(forecast.get("totalUnits")) or _num((project_data.get("architectural_plan") or {}).get("total_units"))
        product_type = str((marketability or {}).get("productType") or (project_data.get("project") or {}).get("type") or "").lower()
        raw_rate = forecast.get("monthlyAbsorptionRate")
        rate = _num(raw_rate)
        basis = "working_assumption"
        status = "planning_only"
        if raw_rate is not None and (rate is None or rate < 0 or rate > 1):
            return {"monthlyAbsorptionRate": None, "rateBasis": "invalid_forecast",
                    "status": "invalid_input", "totalUnits": total_units,
                    "estimatedMonthsToSellout": None, "curve": [],
                    "note": "월 흡수율은 0~1 범위의 유한한 비율이어야 합니다. 입력 근거를 확인하세요."}
        if raw_rate is None:
            rate = _ABSORPTION_BENCHMARK.get(product_type) if allow_benchmark and total_units and total_units > 0 else None
            if rate is None:
                return {"monthlyAbsorptionRate": None, "rateBasis": "missing_forecast",
                        "status": "insufficient_data", "totalUnits": total_units,
                        "estimatedMonthsToSellout": None, "curve": [],
                        "note": "월별 분양 실적이나 검토된 흡수율 입력이 필요합니다."}
            basis = "planning_benchmark"
        elif forecast.get("sourceLocator") and forecast.get("rateBasis") in {"observed", "verified_forecast"}:
            basis = "forecast"
            status = "assessed"
        months_to_sellout = math.ceil(1 / rate) if rate and total_units and total_units > 0 else None
        curve: List[Dict[str, Any]] = []
        if total_units and rate:
            cumulative = 0.0
            for month in range(1, min(months_to_sellout or 0, 36) + 1):
                sold = min(total_units, total_units * rate)
                cumulative = min(total_units, cumulative + sold)
                curve.append({"month": month, "cumulativeRate": round(cumulative / total_units, 3)})
                if cumulative >= total_units:
                    break
        return {
            "monthlyAbsorptionRate": rate,
            "rateBasis": basis,
            "status": status,
            "totalUnits": total_units,
            "estimatedMonthsToSellout": months_to_sellout,
            "curve": curve,
            "horizonMonths": 36,
            "horizonComplete": bool(curve and curve[-1]["cumulativeRate"] >= 1),
            "note": "월별 흡수율은 예측 근거가 없으면 자산유형 계획 벤치마크를 사용합니다(basis 표기)." if basis == "planning_benchmark" else "",
        }

    # --- 5. AI-judged next actions (completeness critic) -------------------
    def _deterministic_next_actions(
        self,
        provenance: Dict[str, Any],
        comparison: Dict[str, Any],
        absorption: Dict[str, Any],
        benchmark: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        actions: List[Dict[str, Any]] = []
        if not provenance.get("salesAgentProvided"):
            actions.append({"priority": "high", "action": "매각 주관사(분양대행) 제공 자료 확보 — 제안 분양가·흡수 가정 교차검증", "category": "evidence"})
        if not provenance.get("publicData"):
            actions.append({"priority": "high", "action": "국토부 실거래가 비교사례 확보 — 제안가 적정성 앵커", "category": "evidence"})
        dev_row = next((r for r in comparison.get("rows", []) if r.get("provider") == "developer"), {})
        if dev_row.get("status") != "submitted":
            actions.append({"priority": "high", "action": "시행사 사업계획서/IM의 분양가 산정근거 확보", "category": "evidence"})
        elif benchmark["status"] == "proposal_basis_required":
            actions.append({"priority": "high", "action": "제안가의 상품·기준월·공급 또는 계약면적 기준을 확인하세요.", "category": "evidence"})
        if benchmark["status"] == "insufficient_data":
            actions.append({"priority": "high", "action": "같은 상품과 면적 기준의 인근 분양 계약서·모집공고·실거래 출처를 확인하세요.", "category": "evidence"})
        if absorption.get("status") != "assessed":
            actions.append({"priority": "medium", "action": "흡수율을 실제 분양속도(청약경쟁률·인근 분양단지 실적)로 대체", "category": "data"})
        if not actions:
            actions.append({"priority": "low", "action": "현재 시장근거로 예비판단 가능 — 승인 전 심사자 최종 확인", "category": "review"})
        return actions

    def _recommend_next_actions(
        self,
        project_data: Dict[str, Any],
        marketability: Dict[str, Any],
        provenance: Dict[str, Any],
        comparison: Dict[str, Any],
        absorption: Dict[str, Any],
        benchmark: Dict[str, Any],
        options: Dict[str, Any],
    ) -> Dict[str, Any]:
        deterministic = self._deterministic_next_actions(provenance, comparison, absorption, benchmark)
        mode = str(options.get("podAiReviewMode") or options.get("pod_ai_review_mode") or "").lower()
        if mode in {"deterministic", "deterministic_only"}:
            return {"mode": "deterministic", "actions": deterministic, "aiBrainUsed": {"mode": "deterministic"}}

        ai_context = resolve_ai_context({
            **(options.get("ai_context") or options.get("aiContext") or {}),
            "agent_id": "MarketProductDepthReviewer",
        })
        prompt = (
            "너는 REALYTICS 시장성 심사 보조자다. 아래 시장자료 제공주체 분류·제안가 비교·흡수율 요약을 보고, "
            "여신 심사를 위해 '추가로 확보/분석해야 할 작업'을 우선순위(high/medium/low)와 함께 JSON으로만 판단하라. "
            "숫자를 새로 만들지 말고, 부족한 근거와 다음 액션만 제시하라. "
            'JSON 형식: {"actions":[{"priority":"high","action":"...","category":"evidence|analysis|data|review"}]}\n\n'
            f"제공주체 요약: {json.dumps({k: provenance.get(k) for k in ('developerProvided','salesAgentProvided','publicData','autoSupplemented')}, ensure_ascii=False)}\n"
            f"제안가 비교: {json.dumps(comparison, ensure_ascii=False, default=str)[:1200]}\n"
            f"흡수율: {json.dumps({k: absorption.get(k) for k in ('monthlyAbsorptionRate','rateBasis','estimatedMonthsToSellout')}, ensure_ascii=False)}\n"
        )
        try:
            result = self.ai.extract_json(prompt, system="Return only JSON. You are an evidence-gap reviewer, not a calculator.", ai_context=ai_context)
            payload = result.data if hasattr(result, "data") else (result.get("data") if isinstance(result, dict) else None)
            actions = payload.get("actions") if isinstance(payload, dict) else None
            if isinstance(actions, list) and actions:
                normed = [
                    {
                        "priority": str(a.get("priority") or "medium"),
                        "action": str(a.get("action") or "").strip(),
                        "category": str(a.get("category") or "review"),
                    }
                    for a in actions if isinstance(a, dict) and a.get("action")
                ]
                if normed:
                    return {
                        "mode": "llm_evidence_aware",
                        "actions": normed,
                        "deterministicActions": deterministic,
                        "aiBrainUsed": {**safe_ai_context(ai_context), "eventId": (result.meta or {}).get("ai_brain_used_event_id") if hasattr(result, "meta") else None},
                    }
        except Exception:
            pass
        return {"mode": "deterministic_fallback", "actions": deterministic, "aiBrainUsed": {**safe_ai_context(ai_context), "fallback": True}}

    # --- helpers -----------------------------------------------------------
    def _comparables(self, project_data: Dict[str, Any], marketability: Dict[str, Any]) -> List[Dict[str, Any]]:
        for key in ("normalizedComparables", "comparables"):
            rows = marketability.get(key)
            if isinstance(rows, list) and rows:
                return [row for row in rows if isinstance(row, dict)]
        out: List[Dict[str, Any]] = []
        seen = set()
        for key in ("market", "documentMarketEvidence", "document_market_evidence", "marketEvidence", "market_evidence"):
            market = project_data.get(key)
            if not isinstance(market, dict):
                continue
            for bucket in ("transactionComparables", "comparables", "listingComparables", "listing_comparables",
                           "manualComparables", "presaleComparables", "presale_comparables"):
                rows = market.get(bucket)
                if not isinstance(rows, list):
                    continue
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    identity = json.dumps(row, sort_keys=True, ensure_ascii=False, default=str)
                    if identity not in seen:
                        seen.add(identity)
                        out.append(row)
        return out

    def _public_median(self, project_data: Dict[str, Any], marketability: Dict[str, Any]) -> Optional[float]:
        prices = []
        for row in self._comparables(project_data, marketability):
            source = str(row.get("source") or row.get("sourceName") or "").casefold()
            if source.strip() not in _MOLIT_SOURCES:
                continue
            if row.get("dealKind") not in (None, "trade") or row.get("comparableCategory") not in (None, "transaction"):
                continue
            price = _num(row.get("pricePerPy") or row.get("rawPricePerPy"))
            if price is not None and price > 0:
                prices.append(price)
        return round(statistics.median(prices)) if prices else None
