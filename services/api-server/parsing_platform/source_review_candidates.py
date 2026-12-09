"""Bounded review candidates from native source text and workbook cells."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import hashlib
import re

from parsing_platform.adapters import ArchivedDocument, ExtractionArtifact, ExtractionChunk
from parsing_platform.contracts import ParsedFactCandidate
from parsing_platform.default_modules import intake_core_profile, _module_output
from parsing_platform.document_taxonomy import DOCUMENT_TAXONOMY_VERSION, DOCUMENT_TYPE_SCOPE_ALL
from parsing_platform.feasibility_domain_modules import (
    DOMAIN_CANDIDATE_CONTENT_HASH_VERSION, FEASIBILITY_DOMAIN_OUTPUT_SCHEMA,
    FEASIBILITY_DOMAIN_PACK_VERSION, build_domain_candidate_content_hash, build_domain_candidate_id,
)
from parsing_platform.orchestrator import ProjectParsingProfile
from parsing_platform.registry import ParserModuleManifest
from parsing_platform.schema_contracts import GENERIC_MODULE_INPUT_SCHEMA

MODULE_ID = "source_review_candidates"
MODULE_VERSION = "1.3.0"
PROFILE_ID = "realytics.source_review_candidates"
PROFILE_VERSION = "1.4.0"
MAX_PAGES = 20
MAX_CHUNKS = 10000
MAX_WORKBOOK_CHUNKS = 2500
MAX_CANDIDATES = 60
MAX_SCANNED_REVIEW_DOCUMENT_PAGES = 3
SCANNED_REVIEW_PAGE_TIMEOUT_SECONDS = 8
_RULES = {
    "사업명": ("project.name", None), "프로젝트명": ("project.name", None),
    "소재지": ("land.address", None), "대지위치": ("land.address", None), "위치": ("land.address", None),
    "PNU": ("land.pnu", None),
    "대지면적": ("land.area_sqm", "sqm"), "연면적": ("program.gross_floor_area_sqm", "sqm"),
    "총분양수입": ("revenue.total_sales_revenue", "krw"), "총매출액": ("revenue.total_sales_revenue", "krw"),
    "총사업비": ("cost.total_project_cost", "krw"), "토지비": ("cost.land_cost", "krw"), "토지매입비": ("cost.land_cost", "krw"),
    "PF대출금액": ("financing.pf_amount", "krw"),
}
_UNITS = {"원": Decimal(1), "천원": Decimal(1000), "백만원": Decimal(1000000), "억원": Decimal(100000000),
          "㎡": Decimal(1), "m²": Decimal(1), "m2": Decimal(1), "제곱미터": Decimal(1)}
_LABEL = re.compile(r"^\s*(" + "|".join(_RULES) + r")\s*(?:[（(]\s*(원|천원|백만원|억원|㎡|m²|m2|제곱미터)\s*[）)])?\s*[:：]?\s*$")
_NUMBER = re.compile(r"^\s*([0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?)\s*(원|천원|백만원|억원|㎡|m²|m2|제곱미터)?\s*$")


_RATIO_NAME = r"(?:용\s*적\s*[률율]|건\s*폐\s*[률율])"
_RATIO_ROLE = r"(?:사업계획|계획|설계|적용|승인|법정|기준|허용|상한)"
_RATIO_LABEL = re.compile(rf"^\s*({_RATIO_ROLE})?\s*({_RATIO_NAME})"
                          rf"\s*(?:[（(]\s*({_RATIO_ROLE}|[%％])\s*[）)])?\s*$")
_SOURCE_NUMBER = r"[0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?"
_PERCENT = re.compile(rf"^({_SOURCE_NUMBER})\s*[%％]\s*(이하|미만|이상|초과)?$")
_EXCEL_PERCENT = re.compile(r"[#0]+(?:\.[#0]+)?%")
_PDF_RATIO_LINE = re.compile(
    rf"^\s*(?P<label>(?:{_RATIO_ROLE}\s*)?{_RATIO_NAME}"
    rf"(?:\s*[（(]\s*(?:{_RATIO_ROLE}|[%％])\s*[）)])?)"
    rf"\s*(?:은|는|[:：])?\s*(?P<value>{_SOURCE_NUMBER}\s*[%％]\s*(?:이하|미만|이상|초과)?)\s*$"
)
_PDF_PAIR_LABEL = re.compile(r"^건\s*폐\s*[률율]\s*/\s*용\s*적\s*[률율]\s*[:：]?$")
_PDF_RATIOS_WITH_LIMITS = re.compile(
    rf"^\s*건\s*폐\s*[률율]\s*/\s*용\s*적\s*[률율]\s*[:：]?\s*"
    rf"({_SOURCE_NUMBER}\s*[%％])\s*[（(]법정\s*({_SOURCE_NUMBER}\s*[%％])\s*[）)]\s*/\s*"
    rf"({_SOURCE_NUMBER}\s*[%％])\s*[（(]법정\s*({_SOURCE_NUMBER}\s*[%％])\s*[）)]\s*$"
)
_HISTORICAL_COMMITTEE = re.compile(r"위원회.{0,48}(?:심의\s*(?:결과|의결)|개최\s*결과)|수정\s*가결")
_HISTORICAL_CLAUSE = re.compile(
    rf"(?P<label>{_RATIO_NAME})은\s*(?P<value>{_SOURCE_NUMBER}\s*[%％]\s*(?:이하|미만|이상|초과))"
    rf"(?:로)?\s*변경(?:한다|함)?[.]?\s*$"
)
_EVENT_DATE = re.compile(
    r"^(?:일시|심의일|기준일)\s*[:：]\s*[’'\u2018]?(20[0-9]{2}|[0-9]{2})[.\-/년]\s*"
    r"([0-9]{1,2})[.\-/월]\s*([0-9]{1,2})(?:[.일]|\b)"
)
_OCR_EVENT_SCHEDULE = re.compile(
    r"""^[^\d:：]{1,12}[:：]\s*['’‘"“]?(?P<year>[0-9]{2})[.]\s*"""
    r"(?P<month>[0-9]{1,2})[.]\s*(?P<day>[0-9]{1,2})[.]\s*"
    r"\((?P<weekday>[월화수목금토일])\)\s*\d{1,2}:\d{2}\s*[~～–-]\s*\d{1,2}:\d{2}$"
)
_SITE_ADDRESS_LABELS = {"대지위치", "소재지", "사업지주소", "대지주소", "위치"}
_CADASTRAL_NUMBER = re.compile(r"(?:[동읍면리]\s*산?\s*\d[\d\-]*|(?:로|길)\s*\d[\d\-]*)")
_PNU = re.compile(r"[0-9]{19}")
_PLAN_ROLES = {"사업계획", "계획", "설계", "적용"}


