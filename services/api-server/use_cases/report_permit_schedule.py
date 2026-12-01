"""Validate and present a stored permit-delay comparison without rerunning finance."""
from datetime import date
import math

from use_cases.cash_flow_dependencies import financial_input_hash
from use_cases.permit_schedule_review import PERMIT_SCHEDULE_VERSION, PermitScheduleReview


PERMIT_SCHEDULE_NOTE = (
    "저장된 인허가·거래 일정에 따른 분석용 비교입니다. 운영자금 부족액과 PF 만기 부족액은 "
    "서로 다른 계정의 결과입니다. 예정 거래, 실제 인허가·약정 및 여신 승인은 별도 확인이 필요합니다."
)
PERMIT_SUMMARY_FIELDS = (
    ("firstOperatingShortfallDate", "최초 운영자금 부족일"),
    ("peakOperatingShortfall", "최대 운영자금 부족액"),
    ("endingOperatingCash", "기말 운영 순자금"),
    ("totalOperatingDrawn", "운영계정 PF 유입액"),
    ("totalDrawn", "전체 PF 인출액"),
    ("totalInterestAccrued", "발생 이자"),
    ("peakMaturityShortfall", "최대 만기 부족액"),
    ("pendingOperatingMovementCount", "기준일 이후 예정 거래 건수"),
    ("pendingOperatingDrawCount", "기준일 이후 예정 인출 건수"),
)


def valid_permit_schedule_run(run: dict) -> bool:
    source, result = run["inputSnapshot"], run["resultSnapshot"]
    review = result.get("permitScheduleReview")
    if (
        source.get("source") != "analyst_model_review"
        or run.get("inputDigest", {}).get("capturePolicy") != "effective_request_v1"
        or not isinstance(source.get("reason"), str)
        or not all(isinstance(source.get(key), dict) for key in (
            "assumptions", "revisedAssumptions", "permitScheduleSelection", "permitScheduleSources",
        ))
        or not isinstance(review, dict)
        or review.get("schemaVersion") != PERMIT_SCHEDULE_VERSION
        or not all(item.get("analysisOnly") is True and item.get("reportEligible") is False for item in (result, review))
    ):
        return False
    selection = PermitScheduleReview.model_validate(source["permitScheduleSelection"])
    digest = financial_input_hash({key: value for key, value in source.items() if key != "financialInputHash"})
    if (
        digest != source.get("financialInputHash")
        or digest != run.get("financialInputHash")
        or selection.baselinePermitDate != review.get("baselinePermitDate")
        or selection.revisedPermitDate != review.get("revisedPermitDate")
        or not isinstance(review.get("asOfDate"), str)
        or review["asOfDate"] != result.get("asOfDate")
        or type(review.get("delayDays")) is not int
        or review["delayDays"] != (date.fromisoformat(selection.revisedPermitDate)
                                    - date.fromisoformat(selection.baselinePermitDate)).days
        or not all(isinstance(review.get(key), list) for key in ("movedPayments", "movedDraws"))
    ):
        return False
    for case_key in ("baseline", "revised"):
        case = review[case_key]
        if not all(isinstance(case.get(key), list) for key in ("operatingLedger", "draws")):
            return False
        summary = case["summary"]
        for key, _ in PERMIT_SUMMARY_FIELDS:
            value = summary[key]
            if key == "firstOperatingShortfallDate":
                if value is not None and not isinstance(value, str):
                    return False
            elif not (type(value) in (int, float) and math.isfinite(value)
                      or (key == "peakMaturityShortfall" and value is None)):
                return False
    return True


def permit_schedule_section(run: dict) -> dict:
    source = run["inputSnapshot"]
    review = run["resultSnapshot"]["permitScheduleReview"]
    permit_source = review.get("permitSource") or {}
    fields = {
        "계산 기록": run["calculationRunId"],
        "검토 사유": source["reason"],
        "검토 범위": PERMIT_SCHEDULE_NOTE,
        "금액 단위": "원",
        "분석 기준일": review["asOfDate"],
        "기준 인허가 가정일": review["baselinePermitDate"],
        "지연 인허가 가정일": review["revisedPermitDate"],
        "지연 일수": review["delayDays"],
        "기초 운영자금": source["permitScheduleSelection"]["openingOperatingCash"],
        "인허가 일정 근거": {
            "원본": permit_source["fileName"], "원본 위치": permit_source["location"],
        } if permit_source else "가정 · 연결한 원본 없음",
    }
    for key, label in (("baseline", "기준안"), ("revised", "지연안")):
        summary = review[key]["summary"]
        fields[label] = {title: summary[field] for field, title in PERMIT_SUMMARY_FIELDS}
        if summary["firstOperatingShortfallDate"] is None:
            fields[label]["최초 운영자금 부족일"] = "입력 범위에서 부족 없음"
    fields["변경 공사비 지급"] = [
        {"항목": row["label"], "저장 금액": row["amount"],
         "기준 지급일": row["baselineDate"], "지연 지급일": row["revisedDate"],
         "원본": (row.get("source") or {}).get("fileName"), "원본 위치": (row.get("source") or {}).get("location")}
        for row in review["movedPayments"]
    ]
    fields["변경 PF 인출"] = [
        {"대출": row["trancheId"], "요청액": row["requested"],
         "기준 인출일": row["baselineDate"], "지연 인출일": row["revisedDate"]}
        for row in review["movedDraws"]
    ]
    return fields
