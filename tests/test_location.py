import json
import os

import pytest

from jobpilot import matching
from jobpilot.config import Settings
from jobpilot.db import Tracker
from jobpilot.location import location_verdict
from jobpilot.models import Job, MatchResult, Profile, Status

# Real location strings from the tracker (location, ATS remote flag) -> expected verdict.
CASES = [
    # in the area
    ("Washington, D.C.", 0, "ok"), ("Washington DC", 1, "ok"), ("McLean, Virginia", 0, "ok"),
    ("Maryland; Virginia; Washington, D.C.", 0, "ok"),
    ("San Francisco, CA | New York City, NY | Washington, DC", 0, "ok"),
    ("Washington, DC; New York; San Francisco (25% in office, 25-50% travel)", None, "ok"),
    ("United States - Remote (Washington, DC listed)", None, "ok"),
    ("Remote - Washington D.C.", 1, "ok"), ("Remote - Virginia; Remote - Washington D.C.", 1, "ok"),
    ("Remote - California; Remote - Virginia; Remote - Washington D.C.", 1, "ok"),
    ("Bellevue, Washington; Boston, Massachusetts; Chicago, Illinois; Denver, Colorado; Seattle, Washington; Washington, D.C.", 0, "ok"),
    ("US-VA-Reston", None, "ok"), ("Reston", None, "ok"), ("Arlington, VA", 0, "ok"),
    # US remote
    ("US - Remote", 1, "ok"), ("Remote - US", 1, "ok"), ("Remote (US)", 1, "ok"),
    ("Remote-Friendly, United States", 1, "ok"), ("United States - Remote", 1, "ok"),
    ("London, UK; Ontario, CAN; Remote-Friendly, United States; San Francisco, CA", 1, "ok"),
    ("Austin, TX | Remote-Friendly, United States", 1, "ok"), ("North America", 1, "ok"),
    # Claude decides
    ("United States", 0, "unclear"), ("Remote", 1, "unclear"), ("Remote (travel)", None, "unclear"),
    ("Remote-Friendly (Travel Required) | San Francisco, CA", 1, "unclear"),
    ("Northeast - United States", 0, "unclear"), ("Virginia", 0, "unclear"), ("3 Locations", None, "unclear"),
    ("", None, "unclear"),
    # out
    ("San Francisco", 1, "no"), ("New York, NY (HQ)", 1, "no"), ("New York, NY (25% in office)", None, "no"),
    ("Mountain View, California; San Francisco, California", 0, "no"),
    ("Bellevue, Washington; Seattle, Washington", 0, "no"), ("Remote - Washington", 1, "no"),
    ("San Francisco, California; United States", 0, "no"),
    ("New York City, United States of America", None, "no"),
    ("Remote - California", 1, "no"), ("Remote - Texas", 1, "no"), ("Remote - Georgia", 1, "no"),
    ("Remote - Austin; Remote - CA; Remote - Chicago; Remote - Dallas; Remote - Houston; Remote - Seattle", 1, "no"),
    ("West Coast - United States", 0, "no"), ("Central - United States", 0, "no"),
    ("Canada - Remote", 1, "no"), ("Remote (Canada)", 1, "no"), ("Ontario - Remote", 1, "no"),
    ("Remote-Friendly (Travel Required) | Canada", 1, "no"), ("Bangalore - Remote", 1, "no"),
    ("Sydney, Australia | Remote-Friendly, Australia", 1, "no"), ("Europe", 1, "no"), ("UAE - Remote", 1, "no"),
    ("London, United Kingdom", 0, "no"), ("Singapore", 0, "no"), ("Munich", 0, "no"), ("Sydney", 1, "no"),
    ("Toronto, ON", 0, "no"), ("Zürich, CH", 0, "no"), ("Rehovot,ISR", None, "no"),
    ("Ho Chi Minh City, Viet Nam / Palo Alto, CA", None, "no"),
    ("Norfolk, VA", 0, "no"), ("Laurel, MD", 0, "no"), ("Vienna, Austria", 0, "no"), ("Arlington, TX", 0, "no"),
    ("Virginia Beach, VA", 0, "no"), ("Charleston, West Virginia", 0, "no"),
]


@pytest.mark.parametrize("loc,remote,expected", CASES)
def test_verdicts_on_real_locations(loc, remote, expected):
    v, why = location_verdict(loc, remote)
    assert v == expected, (loc, v, why)