def _source_site(identities):
    # A lone site-like mention in the title or filename cannot bind a candidate.
    by_key = {"sourceSiteAddress": {}, "sourceSitePnu": {}}
    for label, raw, locator in identities:
        label = re.sub(r"\s+", "", label)
        if not isinstance(raw, str):
            continue
        value = raw.strip()
        if label in _SITE_ADDRESS_LABELS and 5 <= len(value) <= 160 and _CADASTRAL_NUMBER.search(value):
            by_key["sourceSiteAddress"].setdefault(value, locator)
        if label.upper() == "PNU" and _PNU.fullmatch(value):
            by_key["sourceSitePnu"].setdefault(value, locator)
    if any(len(matches) > 1 for matches in by_key.values()):
        return {}, []
    metadata = {key: next(iter(matches)) for key, matches in by_key.items() if matches}
    evidence = [next(iter(matches.values())) for matches in by_key.values() if matches]
    return metadata, evidence


def _ratio_label(label: str):
    match = _RATIO_LABEL.fullmatch(label)
    if not match:
        return None
    prefix, name, suffix = match.groups()
    role = suffix if suffix and suffix not in {"%", "％"} else prefix
    if prefix and role != prefix:
        return None
    return ("far" if name.startswith("용") else "bcr", role)


def _regulatory_candidate(label, raw, numeric, comparison, evidence, *, site=None, historical=False,
                          as_of=None, authority="unknown", source_metadata=None):
    ratio = _ratio_label(label)
    if not ratio or not numeric.is_finite() or not 0 <= numeric <= (100 if ratio[0] == "bcr" else 10000):
        return None
    metric, role = ratio
    if historical:
        field, basis = f"historical_{metric}_limit", "historical_decision"
    elif role in {"법정", "기준", "허용", "상한"}:
        field, basis = f"legal_{metric}", "statutory_limit"
    elif role in _PLAN_ROLES:
        field, basis = f"applied_{metric}", "design"
    elif role == "승인":
        field, basis = f"applied_{metric}", "approved_design"
    else:
        field, basis = f"reported_{metric}", "reported_unspecified"
    source_metadata = source_metadata or {}
    if source_metadata.get("regulatoryBasis") == "design":
        field, basis = f"applied_{metric}", "design"
    # Statutory and historical statements are evidence for Legal Pod review.
    # A workbook/IM label, including “승인”, cannot issue a permit.
    applicable = (field.startswith("applied_") and bool(site) and comparison is None and
                  (basis == "design" or authority == "final_permit") and
                  not source_metadata.get("referenceOnly"))
    metadata = {
        "extractionRule": "explicit_regulatory_percentage_v1", "regulatoryBasis": basis,
        "sourceUnit": "percent", "sourceMeasure": role or "unspecified",
        "referenceOnly": not applicable,
        **(site or {}), **source_metadata,
    }
    if comparison:
        metadata["sourceComparison"] = {"이하": "lte", "미만": "lt", "이상": "gte", "초과": "gt"}[comparison]
    if as_of:
        metadata["sourceAsOfDate"] = as_of
    return f"regulation.{field}", float(numeric), "percent", None, raw, evidence, metadata


