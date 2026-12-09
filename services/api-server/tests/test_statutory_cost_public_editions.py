"""Credential-free edition links never become approval authority."""

from datetime import date

from use_cases import legal_intelligence, public_law_history
from use_cases.statutory_cost_review import statutory_cost_law_preview


def test_cost_preview_falls_back_to_dated_official_act_and_decree(monkeypatch):
    as_of = date(2026, 12, 9)
    calls = []

    def empty_lookup(basis_date, *, cost_key):
        assert basis_date == as_of and cost_key == "overcrowding_charge"
        return {
            "statutoryCostAsOfDate": as_of.isoformat(), "statutoryCostLawReferences": [],
            "statutoryCostLookupStatus": {"수도권정비계획법": "no_match"},
        }

    def public_edition(_client, *, law_id, title, issuer, as_of, today):
        calls.append((law_id, title, issuer, as_of))
        version = "286575" if issuer == "법률" else "292133"
        effective = "2026-06-02" if issuer == "법률" else "2026-12-03"
        return {
            "officialVersionId": version, "effectiveFrom": effective,
            "url": f"https://www.law.go.kr/LSW/lsInfoP.do?lsiSeq={version}",
        }, "official-published"

    monkeypatch.setattr(legal_intelligence, "lookup_statutory_cost_laws", empty_lookup)
    monkeypatch.setattr(public_law_history, "published_law_edition", public_edition)
    preview = statutory_cost_law_preview("overcrowding_charge", as_of)
    assert calls == [
        ("000266", "수도권정비계획법", "법률", as_of),
        ("004002", "수도권정비계획법 시행령", "대통령령", as_of),
    ]
    assert preview["lookupStatus"] == "reference_found"
    assert preview["applicability"] == "unknown"
    assert [(row["status"], row["locator"]["versionId"]) for row in preview["evidence"]] == [
        ("reference_only", "286575"), ("reference_only", "292133"),
    ]


def test_missing_official_edition_leaves_the_cost_preview_unconfirmed(monkeypatch):
    as_of = date(2000, 1, 1)
    monkeypatch.setattr(legal_intelligence, "lookup_statutory_cost_laws", lambda *a, **kw: {
        "statutoryCostAsOfDate": as_of.isoformat(), "statutoryCostLawReferences": [],
        "statutoryCostLookupStatus": {"학교용지 확보 등에 관한 특례법": "no_match"},
    })
    monkeypatch.setattr(public_law_history, "published_law_edition", lambda *a, **kw: None)
    preview = statutory_cost_law_preview("school_site_charge", as_of)
    assert preview["evidence"] == []
    assert preview["applicability"] == "unknown" and preview["lookupStatus"] == "no_match"