def test_every_real_location_string_is_handled():
    rows = json.load(open(os.path.join(os.path.dirname(__file__), "fixtures", "real_locations.json")))
    for loc, remote, _ in rows:
        v, why = location_verdict(loc, remote)
        assert v in ("ok", "no", "unclear") and why
        if v == "ok" and "remote" not in why.lower():
            assert "Washington, DC" in why or "VA" in why or "Virginia" in why, (loc, why)


def test_posting_text_rescues_office_listed_remote_roles():
    assert location_verdict("San Francisco", True, description="This role can be fully remote in the US.")[0] == "unclear"
    assert location_verdict("New York, NY", False, description="Remote within the United States is fine.")[0] == "unclear"
    assert location_verdict("New York, NY (HQ)", True, description="We work in person in NYC.")[0] == "no"
    assert location_verdict("London, UK", True, description="Fully remote")[0] == "no"   # foreign stays out


def test_custom_areas_and_no_remote():
    assert location_verdict("Laurel, MD", 0, onsite_areas=["Washington, DC", "Laurel, MD"])[0] == "ok"
    assert location_verdict("US - Remote", 1, allow_us_remote=False)[0] == "no"


def test_old_locations_setting_merges_into_onsite_areas():
    s = Settings.model_validate({"targets": {"locations": ["Remote", "Washington, DC", "Bethesda, MD"]}})
    areas = s.targets.location.onsite_areas
    assert "Bethesda, MD" in areas and "Remote" not in areas and areas.count("Washington, DC") == 1


# ---------- matching ------------------------------------------------------------------
PROFILE = Profile(name="T", skills=["Python", "RAG", "LLM agents"])


def mkjob(i, company="Acme AI", location="Washington, DC", remote=None, description="Python RAG LLM agents"):
    return Job(source="manual", external_id=str(i), company=company, title="Applied AI Architect",
               location=location, remote=remote, url="u", description=description)


def settings():
    s = Settings()
    s.targets.roles = ["Applied AI Architect"]
    s.targets.exclude_companies = ["palantir"]
    return s


def test_prefilter_drops_out_of_area_before_claude(tmp_path, monkeypatch):
    t = Tracker(tmp_path / "t.db")
    for i, loc in enumerate(["San Francisco, CA", "London, UK", "Washington, DC", "United States", "Remote - US"]):
        t.upsert_job(mkjob(i, location=loc))
    scored = []
    monkeypatch.setattr(matching, "score_job", lambda j, p, s: scored.append(j.location) or matching.apply_preferences(
        MatchResult(score=85, matched_skills=[], missing_skills=[], seniority_fit="ok", rationale="",
                    location_fit="eligible"), s.targets.preferences))
    logs = []
    c = matching.run_matching(settings(), t, PROFILE, log=logs.append)
    assert sorted(scored) == ["Remote - US", "United States", "Washington, DC"]
    assert c["location_out"] == 2
    assert any("(2 for location)" in l and "3 need Claude" in l for l in logs)
    out = {r["location"] for r in t.list_jobs([Status.SCREENED_OUT])}
    assert out == {"San Francisco, CA", "London, UK"}


def test_claude_location_fit_decides_unclear_jobs(tmp_path, monkeypatch):
    t = Tracker(tmp_path / "t.db")
    for i in range(3):
        t.upsert_job(mkjob(i, company=f"Co{i}", location="United States"))
    fits = {"Co0": ("eligible", "remote, US"), "Co1": ("ineligible", "hybrid 3 days in NYC"),
            "Co2": ("unclear", "not stated")}
    seen_prompts = []

    def fake_structured(model, system, user, schema, **kw):
        seen_prompts.append(user)
        co = next(c for c in fits if f"company='{c}'" in user)
        return MatchResult(score=85, matched_skills=[], missing_skills=[], seniority_fit="ok", rationale="",
                           location_fit=fits[co][0], location_note=fits[co][1])
    monkeypatch.setattr(matching.llm, "structured", fake_structured)
    c = matching.run_matching(settings(), t, PROFILE, log=lambda *_: None)
    assert "<candidate_location>" in seen_prompts[0] and "Washington, DC" in seen_prompts[0]
    short = {r["company"] for r in t.list_jobs([Status.SHORTLISTED])}
    assert short == {"Co0", "Co2"}
    assert any("hybrid 3 days in NYC" in e["detail"] for e in t.events() if e["detail"])
    m2 = t.get_match(next(r["key"] for r in t.list_jobs([Status.SHORTLISTED]) if r["company"] == "Co2"))
    assert any("Location unclear" in f for f in m2.red_flags)

    s = settings(); s.targets.location.keep_unclear = False         # stricter: drop unclear too
    t.upsert_job(mkjob(9, company="Co2b", location="United States"))
    fits["Co2b"] = ("unclear", "not stated")
    matching.run_matching(s, t, PROFILE, log=lambda *_: None)
    assert "Co2b" not in {r["company"] for r in t.list_jobs([Status.SHORTLISTED])}