def _workbook_regulatory_rows(chunks, authority):
    from openpyxl.utils.cell import column_index_from_string, get_column_letter

    cells = _worksheet_cells(chunks)
    identities = {}
    for (sheet, column, row), (chunk, data) in cells.items():
        label = data.get("value")
        if data.get("calculationState") != "literal" or not isinstance(label, str):
            continue
        next_cell = cells.get((sheet, get_column_letter(column_index_from_string(column) + 1), row))
        if next_cell and next_cell[1].get("calculationState") == "literal":
            identities.setdefault(sheet, []).append((row, label, next_cell[1].get("value"), next_cell[0]["sourceLocator"]))
    for (sheet, column, row), (label_chunk, label_data) in cells.items():
        label = label_data.get("value")
        if label_data.get("calculationState") != "literal" or not isinstance(label, str) or not _ratio_label(label):
            continue
        adjacent = cells.get((sheet, get_column_letter(column_index_from_string(column) + 1), row))
        if not adjacent:
            continue
        value_chunk, data = adjacent
        raw, state = data.get("value"), data.get("calculationState")
        site, site_evidence = _source_site(
            (name, value, locator) for site_row, name, value, locator in identities.get(sheet, ())
            if max(1, row - 12) <= site_row <= row
        )
        evidence = [*site_evidence, label_chunk["sourceLocator"]]
        locator = value_chunk["sourceLocator"]
        fmt = str(data.get("numberFormat") or "")
        numeric = None
        comparison = None
        metadata = {"sourceCalculationState": state}
        if fmt and _EXCEL_PERCENT.fullmatch(fmt) and isinstance(raw, (int, float)) and not isinstance(raw, bool):
            numeric = Decimal(str(raw)) * 100
            metadata["sourceNumberFormat"] = fmt
        elif isinstance(raw, str) and (match := _PERCENT.fullmatch(raw.strip())):
            numeric, comparison = Decimal(match[1].replace(",", "")), match[2]
        elif label.rstrip().endswith(("(%)", "(％)", "（％）", "（%）")) and type(raw) in {int, float}:
            numeric = Decimal(str(raw))
        if numeric is None:
            continue
        if state != "literal":
            # This map has explicit numerator/denominator labels. The exact
            # two-cell division can be checked without executing workbook code.
            if ((sheet, column, row, data.get("formula")) != ("0. 개요입력", "B", 17, "=M11/D11")
                    or _ratio_label(label) != ("far", None)):
                continue
            if state != "cached_value_unverified" or not _EXCEL_PERCENT.fullmatch(fmt):
                continue
            positions = [("L", "용적률산정면적"), ("C", "실대지면적")]
            inputs = []
            formula_evidence = []
            for input_column, (input_label_column, description) in zip(("M", "D"), positions, strict=True):
                operand = cells.get((sheet, input_column, 11))
                operand_label = cells.get((sheet, input_label_column, 11))
                if not operand or not operand_label:
                    break
                amount, source_label = operand[1].get("value"), operand_label[1].get("value")
                if (operand[1].get("calculationState") != "literal" or
                        operand_label[1].get("calculationState") != "literal" or
                        re.sub(r"\s+", "", str(source_label or "")) != description or
                        type(amount) not in {int, float} or not Decimal(str(amount)).is_finite() or amount <= 0):
                    break
                inputs.append(amount)
                formula_evidence.extend((operand_label[0]["sourceLocator"], operand[0]["sourceLocator"]))
            if len(inputs) != 2 or not numeric.is_finite():
                continue
            checked = Decimal(str(inputs[0])) / Decimal(str(inputs[1])) * 100
            if abs(checked - numeric) > Decimal("0.00000001"):
                continue
            metadata.update(regulatoryBasis="design", referenceOnly=True, sourceAreaBasis="net_site_area",
                            sourceNumeratorAreaSqm=inputs[0], sourceDenominatorAreaSqm=inputs[1],
                            sourceFormulaOperandsVerified=True)
            evidence.extend(formula_evidence)
        result = _regulatory_candidate(label, raw, numeric, comparison, [*evidence, locator], site=site,
                                       authority=authority, source_metadata=metadata)
        if result:
            yield result


