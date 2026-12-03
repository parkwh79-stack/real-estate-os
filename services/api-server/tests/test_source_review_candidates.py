import hashlib
from io import BytesIO

from openpyxl import Workbook
import pytest

from parsing_platform.adapters import ArchivedDocument
from parsing_platform.runtime_modules import build_parser_v2_runtime_orchestrator
from parsing_platform.source_review_candidates import PROFILE_VERSION, _normalized, source_review_profile
from test_parser_v2_pipeline import MemoryRecords
from use_cases.parser_v2_pipeline import run_structural_parsing_use_case
from use_cases.parser_v2_records import ParserV2RecordStore


def document():
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "원본"
    for row in [
        ["사업명", "검토할 실제 프로젝트"],
        ["대지면적(㎡)", 1234],
        ["총사업비(백만원)", 750],
        ["총분양수입", 999],
        ["토지비(원)", "=B3"],
        ["PNU", "1111010100100010000"],
        ["소재지", "서울특별시 서초구 서초동 1303-34"],
    ]:
        sheet.append(row)
    sheet["F12"] = "희소 셀 검증"
    stream = BytesIO()
    workbook.save(stream)
    content = stream.getvalue()
    return ArchivedDocument(
        tenant_id="tenant-1", project_id="project-1", archive_id=hashlib.sha256(content).hexdigest(),
        filename="review.xlsx", content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        content=content,
    )


def test_archive_profile_emits_real_cell_candidates_without_approval_or_formula_guess():
    memory = MemoryRecords()
    store = ParserV2RecordStore(upsert_fn=memory.upsert, list_fn=memory.list)
    original = document()
    kwargs = {
        "document": original, "actor_id": "reviewer", "profile": source_review_profile(project_id="project-1"),
        "orchestrator": build_parser_v2_runtime_orchestrator(), "record_store": store,
        "idempotency_key": "source-review-v1:" + original.archive_id,
    }
    result = run_structural_parsing_use_case(**kwargs)
    assert result["parsingRun"]["executionStatus"] in {"completed", "completed_with_warnings"}, result
    candidates = store.list_candidates("tenant-1", "project-1")
    by_field = {item["canonicalField"]: item for item in candidates}
    assert by_field["project.name"]["normalizedValue"] == "검토할 실제 프로젝트"
    assert by_field["land.area_sqm"]["normalizedValue"] == 1234
    assert by_field["cost.total_project_cost"]["normalizedValue"] == 750000000
    assert by_field["cost.total_project_cost"]["validationStatus"] == "blocked"
    assert "FACT_BASIS_REQUIRED" in by_field["cost.total_project_cost"]["validationCodes"]
    assert "cost.land_cost" not in by_field
    assert "revenue.total_sales_revenue" not in by_field
    for candidate in candidates:
        assert candidate["approvalStatus"] != "approved"
        for locator in candidate["evidence"]:
            assert locator["fileSha256"] == original.sha256
            assert locator["sheetName"] == "원본"
            assert locator["cellReference"]
    repeated = run_structural_parsing_use_case(**kwargs)
    assert repeated["replayed"] is True
    assert len(store.list_candidates("tenant-1", "project-1")) == len(candidates)


def test_units_and_malformed_values_are_not_guessed():
    assert _normalized("총사업비", 100) is None
    assert _normalized("총사업비(억원)", "100 백만원") is None
    assert _normalized("대지면적(원)", 123) is None
    assert _normalized("PNU", "1111010100100010000") == ("land.pnu", "1111010100100010000", None, "parcel:1111010100100010000")
    assert _normalized("소재지", "파일 이름에서 추정한 주소") is None

