# Feasibility Workbook Validation

Updated: 2026-12-09

## Purpose

Feasibility Study Agent handles financial model numbers, so every Excel-driven run must pass validation before the agent treats workbook outputs as authoritative.

This process was designed after reviewing the sample workbook:

`19.12.11 본리동 주상복합 사업수지 (PF검토용).xlsx`

## 보관본 재검증과 Excel 내보내기

- 대출·담보 현황 Excel은 검토 후보 경로로 전달한다. 담보 열이 있어도 토지조서로 교체하거나 대출약정으로 채택하지 않는다. 보관 원본 재추출은 Parser V2 후보 프로필 1.4.0을 사용한다. 이전 원본·실행·승인 기록을 보존한다.
- 미지원 워크북의 수식은 최대 50,000셀 범위에서 검사하고, 실제 Excel 오류 타입과 깨진 참조를 시트·셀 단위로 구분한다. 저장된 캐시를 읽으며 원본을 재계산하거나 정식 입력을 생성하지 않는다.
- 현금흐름 화면은 서버에서 선택한 CalculationRun의 월별 검토·편집용·전체 PF Excel 자격을 조회한다. 전체 PF 계산서는 같은 계보의 후속 계산을 요구한다.
- 편집용 사업수지 Excel은 보관 원본 재생을 포함한 완료된 선택 실행의 대사 결과를 사용한다. 월별 또는 원본 순서별 수금·사업비·금융 조달을 편집하면 사업수지, 조달 전 부족액과 기말 잔액을 Excel에서 다시 계산한다. 원본 판본, 실제 대출 약정, 서버 PF 이자·상환순위·스트레스의 재계산과 정식 승인 기능은 별도다.

## Sample Workbook Findings

Workbook profile:

- 12 worksheets.
- Core sheets: `입력`, `분양`, `제경비`, `사업수지`, `1.수지총괄(대외용)`, `2.현금흐름`, `검토서`.
- Formula-heavy model with more than 11,000 formulas.
- No REALYTICS `fs_*` named ranges.
- No structured Excel tables.

Key verified values from `사업수지`:

| Metric | Cell | Value |
|---|---:|---:|
| Total revenue | `사업수지!D8` | 165,596,965.012 |
| Total revenue after VAT adjustment | `사업수지!D11` | 165,596,965.012 |
| Construction subtotal | `사업수지!D18` | 72,036,344.512 |
| Land subtotal | `사업수지!D26` | 46,032,000.000 |
| Service subtotal | `사업수지!D33` | 3,561,168.000 |
| Sales expense subtotal | `사업수지!D41` | 6,318,199.466 |
| Levy subtotal | `사업수지!D52` | 2,653,950.462 |
| Finance cost subtotal | `사업수지!D62` | 16,298,073.468 |
| Other cost subtotal | `사업수지!D71` | 4,941,829.406 |
| Total cost | `사업수지!D72` | 151,841,565.314 |
| Development profit | `사업수지!D74` | 13,755,399.698 |

Passed reconciliations:

- `사업수지!D74 = 사업수지!D11 - 사업수지!D72`
- `사업수지!D72 = D18 + D26 + D33 + D41 + D52 + D62 + D71`
- `1.수지총괄(대외용)!E51 = 사업수지!D8`
- `검토서!E35 = 사업수지!D74`

Formula integrity issues found:

- `#REF!`: 25 cached error cells.
- `#DIV/0!`: 12 cached error cells.
- The `검토서` sheet has broken scenario formulas in WORST/BEST columns.
- The NORMAL case links correctly to the core `사업수지` sheet.

Conclusion:

- The sample workbook is conceptually well covered by `FeasibilityStudyV2`.
- It is not directly import-ready under `realytics-fs-xlsx-v1` because it lacks REALYTICS named ranges and tables.
- The correct path is to create a legacy-cell-map adapter first, then export future workbooks using the REALYTICS template.

## Validation Gates

### Gate 1. Workbook Structure

Required for the legacy sample profile:

- `입력`
- `분양`
- `제경비`
- `사업수지`
- `1.수지총괄(대외용)`
- `2.현금흐름`
- `검토서`

Fail if any required sheet is missing.

### Gate 2. Key Cell Extraction

Read formula and cached value for:

- Project name, location, land area.
- Total revenue.
- Cost subtotals.
- Total cost.
- Development profit.
- External summary values.
- Review-sheet profit values.

Each extracted cell must store:

- Sheet name.
- Cell address.
- Cached value.
- Formula text.

### Gate 3. Numeric Reconciliation

Required checks:

- Profit equals revenue minus total cost.
- Total cost equals cost subtotals.
- External summary revenue equals business-plan revenue.
- Review NORMAL profit equals business-plan profit.

Default tolerance:

- `1.0` in workbook unit.

### Gate 4. Formula Integrity

Scan all workbook formulas and cached values.

Blocking or warning indicators:

- Formula text containing `#REF!`.
- Cached value `#REF!`.
- Cached value `#DIV/0!`.
- Missing cached values in key formula cells.
- Formula count unexpectedly low for a known template.

### Gate 5. Schema Readiness

Check whether the workbook can be imported directly into `FeasibilityStudyV2`.

Direct import requires:

- REALYTICS `fs_*` named ranges.
- Structured tables such as `tbl_product_mix`, `tbl_cost_items`, `tbl_financing`, and `tbl_monthly_cf`.

If these are missing, use a legacy adapter.

## Code

Validator module:

`services/api-server/agents/feasibility_workbook_validator.py`

Test module:

`services/api-server/tests/test_feasibility_workbook_validator.py`

Core function:

```python
validate_feasibility_workbook(workbook_path)
```

Result shape:

```json
{
  "status": "passed|warning|failed",
  "profile": "legacy-bonri-mixed-use-pf-feasibility",
  "sheets": [],
  "requiredSheetChecks": [],
  "keyCells": {},
  "reconciliationChecks": [],
  "formulaIntegrity": {},
  "schemaReadiness": {},
  "recommendations": []
}
```

## Agent Rule

Feasibility Study Agent should not use Excel outputs as final numbers unless:

1. Required sheets are present.
2. Core reconciliations pass.
3. Formula integrity has no unresolved `#REF!` in authoritative cells.
4. Schema readiness is either direct v2 import or a known legacy adapter.
5. All imported metrics carry workbook cell provenance.
6. Formula export imports preserve product-level monthly collection and sales-rate scenarios under `raw_import.productMonthlySalesRateScenarios`.
7. A reviewer must approve the returned FeasibilityStudyV2 draft through `/projects/{project_id}/feasibility-workbook/approve` before the workbook becomes canonical project data.