def supplement_planning_scan_reference(artifact: ExtractionArtifact, document: ArchivedDocument) -> ExtractionArtifact:
    """Attest OCR boxes for an explicit review of short scanned source PDFs."""
    from parsing_platform.local_pdf_reading import LocalPdfReadingError, read_pdf_pages

    required = [int(match[1]) for warning in artifact.warnings
                if (match := re.fullmatch(r"OCR_REQUIRED_PAGE:([1-9][0-9]*)", warning))]
    if not required:
        return artifact
    page_count = int(artifact.metadata.get("pageCount") or 0)
    if not 1 <= page_count <= MAX_SCANNED_REVIEW_DOCUMENT_PAGES:
        return replace(artifact, metadata={
            **artifact.metadata, "scannedPlanningReview": {"status": "selected_page_reading_required"},
        })
    try:
        result = read_pdf_pages(document, page_numbers=required, timeout_seconds=SCANNED_REVIEW_PAGE_TIMEOUT_SECONDS)
    except LocalPdfReadingError:
        return replace(artifact, metadata={
            **artifact.metadata, "scannedPlanningReview": {"status": "unavailable", "pages": required},
        })
    added = []
    fingerprint = result["readerFingerprint"]
    for page in result["pages"]:
        if page["status"] != "completed" or page["sourceKind"] != "ocr":
            continue
        number = page["pageNumber"]
        for index, block in enumerate(page["blocks"], 1):
            added.append(ExtractionChunk(
                chunk_id=f"planning-ocr-page-{number}-block-{index}", kind="pdf_text_block", text=block["text"],
                source_locator={
                    "documentId": document.archive_id, "documentName": document.filename,
                    "pageNumber": number, "sourceType": "document_page_bbox",
                    "metadata": {"bbox": block["bbox"], "bboxCoordinateSystem": page["coordinateSpace"],
                                 "sourceReadMethod": "local_ocr", "readerFingerprint": fingerprint},
                },
                metadata={"planningOcrReferenceOnly": True},
            ))
    return replace(artifact, chunks=(*artifact.chunks, *added), metadata={
        **artifact.metadata,
        "scannedPlanningReview": {
            "status": "read" if added else "unavailable", "pages": required,
            "completedOcrPages": result["completedOcrPages"], "failedPages": result["failedPages"],
            "analysisOnly": True, "readerFingerprint": fingerprint,
        },
    })


def _review_page_dates(blocks):
    committee_years = {
        int(year) for lines, _locator, _scan in blocks for line in lines
        if "위원회" in line and _HISTORICAL_COMMITTEE.search(line)
        for year in re.findall(r"(?<![0-9])(20[0-9]{2})년", line)
    }
    dates = {}
    for lines, locator, scanned in blocks:
        for line in lines:
            parsed = _EVENT_DATE.match(line)
            if parsed:
                year, month, day = map(int, parsed.groups())
                try:
                    dates[date(year if year >= 2000 else year + 2000, month, day).isoformat()] = locator
                except ValueError:
                    continue
        # The label in a scanned meeting time may be imperfect. Require a
        # year in the committee heading and a dated, weekday-checked time
        # range in a single OCR block before retaining it as a meeting date.
        if not scanned or len(committee_years) != 1:
            continue
        schedule = _OCR_EVENT_SCHEDULE.fullmatch(" ".join(lines))
        if not schedule:
            continue
        year = next(iter(committee_years))
        try:
            event = date(year, int(schedule["month"]), int(schedule["day"]))
        except ValueError:
            continue
        if year % 100 == int(schedule["year"]) and "월화수목금토일"[event.weekday()] == schedule["weekday"]:
            dates[event.isoformat()] = locator
    return dates


def _pdf_regulatory_rows(chunks, authority):
    page_blocks = {}
    for chunk in chunks:
        if chunk.get("kind") != "pdf_text_block":
            continue
        locator = chunk["sourceLocator"]
        page = int(locator.get("pageNumber") or 0)
        if 1 <= page <= MAX_PAGES:
            lines = [line.strip().lstrip("·•○- ") for line in str(chunk.get("text") or "").splitlines() if line.strip()]
            if lines:
                page_blocks.setdefault(page, []).append((
                    lines, locator, (chunk.get("metadata") or {}).get("planningOcrReferenceOnly") is True,
                ))
    for blocks in page_blocks.values():
        historical = any(_HISTORICAL_COMMITTEE.search(line) for lines, _locator, _scan in blocks for line in lines)
        dates = _review_page_dates(blocks)
        as_of = next(iter(dates)) if len(dates) == 1 else None
        for lines, locator, scanned in blocks:
            # OCR can provide review evidence of a dated committee condition.
            # It cannot supply design/permit inputs or generic project facts.
            if scanned and not historical:
                continue
            pairs = [re.split(r"[:：]", line, maxsplit=1) for line in lines]
            site, site_evidence = _source_site((parts[0], parts[1], locator) for parts in pairs if len(parts) == 2)
            for index, line in enumerate(lines):
                values = []
                clause_line = line
                if historical and index + 1 < len(lines) and re.search(r"[%％]\s*$", line):
                    if re.match(r"^(?:이하|미만|이상|초과)", lines[index + 1]):
                        clause_line = f"{line} {lines[index + 1]}"
                matched = (_HISTORICAL_CLAUSE.search(clause_line) if historical else None) or _PDF_RATIO_LINE.fullmatch(line)
                if matched:
                    values.append((matched["label"], matched["value"].strip()))
                elif index + 1 < len(lines) and _ratio_label(line):
                    values.append((line, lines[index + 1]))
                else:
                    row = line
                    if _PDF_PAIR_LABEL.fullmatch(line) and index + 1 < len(lines):
                        row = f"{line} {lines[index + 1]}"
                    if combined := _PDF_RATIOS_WITH_LIMITS.fullmatch(row):
                        values.extend(zip(("건폐율", "법정 건폐율", "용적률", "법정 용적률"),
                                          combined.groups(), strict=True))
                for label, raw in values:
                    match = _PERCENT.fullmatch(raw)
                    if not match or (scanned and not match[2]):
                        continue
                    evidence = [*site_evidence, *([dates[as_of]] if as_of else []), locator]
                    unique_evidence = list({item["evidenceId"]: item for item in evidence}.values())
                    result = _regulatory_candidate(
                        label, raw, Decimal(match[1].replace(",", "")), match[2], unique_evidence,
                        site=site, historical=bool(historical and match[2]), as_of=as_of, authority=authority,
                        source_metadata={"referenceOnly": True, "sourceReadMethod": "local_ocr"} if scanned else None,
                    )
                    if result:
                        yield result


