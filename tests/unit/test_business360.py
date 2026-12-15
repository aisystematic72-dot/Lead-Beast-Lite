"""Business 360 rules (doc 2 section 8; doc 4 section 4.1). No database."""

from __future__ import annotations

from conftest import facts
from leadbeast.business360.lights import NO_LISTING, colour_for, compute_lights, light_from_signals
from leadbeast.business360.rank import effective_weights, score, sort_key

ALL = {"website": 0.25, "seo": 0.25, "gmb": 0.25, "content": 0.15, "aeo": 0.10}


# ---- colours and coverage -------------------------------------------------------------------------


def test_colour_boundaries(b360_pack):
    assert colour_for(70, b360_pack) == "green"
    assert colour_for(69, b360_pack) == "amber"
    assert colour_for(69.99, b360_pack) == "amber"
    assert colour_for(40, b360_pack) == "amber"
    assert colour_for(39, b360_pack) == "red"
    assert colour_for(39.99, b360_pack) == "red"


def _pack_with_signals(b360_pack, n):
    p = dict(b360_pack)
    p["signals"] = {**b360_pack["signals"], "website": {f"s{i}": {"kind": "bool", "points": 1} for i in range(n)}}
    return p


def test_coverage_039_is_unknown_and_040_is_not(b360_pack):
    p = _pack_with_signals(b360_pack, 100)
    f39 = facts(**{f"s{i}": True for i in range(39)})
    f40 = facts(**{f"s{i}": True for i in range(40)})
    assert light_from_signals("website", f39, p).colour == "unknown"
    l40 = light_from_signals("website", f40, p)
    assert l40.colour == "green" and abs(l40.coverage - 0.40) < 1e-9


def test_health_is_points_share_of_checked_signals(b360_pack):
    # https (20) yes, mobile (20) no, contact form (15) no -> 20 / 55 = 36.4 -> red
    lt = light_from_signals("website", facts(https=True, mobile_viewport=False, contact_form=False), b360_pack)
    assert lt.colour == "red"
    assert round(lt.health, 1) == round(100 * 20 / 55, 1)


def test_not_found_counts_as_checked_but_unknown_does_not(b360_pack):
    # 3 of 5 seo signals checked (two "not found") -> known; unknown facts do not add coverage
    lt = light_from_signals(
        "seo", facts(title_ok=True, meta_description=False, h1_present=False, indexable=None), b360_pack
    )
    assert lt.known
    assert abs(lt.coverage - 0.6) < 1e-9


# ---- counting, gap, priority --------------------------------------------------------------------


def test_one_known_light_gives_needs_data(b360_pack):
    s = score({"website": 20, "seo": None, "gmb": None, "content": None, "aeo": None}, ALL, b360_pack)
    assert s.priority == "needs_data" and s.opportunity is None and s.known_count == 1 and s.confidence is None


def test_two_known_lights_give_a_score(b360_pack):
    s = score({"website": 20, "seo": 40, "gmb": None, "content": None, "aeo": None}, ALL, b360_pack)
    assert s.opportunity is not None and s.known_count == 2 and s.confidence == "low"


def test_unsold_light_gets_weight_zero(b360_pack):
    w = effective_weights(b360_pack, ["website", "seo"])
    assert w["gmb"] == 0 and w["content"] == 0 and w["aeo"] == 0 and w["website"] == 0.25
    # A known but unsold light does not count
    s = score({"website": 10, "seo": None, "gmb": 0, "content": 0, "aeo": None}, w, b360_pack)
    assert s.known_count == 1 and s.priority == "needs_data"


def test_campaign_weight_override(b360_pack):
    w = effective_weights(b360_pack, None, {"website": 0.5, "bogus": 9})
    assert w["website"] == 0.5 and "bogus" not in w


def test_weighted_mean_example_by_hand(b360_pack):
    # website 20 (0.25), seo 50 (0.25), content 80 (0.15): mean = (5 + 12.5 + 12) / 0.65 = 45.38 -> gap 55 (54.6)
    s = score({"website": 20, "seo": 50, "gmb": None, "content": 80, "aeo": None}, ALL, b360_pack)
    assert s.opportunity == round(100 - (0.25 * 20 + 0.25 * 50 + 0.15 * 80) / 0.65)
    assert s.opportunity == 55
    assert s.priority == "good"


def test_gap_60_with_2_known_is_not_top(b360_pack):
    s = score({"website": 40, "seo": 40, "gmb": None, "content": None, "aeo": None}, ALL, b360_pack)
    assert s.opportunity == 60 and s.priority == "good"


def test_gap_60_with_3_known_is_top(b360_pack):
    s = score({"website": 40, "seo": 40, "gmb": 40, "content": None, "aeo": None}, ALL, b360_pack)
    assert s.opportunity == 60 and s.priority == "top" and s.confidence == "medium"


def test_gap_85_with_2_known_is_top(b360_pack):
    s = score({"website": 15, "seo": 15, "gmb": None, "content": None, "aeo": None}, ALL, b360_pack)
    assert s.opportunity == 85 and s.priority == "top"


def test_gap_45_is_good_and_44_is_low(b360_pack):
    assert score({"website": 55, "seo": 55}, ALL, b360_pack).priority == "good"
    assert score({"website": 56, "seo": 56}, ALL, b360_pack).priority == "low"


def test_closed_is_excluded_before_anything_else(b360_pack):
    s = score({"website": 0, "seo": 0, "gmb": 0}, ALL, b360_pack, closed=True)
    assert s.priority == "excluded"
    s2 = score({"website": None}, ALL, b360_pack, closed=True)
    assert s2.priority == "excluded"


def test_confidence_levels(b360_pack):
    def conf(n):
        h = dict.fromkeys(["website", "seo", "gmb", "content", "aeo"][:n], 10)
        return score(h, ALL, b360_pack).confidence

    assert conf(5) == "high" and conf(4) == "high" and conf(3) == "medium" and conf(2) == "low"


def test_sort_order():
    rows = [
        ("excluded", 90, "A"),
        ("needs_data", None, "B"),
        ("low", 30, "C"),
        ("good", 50, "D"),
        ("top", 70, "E"),
        ("top", 90, "F"),
        ("good", 50, "Ab"),
    ]
    ordered = sorted(rows, key=lambda r: sort_key(*r))
    assert [r[2] for r in ordered] == ["F", "E", "Ab", "D", "C", "B", "A"]


# ---- special cases ------------------------------------------------------------------------------


def test_no_website_makes_website_red_and_others_unknown(b360_pack):
    lights = compute_lights(facts(has_website=False), b360_pack)
    assert lights["website"].colour == "red"
    assert (
        lights["seo"].colour == "unknown"
        and lights["aeo"].colour == "unknown"
        and lights["content"].colour == "unknown"
    )


def test_parked_site_is_treated_like_no_website(b360_pack):
    lights = compute_lights(facts(has_website=True, parked=True, https=True, title_ok=True), b360_pack)
    assert lights["website"].colour == "red"
    assert lights["seo"].colour == "unknown"


def test_gmb_with_no_data_says_no_listing_data_yet(b360_pack):
    lights = compute_lights(facts(has_website=True, https=True), b360_pack)
    assert lights["gmb"].colour == "unknown"
    assert lights["gmb"].reason == NO_LISTING == "No listing data yet"


def test_missing_website_fact_is_unknown_not_red(b360_pack):
    lights = compute_lights(facts(), b360_pack)
    assert all(not v.known for v in lights.values())