def test_native_pdf_candidates_keep_exact_page_bbox_and_stop_before_later_pages():
    import fitz

    pdf = fitz.open()
    for index in range(21):
        page = pdf.new_page()
        if index == 0:
            page.insert_text((60, 70), "PNU: 1111010100100010000")
            page.insert_text((60, 100), "대지면적(㎡): 1234", fontname="korea")
        if index == 20:
            page.insert_text((60, 70), "PNU: 1111010100100020000")
    content = pdf.tobytes()
    pdf.close()
    original = ArchivedDocument(
        tenant_id="tenant-1", project_id="project-1", archive_id=hashlib.sha256(content).hexdigest(),
        filename="review.pdf", content_type="application/pdf", content=content,
    )
    memory = MemoryRecords()
    store = ParserV2RecordStore(upsert_fn=memory.upsert, list_fn=memory.list)
    result = run_structural_parsing_use_case(
        document=original, actor_id="reader", profile=source_review_profile(project_id="project-1"),
        orchestrator=build_parser_v2_runtime_orchestrator(), record_store=store,
    )
    assert result["parsingRun"]["executionStatus"] == "completed", result
    candidates = store.list_candidates("tenant-1", "project-1")
    pnus = [item for item in candidates if item["canonicalField"] == "land.pnu"]
    assert len(pnus) == 1
    assert pnus[0]["normalizedValue"] == "1111010100100010000"
    for candidate in candidates:
        assert candidate["evidence"][0]["pageNumber"] == 1
        assert len(candidate["evidence"][0]["bbox"]) == 4
        assert candidate["evidence"][0]["rawTextSha256"]
    output = result["orchestration"]["results"]["source_review_candidates"]["output"]
    assert output["summary"]["coverage"] == "partial"


def test_native_recruitment_documents_keep_labeled_dates_as_review_candidates():
    import fitz

    forms = [
        ["착 공 신 고 필 증", "착공신고 수리일 : 2026. 10. 1.", "착공 예정일 : 2026. 12. 1."],
        ["착공확인서", "실제 착공일: 2026-10-02", "착공 확인일: 2026-10-05"],
        ["입주자모집승인서", "입주자모집 승인일: 2026년 10월 2일"],
        ["입주자모집공고문", "입주자모집공고일: 2026.10.03.", "입주자모집공고일: 2026.02.30."],
        ["사업계획 일정", "입주자모집공고일: 2026-12-02"],
    ]
    with fitz.open() as pdf:
        for lines in forms:
            page = pdf.new_page()
            for index, line in enumerate(lines):
                page.insert_text((60, 70 + 20 * index), line, fontname="korea")
        content = pdf.tobytes()
    original = ArchivedDocument(
        tenant_id="tenant-1", project_id="project-1", archive_id=hashlib.sha256(content).hexdigest(),
        filename="renamed-original.pdf", content_type="application/pdf", content=content,
    )
    memory = MemoryRecords()
    store = ParserV2RecordStore(upsert_fn=memory.upsert, list_fn=memory.list)
    result = run_structural_parsing_use_case(
        document=original, actor_id="reader", profile=source_review_profile(project_id="project-1"),
        orchestrator=build_parser_v2_runtime_orchestrator(), record_store=store,
    )
    assert result["parsingRun"]["executionStatus"] == "completed", result
    candidates = store.list_candidates("tenant-1", "project-1")
    assert {
        (item["canonicalField"], item["normalizedValue"], item["sourceLocator"]["pageNumber"])
        for item in candidates if item["canonicalField"].startswith("legal.recruitment.")
    } == {
        ("legal.recruitment.start_report_accepted_date", "2026-10-01", 1),
        ("legal.recruitment.start_confirmed_date", "2026-10-02", 2),
        ("legal.recruitment.recruitment_approved_date", "2026-10-02", 3),
        ("legal.recruitment.notice_date", "2026-10-03", 4),
    }
    for item in candidates:
        assert item["approvalStatus"] != "approved"
        assert item["metadata"]["requiresHumanReview"]
        assert item["sourceLocator"]["rawTextSha256"]
        assert item["sourceLocator"]["fileSha256"] == original.sha256