def _worksheet_cells(chunks):
    cells = {}
    for chunk in chunks:
        if chunk.get("kind") != "worksheet_cell":
            continue
        locator = chunk.get("sourceLocator") or {}
        coordinate = re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]*)", str(locator.get("cellReference") or ""))
        values = (chunk.get("metadata") or {}).get("cells") or []
        if coordinate and len(values) == 1 and isinstance(values[0], dict):
            cells[(locator.get("sheetName"), coordinate[1], int(coordinate[2]))] = (chunk, values[0])
    return cells


def _bridge_table_rows(chunks):
    """Read explicit source terms, not a future PF facility or inferred contract."""
    cells = _worksheet_cells(chunks)
    for sheet in dict.fromkeys(key[0] for key in cells):
        header = None
        for row in range(1, 31):
            labels = {str(data.get("value") or "").strip(): (column, chunk)
                      for (name, column, index), (chunk, data) in cells.items()
                      if name == sheet and index == row and data.get("calculationState") == "literal"}
            if all(label in labels for label in ("대출금", "대주", "만기", "금리")):
                header = row, labels
                break
        if header is None:
            continue
        header_row, labels = header
        context_cells = [(chunk, data) for (name, _column, row), (chunk, data) in cells.items()
                         if name == sheet and row < header_row and data.get("calculationState") == "literal"]
        titles = [chunk for chunk, data in context_cells
                  if re.search(r"브(?:릿|리)지론현황", re.sub(r"\s+", "", str(data.get("value") or "")))]
        units = [(match[1], chunk) for chunk, data in context_cells
                 if (match := re.fullmatch(r"[（(]?\s*단위\s*[:：]\s*(원|천원|백만원|억원)\s*[）)]?",
                                           str(data.get("value") or "").strip()))]
        if not titles or len({unit for unit, _chunk in units}) != 1:
            continue
        source_unit, unit_chunk = units[0]
        for row in range(header_row + 1, header_row + 101):
            amount_cell = cells.get((sheet, labels["대출금"][0], row))
            lender_cell = cells.get((sheet, labels["대주"][0], row))
            if amount_cell is None or lender_cell is None:
                continue
            amount_chunk, amount_data = amount_cell
            lender_chunk, lender_data = lender_cell
            if amount_data.get("calculationState") != "literal" or lender_data.get("calculationState") != "literal":
                continue
            raw_amount, lender = amount_data.get("value"), lender_data.get("value")
            if isinstance(raw_amount, bool) or not isinstance(lender, str) or not 1 <= len(lender.strip()) <= 200:
                continue
            numeric = _NUMBER.fullmatch(str(raw_amount))
            if not numeric or (numeric[2] and numeric[2] != source_unit):
                continue
            amount = Decimal(numeric[1].replace(",", "")) * _UNITS[source_unit]
            if not amount.is_finite() or amount < 0 or amount > Decimal("1e16"):
                continue
            if amount != amount.to_integral_value():
                continue  # A fractional won needs its own explicit rounding decision.
            entity = "source-bridge:" + hashlib.sha256(
                (str(amount_chunk["sourceLocator"].get("fileSha256")) + ":" + str(sheet) + ":" + str(row)).encode()
            ).hexdigest()[:24]
            common = {
                "extractionRule": "explicit_bridge_financial_table_literal_v1",
                "sourceFinancialContext": "current_bridge_snapshot", "referenceOnly": True,
                "noFuturePfProjection": True, "sourceAsOfStatus": "unconfirmed",
                "financingBalanceBasisStatus": "unconfirmed", "sourceTableCurrencyUnit": source_unit,
                "sourceTable": {"sheetName": sheet, "headerRow": header_row, "row": row},
                "sourceDocumentPurpose": "원본 금융현황·현재 브리지 대출 검토용; 미래 PF 약정 아님",
                "sourceCalculationState": "literal",
            }
            context = [titles[0]["sourceLocator"], unit_chunk["sourceLocator"]]
            yield ("financing.tranche.loan_amount", int(amount), "krw", entity, raw_amount,
                   [*context, labels["대출금"][1]["sourceLocator"], amount_chunk["sourceLocator"]],
                   {**common, "sourceUnit": source_unit})
            yield ("financing.tranche.name", lender.strip(), None, entity, lender,
                   [titles[0]["sourceLocator"], labels["대주"][1]["sourceLocator"], lender_chunk["sourceLocator"]],
                   {**common, "sourceFieldRole": "lender_name"})
            for label in ("금리", "만기"):
                term_cell = cells.get((sheet, labels[label][0], row))
                if term_cell is None or term_cell[1].get("calculationState") != "literal":
                    continue  # No merged-cell carry or unverified formula-cache promotion.
                chunk, data = term_cell
                raw = data.get("value")
                evidence = [titles[0]["sourceLocator"], labels[label][1]["sourceLocator"], chunk["sourceLocator"]]
                if label == "금리" and isinstance(raw, str):
                    rate = re.fullmatch(r"\s*(고정|변동)?\s*([0-9]+(?:\.[0-9]+)?)\s*%\s*", raw)
                    if rate is None or not 0 <= Decimal(rate[2]) <= 100:
                        continue
                    yield ("financing.tranche.interest_rate", float(Decimal(rate[2]) / 100), "ratio", entity,
                           raw, evidence, {**common, "sourceUnit": "percent"})
                    if rate[1]:
                        yield ("financing.tranche.interest_rate_type", "floating" if rate[1] == "변동" else "fixed",
                               None, entity, raw, evidence, common)
                elif label == "만기":
                    try:
                        maturity = date.fromisoformat(str(raw))
                    except (ValueError, TypeError):
                        if data.get("sourceValueType") != "datetime":
                            continue
                        try:
                            maturity = datetime.fromisoformat(str(raw)).date()
                        except (ValueError, TypeError):
                            continue
                    yield ("financing.tranche.maturity_date", maturity.isoformat(), None, entity, raw, evidence, common)



