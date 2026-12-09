from use_cases.feasibility_from_program import build_feasibility_from_program


def _project():
    return {
        "sales_assumptions": {"product_mix": [
            {"type": "전용129㎡ (일반분양)", "units": 369, "contractAreaPy": 48, "pricePerPy": 0},
            {"type": "전용84㎡ (공공지원민간임대)", "units": 390, "contractAreaPy": 34, "pricePerPy": 0},
        ]},
        "architectural_plan": {"gross_floor_area_sqm": 211969},
        "land": {"area_sqm": 66971, "officialLandPricePerSqm": 1_466_000},
        "market": {"proposedPricePerPy": 22_831_415},
    }


def test_revenue_from_product_mix_with_comparable_and_rental_factor():
    r = build_feasibility_from_program(_project())
    items = {i["type"]: i for i in r["productRevenue"] if i.get("revenue")}
    # 일반분양 uses the comparable directly; 임대 uses comparable × 0.7 (전환 가정)
    assert items["전용129㎡ (일반분양)"]["pricePerPy"] == 22_831_415
    assert items["전용84㎡ (공공지원민간임대)"]["pricePerPy"] == 15_981_991  # Excel ROUND: .5 away from zero
    expected_revenue = 22_831_415 * 48 * 369 + 15_981_991 * 34 * 390
    assert r["feasibilityInput"]["total_revenue"] == expected_revenue
    assert r["feasibilityInput"]["land_cost"] == 1_466_000 * 66971
    assert r["feasibilityInput"]["construction_cost"] == 211969 * 3_000_000
    assert r["hasRevenueAndCost"] is True
    assert r["needsReview"] is True and r["assumptions"]


def test_no_price_basis_leaves_revenue_unset():
    pd = {"sales_assumptions": {"product_mix": [{"type": "일반분양", "units": 100, "contractAreaPy": 30, "pricePerPy": 0}]}}
    r = build_feasibility_from_program(pd)
    assert "total_revenue" not in r["feasibilityInput"]  # no comparable/override → not fabricated


def test_override_sale_price():
    pd = {"sales_assumptions": {"product_mix": [{"type": "일반분양", "units": 100, "contractAreaPy": 30, "pricePerPy": 0}]}}
    r = build_feasibility_from_program(pd, options={"sale_price_per_py": 20_000_000})
    assert r["feasibilityInput"]["total_revenue"] == 20_000_000 * 30 * 100


def test_parsed_price_preferred_over_estimate():
    pd = {"sales_assumptions": {"product_mix": [{"type": "일반분양", "units": 10, "contractAreaPy": 30, "pricePerPy": 15_000_000}]}, "market": {"proposedPricePerPy": 99_000_000}}
    r = build_feasibility_from_program(pd)
    item = next(i for i in r["productRevenue"] if i.get("revenue"))
    assert item["pricePerPy"] == 15_000_000  # parsed price wins over comparable
    assert item["priceSource"] == "parsed"


def test_individual_market_price_cannot_leak_to_a_different_product():
    apartment = {"type": "apartment", "units": 1, "contractAreaPy": 30, "pricePerPy": 20_000_000}
    retail = {"type": "상가", "units": 2, "contractAreaPy": 12}
    project = {"product_mix": [apartment, retail], "market": {"proposedPricePerPy": 30_000_000},
               "marketProductDepth": {"publicTransactionMedianPerPy": 20_000_000}}
    incomplete = build_feasibility_from_program(project)
    assert "total_revenue" not in incomplete["feasibilityInput"]
    rows = incomplete["productRevenue"]
    assert rows[0]["pricePerPy"] == 20_000_000
    assert rows[1]["pricePerPy"] is None
    assert rows[1]["allowPriceOverride"]
    retail_id = rows[1]["productId"]
    options = {"product_prices_per_py": {retail_id: 10_000_000}}
    project["product_mix"].reverse()
    result = build_feasibility_from_program(project, options=options)
    assert result["feasibilityInput"]["total_revenue"] == 840_000_000
    assert result["productRevenue"][0]["priceSource"] == "user_price_estimate"
    retail["contractAreaPy"] = 13
    revised = build_feasibility_from_program(project, options=options)
    assert "total_revenue" not in revised["feasibilityInput"]


