"""Plan, policy gate, dedupe, parsing and detectors (doc 4 section 4.1). No database, no network."""

from __future__ import annotations

from pathlib import Path

import pytest

from conftest import facts
from leadbeast.business360.lights import compute_lights
from leadbeast.detectors.online_presence import CrawledPage, analyze, guess_domains, page_names_business
from leadbeast.evidence.facts import fold
from leadbeast.packs import PackError, file_hash, published_hashes, verify_published
from leadbeast.sourcing import registry
from leadbeast.sourcing.areas import UnknownArea, resolve
from leadbeast.sourcing.collectors.base import RawRecord
from leadbeast.sourcing.collectors.permits import parse_contractor
from leadbeast.sourcing.html import find_emails, parse_html
from leadbeast.sourcing.merge import dedupe
from leadbeast.sourcing.plan import NOT_RELEVANT, build_plan
from leadbeast.sourcing.policy import PolicyError, SettingView, check_run, check_switch, check_url

SRC = registry.sources()


def all_on(**over):
    v = {k: SettingView(enabled=True, added=True) for k in SRC}
    v.update(over)
    return v


# ---- plan -----------------------------------------------------------------------------------------


def test_plan_skips_other_industry_sources_with_a_reason():
    p = build_plan(SRC.values(), all_on(), "Roofing", paid_approved=["google_places", "contact_finder"])
    skipped = {s.id: why for s, why in p.skipped}
    assert skipped["towing_permits"] == NOT_RELEVANT == "not relevant to this Industry"
    assert skipped["cleaning_licences"] == NOT_RELEVANT
    assert "roofing_licences" in p.chosen_ids


def test_plan_never_includes_blocked_even_if_on():
    p = build_plan(SRC.values(), all_on(), "Roofing", paid_approved=list(SRC))
    for bid in ("google_maps_scrape", "linkedin_scrape", "google_search_scrape"):
        assert bid not in p.chosen_ids
        assert dict((s.id, w) for s, w in p.skipped)[bid] == "Blocked by policy"


def test_plan_paid_not_added_is_skipped():
    v = all_on(google_places=SettingView(enabled=True, added=False))
    p = build_plan(SRC.values(), v, "Roofing", paid_approved=["google_places"])
    assert "google_places" not in p.chosen_ids


def test_plan_paid_needs_cost_approval_for_this_run():
    p = build_plan(SRC.values(), all_on(), "Roofing", paid_approved=[])
    why = dict((s.id, w) for s, w in p.skipped)
    assert "google_places" not in p.chosen_ids
    assert "approved" in why["google_places"]


def test_plan_ai_bot_stays_off_until_d1():
    p = build_plan(SRC.values(), all_on(), "Roofing", ai_bot_allowed=False)
    assert "ai_bot" not in p.chosen_ids


def test_plan_starts_from_sources_that_are_on():
    v = {k: SettingView(enabled=False, added=False) for k in SRC}
    v["company_websites"] = SettingView(enabled=True, added=False)
    assert build_plan(SRC.values(), v, "Roofing").chosen_ids == ["company_websites"]


# ---- policy gate ----------------------------------------------------------------------------------


def test_policy_refuses_google_maps_scraping_even_with_setting_on():
    with pytest.raises(PolicyError):
        check_run(
            SRC["google_maps_scrape"], SettingView(enabled=True, added=True), ai_bot_allowed=True, paid_approved=True
        )
    with pytest.raises(PolicyError):
        check_switch(SRC["linkedin_scrape"], SettingView(False, False), turn_on=True, ai_bot_allowed=True)


def test_policy_refuses_paid_switch_before_add():
    with pytest.raises(PolicyError, match="Add this paid source"):
        check_switch(SRC["google_places"], SettingView(False, False), turn_on=True, ai_bot_allowed=False)
    check_switch(SRC["google_places"], SettingView(False, True), turn_on=True, ai_bot_allowed=False)


def test_policy_refuses_blocked_urls_for_any_collector():
    for url in (
        "https://www.google.com/maps/place/x",
        "https://maps.google.com/?q=x",
        "https://www.linkedin.com/in/x",
        "https://www.google.com/search?q=roofers",
    ):
        with pytest.raises(PolicyError):
            check_url(url)
    check_url("https://example.com/")