_RECRUITMENT_DATE_FIELDS = {
    "착공신고필증": {"착공신고수리일": "start_report_accepted_date"},
    "착공신고수리통지서": {"착공신고수리일": "start_report_accepted_date"},
    "착공확인서": {"실제착공일": "start_confirmed_date", "착공일": "start_confirmed_date"},
    "입주자모집승인서": {"입주자모집승인일": "recruitment_approved_date"},
    "입주자모집공고": {"입주자모집공고일": "notice_date"},
    "입주자모집공고문": {"입주자모집공고일": "notice_date"},
    "분양보증서": {"분양보증개시일": "guarantee_effective_date", "보증개시일": "guarantee_effective_date"},
}
_RECRUITMENT_DATE = re.compile(
    r"([0-9]{4})\s*(?:[./-]|년)\s*([0-9]{1,2})\s*(?:[./-]|월)\s*([0-9]{1,2})(?:\s*[.일])?"
)


def _pdf_recruitment_dates(chunks):
    pages = {}
    for chunk in chunks:
        if chunk.get("kind") != "pdf_text_block" or (chunk.get("metadata") or {}).get("planningOcrReferenceOnly"):
            continue
        locator = chunk["sourceLocator"]
        page = int(locator.get("pageNumber") or 0)
        if 1 <= page <= MAX_PAGES:
            pages.setdefault(page, []).extend(
                (line.strip(), locator) for line in str(chunk.get("text") or "").splitlines() if line.strip()
            )
    for lines in pages.values():
        forms = {
            re.sub(r"\s+", "", heading)
            for heading, _ in lines[:5]
        } & _RECRUITMENT_DATE_FIELDS.keys()
        if len(forms) != 1:
            continue
        fields = _RECRUITMENT_DATE_FIELDS[next(iter(forms))]
        for line, locator in lines:
            label, separator, raw = line.replace("：", ":").partition(":")
            field = fields.get(re.sub(r"\s+", "", label))
            matched = _RECRUITMENT_DATE.fullmatch(raw.strip()) if separator and field else None
            if not matched:
                continue
            try:
                value = date(*map(int, matched.groups())).isoformat()
            except ValueError:
                continue
            yield "legal.recruitment." + field, value, None, None, raw.strip(), [locator], {
                "extractionRule": "housing_recruitment_form_labeled_date_v1",
            }

def _review_rows(chunks, authority):
    yield from _pdf_recruitment_dates(chunks)
    yield from _workbook_regulatory_rows(chunks, authority)
    yield from _pdf_regulatory_rows(chunks, authority)
    for label, raw, evidence in _pairs(chunks):
        parsed = _normalized(label, raw)
        if parsed is not None:
            field, value, unit, entity = parsed
            yield field, value, unit, entity, raw, evidence, {}
    yield from _bridge_table_rows(chunks)


