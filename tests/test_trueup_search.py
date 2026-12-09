"""TrueUp searches with a POST, not the URL: JobPilot types the term into its search box."""
import re

import pytest

from jobpilot.sources import browser_boards as bb


def test_split_search():
    assert bb.split_search("https://www.trueup.io/jobs#q=Forward%20Deployed%20Engineer") == \
        ("https://www.trueup.io/jobs", "Forward Deployed Engineer")
    assert bb.split_search("https://www.trueup.io/jobs#q=AI+Architect") == ("https://www.trueup.io/jobs", "AI Architect")
    assert bb.split_search("https://www.trueup.io/jobs") == ("https://www.trueup.io/jobs", "")
    assert bb.split_search("https://x.com/jobs#section") == ("https://x.com/jobs#section", "")


class FakeBox:
    def __init__(self, log): self.log = log
    @property
    def first(self): return self
    def wait_for(self, **kw): self.log.append("visible")
    def fill(self, v): self.log.append(("fill", v))
    def type(self, v, delay=0): self.log.append(("type", v))
    def press(self, k): self.log.append(("press", k))


class FakeExpect:
    def __init__(self, log): self.log = log
    def __enter__(self): self.log.append("expect POST"); return self
    def __exit__(self, *a): return False


class FakePage:
    url = "https://www.trueup.io/jobs"
    def __init__(self): self.log = []
    def goto(self, u, **kw): self.log.append(("goto", u))
    def locator(self, sel): self.log.append(("locator", sel)); return FakeBox(self.log)
    def expect_response(self, pred, timeout=0): return FakeExpect(self.log)
    def wait_for_timeout(self, ms): pass
    def inner_text(self, sel): return "jobs"
    def title(self): return "TrueUp"


def test_open_search_types_the_term_and_waits_for_the_post(monkeypatch):
    monkeypatch.setattr(bb, "is_challenge", lambda page: False)
    p = FakePage()
    bb.open_search(p, "https://www.trueup.io/jobs#q=Forward%20Deployed%20Engineer", bb.BOARDS["lennysjobs"], 5, print)
    assert p.log[0] == ("goto", "https://www.trueup.io/jobs")        # the fragment never goes to the server
    assert ("type", "Forward Deployed Engineer") in p.log
    assert p.log.index("expect POST") < p.log.index(("press", "Enter"))
    p2 = FakePage()
    bb.open_search(p2, "https://www.linkedin.com/jobs/search/?keywords=x", bb.BOARDS["linkedin"], 5, print)
    assert p2.log == [("goto", "https://www.linkedin.com/jobs/search/?keywords=x")]   # URL-searchable: no typing


@pytest.mark.parametrize("text,locked", [
    ("Principal Forward Deployed Engineer\nSign up for free to see the full job description and apply", True),
    ("Log in to view this job", True),
    ("About the role: build with customers. Apply at BetterUp", False),
])
def test_locked_details(text, locked):
    assert bool(bb.BOARDS["lennysjobs"].details_locked.search(text)) is locked


def test_search_places():
    u = "https://www.trueup.io/jobs#q=Forward%20Deployed%20Engineer&loc=Washington%2C%20DC%7CRemote"
    assert bb.split_search(u) == ("https://www.trueup.io/jobs", "Forward Deployed Engineer")
    assert bb.search_places(u) == ["Washington, DC", "Remote"]
    assert bb.search_places("https://www.trueup.io/jobs#q=x") == []


class Opt:
    """A row of the Location list. With checked=None it has no checkbox; else a checkbox in that state."""
    def __init__(self, text, log, checked=False): self.text, self.log, self.checked = text, log, checked
    def inner_text(self): return self.text
    def click(self): self.log.append(("pick", self.text))
    def locator(self, sel): return CB(self)


class CB:
    def __init__(self, row): self.row = row
    @property
    def first(self): return self
    def count(self): return 0 if self.row.checked is None else 1
    def get_attribute(self, name):
        return {"aria-checked": "true" if self.row.checked else "false", "role": "checkbox"}.get(name)
    def is_checked(self): return bool(self.row.checked)
    def click(self): self.row.log.append(("pick", self.row.text)); self.row.log.append(("tick", self.row.text))


