import json
import os

import pytest

from jobpilot import matching
from jobpilot.clearance import classify_line, clearance_requirement, satisfies
from jobpilot.config import Settings
from jobpilot.db import Tracker
from jobpilot.models import Job, MatchResult, Profile, Status

# (heading, line) from real postings -> strongest kind
CASES = [
    # must already hold one
    ("You might thrive in this role if you", "- Active TS/SCI clearance or equivalent", "active"),
    ("What We Require", "• TS/SCI Clearance", "active"),
    ("This career opportunity is a good match", "- Must have: Security Clearance", "active"),
    ("Must have:", "• At least an active secret clearance. This is a requirement and candidates will not be "
                   "considered who do not hold at least a secret clearance", "active"),
    ("Requirements", "• Clearance: Active Secret clearance required; TS/SCI strongly preferred.", "active"),
    ("Ideally you'd have:", "• Active Secret U.S. security clearance is required; Top Secret U.S. clearance is preferred", "active"),
    ("What We Require", "• Active Top Secret Clearance with eligibility and willingness to obtain SCI.", "active"),
    ("What We Require", "• Active U.S. DoD Top Secret, with eligibility and willingness to obtain a TS/SCI", "active"),
    ("What We Require", "• Active U.S. DoD Secret or Top Secret clearance and willingness to upgrade and maintain a higher level of access", "active"),
    ("Minimum qualifications", "• Active security clearance (TS/SCI required) with ability to discuss capabilities", "active"),
    ("YOU MIGHT THRIVE IN THIS ROLE IF YOU", "- Hold an active security clearance, preferably TS/SCI", "active"),
    ("You will:", "• Maintain a Top Secret security clearance", "active"),
    ("Required Experience:", "- Active Top Secret security clearance (mandatory)", "active"),
    # eligibility is enough
    ("What We Require", "• Active US Security clearance, or eligibility and willingness to obtain a US Security clearance", "obtainable"),
    ("What We Require", "• Eligibility and willingness to obtain a US Security clearance", "obtainable"),
    ("Required", "• An active TS/SCI clearance, or eligibility to obtain one.", "obtainable"),
    ("What we look for", "• US citizenship and ability to obtain and hold a security clearance", "obtainable"),
    ("Security Requirements", "Candidates must be eligible and willing to obtain and maintain a U.S. government security "
                              "clearance. An active clearance is not required at the time of hire.", "obtainable"),
    ("PLEASE NOTE:", "Due to federal contract requirements and client site access obligations, U.S. citizenship and "
                     "eligibility for a U.S. government secret clearance are required to access classified "
                     "information. Candidates with an active Secret or higher clearance are strongly encouraged to apply.",
     "obtainable"),
    ("What We Value", "• For USG: An active U.S. security clearance, or eligibility and willingness to obtain one, is required", "obtainable"),
    # a plus
    ("What We Value", "• Active clearance a plus, but not required", "preferred"),
    ("Nice-to-haves", "• Active security clearance.", "preferred"),
    ("Strong candidates may also have", "• Active Top Secret security clearance", "preferred"),
    ("What we look for", "• [Preferred] Active US security clearance (i.e. Top Secret, or TS/SCI)", "preferred"),
    ("You may be a good fit if you", "• Have worked on public sector, defense, or government cloud programs, or hold or "
                                     "are eligible for a US security clearance (preferred but not required)", "preferred"),
    ("You will thrive in this role if you:", "- Existing UK Developed Vetting (DV) clearance is strongly preferred", "preferred"),
    ("The Public Sector context", "Some UK assignments require BPSS screening and may require SC or DV clearance.", "preferred"),
    ("You may be a good fit if you have", "• Willingness to go through French security clearance (habilitation) "
                                          "should specific accounts require it", "preferred"),
    # not required / not about a person's clearance
    ("About the role", "This role involves regular travel to data center sites. No security clearance is required.", "none"),
    ("You may be a good fit if you have:", "Security clearance not required, but a plus", "none"),
    ("Key responsibilities", "Run trademark clearance for new model, product, and feature names", None),
    ("In this role, you will:", "- Partner with Legal to devise and execute regulatory clearance strategies.", None),
    ("Responsibilities", "- Coordinate rack elevations, floor layouts, service clearances, containment", None),
    ("We're seeking someone with experience in", "- Designing deal strategies, including familiarity with government "
                                                 "contracting, security clearances, and ITAR", None),
]


@pytest.mark.parametrize("heading,line,expected", CASES)
def test_real_clearance_lines(heading, line, expected):
    kind = clearance_requirement(f"{heading}\n{line}")[0]
    assert kind == expected, (line, classify_line(line, heading))


def test_level_and_satisfies():
    k, level, ev = clearance_requirement("Must haves:\n• An active TS/SCI clearance (Full Scope Polygraph is a nice to have)")
    assert (k, level) == ("active", "ts_sci") and "TS/SCI" in ev
    assert not satisfies("none", "secret") and not satisfies("secret", "ts_sci")
    assert satisfies("top_secret", "secret") and satisfies("ts_sci", "any")