def test_reserved_profile_executes_existing_archive_through_http(monkeypatch):
    from test_project_parser_v2_router import _client

    original = document()
    client, archive_id, _projects, _audits = _client(
        monkeypatch, orchestrator_factory=None, primary_content=original.content,
        primary_filename="review.xlsx",
        primary_media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    payload = {
        "archiveId": archive_id, "profileId": "realytics.source_review_candidates", "profileVersion": PROFILE_VERSION,
        "idempotencyKey": "source-review-v1-" + archive_id,
    }
    first = client.post("/projects/p-1/parsing-v2/runs", json=payload)
    assert first.status_code == 201, first.text
    assert first.json()["candidateCollection"]["candidateCount"] >= 4
    again = client.post("/projects/p-1/parsing-v2/runs", json=payload)
    assert again.status_code == 201, again.text
    assert again.json()["replayed"] is True
    assert again.json()["parsingRun"]["parsingRunId"] == first.json()["parsingRun"]["parsingRunId"]

def test_native_split_labels_inline_notes_and_explicit_dual_units():
    from parsing_platform.source_review_candidates import _pairs

    locator = {"pageNumber": 6, "bbox": [395, 357, 618, 374], "evidenceId": "source"}
    rows = list(_pairs([{
        "kind": "pdf_text_block", "text": "대\n지\n면\n적\n605평(2,000㎡)", "sourceLocator": locator,
    }]))
    assert any(_normalized(label, raw) == ("land.area_sqm", 2000, "sqm", None) for label, raw, _ in rows)
    assert _normalized("· 연면적 ", "28,714㎡ (8,685평)") == ("program.gross_floor_area_sqm", 28714, "sqm", None)
    assert _normalized("위치", "서울시서초구서초동1303-34 (백암빌딩)")[0] == "land.address"
    assert _normalized("연면적", "8,316평") is None

def test_source_review_profile_binds_its_scan_budget_before_serializing_large_workbooks(monkeypatch):
    import parsing_platform.source_review_candidates as source_review
    monkeypatch.setattr(source_review, "MAX_CHUNKS", 2)
    memory = MemoryRecords()
    store = ParserV2RecordStore(upsert_fn=memory.upsert, list_fn=memory.list)
    result = run_structural_parsing_use_case(document=document(), actor_id="reviewer",
        profile=source_review_profile(project_id="project-1"), orchestrator=build_parser_v2_runtime_orchestrator(), record_store=store)
    assert result["parsingRun"]["executionStatus"] in {"completed", "completed_with_warnings"}
    artifact = result["parsingRun"]["orchestrationArtifact"]["results"]["structural_extraction"]["output"]["artifact"]
    assert artifact["chunkCount"] == 2
    assert artifact["complete"] is False
    assert artifact["metadata"]["chunkLimit"] == 2
    assert artifact["metadata"]["coverage"] == "partial"
    assert "ADAPTER_CHUNK_LIMIT_REACHED" in artifact["warnings"]
    assert len(store.list_candidates("tenant-1", "project-1")) == 1


def bridge_document(*, title="■ [검증]브릿지론 현황", source_unit="억원", formula_principal=False):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "bridge"
    sheet["A1"] = title
    sheet["F2"] = "(단위: " + source_unit + ")" if source_unit else None
    for column, label in enumerate(["구분", "대출금", "대주", "만기", "금리", "연대보증인", "담보"], 1):
        sheet.cell(3, column, label)
    amounts = [50, 50, 50, 50, 50, 40, 40, 200, 50, 50, 115]
    for index, amount in enumerate(amounts, 4):
        sheet.cell(index, 2, "=25+25" if formula_principal and index == 4 else amount)
        sheet.cell(index, 3, "검증 대주 " + str(index))
    for row, label, rate in [(4, "Tr.A", "변동 7.70 %"), (11, "Tr.B", "변동 8.20%"),
                             (12, "Tr.C", "변동 9.00%"), (14, "Tr.D", "변동 9.50%")]:
        sheet.cell(row, 1, label)
        sheet.cell(row, 5, rate)
    sheet["D4"] = "2025-06-17"
    sheet.merge_cells("D4:D14")
    sheet.merge_cells("E4:E10")
    sheet.merge_cells("E12:E13")
    sheet["B17"] = "=SUM(B4:B14)"
    stream = BytesIO()
    workbook.save(stream)
    content = stream.getvalue()
    return ArchivedDocument(
        tenant_id="tenant-1", project_id="project-1", archive_id=hashlib.sha256(content).hexdigest(),
        filename="bridge.xlsx", content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        content=content,
    )


def extract_review_candidates(original):
    memory = MemoryRecords()
    store = ParserV2RecordStore(upsert_fn=memory.upsert, list_fn=memory.list)
    result = run_structural_parsing_use_case(document=original, actor_id="reviewer",
        profile=source_review_profile(project_id="project-1"),
        orchestrator=build_parser_v2_runtime_orchestrator(), record_store=store)
    assert result["parsingRun"]["executionStatus"] in {"completed", "completed_with_warnings"}, result
    return result, store.list_candidates("tenant-1", "project-1")


def test_bridge_financial_table_is_source_bound_review_only_and_not_future_pf():
    original = bridge_document()
    original_hash = original.sha256
    result, candidates = extract_review_candidates(original)
    assert len(candidates) == 31
    amounts = [item for item in candidates if item["fieldKey"] == "financing.tranche.loan_amount"]
    assert len(amounts) == 11
    assert sum(item["normalizedValue"] for item in amounts) == 74_500_000_000
    assert all(item["validationStatus"] == "blocked" for item in amounts)
    assert all(item["validationCodes"] == ["FACT_BASIS_REQUIRED"] for item in amounts)
    assert {item["fieldKey"] for item in candidates} == {
        "financing.tranche.loan_amount", "financing.tranche.name", "financing.tranche.interest_rate",
        "financing.tranche.interest_rate_type", "financing.tranche.maturity_date",
    }
    assert len([item for item in candidates if item["fieldKey"] == "financing.tranche.maturity_date"]) == 1
    rates = [item for item in candidates if item["fieldKey"] == "financing.tranche.interest_rate"]
    assert [item["normalizedValue"] for item in rates] == [0.077, 0.082, 0.09, 0.095]
    assert all(item["validationStatus"] == "passed" for item in candidates if item not in amounts)
    for candidate in candidates:
        assert candidate["approvalStatus"] != "approved"
        assert candidate["reviewStatus"] == "pending"
        assert candidate["metadata"]["referenceOnly"] is True
        assert candidate["metadata"]["sourceFinancialContext"] == "current_bridge_snapshot"
        assert candidate["metadata"]["sourceAsOfStatus"] == "unconfirmed"
        assert "basis" not in candidate["metadata"]
        assert not candidate.get("asOfDate")
        for locator in candidate["evidence"]:
            assert locator["fileSha256"] == original_hash
            assert locator["sheetName"] == "bridge"
            assert locator["cellReference"]
            assert "workbookFormula" not in locator
    summary = result["orchestration"]["results"]["source_review_candidates"]["output"]["summary"]
    assert summary["formulaControls"][0]["sourceLocator"]["cellReference"] == "B17"
    assert summary["formulaControls"][0]["formulaSha256"] == hashlib.sha256(b"=SUM(B4:B14)").hexdigest()
    assert "formula" not in summary["formulaControls"][0]
    assert summary["formulaControls"][0]["approvalEligible"] is False
    assert hashlib.sha256(original.content).hexdigest() == original_hash


@pytest.mark.parametrize("kwargs", [{"title": "일반 대출 현황"}, {"source_unit": ""}, {"source_unit": "달러"}])
def test_bridge_table_requires_its_actual_title_headers_and_explicit_currency_unit(kwargs):
    _result, candidates = extract_review_candidates(bridge_document(**kwargs))
    assert candidates == []


def test_bridge_formula_principal_and_aggregate_cache_are_never_promoted():
    _result, candidates = extract_review_candidates(bridge_document(formula_principal=True))
    amounts = [item for item in candidates if item["fieldKey"] == "financing.tranche.loan_amount"]
    assert len(amounts) == 10
    assert all(item["evidence"][-1]["cellReference"] not in {"B4", "B17"} for item in amounts)


@pytest.mark.parametrize("target,version", [("realytics-feasibility-study-v2", "2.0"),
                                           ("realytics-cash-flow-run-request-v1", "1.0")])
def test_even_a_reviewed_bridge_snapshot_has_no_future_pf_or_cashflow_projection(target, version):
    from parsing_platform.field_registry import project_approved_inputs
    from test_parser_v2_field_registry import _approved_snapshot, _financing_basis

    snapshot = _approved_snapshot([{
        "fieldKey": "financing.tranche.loan_amount", "normalizedValue": 5_000_000_000,
        "unit": "krw", "entityId": "source-bridge:literal-row-4",
        "metadata": {"sourceFinancialContext": "current_bridge_snapshot", "referenceOnly": True,
                     **_financing_basis(financingBalanceBasis="outstanding")},
    }])
    with pytest.raises(ValueError, match="no registered projection"):
        project_approved_inputs(target_schema_id=target, target_schema_version=version, approved_snapshot=snapshot)


def regulatory_workbook_with_cached_formula(cache="7.267190150744026"):
    from zipfile import ZipFile

    workbook = Workbook()
    overview = workbook.active
    overview.title = "0. 개요입력"
    overview["B5"], overview["C5"] = "대지위치", "서울특별시 중랑구 상봉동 107-6외 2필지"
    overview["C11"], overview["D11"] = "실대지면적", 4126.2
    overview["L11"], overview["M11"] = "용적률산정 면적", 29985.88
    overview["B14"], overview["C14"] = "계획 건폐율", 0.5412
    overview["C14"].number_format = "0.00%"
    overview["B15"], overview["C15"] = "건폐율(법정)", "60%"
    overview["B16"], overview["C16"] = "용적률", "550%"
    overview["B17"], overview["C17"] = "용적율", "=M11/D11"
    overview["C17"].number_format = "0.00%"
    unrelated = workbook.create_sheet("다른 비교 사업장")
    unrelated["B1"], unrelated["C1"] = "소재지", "서울특별시 중구 남학동 1-2"
    unrelated["B2"], unrelated["C2"] = "소재지", "서울특별시 중구 남학동 3-4"
    unrelated["B3"], unrelated["C3"] = "설계 용적률", "550%"
    unrelated["B4"], unrelated["C4"] = "법정 건폐율", "120%"
    unrelated["B5"], unrelated["C5"] = "계획 건폐율", 0.4  # No percent format or label unit.
    stream = BytesIO()
    workbook.save(stream)
    archive = BytesIO()
    with ZipFile(stream) as original, ZipFile(archive, "w") as output:
        for entry in original.infolist():
            data = original.read(entry.filename)
            if entry.filename == "xl/worksheets/sheet1.xml":
                from xml.etree import ElementTree

                namespace = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
                worksheet = ElementTree.fromstring(data)
                cell = worksheet.find(f".//{namespace}c[@r='C17']")
                assert cell is not None and cell.findtext(f"{namespace}f") == "M11/D11"
                cached_value = cell.find(f"{namespace}v")
                assert cached_value is not None
                cached_value.text = cache
                data = ElementTree.tostring(worksheet, encoding="utf-8")
            output.writestr(entry, data)
    return _regulatory_source_document(archive.getvalue(), "regulatory.xlsx",
                                       "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def _regulatory_source_document(content, filename, media_type):
    return ArchivedDocument(
        tenant_id="tenant-1", project_id="project-1", archive_id=hashlib.sha256(content).hexdigest(),
        filename=filename, content_type=media_type, content=content,
    )


def test_regulatory_workbook_captures_percent_format_and_keeps_verified_cache_review_only():
    original = regulatory_workbook_with_cached_formula()
    _, candidates = extract_review_candidates(original)
    ratios = [item for item in candidates if item["fieldKey"].startswith("regulation.")]
    by_cell = {(item["evidence"][-1]["sheetName"], item["evidence"][-1]["cellReference"]): item for item in ratios}
    sheet = "0. 개요입력"
    assert len(ratios) == 5
    plan = by_cell[(sheet, "C14")]
    assert plan["fieldKey"] == "regulation.applied_bcr"
    assert plan["normalizedValue"] == 54.12 and plan["unit"] == "percent"
    assert plan["rawValue"] == 0.5412
    assert plan["metadata"]["sourceNumberFormat"] == "0.00%"
    assert plan["metadata"]["sourceSiteAddress"] == "서울특별시 중랑구 상봉동 107-6외 2필지"
    assert plan["metadata"]["regulatoryBasis"] == "design"
    assert plan["metadata"]["referenceOnly"] is False
    assert plan["validationStatus"] == "passed"
    assert by_cell[(sheet, "C15")]["fieldKey"] == "regulation.legal_bcr"
    assert by_cell[(sheet, "C15")]["metadata"]["referenceOnly"] is True
    assert by_cell[(sheet, "C16")]["fieldKey"] == "regulation.reported_far"
    assert by_cell[(sheet, "C16")]["metadata"]["referenceOnly"] is True
    assert by_cell[("다른 비교 사업장", "C3")]["metadata"]["referenceOnly"] is True
    assert "sourceSiteAddress" not in by_cell[("다른 비교 사업장", "C3")]["metadata"]

    formula = by_cell[(sheet, "C17")]
    assert formula["fieldKey"] == "regulation.applied_far"
    assert formula["normalizedValue"] == pytest.approx(726.7190150744026)
    assert formula["metadata"]["sourceNumeratorAreaSqm"] == 29985.88
    assert formula["metadata"]["sourceDenominatorAreaSqm"] == 4126.2
    assert formula["metadata"]["sourceAreaBasis"] == "net_site_area"
    assert formula["metadata"]["sourceFormulaOperandsVerified"] is True
    assert formula["metadata"]["referenceOnly"] is True
    assert formula["approvalStatus"] == "not_requested"
    assert formula["validationStatus"] == "blocked"
    assert "WORKBOOK_FORMULA_RECALCULATION_REQUIRED" in formula["validationCodes"]
    assert {"B17", "C17", "L11", "M11", "C11", "D11"}.issubset(
        locator["cellReference"] for locator in formula["evidence"]
    )
    assert all(locator["fileSha256"] == original.sha256 for locator in formula["evidence"])


def test_regulatory_workbook_mismatched_formula_cache_is_not_a_candidate():
    _, candidates = extract_review_candidates(regulatory_workbook_with_cached_formula(cache="8"))
    assert all(
        not any(locator.get("cellReference") == "C17" for locator in item["evidence"])
        for item in candidates
    )


def test_native_regulatory_values_keep_reported_legal_and_historical_roles_separate():
    import fitz

    with fitz.open() as pdf:
        page = pdf.new_page()
        page.insert_text((40, 80), "대지위치: 서울특별시 중구 남학동 1-2\n계획 건폐율: 65.29%\n용적률(법정): 663.2%", fontname="korea", fontsize=11)
        page.insert_text((40, 145), "건폐률/용적률\n65.29%(법정 80%) / 662.66%(법정 663.2%)", fontname="korea", fontsize=11)
        page = pdf.new_page()
        page.insert_text((40, 80), "도시재정비위원회 개최결과\n일시: 2023. 11. 21.", fontname="korea", fontsize=11)
        page.insert_text((40, 150), "상업지역에 주거 기능 도입에 따라 용적률은 600%이하로 변경", fontname="korea", fontsize=11)
        original = _regulatory_source_document(pdf.tobytes(), "sources.pdf", "application/pdf")
    _, candidates = extract_review_candidates(original)
    ratios = [item for item in candidates if item["fieldKey"].startswith("regulation.")]
    by_value = {(item["fieldKey"], item["normalizedValue"]): item for item in ratios}
    design = by_value[("regulation.applied_bcr", 65.29)]
    assert design["metadata"]["sourceSiteAddress"] == "서울특별시 중구 남학동 1-2"
    assert design["metadata"]["referenceOnly"] is False
    assert by_value[("regulation.reported_bcr", 65.29)]["metadata"]["referenceOnly"] is True
    assert by_value[("regulation.reported_far", 662.66)]["metadata"]["referenceOnly"] is True
    assert by_value[("regulation.legal_bcr", 80)]["metadata"]["referenceOnly"] is True
    assert by_value[("regulation.legal_far", 663.2)]["metadata"]["regulatoryBasis"] == "statutory_limit"
    historical = by_value[("regulation.historical_far_limit", 600)]
    assert historical["metadata"]["sourceComparison"] == "lte"
    assert historical["metadata"]["sourceAsOfDate"] == "2023-11-21"
    assert historical["metadata"]["referenceOnly"] is True
    assert historical["metadata"]["sourceSection"]["pageNumber"] == 2
    assert all(locator["bbox"] and locator["fileSha256"] == original.sha256
               for item in ratios for locator in item["evidence"])


def scanned_regulatory_source(page_count):
    import fitz

    with fitz.open() as pdf:
        for _ in range(page_count):
            pdf.new_page()
        return _regulatory_source_document(pdf.tobytes(), "scanned-review.pdf", "application/pdf")


def test_user_selected_scan_read_only_stores_historical_regulatory_condition(monkeypatch):
    from test_project_parser_v2_router import _client

    original = scanned_regulatory_source(3)
    client, archive, projects, _ = _client(
        monkeypatch, orchestrator_factory=None, primary_content=original.content,
        primary_filename=original.filename, primary_media_type="application/pdf",
    )
    calls = []

    def read_pages(document, *, page_numbers, timeout_seconds):
        calls.append((document.sha256, page_numbers, timeout_seconds))
        return {
            "readerFingerprint": "test-local-reader",
            "completedOcrPages": [2],
            "failedPages": [1, 3],
            "pages": [{
                "pageNumber": 2, "status": "completed", "sourceKind": "ocr",
                "coordinateSpace": "pdf_points_top_left",
                "blocks": [
                    {"text": "2023년제10차도시재정비위원회개최결과", "bbox": [65, 70, 420, 135]},
                    {"text": "ㅇ일Al: “23. 11. 21.\n(화) 15:00 ~ 16:20", "bbox": [65, 200, 420, 235]},
                    {"text": "상업지역에주거기능도입에따라용적률은600%\n이하로변경",
                     "bbox": [75, 625, 486, 646]},
                    {"text": "계획 건폐율: 40%\n소재지: 서울특별시 중랑구 상봉동 107-6",
                     "bbox": [75, 660, 486, 685]},
                ],
            }],
        }

    monkeypatch.setattr("parsing_platform.local_pdf_reading.read_pdf_pages", read_pages)
    payload = {"archiveId": archive, "profileId": "realytics.source_review_candidates", "profileVersion": PROFILE_VERSION}
    route = "/projects/p-1/parsing-v2/runs"
    native = client.post(route, json=payload)
    assert native.status_code == 201, native.text
    assert native.json()["candidateCollection"]["candidateCount"] == 0
    assert not calls
    response = client.post(route, json={**payload, "includeScannedPlanningReview": True})
    assert response.status_code == 201, response.text
    assert response.json()["candidateCollection"]["candidateCount"] == 1
    assert calls == [(archive, [1, 2, 3], 8)]
    run_id = response.json()["parsingRun"]["parsingRunId"]
    assert run_id != native.json()["parsingRun"]["parsingRunId"]
    package = client.get(f"{route}/{run_id}").json()
    historical, = package["candidates"]
    assert historical["fieldKey"] == "regulation.historical_far_limit"
    assert historical["normalizedValue"] == 600
    assert historical["metadata"]["sourceComparison"] == "lte"
    assert historical["metadata"]["sourceAsOfDate"] == "2023-11-21"
    assert historical["metadata"]["sourceReadMethod"] == "local_ocr"
    assert historical["metadata"]["referenceOnly"] is True
    assert historical["approvalStatus"] == "not_requested"
    assert all(locator["pageNumber"] == 2 and locator["fileSha256"] == archive
               and locator["metadata"]["readerFingerprint"] == "test-local-reader"
               for locator in historical["evidence"])
    assert projects["p-1"]["name"] == "unchanged"
    assert "regulation" not in projects["p-1"]
    assert "상업지역에주거기능도입" not in response.text


def test_scanned_review_leaves_long_pdf_for_page_selection_without_running_ocr(monkeypatch):
    from test_project_parser_v2_router import _client

    original = scanned_regulatory_source(4)
    client, archive, _, _ = _client(
        monkeypatch, orchestrator_factory=None, primary_content=original.content,
        primary_filename=original.filename, primary_media_type="application/pdf",
    )

    def unavailable(*_args, **_kwargs):
        pytest.fail("a long scan must not allocate OCR work")

    monkeypatch.setattr("parsing_platform.local_pdf_reading.read_pdf_pages", unavailable)
    response = client.post("/projects/p-1/parsing-v2/runs", json={
        "archiveId": archive, "profileId": "realytics.source_review_candidates", "profileVersion": PROFILE_VERSION,
        "includeScannedPlanningReview": True,
    })
    assert response.status_code == 201, response.text
    assert response.json()["candidateCollection"]["candidateCount"] == 0
    output = response.json()["orchestration"]["results"]["source_review_candidates"]["output"]
    assert output["summary"]["scannedPlanningReview"]["status"] == "selected_page_reading_required"


def test_legacy_source_review_empty_key_upgrades_to_current_profile_and_replays_only_the_same_source(monkeypatch):
    from test_project_parser_v2_router import _client

    original = document()
    client, archive, _projects, _ = _client(
        monkeypatch, orchestrator_factory=None, primary_content=original.content,
        primary_filename=original.filename, primary_media_type=original.content_type,
    )
    route = "/projects/p-1/parsing-v2/runs"
    payload = {
        "archiveId": archive, "profileId": "realytics.source_review_candidates",
        "profileVersion": "1.1.0", "idempotencyKey": "source-review-v1-1-0-" + archive,
    }
    first = client.post(route, json=payload)
    assert first.status_code == 201, first.text
    assert first.json()["parsingRun"]["profileVersion"] == PROFILE_VERSION
    assert first.json()["parsingRun"]["idempotencyKey"].startswith(f"source-review-upgrade:{PROFILE_VERSION}:")
    replay = client.post(route, json=payload)
    assert replay.status_code == 201, replay.text
    assert replay.json()["replayed"] is True
    assert replay.json()["parsingRun"]["parsingRunId"] == first.json()["parsingRun"]["parsingRunId"]


def test_legacy_source_review_reads_existing_terminal_run_and_rejects_modified_binding(monkeypatch):
    from test_project_parser_v2_router import _client

    original = document()
    client, archive, _projects, _ = _client(
        monkeypatch, orchestrator_factory=None, primary_content=original.content,
        primary_filename=original.filename, primary_media_type=original.content_type,
    )
    route = "/projects/p-1/parsing-v2/runs"
    native = client.post(route, json={
        "archiveId": archive, "profileId": "realytics.source_review_candidates", "profileVersion": PROFILE_VERSION,
    })
    assert native.status_code == 201, native.text
    document_version = native.json()["documentVersion"]["documentVersionId"]
    versioned_key = "source-review-v1-1-0-" + archive
    scope = {"tenant_id": "tenant-a", "project_id": "p-1", "run_id": "legacy-retained-run", "actor_id": "archive-test"}
    store = client.parser_records
    store.create_parsing_run(
        **scope, document_version_id=document_version,
        parser_version="realytics-parser-platform-v2.0.0", ontology_version="realytics-real-estate-domain-standard-v1",
        prompt_version="structural-intake-no-llm-v1", model_version="deterministic-only",
        profile_id="realytics.source_review_candidates", profile_version="1.1.0",
        plan_hash="1" * 64, input_hash="2" * 64, requested_modules=["source_review_candidates"],
        idempotency_key=versioned_key,
    )
    store.append_parsing_run_event(**scope, execution_status="running")
    store.append_parsing_run_event(**scope, execution_status="completed", orchestration_artifact={
        "candidateCollection": {"candidateCount": 0}, "candidateOnly": True,
    })
    payload = {"archiveId": archive, "profileId": "realytics.source_review_candidates",
               "profileVersion": "1.1.0", "idempotencyKey": versioned_key}
    replay = client.post(route, json=payload)
    assert replay.status_code == 201, replay.text
    assert replay.json()["replayed"] is True
    assert replay.json()["parsingRun"]["profileVersion"] == "1.1.0"
    assert replay.json()["parsingRun"]["parsingRunId"] == scope["run_id"]
    assert replay.json()["orchestration"]["candidateCollection"] == {"candidateCount": 0}
    mismatch = client.post(route, json={**payload, "archiveId": client.second_archive_id})
    assert mismatch.status_code == 409, mismatch.text
    assert len(store.list_parsing_runs("tenant-a", "p-1")) == 2