def test_registry_starter_set():
    on = {k for k, s in SRC.items() if s.starts_on}
    assert on == {"state_registry", "company_websites", "industry_directories", "open_map_data", "hand_entry"}
    assert all(s.layer != "blocked" or not s.collector for s in SRC.values())


# ---- dedupe ---------------------------------------------------------------------------------------


def rec(name, city="", phone=None, website=None, src="a"):
    return RawRecord(source_id=src, name=name, city=city, phone=phone, website=website)


def test_dedupe_phone_then_domain_then_name_city():
    rs = [
        rec("Kpost Roofing", "Dallas", "(214) 555-0101", src="osm"),
        rec("KPOST ROOFING, LLC", "", "214.555.0101", src="permits"),
        rec("Other Co", "Plano", website="https://www.other.com/x", src="osm"),
        rec("Other Company LLC", "Frisco", website="http://other.com", src="hand"),
        rec("Blue Roofing", "Dallas", src="osm"),
        rec("Blue Roofing Inc", "Dallas", src="permits"),
    ]
    groups = dedupe(rs)
    assert len(groups) == 3
    assert {r.source_id for r in groups[0].records} == {"osm", "permits"}
    assert groups[0].name == "Kpost Roofing"  # mixed case preferred


def test_never_merge_same_name_different_city():
    groups = dedupe([rec("Ace Roofing", "Dallas"), rec("Ace Roofing", "Plano")])
    assert len(groups) == 2


def test_shared_domains_never_merge():
    groups = dedupe(
        [rec("A", "Dallas", website="https://facebook.com/a"), rec("B", "Dallas", website="https://facebook.com/b")]
    )
    assert len(groups) == 2


# ---- parsing --------------------------------------------------------------------------------------


def test_parse_permit_contractor():
    p = parse_contractor("ALL MASTERS PLUMBING 7501 US HWY 287, SuiteC4, ARLINGTON, TX 76001 (817) 969-5050")
    assert p["name"] == "All Masters Plumbing"
    assert p["phone"] == "(817) 969-5050"
    assert p["city"] == "Arlington"
    q = parse_contractor("KPOST ROOFING, LLC")
    assert q["name"] == "Kpost Roofing, LLC" and q["phone"] is None


def test_area_resolution():
    assert resolve("Dallas, TX").city == "Dallas"
    assert resolve("dallas tx").key == "dallas"
    with pytest.raises(UnknownArea):
        resolve("Atlantis")
    assert resolve("32.6,-97.0,33.0,-96.5").key == "custom"


# ---- detectors ------------------------------------------------------------------------------------

FIXTURES = Path(__file__).parent.parent / "fixtures"


def page(name, url="https://acmeroofing.com/", elapsed=900, headers=None):
    html = (FIXTURES / name).read_text(encoding="utf-8")
    return CrawledPage(url, url, 200, headers or {}, parse_html(html), elapsed)


def test_detectors_on_a_strong_site(vg_pack, b360_pack):
    home = page("strong_home.html")
    faq = page("strong_faq.html", "https://acmeroofing.com/faq")
    got = {f.signal: f for f in analyze(home, [faq], city="Dallas", industry_keywords=["roofing"], pack=vg_pack)}
    assert got["https"].value is True and got["mobile_viewport"].value is True
    assert got["title_ok"].value is True and got["meta_description"].value is True
    assert got["local_keywords"].value is True and got["faq_markup"].value is True
    assert got["local_business_schema"].value is True and got["contact_form"].value is True
    assert got["service_pages"].value >= 4
    from leadbeast.evidence.facts import Fact

    lights = compute_lights(
        fold(Fact(k, v.state, v.value, "t", __import__("conftest").NOW, 1.0) for k, v in got.items()), b360_pack
    )
    assert lights["website"].colour == "green"
    assert lights["seo"].colour == "green"
    assert lights["aeo"].colour == "green"


