from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from math import isclose, isfinite
import re
from typing import Annotated, Any, Literal

from openpyxl.utils import get_column_letter
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from agents.cash_flow_engine import cash_flow_cost_schedule_for_review
from agents.cash_flow_mapper import statutory_cost_key_from_label
from agents.sangbong_workbook_cash_flow import PROFILE_VERSION, SCALE, SHEET_NAME
from core.cash_flow_periods import period_basis, require_monthly_financing_period
from core.schedule import schedule_event_map, schedule_month_indices
from domains.feasibility.numeric import excel_round_int, to_decimal
from use_cases.cash_flow import CASH_FLOW_REQUEST_TYPE, _external_candidate_request, execute_cash_flow_request_use_case
from use_cases.cash_flow_dependencies import financial_input_hash
from use_cases.school_site_law_basis import SchoolSiteEvent, SchoolSiteLawSelection, resolve_school_site_law_basis
from use_cases.statutory_cost_review import STATUTORY_COST_CATALOG


StatutoryCostKey = Literal["school_site_charge", "building_artwork"]
ArchiveId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
RunId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
DocumentLocation = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
AmountKrw = Annotated[int, Field(gt=0, le=1_000_000_000_000_000)]
AmountKind = Literal["estimate", "notified", "paid"]
IsoDate = Annotated[str, StringConstraints(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")]


class StatutoryCostPaymentEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    amountKrw: AmountKrw
    archiveId: ArchiveId
    location: DocumentLocation
    paidOn: IsoDate

    @model_validator(mode="after")
    def validate_payment_date(self) -> StatutoryCostPaymentEvidence:
        try:
            paid_date = date.fromisoformat(self.paidOn)
        except ValueError as exc:
            raise ValueError("실제 납부일을 연-월-일로 입력하세요.") from exc
        if paid_date > datetime.now(timezone(timedelta(hours=9))).date():
            raise ValueError("실제 납부일은 미래 날짜일 수 없습니다.")
        return self


class StatutoryCostNoticeDates(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    issuedOn: IsoDate
    dueOn: IsoDate

    @model_validator(mode="after")
    def validate_notice_dates(self) -> StatutoryCostNoticeDates:
        try:
            issue_date = date.fromisoformat(self.issuedOn)
            due_date = date.fromisoformat(self.dueOn)
        except ValueError as exc:
            raise ValueError("고지일과 납부기한을 유효한 날짜로 입력하세요.") from exc
        if issue_date > datetime.now(timezone(timedelta(hours=9))).date():
            raise ValueError("이미 발행된 고지서의 고지일을 입력하세요.")
        if due_date < issue_date:
            raise ValueError("납부기한은 고지일 이전일 수 없습니다.")
        return self


class StatutoryCostReplacement(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    expectedAmountKrw: AmountKrw
    expectedMonthIndex: int = Field(ge=0, le=600)


class StatutoryCostChoice(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    key: StatutoryCostKey
    amountKrw: AmountKrw | None = None
    amountKind: AmountKind | None = None
    inclusion: Literal["included", "additional", "not_applicable", "replace_existing"]
    archiveId: ArchiveId
    location: DocumentLocation
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]
    paymentMonthIndex: int | None = Field(default=None, ge=0, le=600)
    paymentEvidence: StatutoryCostPaymentEvidence | None = None
    noticeDates: StatutoryCostNoticeDates | None = None
    replaceExisting: StatutoryCostReplacement | None = None

    @model_validator(mode="after")
    def validate_amount_and_timing(self) -> StatutoryCostChoice:
        if self.inclusion == "not_applicable":
            if any(value is not None for value in (self.amountKrw, self.amountKind, self.paymentMonthIndex)):
                raise ValueError("비적용 근거를 기록할 때는 금액과 월차를 비워 주세요.")
        elif self.amountKrw is None or self.amountKind is None:
            raise ValueError("반영할 비용의 금액과 구분을 확인하세요.")
        if self.noticeDates is not None and self.amountKind != "notified":
            raise ValueError("고지서를 근거로 고지액을 채택하는 경우에만 고지일과 납부기한을 입력하세요.")
        if self.inclusion == "additional" and self.paymentMonthIndex is None and self.noticeDates is None:
            raise ValueError("추가 비용의 납부 시점(M월) 또는 고지서의 납부기한을 입력하세요.")
        if self.inclusion == "replace_existing" and (
            self.key != "school_site_charge" or self.amountKind != "notified"
            or self.noticeDates is None or self.replaceExisting is None
        ):
            raise ValueError("기존 비용을 교체하려면 학교용지부담금 고지액·고지일·납부기한과 기존 금액·월차를 확인하세요.")
        if self.inclusion != "replace_existing" and self.replaceExisting is not None:
            raise ValueError("기존 비용 교체를 선택할 때만 기준 금액과 월차를 입력하세요.")
        if self.paymentEvidence and (self.amountKind == "paid" or self.inclusion == "not_applicable"):
            raise ValueError("실납부 증빙은 추정액이나 고지액을 채택할 때 별도로 기록하세요.")
        return self


class StatutoryCostSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    baseCalculationRunId: RunId
    expectedFinancialInputHash: ArchiveId
    previousReviewCalculationRunId: RunId | None = None
    items: list[StatutoryCostChoice] = Field(min_length=1, max_length=len(STATUTORY_COST_CATALOG))
    schoolSiteEvent: SchoolSiteLawSelection | None = None

    @model_validator(mode="after")
    def require_distinct_costs(self) -> StatutoryCostSelection:
        if len({choice.key for choice in self.items}) != len(self.items):
            raise ValueError("같은 종류의 비용은 한 번만 선택하세요.")
        if self.schoolSiteEvent:
            if not any(choice.key == "school_site_charge" for choice in self.items):
                raise ValueError("학교용지부담금 선택에만 해당 사건을 연결할 수 있습니다.")
            if self.schoolSiteEvent.status != "unknown" and not self.schoolSiteEvent.expectedBasisHash:
                raise ValueError("입력한 사건일의 법령 판본을 먼저 조회하세요.")
        return self


class StatutoryCostBasisConflict(ValueError):
    pass


def reviewable_statutory_basis(record: dict[str, Any]) -> bool:
    snapshot = record.get("inputSnapshot")
    uses = snapshot.get("sourcesAndUses") if isinstance(snapshot, dict) else None
    if not (
        record.get("engineKey") == "cash_flow_engine"
        and record.get("status") == "completed"
        and record.get("financialInputHash")
        and isinstance(snapshot, dict)
        and snapshot.get("requestType") == CASH_FLOW_REQUEST_TYPE
        and snapshot.get("financialInputHash") == record["financialInputHash"]
        and isinstance(uses, dict)
        and isinstance(uses.get("cost"), dict)
        and "capturedWorkbookCashFlow" not in snapshot
        and "statutoryCostSelection" not in snapshot
    ):
        return False
    try:
        require_monthly_financing_period(snapshot)
    except ValueError:
        return False
    return True


def _calendar_month_number(value: Any) -> int | None:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}(?:-[0-9]{2})?", value):
        return None
    try:
        day = date.fromisoformat(value if len(value) == 10 else value + "-01")
    except ValueError:
        return None
    return day.year * 12 + day.month - 1


_CAPTURED_COST_LABELS = {
    "school_site_charge": ("학교용지부담금", "학교용지분담금"),
    "building_artwork": ("건축물미술작품", "미술작품설치", "예술장식품비"),
    "wide_area_transport_charge": ("광역교통시설부담금",),
    "overcrowding_charge": ("과밀부담금",),
}
_CAPTURED_COST_DISPLAY = {
    **STATUTORY_COST_CATALOG,
    "wide_area_transport_charge": "광역교통시설부담금",
    "overcrowding_charge": "과밀부담금",
}
_BUNDLED_COST_LABELS = {"제세공과금", "각종부담금", "인허가부담금"}
_CAPTURED_TRANSACTION_KEY = re.compile(r"row_([0-9]{1,3})_(.+)")


def _defined_captured_cost_rows(source_review: dict, locator: dict[str, str]) -> dict[int, dict]:
    definitions = source_review.get("rowDefinitions")
    if not isinstance(definitions, list) or len(definitions) > 240:
        return {}
    rows = {}
    for entry in definitions:
        if not isinstance(entry, dict) or entry.get("kind") != "cash_out":
            continue
        index, label = entry.get("row"), entry.get("label")
        if (type(index) is not int or not 1 <= index <= 240 or not isinstance(label, str)
                or not label.strip() or entry.get("sourceCell") != f"B{index}:G{index}" or index in rows):
            return {}
        declared = entry.get("declaredTotal")
        if not isinstance(declared, dict) or declared.get("cell") != f"G{index}":
            return {}
        raw_amount = declared.get("rawValue")
        amount = (
            excel_round_int(to_decimal(raw_amount) * SCALE)
            if type(raw_amount) in (int, float) and abs(raw_amount) < 9_000_000_000 else None
        )
        rows[index] = {
            "sourceRow": index, "sourceLabel": label, "sourceLocator": {**locator, "cell": f"B{index}:G{index}"},
            "declaredTotalKrw": amount, "declaredTotalLocator": {**locator, "cell": f"G{index}"},
            "scheduledPaymentKrw": 0, "scheduledRefundKrw": 0, "transactions": [],
        }
    return rows


def captured_statutory_cost_reconciliation(
    request_snapshot: dict, source_review: dict, *, replay_result: dict | None = None,
) -> dict | None:
    """Locate budgeted charges in an archived, validated Sangbong general-sale replay.

    The caller supplies raw review data from the same registered workbook draft.
    A supplied replay must be freshly executed by the server for that draft.
    This projection never adopts a notice or treats saved budget dates as due dates.
    """
    capture = request_snapshot.get("capturedWorkbookCashFlow")
    if (not isinstance(capture, dict) or capture.get("sourceProfile") != "sangbong-sale-feasibility"
            or not isinstance(source_review, dict) or source_review.get("schemaVersion") != PROFILE_VERSION
            or source_review.get("sourceSheet") != SHEET_NAME or source_review.get("variant") != "sale"
            or source_review.get("sourceUnit") != "KRW_MILLION"
            or not isinstance(capture.get("periodChecks"), list)
            or source_review.get("periodChecks") != capture["periodChecks"]):
        return None
    if replay_result is None:
        try:
            replay_result = execute_cash_flow_request_use_case(request_snapshot)
        except (ValueError, KeyError, TypeError, AttributeError):
            return None
    archive_id = capture.get("originalFileHash")
    basis = replay_result.get("periodBasis") or {}
    provenance = (replay_result.get("scheduleProvenance") or {}).get("costSchedule") or {}
    monthly, periods = replay_result.get("monthlyCashFlow"), basis.get("periods")
    if (replay_result.get("sourceBasis") != "captured_workbook_cash_flow"
            or provenance.get("sourceFileHash") != archive_id or replay_result.get("reportEligible") is not False
            or basis.get("kind") != "calendar_monthly" or not isinstance(periods, list)
            or not isinstance(monthly, list) or not 1 <= len(monthly) == len(periods) <= 240
            or len(capture["periodChecks"]) != len(periods)):
        return None
    base_month = basis.get("calendarStart")
    first = _calendar_month_number(base_month)
    if first is None or len(base_month) != 7:
        return None
    locator = {"archiveId": archive_id, "sheetName": SHEET_NAME}
    definitions = _defined_captured_cost_rows(source_review, locator)
    if not definitions:
        return None
    for index, (row, period) in enumerate(zip(monthly, periods, strict=True)):
        if not isinstance(row, dict) or not isinstance(period, dict):
            return None
        column = get_column_letter(index + 10)
        date_locator = period.get("sourceLocator") or {}
        month = row.get("period")
        if (_calendar_month_number(month) != first + index or month != period.get("label")
                or len(month) != 7 or row.get("monthIndex") != index or not isinstance(date_locator, dict)
                or date_locator.get("sheet") != SHEET_NAME
                or date_locator.get("cell") != f"{column}8"):
            return None
        for kind, entries, counter in (
            ("scheduled_payment", row["cashOut"]["sourceBreakdown"], "scheduledPaymentKrw"),
            ("scheduled_refund", row["cashIn"]["salesCollection"], "scheduledRefundKrw"),
        ):
            for name, value in entries.items():
                if not (match := _CAPTURED_TRANSACTION_KEY.fullmatch(name)):
                    continue
                definition = definitions.get(int(match[1]))
                if definition is None:
                    if kind == "scheduled_payment":
                        return None
                    continue
                if (definition["sourceLabel"] != match[2] or type(value) not in (int, float)
                        or not 0 <= value < 9_000_000_000_000_000 or value != int(value)):
                    return None
                definition[counter] += int(value)
                definition["transactions"].append({
                    "monthIndex": index, "calendarMonth": month, "kind": kind, "amountKrw": int(value),
                    "sourceLocator": {**locator, "cell": f"{column}{definition['sourceRow']}"},
                })
    items, bundled = [], []
    for definition in definitions.values():
        amount = definition["scheduledPaymentKrw"] - definition["scheduledRefundKrw"]
        declared = definition["declaredTotalKrw"]
        if declared is None:
            status, difference = "declared_total_missing", None
        else:
            difference = amount - declared
            rounding_bound = (len(definition["transactions"]) + 2) // 2
            status = "matched" if difference == 0 else (
                "within_rounding_bound" if abs(difference) <= rounding_bound else "different"
            )
        definition.update(netScheduledKrw=amount, differenceKrw=difference, reconciliationStatus=status)
        definition["transactions"] = [entry for entry in definition["transactions"] if entry["amountKrw"] != 0]
        if "".join(definition["sourceLabel"].rsplit(" · ", 1)[-1].split()) in _BUNDLED_COST_LABELS:
            bundled.append({key: value for key, value in definition.items() if key != "transactions"})
    for key, aliases in _CAPTURED_COST_LABELS.items():
        rows = [row for row in definitions.values()
                if any(alias in "".join(row["sourceLabel"].split()) for alias in aliases)]
        if not rows:
            status = "not_identified"
        elif len(rows) != 1 or "".join(rows[0]["sourceLabel"].rsplit(" · ", 1)[-1].split()) not in aliases:
            status = "bundled_or_ambiguous"
        elif rows[0]["scheduledPaymentKrw"]:
            status = "scheduled"
        elif rows[0]["scheduledRefundKrw"]:
            status = "refunds_only"
        else:
            status = "no_scheduled_payment"
        items.append({"key": key, "label": _CAPTURED_COST_DISPLAY[key], "status": status, "rows": rows})
    return {
        "analysisOnly": True, "reportEligible": False, "sourceFileHash": archive_id, "sourceSheet": SHEET_NAME,
        "calendarBaseMonth": base_month, "periodCount": len(monthly), "items": items, "bundledCostRows": bundled,
    }


def statutory_cost_calendar_base_month(snapshot: dict) -> str | None:
    """Resolve M0 from the saved dated timeline, requiring consistent calendar anchors."""
    try:
        basis = period_basis(snapshot) or {}
        if basis.get("kind") == "source_sequence":
            return None
        schedule = snapshot.get("schedule")
        indices = schedule_month_indices(schedule)
        calendar_months = {
            month - indices[key]
            for key, value in schedule_event_map(schedule).items()
            if key in indices and (month := _calendar_month_number(value)) is not None
        }
    except ValueError:
        return None
    if "baseMonth" in basis:
        declared = _calendar_month_number(basis["baseMonth"])
        if declared is None:
            return None
        calendar_months.add(declared)
    if len(calendar_months) != 1:
        return None
    year, month = divmod(calendar_months.pop(), 12)
    return f"{year:04d}-{month + 1:02d}" if 1 <= year <= 9999 else None


def _notice_payment_month(
    notice_dates: StatutoryCostNoticeDates, selected_month: int | None, calendar_base_month: str | None,
) -> int:
    if calendar_base_month is None:
        raise StatutoryCostBasisConflict("고지서 납부기한을 연결하려면 기준 현금흐름에 달력 M0가 있어야 합니다.")
    due = date.fromisoformat(notice_dates.dueOn)
    origin = date.fromisoformat(calendar_base_month + "-01")
    month = (due.year - origin.year) * 12 + (due.month - origin.month)
    if selected_month is not None and selected_month != month:
        raise ValueError("선택한 납부 월차와 고지서 납부기한의 달력 월차가 일치하지 않습니다.")
    return month


def _explicit_cost_rows(snapshot: dict) -> list[dict]:
    stored = snapshot.get("costSchedule") or snapshot.get("cost_schedule") or {}
    rows = stored.get("rows") if isinstance(stored, dict) else stored
    return rows if isinstance(rows, list) else []


def _single_school_charge_row(snapshot: dict) -> tuple[int, str, dict] | None:
    """Find one separately scheduled school-site expense with an exact amount."""
    matches = [
        (index, label, amount) for index, row in enumerate(_explicit_cost_rows(snapshot))
        if isinstance(row, dict) and isinstance(row.get("sourceBreakdown"), dict)
        for label, amount in row["sourceBreakdown"].items()
        if statutory_cost_key_from_label(str(label)) == "school_site_charge" and amount != 0
    ]
    if len(matches) != 1:
        return None
    index, label, amount = matches[0]
    row = _explicit_cost_rows(snapshot)[index]
    month = row.get("monthIndex")
    if (
        not isinstance(label, str) or "".join(label.split()) not in {"학교용지부담금", "학교용지분담금"}
        or not isinstance(amount, (int, float)) or isinstance(amount, bool)
        or not isfinite(amount) or not 0 < amount <= 1_000_000_000_000_000 or amount != int(amount)
        or type(row.get("otherCost")) not in (int, float) or row["otherCost"] != amount
        or "other_cost" in row or "indirectCost" in row
        or type(month) is not int or not 0 <= month <= 600
        or any(value != 0 for key, value in row["sourceBreakdown"].items() if key != label)
    ):
        return None
    source_locator = row.get("sourceLocator")
    return index, label, {
        "previousAmountKrw": int(amount),
        "previousMonthIndex": month,
        **({"sourceLocator": source_locator} if isinstance(source_locator, dict) and source_locator else {}),
    }


def replaceable_school_site_charge(snapshot: dict, last_month_index: int) -> dict | None:
    """Only offer replacement when the old expense and new calendar are identifiable."""
    if not statutory_cost_calendar_base_month(snapshot):
        return None
    existing = _single_school_charge_row(snapshot)
    if existing and existing[2]["previousMonthIndex"] <= last_month_index:
        return existing[2]
    return None


def _previous_cost_items(previous_run: dict[str, Any] | None, selection: StatutoryCostSelection) -> dict:
    if not selection.previousReviewCalculationRunId:
        return {}
    snapshot = (previous_run or {}).get("inputSnapshot") or {}
    previous = snapshot.get("statutoryCostSelection") or {}
    if not (
        previous_run
        and previous_run.get("calculationRunId") == selection.previousReviewCalculationRunId
        and previous_run.get("engineKey") == "cash_flow_engine"
        and previous_run.get("status") == "completed"
        and previous.get("schemaVersion") == "realytics-statutory-cost-selection-v1"
        and previous.get("analysisOnly") is True
        and previous.get("baseCalculationRunId") == selection.baseCalculationRunId
        and previous.get("baseFinancialInputHash") == selection.expectedFinancialInputHash
    ):
        raise StatutoryCostBasisConflict("같은 기준 현금흐름에서 저장한 직전 법정 비용 검토안을 선택하세요.")
    items = {item["key"]: item for item in previous["items"]}
    if not any(choice.key in items for choice in selection.items):
        raise StatutoryCostBasisConflict("직전 검토안과 이어지는 법정 비용 항목을 선택하세요.")
    return items


def _cost_document_locator(archive_id: str, location: str, documents: dict) -> dict:
    document = documents.get(archive_id)
    if not document or document.get("archiveId") != archive_id:
        raise ValueError("현재 프로젝트에 보관된 근거 문서를 다시 선택하세요.")
    return {"archiveId": archive_id, "fileName": document["fileName"], "location": location}


def _adoption_record(item: dict) -> dict:
    return {**_amount_record(item), "amountKind": item["amountKind"], "inclusion": item["inclusion"]}


def _amount_record(item: dict) -> dict:
    fields = ("amountKrw", "paymentMonthIndex", "sourceLocator", "noticeDates", "noticeCashFlowTiming", "replacement")
    return {field: item[field] for field in fields if field in item}


def _reconcile_cost_amounts(item: dict, previous: dict | None, payment: StatutoryCostPaymentEvidence | None,
                            documents: dict) -> None:
    amounts = dict((previous or {}).get("amountRecords") or {})
    previous_kind = previous.get("amountKind") if previous else None
    if previous_kind is not None and previous_kind not in amounts:
        amounts[previous_kind] = _amount_record(previous)
    kind = item["amountKind"]
    if kind is not None:
        adopted = _amount_record(item)
        prior_amount = amounts.get(kind) or {}
        if (kind == "paid" and prior_amount.get("paidOn") and prior_amount["amountKrw"] == adopted["amountKrw"]
                and prior_amount["sourceLocator"] == adopted["sourceLocator"]):
            adopted["paidOn"] = prior_amount["paidOn"]
        amounts[kind] = adopted
    if payment:
        amounts["paid"] = {
            "amountKrw": payment.amountKrw,
            "paymentMonthIndex": None,
            "paidOn": payment.paidOn,
            "sourceLocator": _cost_document_locator(payment.archiveId, payment.location, documents),
        }
    if amounts:
        item["amountRecords"] = amounts
    if previous:
        item["previousAdoption"] = _adoption_record(previous)


def review_statutory_cost_cash_flow(
    project: dict[str, Any],
    base_run: dict[str, Any],
    selection: StatutoryCostSelection,
    documents: dict[str, dict[str, Any]],
    previous_run: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Adopt selected costs in an isolated analysis tied to a saved cash flow."""
    if (base_run.get("calculationRunId") != selection.baseCalculationRunId
            or not reviewable_statutory_basis(base_run)):
        raise StatutoryCostBasisConflict("월차와 실효 입력이 저장된 기준 현금흐름을 선택하세요.")
    source = dict(base_run["inputSnapshot"])
    stored_hash = source.pop("financialInputHash")
    if stored_hash != selection.expectedFinancialInputHash or financial_input_hash(source) != stored_hash:
        raise StatutoryCostBasisConflict("기준 실행의 입력을 확인할 수 없습니다. 최신 계산에서 다시 선택하세요.")

    previous_items = _previous_cost_items(previous_run, selection)
    request = _external_candidate_request(project, source)
    for key in ("programAreaBasis", "programRevenueBasis", "approvedSalePriceSelection", "marketSaleAssumption"):
        if key in source:
            request[key] = source[key]
    source_metadata = request["sourceMetadata"]
    source_metadata.update(analysisOnly=True, reportEligible=False, sourceType="statutory_cost_review")
    costs = request["sourcesAndUses"]["cost"]
    other_cost = costs.get("otherCost") or 0
    total_cost = costs.get("totalProjectCost")
    if not isinstance(total_cost, (int, float)) or not isfinite(total_cost) or total_cost <= 0:
        raise StatutoryCostBasisConflict("기준 계산의 총사업비가 확인되어야 합니다.")
    schedule, provenance = cash_flow_cost_schedule_for_review(source)
    if not isclose(sum(sum(row.values()) for row in schedule), total_cost, rel_tol=1e-9, abs_tol=1e-6):
        raise StatutoryCostBasisConflict("기준 계산의 월별 지출 합계와 총사업비를 먼저 대사하세요.")

    scheduled_statutory_costs = {
        statutory_cost_key_from_label(str(key))
        for row in _explicit_cost_rows(source)
        if isinstance(row, dict) and isinstance(row.get("sourceBreakdown"), dict)
        for key, amount in row["sourceBreakdown"].items()
        if isinstance(amount, (int, float)) and not isinstance(amount, bool) and amount != 0
    }

    items = []
    insertions = []
    replaced_rows: dict[int, str] = {}
    additional_cost = 0
    replacement_difference = 0
    included_total = 0
    calendar_base_month = statutory_cost_calendar_base_month(source)
    for choice in sorted(selection.items, key=lambda item: item.key):
        locator = _cost_document_locator(choice.archiveId, choice.location, documents)
        month = choice.paymentMonthIndex
        notice_timing = None
        replacement = None
        if choice.noticeDates and choice.inclusion in {"additional", "replace_existing"}:
            month = _notice_payment_month(choice.noticeDates, month, calendar_base_month)
            notice_timing = {"calendarBaseMonth": calendar_base_month, "paymentMonthIndex": month}
        if month is not None and not 0 <= month < len(schedule):
            raise ValueError(f"{STATUTORY_COST_CATALOG[choice.key]} 납부 시점은 M0~M{len(schedule) - 1} 안에서 선택하세요.")
        if choice.inclusion in {"additional", "replace_existing"}:
            if choice.inclusion == "replace_existing":
                existing = _single_school_charge_row(source)
                expected = choice.replaceExisting
                if (
                    existing is None or provenance["sourceMode"] == "benchmark_estimate"
                    or existing[2]["previousMonthIndex"] >= len(schedule)
                    or expected.expectedAmountKrw != existing[2]["previousAmountKrw"]
                    or expected.expectedMonthIndex != existing[2]["previousMonthIndex"]
                    or not isclose(other_cost, sum(row["otherCost"] for row in schedule), rel_tol=1e-9, abs_tol=1e-6)
                ):
                    raise StatutoryCostBasisConflict(
                        "기준 실행에서 월차와 금액이 일치하는 별도 학교용지부담금 행을 확인할 수 없습니다. 기존 비용을 먼저 대사하세요."
                    )
                row_index, label, previous = existing
                replaced_rows[row_index] = label
                difference = choice.amountKrw - previous["previousAmountKrw"]
                replacement = {**previous, "deltaKrw": difference}
                replacement_difference += difference
            else:
                if choice.key in scheduled_statutory_costs:
                    raise ValueError(f"기준 일정에 {STATUTORY_COST_CATALOG[choice.key]} 항목이 있습니다. 기존 비용을 먼저 대사하세요.")
                additional_cost += choice.amountKrw
            insertions.append({
                "monthIndex": month, "otherCost": choice.amountKrw, "sourceLocator": locator,
                "sourceBreakdown": {STATUTORY_COST_CATALOG[choice.key]: choice.amountKrw},
            })
        elif choice.inclusion == "included":
            included_total += choice.amountKrw
        item = {
            **choice.model_dump(exclude={"archiveId", "location", "paymentEvidence", "noticeDates", "replaceExisting"}),
            "paymentMonthIndex": month,
            "label": STATUTORY_COST_CATALOG[choice.key],
            "sourceLocator": locator,
            "reviewStatus": "analyst_selected",
            "applicability": "not_applicable" if choice.inclusion == "not_applicable" else "applicable",
        }
        if choice.noticeDates:
            item["noticeDates"] = choice.noticeDates.model_dump()
        if notice_timing:
            item["noticeCashFlowTiming"] = notice_timing
        if replacement:
            item["replacement"] = replacement
        _reconcile_cost_amounts(item, previous_items.get(choice.key), choice.paymentEvidence, documents)
        items.append(item)
    if included_total > other_cost or included_total > sum(row["otherCost"] for row in schedule) + 0.01:
        raise ValueError("이미 포함된 비용의 합계가 기준 계산의 기타 사업비를 초과합니다.")

    school_cost = next((item for item in items if item["key"] == "school_site_charge"), None)
    school_event = selection.schoolSiteEvent or SchoolSiteLawSelection()
    if school_cost is not None:
        event_source = None
        if school_event.archiveId:
            document = documents.get(school_event.archiveId)
            if not document or document.get("archiveId") != school_event.archiveId:
                raise ValueError("현재 프로젝트의 사업 사건 증빙을 확인하세요.")
            event_source = {**document, "location": school_event.location}
        law_basis = resolve_school_site_law_basis(SchoolSiteEvent.model_validate(
            school_event.model_dump(exclude={"expectedBasisHash"}),
        ), event_source)
        if school_event.expectedBasisHash and law_basis["basisHash"] != school_event.expectedBasisHash:
            raise StatutoryCostBasisConflict("법령 판본 또는 사업 사건 근거가 바뀌었습니다. 사건일 판본을 다시 조회하세요.")
        school_cost.update(legalBasis=law_basis, applicability="unknown")

    net_change = additional_cost + replacement_difference
    if insertions:
        costs["otherCost"] = other_cost + net_change
        costs["totalProjectCost"] = total_cost + net_change
        candidate_schedule = request.get("costSchedule") or request.get("cost_schedule") or {}
        if provenance["sourceMode"] == "benchmark_estimate":
            rows = [{"monthIndex": index, **row} for index, row in enumerate(schedule)]
            candidate_schedule = {}
        elif isinstance(candidate_schedule, list):
            rows, candidate_schedule = candidate_schedule, {}
        else:
            rows = candidate_schedule["rows"]
        for index, label in replaced_rows.items():
            row = rows[index]
            rows[index] = {**row, "otherCost": 0, "sourceBreakdown": {
                key: value for key, value in row["sourceBreakdown"].items() if key != label
            }}
        request.pop("cost_schedule", None)
        request["costSchedule"] = {
            **candidate_schedule,
            "rows": rows + insertions,
            "approvalStatus": "unapproved",
            "sourceLocator": candidate_schedule.get("sourceLocator") or {"calculationRunId": selection.baseCalculationRunId},
        }
    request["statutoryCostSelection"] = {
        "schemaVersion": "realytics-statutory-cost-selection-v1",
        "baseCalculationRunId": selection.baseCalculationRunId,
        "baseFinancialInputHash": stored_hash,
        "baselineCostSchedule": provenance,
        "items": items,
        "additionalCostKrw": additional_cost,
        **({"replacementDifferenceKrw": replacement_difference, "netChangeKrw": net_change} if replaced_rows else {}),
        "analysisOnly": True,
    }
    if selection.previousReviewCalculationRunId:
        request["statutoryCostSelection"]["previousReviewCalculationRunId"] = selection.previousReviewCalculationRunId
    request["inputEvidenceIds"] = list(dict.fromkeys([
        *(request.get("inputEvidenceIds") or request.get("evidenceIds") or []),
        *(item.archiveId for item in selection.items),
        *(item.paymentEvidence.archiveId for item in selection.items if item.paymentEvidence),
        *([school_event.archiveId] if school_event.archiveId else []),
    ]))
    return request