def test_recheck_cleans_existing_shortlist(tmp_path):
    t = Tracker(tmp_path / "t.db")
    rows = [("sf", "Acme AI", "San Francisco, CA"), ("dc", "Acme AI", "Washington, D.C."),
            ("pal", "Palantir", "Washington, D.C."), ("nyc_llm", "Beta", "United States"),
            ("tail", "Perplexity", "San Francisco")]
    for key, co, loc in rows:
        t.upsert_job(mkjob(key, company=co, location=loc))
        t.set_status(f"manual:{key}", Status.SHORTLISTED)
    t.save_match("manual:nyc_llm", 0.5, MatchResult(score=80, matched_skills=[], missing_skills=[], seniority_fit="",
                 rationale="", location_fit="ineligible", location_note="on-site in NYC"))
    t.set_status("manual:tail", Status.TAILORED)
    logs = []
    n = matching.recheck_tracked(settings(), t, log=logs.append)
    assert n == 3
    assert {r["external_id"] for r in t.list_jobs([Status.SHORTLISTED])} == {"dc"}
    assert t.get_job("manual:tail")[1] == Status.TAILORED                  # in-progress work untouched...
    assert any("Perplexity" in l and "in progress but doesn't fit" in l for l in logs)   # ...but reported
    reasons = " ".join(e["detail"] or "" for e in t.events())
    assert "excluded company: Palantir" in reasons and "on-site in NYC" in reasons


def test_enforce_off_keeps_everything(tmp_path):
    t = Tracker(tmp_path / "t.db")
    t.upsert_job(mkjob(1, location="San Francisco, CA"))
    t.set_status("manual:1", Status.SHORTLISTED)
    s = settings(); s.targets.location.enforce = False
    assert matching.recheck_tracked(s, t, log=lambda *_: None) == 0


def test_limit_zero_still_runs_free_checks_and_counts_honestly(tmp_path, monkeypatch):
    from jobpilot.cli import match_summary
    t = Tracker(tmp_path / "t.db")
    locs = ["San Francisco, CA"] * 6 + ["London, UK"] * 2 + ["Washington, DC", "United States"]
    for i, loc in enumerate(locs):
        t.upsert_job(mkjob(i, location=loc))
    t.upsert_job(mkjob("old", location="New York, NY"))
    t.set_status("manual:old", Status.SHORTLISTED)
    monkeypatch.setattr(matching, "score_job", lambda *a: (_ for _ in ()).throw(AssertionError("called Claude")))
    logs = []
    c = matching.run_matching(settings(), t, PROFILE, limit=0, log=logs.append)
    assert c["rechecked_out"] == 1 and c["screened_out"] == 8 and c["location_out"] == 8
    assert c["scored"] == 0 and c["remaining"] == 2               # only DC + "United States" need Claude
    assert any("8 of 10 unscored jobs dropped without Claude" in l and "2 need Claude" in l for l in logs)
    assert match_summary(c) == ("Removed 1 from the shortlist, dropped 8 unscored jobs (8 for location), "
                                "scored 0 with Claude, shortlisted 0, 2 still need Claude")


def test_ineligible_reading_cannot_hide_a_job_listed_in_your_area(tmp_path, monkeypatch):
    t = Tracker(tmp_path / "t.db")
    t.upsert_job(mkjob("dc", company="InArea", location="Washington, DC"))
    t.upsert_job(mkjob("us", company="NotListed", location="United States"))
    monkeypatch.setattr(matching.llm, "structured", lambda *a, **k: MatchResult(
        score=85, matched_skills=[], missing_skills=[], seniority_fit="ok", rationale="",
        location_fit="ineligible", location_note="hybrid"))
    for _ in range(2):                                  # the second pass rechecks the saved shortlist
        matching.run_matching(settings(), t, PROFILE, log=lambda *_: None)
        short = t.list_jobs([Status.SHORTLISTED])
        assert {r["company"] for r in short} == {"InArea"}
    assert sum("Check location" in f for f in t.get_match(short[0]["key"]).red_flags) == 1