def test_every_real_line_classifies_without_error():
    data = json.load(open(os.path.join(os.path.dirname(__file__), "fixtures", "real_clearance_lines.json")))
    for job in data:
        clearance_requirement("\n".join(f"{h['heading']}\n{h['line']}" for h in job["hits"]))


# ---------- matching ------------------------------------------------------------------
PROFILE = Profile(name="T", skills=["Python", "RAG", "LLM agents"])
OPENAI_GOV = ("About the role\nBuild with government customers. Python RAG LLM agents.\n"
              "You might thrive in this role if you\n- Active TS/SCI clearance or equivalent\n- Python")


def job(i, desc, company="OpenAI"):
    return Job(source="ashby", external_id=f"openai/{i}", company=company, title="Applied AI Architect",
               location="Washington, DC", url="u", ats="ashby", description=desc)


def settings():
    s = Settings(); s.targets.roles = ["Applied AI Architect"]
    return s


def test_free_check_drops_active_clearance_before_claude(tmp_path, monkeypatch):
    t = Tracker(tmp_path / "t.db")
    t.upsert_job(job(1, OPENAI_GOV))
    t.upsert_job(job(2, "Python RAG LLM agents.\nWhat We Require\n• Eligibility and willingness to obtain a US Security clearance"))
    scored = []
    monkeypatch.setattr(matching, "score_job", lambda j, p, s: scored.append(j.external_id) or matching.apply_preferences(
        MatchResult(score=85, matched_skills=[], missing_skills=[], seniority_fit="", rationale="",
                    location_fit="eligible", clearance="obtainable", clearance_level="Secret"), s.targets.preferences))
    matching.run_matching(settings(), t, PROFILE, log=lambda *_: None)
    assert scored == ["openai/2"]
    reason = next(e["detail"] for e in t.events("ashby:openai/1") if e["kind"] == "status:screened_out")
    assert reason.startswith("clearance: requires an active TS/SCI clearance")
    m = t.get_match("ashby:openai/2")
    assert t.get_job("ashby:openai/2")[1] == Status.SHORTLISTED
    assert any("eligibility to obtain a Secret clearance" in f for f in m.red_flags)


def test_holding_a_clearance_keeps_those_roles(tmp_path, monkeypatch):
    t = Tracker(tmp_path / "t.db")
    t.upsert_job(job(1, OPENAI_GOV))
    s = settings(); s.targets.clearance.held = "ts_sci"
    monkeypatch.setattr(matching, "score_job", lambda j, p, st: matching.apply_preferences(
        MatchResult(score=85, matched_skills=[], missing_skills=[], seniority_fit="", rationale="",
                    clearance="active", clearance_level="TS/SCI"), st.targets.preferences))
    matching.run_matching(s, t, PROFILE, log=lambda *_: None)
    assert t.get_job("ashby:openai/1")[1] == Status.SHORTLISTED


def test_claude_catches_wording_the_free_check_misses(tmp_path, monkeypatch):
    t = Tracker(tmp_path / "t.db")
    t.upsert_job(job(3, "Python RAG LLM agents. You'll be cleared into our classified program on day one."))
    seen = []

    def fake(model, system, user, schema, **kw):
        seen.append(user)
        return MatchResult(score=85, matched_skills=[], missing_skills=[], seniority_fit="", rationale="",
                           clearance="active", clearance_level="Top Secret")
    monkeypatch.setattr(matching.llm, "structured", fake)
    matching.run_matching(settings(), t, PROFILE, log=lambda *_: None)
    assert "<candidate_clearance>The candidate does not hold a security clearance." in seen[0]
    assert t.get_job("ashby:openai/3")[1] == Status.SCREENED_OUT


def test_recheck_removes_already_shortlisted_clearance_roles(tmp_path):
    t = Tracker(tmp_path / "t.db")
    t.upsert_job(job("db5a708d", OPENAI_GOV))
    t.set_status("ashby:openai/db5a708d", Status.SHORTLISTED)
    t.upsert_job(job("scored", "Python"))
    t.set_status("ashby:openai/scored", Status.SHORTLISTED)
    t.save_match("ashby:openai/scored", 0.5, MatchResult(score=80, matched_skills=[], missing_skills=[], seniority_fit="",
                 rationale="", clearance="active", clearance_level="Secret"))
    logs = []
    assert matching.recheck_tracked(settings(), t, log=logs.append) == 2
    assert not t.list_jobs([Status.SHORTLISTED])
    assert any("clearance" in l for l in logs)


def test_enforce_off(tmp_path):
    t = Tracker(tmp_path / "t.db")
    t.upsert_job(job(1, OPENAI_GOV)); t.set_status("ashby:openai/1", Status.SHORTLISTED)
    s = settings(); s.targets.clearance.enforce = False
    assert matching.recheck_tracked(s, t, log=lambda *_: None) == 0