def source_review_profile(*, project_id: str | None = None) -> ProjectParsingProfile:
    value = intake_core_profile(project_id=project_id).to_dict()
    value.update(profile_id=PROFILE_ID, version=PROFILE_VERSION)
    value["ordered_stages"] = [
        *value["ordered_stages"],
        {"stage_id": "review_candidates", "module_refs": [MODULE_ID + "@" + MODULE_VERSION]},
    ]
    value["metadata"] = {
        **value["metadata"], "candidateOnly": True, "authoritativeProjectionAllowed": False,
        "nativePageLimit": MAX_PAGES, "chunkScanLimit": MAX_CHUNKS, "workbookCellLimit": MAX_WORKBOOK_CHUNKS,
    }
    return ProjectParsingProfile.from_value(value)


def _normalized(label: str, value):
    match = _LABEL.fullmatch(re.sub(r"\s+", "", label.lstrip("·• ")))
    if not match or isinstance(value, bool):
        return None
    field, unit = _RULES[match[1]]
    raw = str(value).strip()
    if not raw or len(raw) > 200:
        return None
    if field == "land.pnu":
        return (field, raw, None, "parcel:" + raw) if re.fullmatch(r"[0-9]{19}", raw) else None
    if field == "land.address":
        return (field, raw, None, None) if re.match(r"^(서울|부산|대구|인천|광주|대전|울산|세종|경기|강원|충청|전라|경상|제주)", raw) else None
    if field == "project.name":
        return (field, raw, None, None) if len(raw) >= 3 else None
    numeric_text = raw
    if unit == "sqm":
        dual_area = re.fullmatch(r"(?:[0-9,.]+\s*평\s*[（(]\s*)?([0-9,.]+\s*(?:㎡|m²|m2|제곱미터))\s*(?:[）)]|\s*[（(]\s*[0-9,.]+\s*평\s*[）)])?", raw)
        if dual_area:
            numeric_text = dual_area[1]
    number = _NUMBER.fullmatch(numeric_text)
    if not number or (match[2] and number[2] and match[2] != number[2]):
        return None
    source_unit = number[2] or match[2]
    if source_unit not in _UNITS or (unit == "krw") != (source_unit in {"원", "천원", "백만원", "억원"}):
        return None
    try:
        amount = Decimal(number[1].replace(",", "")) * _UNITS[source_unit]
    except InvalidOperation:
        return None
    if not amount.is_finite() or amount < 0 or amount > Decimal("1e16"):
        return None
    normalized = int(amount) if amount == amount.to_integral_value() else float(amount)
    return field, normalized, unit, None


def _pairs(chunks):
    cells = {}
    for chunk in chunks:
        if chunk.get("kind") != "worksheet_cell":
            continue
        locator = chunk.get("sourceLocator") or {}
        cell = re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]*)", str(locator.get("cellReference") or ""))
        values = (chunk.get("metadata") or {}).get("cells") or []
        if cell and len(values) == 1 and values[0].get("calculationState") == "literal":
            cells[(locator.get("sheetName"), cell[1], int(cell[2]))] = (chunk, values[0].get("value"))
    for chunk, value in cells.values():
        if isinstance(value, str):
            parts = re.split(r"[:：]", value, maxsplit=1)
            if len(parts) == 2:
                yield parts[0], parts[1], [chunk["sourceLocator"]]
    from openpyxl.utils.cell import column_index_from_string, get_column_letter
    for (sheet, column, row), (chunk, label) in cells.items():
        if not isinstance(label, str) or not _LABEL.fullmatch(re.sub(r"[ \t]+", "", label)):
            continue
        adjacent = cells.get((sheet, get_column_letter(column_index_from_string(column) + 1), row))
        if adjacent:
            yield label, adjacent[1], [chunk["sourceLocator"], adjacent[0]["sourceLocator"]]
    for chunk in chunks:
        if chunk.get("kind") != "pdf_text_block" or (chunk.get("metadata") or {}).get("planningOcrReferenceOnly"):
            continue
        locator = chunk.get("sourceLocator") or {}
        if not 1 <= int(locator.get("pageNumber") or 0) <= MAX_PAGES:
            continue
        lines = [line.strip() for line in str(chunk.get("text") or "").splitlines() if line.strip()]
        for index, line in enumerate(lines):
            parts = re.split(r"[:：]", line, maxsplit=1)
            if len(parts) == 2:
                yield parts[0], parts[1], [locator]
            else:
                for end in range(index + 1, min(index + 6, len(lines))):
                    label = "".join(lines[index:end])
                    if _LABEL.fullmatch(re.sub(r"\s+", "", label)):
                        yield label, lines[end], [locator]


