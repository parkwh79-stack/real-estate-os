"""School-site charge arithmetic for a verified rule and an explicit sale price basis."""


from dataclasses import dataclass


SCHOOL_SITE_ESTIMATE_OFFICIAL_ID = "000894"
SCHOOL_SITE_ESTIMATE_RATE_PER_THOUSAND = 4


@dataclass(frozen=True)
class SchoolSiteEstimateEdition:
    version_id: str
    effective_from: str
    next_edition: str
    notice_number: str
    published_on: str


_SCHOOL_SITE_ESTIMATE_EDITIONS = (
    SchoolSiteEstimateEdition("267343", "2025-06-21", "2026-12-03", "20568", "2024-12-20"),
    SchoolSiteEstimateEdition("286359", "2026-12-03", "2027-09-09", "21722", "2026-06-02"),
)


def school_site_estimate_edition(day: str | None) -> SchoolSiteEstimateEdition | None:
    """Return a supported formula edition for a validated ISO event date."""
    if day is None:
        return None
    return next((
        edition for edition in _SCHOOL_SITE_ESTIMATE_EDITIONS
        if edition.effective_from <= day < edition.next_edition
    ), None)


def estimate_school_site_charge_krw(chargeable_sale_price_krw: int, rate_per_thousand: int) -> int:
    """Round fractional won half up for an analysis estimate."""
    return (chargeable_sale_price_krw * rate_per_thousand + 500) // 1000
