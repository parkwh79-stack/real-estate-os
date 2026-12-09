"""Verified aggregate private housing receipts in a captured Sangbong sale workbook."""

from typing import Any


PRIVATE_HOUSING_PRODUCTS = frozenset(f"source_product_{row}" for row in range(25, 30))
MAX_WON = 2**53 - 1
_HOUSING_ROW_PREFIX = "row_123_"


def private_housing_receipt_rows(months: list[dict]) -> list[tuple[str | None, int]]:
    """Identify only the separately mapped private housing receipt, never sales extras."""
    private_rows = []
    for month in months:
        receipts = month["cashIn"]["salesCollection"]
        expenses = month["cashOut"]["sourceBreakdown"]
        if any(key.startswith(_HOUSING_ROW_PREFIX) and amount for key, amount in expenses.items()):
            raise ValueError("공동주택 수금 원본에 환급 또는 역거래가 있어 먼저 별도로 대사해야 합니다.")
        old_receipts = [(key, amount) for key, amount in receipts.items() if key.startswith(_HOUSING_ROW_PREFIX)]
        if len(old_receipts) > 1:
            raise ValueError("같은 월차의 공동주택 수금 원본이 중복됐습니다.")
        key, amount = old_receipts[0] if old_receipts else (None, 0)
        if type(amount) not in (int, float) or not 0 <= amount <= MAX_WON or int(amount) != amount:
            raise ValueError("공동주택 수금의 원 단위 금액을 확인하세요.")
        private_rows.append((key, int(amount)))
    if not any(amount for _, amount in private_rows):
        raise ValueError("대체할 공동주택 수금 원본 123행이 없습니다.")
    return private_rows


def reviewed_housing_receipts(products: list[dict[str, Any]], count: int) -> list[dict[str, int]]:
    if (not isinstance(products, list) or len(products) != len(PRIVATE_HOUSING_PRODUCTS)
            or {row["productId"] for row in products} != PRIVATE_HOUSING_PRODUCTS):
        raise ValueError("공동주택 모든 주택형의 확인된 수금 근거가 필요합니다.")
    months: list[dict[str, int]] = [{} for _ in range(count)]
    for row in products:
        total = 0
        seen: set[int] = set()
        for period in row["collections"]:
            index = period["monthIndex"]
            if type(index) is not int or not 0 <= index < count or index in seen:
                raise ValueError("주택형별 수금 월차가 중복되거나 기준 기간을 벗어났습니다.")
            seen.add(index)
            for field, stage in (("contractKrw", "contract"), ("interimKrw", "interim"), ("balanceKrw", "balance")):
                amount = period[field]
                if type(amount) is not int or not 0 <= amount <= MAX_WON:
                    raise ValueError("주택형별 수금 금액을 확인하세요.")
                if amount:
                    months[index][f"reviewed_housing:{row['productId']}:{stage}"] = amount
                total += amount
        if total != row["approvedRevenueKrw"] or total > MAX_WON:
            raise ValueError("주택형 수금 합계와 확인한 분양금액이 일치하지 않습니다.")
    return months