class SourceReviewCandidateModule:
    manifest = ParserModuleManifest(
        module_id=MODULE_ID, version=MODULE_VERSION, capabilities=("document.source_review_candidates",),
        document_taxonomy_version=DOCUMENT_TAXONOMY_VERSION, document_type_scope=DOCUMENT_TYPE_SCOPE_ALL,
        requires=("document.structure",), provides=("document.source_review_candidates_completed",),
        execution_class="deterministic", input_schema=GENERIC_MODULE_INPUT_SCHEMA,
        output_schema=FEASIBILITY_DOMAIN_OUTPUT_SCHEMA, required_locator_precision="exact",
        data_classification="restricted", max_output_bytes=2 * 1024 * 1024,
        metadata={"candidateOnly": True, "authoritative": False, "nativePageLimit": MAX_PAGES},
    )

    def execute(self, payload, context):
        structural = _module_output(payload, "structural_extraction")
        artifact = structural.get("artifact") or {}
        chunks = artifact.get("chunks") or []
        limited = chunks[:MAX_CHUNKS]
        candidates = {}
        for field, value, unit, entity, raw, evidence, source_metadata in _review_rows(limited, context["source_authority"]):
            metadata = {
                "domainModuleId": MODULE_ID, "domainModuleVersion": MODULE_VERSION,
                "domainPackVersion": FEASIBILITY_DOMAIN_PACK_VERSION,
                "candidateContentHashVersion": DOMAIN_CANDIDATE_CONTENT_HASH_VERSION,
                "sourceRowId": str(evidence[-1].get("evidenceId")) + ":" + field,
                "extractionRule": "exact_label_literal_explicit_unit_v1", "requiresHumanReview": True,
                "sourceSection": {key: evidence[-1][key] for key in ("pageNumber", "sheetName") if key in evidence[-1]},
                "requiresProjectAssociation": True,
                **source_metadata,
            }
            wire = {
                "candidateId": "pending", "tenantId": context["tenant_id"], "projectId": context["project_id"],
                "parsingRunId": context["parsing_run_id"], "documentVersionId": context["document_version_id"],
                "fieldKey": field, "entityId": entity, "rawValue": raw, "normalizedValue": value, "unit": unit,
                "originType": "extracted", "presenceStatus": "present",
                "confidence": None if source_metadata.get("sourceReadMethod") == "local_ocr" else 0.8,
                "authority": context["source_authority"], "evidence": evidence,
                "parserVersion": MODULE_ID + "@" + MODULE_VERSION, "ontologyVersion": context["ontology_version"],
                "promptVersion": "source-review-labels-v2", "modelVersion": "deterministic-only",
                "createdAt": context["candidate_created_at"], "metadata": metadata,
            }
            try:
                candidate = ParsedFactCandidate.model_validate(wire)
                wire = candidate.model_dump(by_alias=True, mode="json", exclude_none=True)
                wire["metadata"]["candidateContentHash"] = build_domain_candidate_content_hash(wire)
                wire["candidateId"] = build_domain_candidate_id(wire)
                candidate = ParsedFactCandidate.model_validate(wire)
            except ValueError:
                continue
            candidates[candidate.candidate_id] = candidate.model_dump(by_alias=True, mode="json", exclude_none=True)
            if len(candidates) >= MAX_CANDIDATES:
                break
        partial = (len(chunks) > MAX_CHUNKS or len(candidates) >= MAX_CANDIDATES
                   or artifact.get("complete") is not True
                   or int((artifact.get("metadata") or {}).get("pageCount") or 0) > MAX_PAGES)
        summary = {"candidateCount": len(candidates), "scannedChunkCount": len(limited),
                   "nativePageLimit": MAX_PAGES, "coverage": "partial" if partial else "native_source",
                   "outcome": "review_candidates" if candidates else "needs_mapping_or_reading"}
        scan_review = (artifact.get("metadata") or {}).get("scannedPlanningReview")
        if scan_review:
            summary["scannedPlanningReview"] = scan_review
        bridge_sheets = {item["metadata"]["sourceTable"]["sheetName"] for item in candidates.values()
                         if item["metadata"].get("sourceFinancialContext") == "current_bridge_snapshot"}
        if bridge_sheets:
            summary["sourceFinancialContext"] = "current_bridge_snapshot"
            summary["referenceOnly"] = True
            summary["formulaControls"] = [
                {"sourceLocator": chunk["sourceLocator"], "formula": data.get("formula"),
                 "cachedValue": data.get("value"), "calculationState": data.get("calculationState"),
                 "approvalEligible": False}
                for (sheet, _column, _row), (chunk, data) in _worksheet_cells(limited).items()
                if sheet in bridge_sheets and data.get("formula") is not None
            ][:20]
        return {
            "schemaVersion": FEASIBILITY_DOMAIN_OUTPUT_SCHEMA, "outputKind": "candidate_batch",
            "moduleId": MODULE_ID, "moduleVersion": MODULE_VERSION, "domainPackVersion": FEASIBILITY_DOMAIN_PACK_VERSION,
            "domain": "source_review", "candidateOnly": True, "authoritative": False,
            "candidates": list(candidates.values()), "diagnostics": [], "summary": summary,
            "pendingCapabilities": ["arbitrary_table_semantics", "scanned_pdf_fact_extraction", "formula_recalculation"],
            "providedCapabilities": [],
        }
