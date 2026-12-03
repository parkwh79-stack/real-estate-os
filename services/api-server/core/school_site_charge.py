"""School-site charge arithmetic for a verified rule and an explicit sale price basis."""


SCHOOL_SITE_ESTIMATE_OFFICIAL_ID = "000894"
SCHOOL_SITE_ESTIMATE_VERSION = "267343"
SCHOOL_SITE_ESTIMATE_EFFECTIVE_FROM = "2025-06-21"
SCHOOL_SITE_ESTIMATE_NEXT_EDITION = "2026-12-03"
SCHOOL_SITE_ESTIMATE_RATE_PER_THOUSAND = 4


def estimate_school_site_charge_krw(chargeable_sale_price_krw: int, rate_per_thousand: int) -> int:
    """Round fractional won half up for an analysis estimate."""
    return (chargeable_sale_price_krw * rate_per_thousand + 500) // 1000