def test_multi_parcel_far_uses_weighted_capacity_not_max_far():
    pd = {
        "land": {"area_sqm": 3000},
        "landLedger": {"parcels": [
            {
                "pnu": "1111010100100010000",
                "areaSqm": 1000,
                "landUsePlanning": {"legalFar": 200, "landUseZones": ["제2종일반주거지역"]},
            },
            {
                "pnu": "1111010100100020000",
                "areaSqm": 2000,
                "landUsePlanning": {"legalFar": 300, "landUseZones": ["제3종일반주거지역"]},
            },
        ]},
        "regulatoryConstraintSnapshot": {
            "snapshotId": "reg-1",
            "approvalStatus": "approved",
            "aggregationApproved": True,
        },
    }

    result = build_feasibility_from_program(pd)

    assert result["grossFloorAreaSqm"] is None
    assert result["buildableEnvelope"]["farCountedGfaCapacitySqm"] == 8000
    assert "construction_cost" not in result["feasibilityInput"]
    assert result["buildableEnvelope"]["reportGrade"] is False
    assert result["scenarioEligibility"]["eligibility"] == "conditional"
    assert "REGULATORY_BINDING_APPROVAL_REPOSITORY_VERIFICATION" in result["buildableEnvelope"]["warningCodes"]


def test_missing_parcel_far_does_not_create_aggregate_gfa():
    pd = {
        "land": {"area_sqm": 3000},
        "landLedger": {"parcels": [
            {"pnu": "1111010100100010000", "areaSqm": 1000, "landUsePlanning": {"legalFar": 200}},
            {"pnu": "1111010100100020000", "areaSqm": 2000, "landUsePlanning": {}},
        ]},
    }

    result = build_feasibility_from_program(pd)

    assert result["grossFloorAreaSqm"] is None
    assert "construction_cost" not in result["feasibilityInput"]
    assert result["buildableEnvelope"]["eligibility"] == "not_assessable"
    assert "PARCEL_LEGAL_FAR_MISSING" in result["buildableEnvelope"]["blockingCodes"]


def test_parcel_cost_uses_same_membership_and_partial_area_as_regulation():
    project = _project()
    project["land"]["area_sqm"] = 80
    project["landLedger"] = {"parcels": [
        {"pnu": "1111010100100010000", "areaSqm": 100, "includedAreaSqm": 80,
         "legalFar": 200, "officialLandPricePerSqm": 1_000},
        {"pnu": "1111010100100020000", "areaSqm": 500, "excludedFromProject": True,
         "legalFar": 300, "officialLandPricePerSqm": 9_000},
    ]}
    result = build_feasibility_from_program(project)
    assert result["feasibilityInput"]["land_cost"] == 80_000
    assert result["buildableEnvelope"]["siteParcelSnapshot"]["totalIncludedAreaSqm"] == 80
    basis = result["programAreaBasis"]["land"]
    assert basis["parcels"][1]["excluded"] and basis["parcels"][1]["estimatedCostKrw"] is None

    project["landLedger"]["parcels"][0]["includedAreaSqm"] = 0
    unresolved = build_feasibility_from_program(project)
    assert "land_cost" not in unresolved["feasibilityInput"]
    assert "total_cost" not in unresolved["feasibilityInput"]
    assert unresolved["programAreaBasis"]["land"]["status"] == "unconfirmed"


def test_estimate_uses_drawing_not_regulatory_capacity_for_construction():
    project = _project()
    drawing = {"grossFloorAreaSqm": 900.5, "revision": "R2", "sourceLocator": {"archiveId": "a" * 64, "location": "A-10"}}
    result = build_feasibility_from_program(project, options={"construction_cost_per_sqm": 1_000_000}, drawing=drawing)
    assert result["feasibilityInput"]["construction_cost"] == 900_500_000
    basis = result["programAreaBasis"]["construction"]
    assert basis["sourceLocator"] == drawing["sourceLocator"]
    assert basis["drawingComparison"] == {
        "planGrossFloorAreaSqm": 211969,
        "drawingMinusPlanSqm": -211068.5,
    }
    assert project["architectural_plan"]["gross_floor_area_sqm"] == 211969


def test_drawing_comparison_does_not_infer_a_baseline_from_parcel_capacity():
    project = {
        "landLedger": {"parcels": [{"pnu": "1111010100100010000", "areaSqm": 500, "legalFar": 200}]},
        "land": {"area_sqm": 500},
    }
    drawing = {"grossFloorAreaSqm": 1000, "revision": "R1", "sourceLocator": {"location": "A-10"}}
    no_plan = build_feasibility_from_program(project, drawing=drawing)
    assert no_plan["buildableEnvelope"]["farCountedGfaCapacitySqm"] == 1000
    assert no_plan["programAreaBasis"]["construction"]["drawingComparison"] == {
        "planGrossFloorAreaSqm": None,
        "drawingMinusPlanSqm": None,
    }
    project["architectural_plan"] = {"gross_floor_area_sqm": "1,000"}
    with_plan = build_feasibility_from_program(project, drawing=drawing)
    assert with_plan["programAreaBasis"]["construction"]["drawingComparison"]["drawingMinusPlanSqm"] == 0
    assert with_plan["feasibilityInput"]["construction_cost"] == no_plan["feasibilityInput"]["construction_cost"]
