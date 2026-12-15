"""Suggested words, AI checker and the desk filter (doc 4 section 4.1). No database."""

from __future__ import annotations

import pytest

from conftest import facts
from leadbeast.dialer.board import DeskEntry, group_for, pick_desk
from leadbeast.dialer.checker import check_ai
from leadbeast.dialer.suggest import pick_light, standard

ORDER = ["website", "seo", "gmb", "content", "aeo"]


def lights(**c):
    return {k: {"colour": c.get(k, "unknown"), "reason": ""} for k in ORDER}


# ---- standard words -------------------------------------------------------------------------------


def test_standard_words_use_first_red_lights_fact(dialer_pack):
    f = facts(has_website=True, https=False, mobile_viewport=True, title_ok=False)
    s = standard(
        business_name="Acme Roofing",
        industry="Roofing",
        city="Dallas",
        lights=lights(website="amber", seo="red", content="red"),
        facts=f,
        pack=dialer_pack,
        light_order=ORDER,
    )
    assert s.light == "seo"
    assert "page title is missing or a poor length" in s.say
    assert "[your name]" in s.say
    assert "roofing businesses" in s.say  # Industry lowercased
    assert "Roofing businesses" not in s.say
    assert s.services == ["SEO", "content"]  # up to two weak services, reds first


def test_amber_used_when_no_red(dialer_pack):
    f = facts(has_website=True, https=False)
    assert pick_light(lights(website="amber", seo="green"), ORDER, None) == "website"
    s = standard(
        business_name="B",
        industry="Towing",
        city="",
        lights=lights(website="amber"),
        facts=f,
        pack=dialer_pack,
        light_order=ORDER,
    )
    assert "does not use https" in s.say.lower()
    assert "[your name]" in s.body


def test_only_sold_services_are_pitched(dialer_pack):
    assert pick_light(lights(website="red", seo="red"), ORDER, ["seo"]) == "seo"


def test_no_data_words_do_not_invent_facts(dialer_pack):
    s = standard(
        business_name="Zed",
        industry="Roofing",
        city="Dallas",
        lights=lights(),
        facts=facts(),
        pack=dialer_pack,
        light_order=ORDER,
    )
    assert s.fact is None and "[your name]" in s.say
    assert not any(ch.isdigit() for ch in s.say)


# ---- AI checker -----------------------------------------------------------------------------------


def check(text, dialer_pack, allowed=("3",), domain="acmeroofing.com"):
    return check_ai(
        text,
        allowed_numbers=allowed,
        business_domain=domain,
        max_length=dialer_pack["max_length"],
        placeholder=dialer_pack["placeholder"],
        banned_phrases=dialer_pack["banned_phrases"],
    )


CLEAN = "Hi, it's [your name]. I noticed your site has 3 service pages but no contact form. Could we talk?"


@pytest.mark.parametrize(
    "bad, why",
    [
        ("Hi, [your name] here. We guarantee more calls.", "promise"),
        ("Hi, [your name] here. We can grow leads by 300%.", "percentage"),
        ("Hi, [your name] here. Be the #1 roofer in town.", "#1"),
        ("Hi, [your name] here. Get on the first page.", "first page"),
        ("Hi, [your name] here. See https://othersite.com for details.", "link"),
        ("Hi, [your name] here. Mail sales@agency.com today.", "email"),
        ("Hi, [your name] here. You have 17 reviews.", "number 17"),
        ("Hi, I noticed your site has 3 service pages.", "placeholder"),
    ],
)
def test_checker_rejects(bad, why, dialer_pack):
    r = check(bad, dialer_pack)
    assert not r.ok, why
    assert r.reason


def test_checker_rejects_too_long(dialer_pack):
    assert not check("[your name] " + "word " * 200, dialer_pack).ok


def test_checker_accepts_clean_rewrite(dialer_pack):
    r = check(CLEAN, dialer_pack)
    assert r.ok and r.reason == "passed"


def test_checker_allows_the_business_own_link_and_email(dialer_pack):
    t = "Hi, [your name] here. I looked at acmeroofing.com and wrote to info@acmeroofing.com."
    assert check(t, dialer_pack).ok


# ---- desk -----------------------------------------------------------------------------------------


def entry(bid, prio, gap=None, *, campaign=1, closed=False, blocked=False, group="todo", name=None):
    return DeskEntry(bid, campaign, name or f"B{bid}", prio, gap, closed, blocked, group)


def test_desk_keeps_needs_data_and_drops_closed_other_campaign_and_dnc():
    es = [
        entry(1, "top", 80),
        entry(2, "needs_data", None, group="fix"),
        entry(3, "good", 70, closed=True),
        entry(4, "top", 90, campaign=2),
        entry(5, "good", 60, blocked=True),
        entry(6, "excluded", 95),
        entry(7, "low", 20),
        entry(8, None, None),
    ]
    kept = pick_desk(es, 1)
    assert [e.business_id for e in kept] == [1, 2]
    assert [e.business_id for e in pick_desk(es, 1, include_low=True)] == [1, 7, 2]


def test_desk_order_scored_by_gap_then_unscored_by_name():
    es = [
        entry(1, "good", 50),
        entry(2, "needs_data", name="Zeta"),
        entry(3, "top", 90),
        entry(4, "needs_data", name="Alpha"),
    ]
    assert [e.business_id for e in pick_desk(es, 1)] == [3, 1, 4, 2]


def test_groups_from_outcomes():
    assert group_for("top", None) == "todo"
    assert group_for("needs_data", None) == "fix"
    assert group_for("top", "voicemail") == "follow"
    assert group_for("top", "call_back") == "follow"
    assert group_for("top", "spoke_interested") == "meeting"
    assert group_for("top", "not_interested") == "done"
    assert group_for("top", "do_not_contact") == "dnc"


def test_zero_counts_read_naturally(dialer_pack):
    f = facts(has_website=True, service_pages=0, blog_posts=1, word_count=900)
    s = standard(
        business_name="C",
        industry="Roofing",
        city="Dallas",
        lights=lights(content="red"),
        facts=f,
        pack=dialer_pack,
        light_order=ORDER,
    )
    assert "One thing I noticed: no service pages found." in s.say