class Opts:
    def __init__(self, items): self.items = items
    def count(self): return len(self.items)
    def nth(self, i): return self.items[i]


class Pop:
    def __init__(self, page): self.page = page
    @property
    def last(self): return self
    @property
    def first(self): return self
    def wait_for(self, **kw): pass
    def locator(self, sel):
        if sel == "input":
            return self
        return Opts([Opt(t, self.page.log) for t in self.page.options[self.page.typed]])
    def fill(self, v): pass
    def type(self, v, delay=0): self.page.typed = v; self.page.log.append(("type", v))


class Btn(Pop):
    def click(self): self.page.log.append("open Location")


class LocPage:
    def __init__(self, options):
        self.options, self.typed, self.log = options, "", []
        self.keyboard = self
    def press(self, k): self.log.append(k)
    def locator(self, sel): return Btn(self) if "popover-trigger" in sel else Pop(self)
    def wait_for_timeout(self, ms): pass
    def expect_response(self, pred, timeout=0): return FakeExpect(self.log)


def test_set_location_filter_picks_matching_options():
    p = LocPage({"Washington": ["Washington (state), US", "Washington, DC, US"], "Remote": ["Remote, Canada", "Remote, US"]})
    picked = bb.set_location_filter(p, bb.BOARDS["lennysjobs"], ["Washington, DC", "Remote"])
    assert picked == ["Washington, DC", "Remote"]
    assert ("pick", "Washington, DC, US") in p.log                 # not Washington state
    assert ("pick", "Remote, US") in p.log and ("pick", "Remote, Canada") not in p.log
    p2 = LocPage({"Remote": ["Remote, Canada", "Remote, Europe"]})
    with pytest.raises(bb.FilterNotSet):                           # no US remote option: don't pick a foreign one
        bb.set_location_filter(p2, bb.BOARDS["lennysjobs"], ["Remote"])


def test_set_location_filter_reports_when_no_option_matches():
    p = LocPage({"Washington": ["Seattle, WA"]})
    with pytest.raises(bb.FilterNotSet):
        bb.set_location_filter(p, bb.BOARDS["lennysjobs"], ["Washington, DC"])


def test_picks_trueups_washington_dc_option():
    p = LocPage({"Washington D.C.": ["Washington", "Washington D.C.", "Washington D.C. Metro"]})
    assert bb.set_location_filter(p, bb.BOARDS["lennysjobs"], ["Washington D.C."]) == ["Washington D.C."]
    assert ("pick", "Washington D.C.") in p.log                     # the exact option first
    p2 = LocPage({"Washington": ["Washington (state)", "Washington D.C."]})
    bb.set_location_filter(p2, bb.BOARDS["lennysjobs"], ["Washington, DC"])   # comma/no-dots spelling still matches
    assert ("pick", "Washington D.C.") in p2.log


def test_ticks_the_checkbox_and_leaves_ticked_ones_alone():
    p = LocPage({"Washington D.C.": ["Washington D.C."]})
    bb.set_location_filter(p, bb.BOARDS["lennysjobs"], ["Washington D.C."])
    assert ("tick", "Washington D.C.") in p.log                     # the checkbox, not the row text

    class Ticked(LocPage):
        def locator(self, sel):
            loc = super().locator(sel)
            return loc
    p2 = LocPage({"Washington D.C.": []})
    p2.options = {"Washington D.C.": ["Washington D.C."]}
    real = Pop.locator
    def pre_ticked(self, sel):
        if sel == "input":
            return self
        return Opts([Opt(t, self.page.log, checked=True) for t in self.page.options[self.page.typed]])
    Pop.locator = pre_ticked
    try:
        assert bb.set_location_filter(p2, bb.BOARDS["lennysjobs"], ["Washington D.C."]) == ["Washington D.C."]
    finally:
        Pop.locator = real
    assert not any(isinstance(x, tuple) and x[0] in ("tick", "pick") for x in p2.log)   # already ticked: untouched
