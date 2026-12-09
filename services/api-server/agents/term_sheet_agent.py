from __future__ import annotations

from datetime import date, datetime, timezone
from math import isfinite
from typing import Any, Dict, List, Optional

from agents.credit_document_i18n import localize as _localize_condition
from agents.term_sheet_templates import (
    BOILERPLATE,
    DEFAULT_SECTION_SOURCE_AGENT,
    SECTION_SOURCE_AGENT,
    STAGE_META,
    STAGE_SECTIONS,
    TBD,
    TERM_SHEET_STAGE_BRIDGE,
    TERM_SHEET_STAGE_MAIN_PF,
)

TERM_SHEET_SCHEMA_VERSION = "realytics-term-sheet-v1"


def _num(value: Any) -> Optional[float]:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = float(value)
        return number if isfinite(number) else None
    return None


def _eok(value: Any) -> Optional[float]:
    n = _num(value)
    return round(n / 1e8, 1) if n is not None else None


def _eok_str(value: Any) -> str:
    e = _eok(value)
    return f"{e:,.1f}억원" if e is not None else "—"


def _pct_str(value: Any) -> str:
    n = _num(value)
    return f"{n * 100:.1f}%" if n is not None else "—"


def _man_per_sqm(value: Any) -> str:
    """Official land price is per ㎡; show in 만원/㎡."""
    n = _num(value)
    return f"{n / 1e4:,.0f}만원/㎡" if n is not None else "—"