def test_detectors_on_a_weak_site(vg_pack, b360_pack):
    home = page("weak_home.html", "http://bobsroofs.com/", elapsed=9500)
    got = {f.signal: f for f in analyze(home, [], city="Dallas", industry_keywords=["roofing"], pack=vg_pack)}
    assert got["https"].state == "not_detected"
    assert got["mobile_viewport"].state == "not_detected"
    assert got["meta_description"].state == "not_detected"
    assert got["faq_markup"].state == "not_detected"
    from leadbeast.evidence.facts import Fact

    lights = compute_lights(
        fold(Fact(k, v.state, v.value, "t", __import__("conftest").NOW, 1.0) for k, v in got.items()), b360_pack
    )
    assert lights["website"].colour == "red"
    assert lights["aeo"].colour == "red"


def test_detectors_find_parked_pages(vg_pack):
    home = page("parked.html", "https://sold-roofing.com/")
    got = {f.signal: f for f in analyze(home, [], city="Dallas", industry_keywords=["roofing"], pack=vg_pack)}
    assert got["parked"].value is True and "https" not in got


def test_guessed_domain_must_name_the_business_and_region(vg_pack):
    home = page("strong_home.html")
    assert page_names_business(home, ["acme"], 2, None, ["TX", "Texas"])
    assert not page_names_business(home, ["zenith"], 2, None, ["TX", "Texas"])
    assert not page_names_business(home, ["acme"], 2, None, ["OH", "Ohio"])
    assert guess_domains("kpost roofing", "TX") == ["kpostroofing.com", "kpost-roofing.com", "kpostroofingtx.com"]


def test_emails_found_skip_images():
    d = parse_html('<a href="mailto:Info@Acme.com">x</a> logo@2x.png sales@acme.com')
    assert find_emails(d) == ["info@acme.com", "sales@acme.com"]


# ---- packs and config -----------------------------------------------------------------------------


def test_published_packs_are_unchanged():
    assert verify_published() == []
    assert set(published_hashes()) >= {"business360/1.0.0.yaml", "visibility_gap/1.1.0.yaml", "dialer/1.0.0.yaml"}


def test_editing_a_published_pack_is_refused(tmp_path, monkeypatch):
    import shutil

    from leadbeast import packs
    from leadbeast.config import get_settings

    root = tmp_path / "packs"
    shutil.copytree(get_settings().pack_dir, root)
    monkeypatch.setattr(packs, "pack_dir", lambda: root)
    packs.clear_pack_cache()
    try:
        p = root / "business360" / "1.0.0.yaml"
        p.write_text(p.read_text(encoding="utf-8").replace("green_min: 70", "green_min: 65"), encoding="utf-8")
        assert file_hash(p) != published_hashes(root)["business360/1.0.0.yaml"]
        assert verify_published(root)
        with pytest.raises(PackError):
            packs.load_pack("business360")
    finally:
        packs.clear_pack_cache()


def test_no_thresholds_in_scoring_code():
    import re

    src = Path(__file__).parents[2] / "src" / "leadbeast" / "business360" / "rank.py"
    code = re.sub(r'""".*?"""', "", src.read_text(encoding="utf-8"), flags=re.S)
    for n in ("0.25", "0.15", "0.10", " 70", " 60", " 85", " 45", "0.40"):
        assert n not in code, n


def test_facts_helper_sanity():
    f = facts(a=True, b=False, c=None, d=5)
    assert f.is_yes("a") and f.is_yes("b") is False and f.is_yes("c") is None and f.value("d") == 5


def test_viewport_added_by_script_is_inferred(vg_pack):
    html = """<html><head><title>x</title><script>$('head').append('<meta name="viewport" content="w">');</script></head></html>"""
    cp = CrawledPage("https://a.com/", "https://a.com/", 200, {}, parse_html(html), 500)
    got = {f.signal: f for f in analyze(cp, [], city="Dallas", industry_keywords=["roofing"], pack=vg_pack)}
    assert got["mobile_viewport"].state == "inferred" and got["mobile_viewport"].value is True


def test_empty_page_redirecting_to_a_parking_lander_is_parked(vg_pack):
    html = '<!DOCTYPE html><html><head><script>window.onload=function(){window.location.href="/lander"}</script></head></html>'
    cp = CrawledPage("https://x.com/", "https://x.com/", 200, {}, parse_html(html), 300)
    got = {f.signal: f for f in analyze(cp, [], city="Dallas", industry_keywords=["roofing"], pack=vg_pack)}
    assert got["parked"].value is True and "title_ok" not in got
    assert vg_pack["version"] == "1.2.0"