class TermSheetAgent:
    """Compose a stage-specific term sheet (거래조건서) as a multi-agent collaboration.

    A term sheet is the lender side's indicative conditions to the borrower, so
    each section is contributed by the agent that owns that domain — the Land
    Agent supplies 대지위치·지번(PNU)·공시지가·면적·감정가, the Feasibility/Cash Flow
    agents supply 사업수지·한도·상환, Marketability supplies 분양조건, and
    Credit/Legal supply 담보·책임준공·covenants·EOD. Every section records its
    source agent and evidence so the document is auditable, and unknown values
    stay unresolved. Standard clauses are kept as explicitly labelled references.
    """

    analysis_type = "term_sheet"

    def compose(
        self,
        project_data: Dict[str, Any],
        artifacts: Dict[str, Any],
        stage: str = "auto",
    ) -> Dict[str, Any]:
        project = project_data.get("project") or {}
        project_stage = self._project_stage(project_data)
        rows = [row for row in (project_data.get("pf_structure") or [])
                if isinstance(row, dict) and str(row.get("priority") or "").lower() != "equity"
                and str(row.get("fundingType") or "").lower() != "equity"]
        stages = [(self._tranche_stage(row) or project_stage, row) for row in rows]
        resolved_stage = self._resolve_stage(stage, project_stage, stages)
        tranches_in = [row for row_stage, row in stages if row_stage == resolved_stage]
        unassigned_count = sum(row_stage is None for row_stage, _ in stages)
        # A mixed- or unknown-stage PF artifact cannot substantiate this stage's ratios or covenants.
        shared_basis = bool(stages) and all(row_stage == resolved_stage for row_stage, _ in stages)
        covenants = (project_data.get("covenants") or {}) if shared_basis else {}
        raw_pf_structure = artifacts.get("pfStructure") or {}
        explicit_metric_stage = self._stage_key(raw_pf_structure.get("financingStage") or raw_pf_structure.get("stage"))
        pf_structure = raw_pf_structure if explicit_metric_stage == resolved_stage or (not explicit_metric_stage and shared_basis) else {}
        credit_enhancement = (artifacts.get("creditEnhancement") or {}) if shared_basis else {}
        cash_sweep = (artifacts.get("cashSweep") or {}) if shared_basis else {}
        credit_review = artifacts.get("creditReviewDecision") or {}
        land_review = artifacts.get("landAgentReview") or {}

        tranches = [
            {
                "name": t.get("tranche") or t.get("name") or f"Tranche {idx + 1}",
                "amount": _num(t.get("amount")),
                "amountEok": _eok(t.get("amount")),
                "interestRate": self._number_field(t, "interest_rate", "interestRate", "rate"),
                "feeRate": self._number_field(t, "fee_rate", "feeRate"),
                "allInCost": self._number_field(t, "all_in_cost", "allInCost"),
                "priority": t.get("repaymentPriority", t.get("priority")),
                "termMonths": self._term_months(t),
                "maturityDate": self._maturity_date(t.get("maturityDate") or t.get("maturity_date")),
                "repaymentSource": t.get("repayment_source") or t.get("repaymentSource"),
                "sourceLocator": t.get("sourceLocator") or (
                    {"type": "spreadsheet_cell", "ref": t["excel_row_id"]} if t.get("excel_row_id") else None
                ),
            }
            for idx, t in enumerate(tranches_in)
        ]
        total_facility = sum(t["amount"] for t in tranches) if tranches and all(
            t["amount"] is not None for t in tranches
        ) else None

        stage_meta = STAGE_META[resolved_stage]

        facility = {
            "totalFacility": total_facility,
            "totalFacilityEok": _eok(total_facility),
            "tranches": tranches,
            "ltv": pf_structure.get("ltv"),
            "ltc": pf_structure.get("ltc"),
            "exitSaleRate": pf_structure.get("exit_sale_rate"),
            "status": "analysis_input" if tranches else "missing_stage_inputs",
            "unassignedTrancheCount": unassigned_count,
        }

        security = [str(item) for item in (covenants.get("claim_preservation") or [])]
        ce_measures = [
            m.get("label") or m.get("measure") or m.get("type")
            for m in (credit_enhancement.get("measures") or [])
            if isinstance(m, dict) and (m.get("active") or m.get("status") == "active")
        ]
        ce_measures = [str(m) for m in ce_measures if m]

        ctx = {
            "project": project,
            "land": project_data.get("land") or project_data.get("site") or {},
            "regulation": project_data.get("regulation") or {},
            "feasibility_input": project_data.get("feasibility_input") or {},
            "land_review": land_review,
            "covenants": covenants,
            "tranches": tranches,
            "total_facility": total_facility,
            "unassigned_count": unassigned_count,
            "pf_structure": pf_structure,
            "security": security,
            "ce_measures": ce_measures,
            "borrower": (project_data.get("developer_info") or {}).get("name") or project.get("developer"),
            "contractor": (project_data.get("contractor_info") or {}).get("name") or project.get("contractor"),
        }

        sections = []
        for key, label in STAGE_SECTIONS[resolved_stage]:
            source_agent = SECTION_SOURCE_AGENT.get(key, DEFAULT_SECTION_SOURCE_AGENT)
            value = self._section_value(key, resolved_stage, ctx)
            evidence = self._evidence_for(source_agent, artifacts)
            if key in {"loan_amount", "interest_rate", "tenor", "repayment"}:
                evidence["sourceLocators"] = [row["sourceLocator"] for row in tranches if row["sourceLocator"]]
                basis = artifacts.get("formalCashFlowBasis") or {}
                if tranches and basis.get("calculationRunId"):
                    evidence["sourceLocators"].append({
                        "calculationRunId": basis["calculationRunId"],
                        "inputHash": basis.get("inputHash"),
                    })
            sections.append({
                "key": key,
                "label": label,
                "value": value,
                "sourceAgent": source_agent,
                "evidence": evidence,
            })

        contributions = self._contributions_summary(sections)

        term_sheet = {
            "schemaVersion": TERM_SHEET_SCHEMA_VERSION,
            "analysisType": self.analysis_type,
            "generatedAt": datetime.now(timezone.utc).isoformat(),
            "documentType": f"거래조건서(Term Sheet) 초안 — {stage_meta['name']}",
            "stage": resolved_stage,
            "stageName": stage_meta["name"],
            "stageDescription": stage_meta["description"],
            "status": "draft",
            "header": {
                "projectName": project.get("name"),
                "projectType": project.get("type"),
                "location": ctx["land"].get("address"),
                "currency": "KRW",
            },
            "parties": {"borrower": ctx["borrower"], "contractor": ctx["contractor"]},
            "facility": facility,
            "security": security,
            "creditEnhancement": {
                "grade": credit_enhancement.get("enhancementGrade"),
                "baseSeniorLtv": credit_enhancement.get("baseSeniorLtv"),
                "adjustedSeniorLtv": credit_enhancement.get("adjustedSeniorLtv"),
                "activeMeasures": ce_measures,
                "missingCriticalMeasures": credit_enhancement.get("missingCriticalMeasures") or [],
            },
            "cashSweepReserve": {
                "applied": bool(cash_sweep) and cash_sweep.get("status") != "skipped",
                "summary": cash_sweep.get("summary") if isinstance(cash_sweep, dict) else None,
            },
            "sections": sections,
            "contributions": contributions,
            "drawdownConditions": [str(x) for x in (covenants.get("drawdown_conditions") or [])],
            "subsequentConditions": [str(x) for x in (covenants.get("subsequent_conditions") or [])],
            "repaymentWaterfall": [str(x) for x in (covenants.get("execution_order") or [])],
            "eodTriggers": [str(x) for x in (covenants.get("eod") or [])]
            + [str(x) for x in (covenants.get("automatic_eod") or [])],
            "approvalConditions": [_localize_condition(str(x)) for x in (credit_review.get("approvalConditions") or [])],
        }
        term_sheet["markdown"] = self._markdown(term_sheet)
        return term_sheet

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _stage_key(value: Any) -> str | None:
        token = str(value or "").lower().strip().replace("-", "_").replace(" ", "")
        if token in {"bridge", "bridge_loan", "bridgeloan", "브릿지", "브릿지론", "브리지", "브리지론", "토지담보", "토지담보대출"}:
            return TERM_SHEET_STAGE_BRIDGE
        if token in {"pf", "main", "main_pf", "mainpf", "본pf", "본대출"}:
            return TERM_SHEET_STAGE_MAIN_PF
        return None

    @classmethod
    def _project_stage(cls, data: dict) -> str | None:
        return cls._stage_key(
            data.get("term_sheet_stage") or data.get("financing_stage")
            or (data.get("pf_structure_meta") or {}).get("facilityType")
        )

    @classmethod
    def _tranche_stage(cls, row: dict) -> str | None:
        for key in ("financingStage", "financing_stage", "stage", "facilityType", "fundingType", "tranche_id", "trancheId"):
            if stage := cls._stage_key(row.get(key)):
                return stage
        # CashFlowRunRequest stores the financing priority class in "name".
        # Its numeric repayment order does not establish the financing stage.
        projected = "trancheId" in row and "repaymentPriority" in row
        priority = str(row.get("name" if projected else "priority") or "").lower()
        if priority == "bridge":
            return TERM_SHEET_STAGE_BRIDGE
        if stage := cls._stage_key(row.get("tranche") or row.get("name")):
            return stage
        if priority in {"senior", "mezzanine", "middle", "junior", "1", "2", "3"}:
            return TERM_SHEET_STAGE_MAIN_PF
        return None

    @classmethod
    def _resolve_stage(cls, stage: str, project_stage: str | None, stages: list) -> str:
        requested = cls._stage_key(stage)
        if requested:
            return requested
        if project_stage:
            return project_stage
        return TERM_SHEET_STAGE_MAIN_PF if any(
            row_stage == TERM_SHEET_STAGE_MAIN_PF for row_stage, _ in stages
        ) else TERM_SHEET_STAGE_BRIDGE

    @staticmethod
    def _number_field(row: dict, *keys: str) -> float | None:
        return next((value for key in keys if (value := _num(row.get(key))) is not None), None)

    @classmethod
    def _term_months(cls, row: dict) -> int | None:
        months = cls._number_field(row, "term_months", "maturityMonths", "termMonths")
        return int(months) if months is not None and 0 < months <= 1200 and months.is_integer() else None

    @staticmethod
    def _maturity_date(value: Any) -> str | None:
        if not isinstance(value, str):
            return None
        try:
            return value if date.fromisoformat(value).isoformat() == value else None
        except ValueError:
            return None

    @staticmethod
    def _evidence_for(source_agent: str, artifacts: Dict[str, Any]) -> Dict[str, Any]:
        if source_agent == "LandAgent":
            land_review = artifacts.get("landAgentReview") or {}
            return {
                "sourceAgent": source_agent,
                "evidenceIds": land_review.get("evidenceIds") or [],
                "sourceLocators": land_review.get("sourceLocators") or [],
            }
        artifact_key = {
            "DevelopmentFeasibilityAgent": "developerFeasibility",
            "CashFlowEngine": "cashFlow",
            "ScenarioEngine": "scenariosEvaluation",
            "MarketabilityAgent": "marketabilityAnalysis",
            "CreditReviewAgent": "creditReviewDecision",
            "CreditEnhancementAgent": "creditEnhancement",
            "LegalReviewAgent": "legalPermitReview",
        }.get(source_agent)
        return {"sourceAgent": source_agent, "evidenceIds": [],
                "sourceLocators": [{"artifact": artifact_key}] if artifact_key and artifacts.get(artifact_key) else []}

    @staticmethod
    def _contributions_summary(sections: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        by_agent: Dict[str, List[str]] = {}
        for sec in sections:
            by_agent.setdefault(sec["sourceAgent"], []).append(sec["label"])
        return [{"agent": agent, "sections": labels} for agent, labels in by_agent.items()]

    def _section_value(self, key: str, stage: str, ctx: Dict[str, Any]) -> str:
        bridge = stage == TERM_SHEET_STAGE_BRIDGE
        covenants = ctx["covenants"]
        tranches = ctx["tranches"]
        total = ctx["total_facility"]
        land = ctx["land"]
        land_summary = (ctx["land_review"] or {}).get("summary") or {}
        fi = ctx["feasibility_input"]

        def joined(items: List[Any]) -> str:
            cleaned = [str(i).strip() for i in items if str(i).strip()]
            return " / ".join(cleaned) if cleaned else TBD

        def reference(template_key: str) -> str:
            value = BOILERPLATE[template_key]
            return f"확인 필요 · 참고 조항: {joined(value) if isinstance(value, list) else value}"

        # ---- Land Agent contributions
        if key == "site_location":
            return land.get("address") or TBD
        if key == "zoning_use":
            zoning = ctx["regulation"].get("zoning") or land.get("zoning")
            scale = ctx["project"].get("scale") or ctx["project"].get("규모")
            return " · ".join([str(x) for x in [zoning, scale] if x]) or TBD
        if key == "lot_pnu":
            pnu = land_summary.get("pnu") or land.get("pnu")
            lot = land.get("lotNumber") or land.get("lot_number")
            return " / ".join([str(x) for x in [lot, pnu] if x]) or TBD
        if key == "official_land_price":
            price = land_summary.get("officialLandPrice") or land.get("officialLandPrice") or land.get("official_land_price")
            base_year = land_summary.get("officialLandPriceBaseYear")
            if price:
                base = f" (기준연도 {base_year})" if base_year else ""
                return f"{_man_per_sqm(price)}{base}"
            return "[공시지가 확인 필요]"
        if key == "land_area":
            area = land_summary.get("totalAreaSqm") or land.get("area_sqm") or land.get("land_area_sqm") or land.get("areaSqm")
            gfa = fi.get("gross_floor_area") or fi.get("gfa") or land.get("gross_floor_area")
            area_str = f"{_num(area):,.1f}㎡" if _num(area) is not None else "[대지면적 확인 필요]"
            gfa_str = f" / 연면적 {_num(gfa):,.1f}㎡" if _num(gfa) is not None else ""
            return f"{area_str}{gfa_str}"
        if key == "appraisal_collateral":
            parcels = land_summary.get("parcelCount")
            appraisal = land_summary.get("totalPurchaseAmount") or fi.get("land_cost")
            parts = []
            if parcels:
                parts.append(f"필지 {parcels}건")
            if appraisal:
                parts.append(f"토지가액 {_eok_str(appraisal)}")
            parts.append("담보 감정가와 감정평가서 확인 필요")
            return " · ".join(parts)

        # ---- Feasibility / Cash Flow contributions
        if key == "business_summary":
            revenue = fi.get("total_revenue") or fi.get("sales_revenue")
            cost = fi.get("total_cost")
            profit = (_num(revenue) - _num(cost)) if (_num(revenue) is not None and _num(cost) is not None) else None
            margin = (profit / _num(revenue)) if (profit is not None and _num(revenue)) else None
            return (
                f"총 매출 {_eok_str(revenue)} · 총 사업비 {_eok_str(cost)} · "
                f"개발이익 {_eok_str(profit)} (이익률 {_pct_str(margin)})"
            )
        if key == "borrower":
            return ctx["borrower"] or TBD
        if key == "contractor":
            return ctx["contractor"] or TBD
        if key in {"guarantor", "lenders", "trustee"}:
            return TBD
        if key == "loan_amount":
            total_label = "단계 분류된 대출 합계" if ctx["unassigned_count"] else "합계"
            return joined([f"{total_label} {_eok_str(total)}", *[
                f"{t['name']} {_eok_str(t['amount'])}" for t in tranches
            ]]) if tranches else TBD
        if key == "fund_purpose":
            return "확인 필요 · 참고 용도: " + (
                "토지 계약금·중도금" if bridge else "토지비 및 필수사업비"
            )
        if key == "ltv":
            ltv = _num(ctx["pf_structure"].get("ltv"))
            return f"{_pct_str(ltv)} (담보감정가액 대비 · 분석값)" if ltv is not None else "담보감정가액과 대출한도 확인 필요"
        if key == "interest_rate":
            return joined([
                f"{t['name']} 금리 {_pct_str(t['interestRate'])} · 수수료 {_pct_str(t['feeRate'])} · All-in {_pct_str(t['allInCost'])}"
                for t in tranches if any(t[k] is not None for k in ("interestRate", "feeRate", "allInCost"))
            ])
        if key == "tenor":
            terms = []
            for tranche in tranches:
                months, date_value = tranche["termMonths"], tranche["maturityDate"]
                term = " · ".join(filter(None, [f"기간 {months}개월" if months else None, f"만기일 {date_value}" if date_value else None]))
                if term:
                    terms.append(f"{tranche['name']} {term}")
            return joined(terms) if terms else "만기·기산일 확인 필요"
        if key == "repayment":
            sources = [f"{t['name']} {t['repaymentSource']}" for t in tranches if t["repaymentSource"]]
            return joined(sources) if sources else reference("repayment_main_pf")
        if key == "conditions_precedent":
            override = covenants.get("drawdown_conditions")
            return joined(override) if override else reference("conditions_precedent_bridge" if bridge else "conditions_precedent_main_pf")
        if key == "conditions_subsequent":
            override = covenants.get("subsequent_conditions")
            return joined(override) if override else reference("conditions_subsequent_main_pf")
        if key == "security":
            return joined(ctx["security"] + ctx["ce_measures"])
        if key == "discount_sale":
            override = covenants.get("discount_triggers")
            return joined(override) if override else reference("discount_sale_main_pf")
        if key == "revenue_distribution":
            override = covenants.get("revenue_distribution")
            return override if isinstance(override, str) and override.strip() else reference("revenue_distribution_main_pf")
        if key == "fund_management":
            override = covenants.get("execution_order")
            return "자금집행순서: " + " → ".join(str(x) for x in override) if override else reference("fund_management_main_pf")
        if key == "eod_events":
            override = (covenants.get("eod") or []) + (covenants.get("automatic_eod") or [])
            examples = list(BOILERPLATE["eod_events_common"])
            if not bridge:
                examples.append(BOILERPLATE["eod_events_main_pf_extra"])
            return joined(override) if override else f"확인 필요 · 참고 조항: {joined(examples)}"
        variant = "bridge" if bridge else "main_pf"
        template_key = {
            "rate_method": "rate_method",
            "interest_payment": f"interest_payment_{variant}",
            "drawdown_method": "drawdown_method",
            "prepayment": f"prepayment_{variant}",
            "default_interest": f"default_interest_{variant}",
            "conditions_concurrent": "conditions_concurrent_bridge",
            "covenants": "covenants_main_pf",
            "responsible_completion": "responsible_completion_main_pf",
            "eod_consequences": "eod_consequences",
            "disposal_waterfall": "disposal_waterfall_bridge",
            "governing_court": "governing_court",
        }.get(key)
        if template_key:
            return reference(template_key)
        return TBD

    def _markdown(self, ts: Dict[str, Any]) -> str:
        h = ts["header"]
        f = ts["facility"]
        ce = ts["creditEnhancement"]
        lines: List[str] = []
        lines.append(f"# 거래조건서 (Term Sheet) 초안 — {h.get('projectName') or '미상'}")
        lines.append("")
        lines.append(f"> 금융단계: {ts.get('stageName')}")
        lines.append("> 검토용 초안 · 수치와 날짜는 저장된 분석 입력입니다. 약정 체결 및 조건은 증빙 확인이 필요합니다.")
        lines.append("")
        lines.append(f"- 사업유형: {h.get('projectType') or '—'}")
        lines.append(f"- 소재지: {h.get('location') or '—'}")
        lines.append(f"- 차주(시행사): {ts['parties'].get('borrower') or '—'}")
        lines.append(f"- 시공사: {ts['parties'].get('contractor') or '—'}")
        lines.append("")
        lines.append("## 1. 여신 한도 및 구조")
        facility_label = "단계 분류된 대출 합계" if f["unassignedTrancheCount"] else "총 한도"
        lines.append(f"- {facility_label} {_eok_str(f.get('totalFacility'))}")
        if f["unassignedTrancheCount"]:
            lines.append(f"- 금융단계 확인이 필요한 대출 {f['unassignedTrancheCount']}건")
        if f["status"] == "missing_stage_inputs":
            lines.append("- 이 단계의 대출 조건이 입력되지 않았습니다.")
        lines.append(f"- LTV: {_pct_str(f.get('ltv'))} · LTC: {_pct_str(f.get('ltc'))} · Exit 분양률: {_pct_str(f.get('exitSaleRate'))}")
        if f.get("tranches"):
            lines.append("")
            lines.append("| Tranche | 금액 | 금리 | 수수료 | All-in | 순위 |")
            lines.append("|---|---|---|---|---|---|")
            for t in f["tranches"]:
                lines.append(
                    f"| {t.get('name')} | {_eok_str(t.get('amount'))} | {_pct_str(t.get('interestRate'))} "
                    f"| {_pct_str(t.get('feeRate'))} | {_pct_str(t.get('allInCost'))} | {t.get('priority') if t.get('priority') is not None else '—'} |"
                )
        lines.append("")
        lines.append("## 2. 신용보강")
        lines.append(f"- 신용보강 등급: {ce.get('grade') or '—'}")
        lines.append(f"- 선순위 LTV: {_pct_str(ce.get('baseSeniorLtv'))} → {_pct_str(ce.get('adjustedSeniorLtv'))} (보강 후)")
        if ce.get("missingCriticalMeasures"):
            lines.append(f"- ⚠ 핵심수단 미확보: {', '.join(ce['missingCriticalMeasures'])}")
        lines.append("")
        lines.append("## 3. 상세 거래조건")
        lines.append("| 구분 | 내용 | 작성 |")
        lines.append("|---|---|---|")
        for sec in ts.get("sections", []):
            value = str(sec.get("value") or "—").replace("\n", " / ").replace("|", "·")
            lines.append(f"| {sec.get('label')} | {value} | {sec.get('sourceAgent')} |")
        if ts.get("approvalConditions"):
            lines.append("")
            lines.append("## 4. 프로젝트 심사 의견")
            lines.extend([f"- {s}" for s in ts["approvalConditions"]])
        return "\n".join(lines)
