"""Location eligibility: can the candidate take this job from where they are?

Rule (set `targets.location` in config.yaml):
  - on-site or hybrid only in the listed areas (`onsite_areas`, e.g. "Austin, TX", "Round Rock, TX"), or
  - remote anywhere in the US (`allow_us_remote`), or remote scoped to your own state(s). Your states come from
    the areas you list ("Austin, TX" -> TX), or from `home_states`.

`location_verdict` reads the job's location text (and the ATS "remote" flag) and returns
  ("ok" | "no" | "unclear", reason).
"no" is decided here, for free, before any Claude call. "unclear" goes to Claude, which reads the posting
and returns location_fit. Pure standard library so it can run anywhere.
"""
from __future__ import annotations

import re
from functools import lru_cache

DEFAULT_ONSITE_AREAS: list[str] = []          # set yours in config.yaml: targets.location.onsite_areas

# A worked example (Washington, DC and nearby Northern Virginia), used in the docs and tests.
EXAMPLE_DC_AREAS = [
    "Washington, DC", "Arlington, VA", "Alexandria, VA", "Falls Church, VA", "McLean, VA", "Tysons, VA",
    "Vienna, VA", "Fairfax, VA", "Reston, VA", "Herndon, VA", "Chantilly, VA", "Dulles, VA", "Sterling, VA",
    "Ashburn, VA", "Leesburg, VA", "Springfield, VA", "Centreville, VA", "Manassas, VA", "Northern Virginia",
]

# Town names that are unambiguous on their own, so "Reston" alone counts when "Reston, VA" is one of your
# areas. For your own towns, list them without a state too (e.g. "Round Rock") to match them alone.
_UNAMBIGUOUS = {"reston", "herndon", "ashburn", "tysons", "tysons corner", "chantilly", "dulles", "mclean",
                "centreville", "northern virginia", "crystal city", "rosslyn", "ballston"}

DC_RE = re.compile(r"\bWashington\W{0,3}D\.?\s?C\b|\bDistrict of Columbia\b|(?<![A-Za-z])D\.?C(?![A-Za-z])", re.I)
VA_STATE_RE = re.compile(r"(?<!West )\bVirginia\b(?!\s+Beach)|(?<![A-Za-z])VA(?![A-Za-z])")

REMOTE_RE = re.compile(r"\bremote(?:[- ]friendly|[- ]first|[- ]eligible)?\b|\banywhere\b|work from home|\bWFH\b|"
                       r"\bdistributed\b|\btelecommut\w*|\bvirtual\b", re.I)
_FILLER_RE = re.compile(r"\b(?:travel(?:[- ]required)?|required|friendly|first|only|based|eligible|option(?:al)?|"
                        r"ok|position|role|with|w|in|within|from|the|and|hq|office|headquarters|"
                        r"\d+%?|days?|week|per|travel)\b", re.I)

US_COUNTRY_CS = re.compile(r"(?<![A-Za-z])(?:US|USA|U\.S\.A?\.?)(?![A-Za-z])")
US_COUNTRY_CI = re.compile(r"\b(?:United States(?: of America)?|North America|Americas|Nationwide|US-wide)\b", re.I)

# US regions as postings use them -> (states, tight). A region holding one of your states is "ok" when it's
# tight (Mid-Atlantic, New England...) and "unclear" when it's broad (East Coast, South...); otherwise "no".
_EAST = "ME NH VT MA RI CT NY NJ PA DE MD DC VA NC SC GA FL"
_REGIONS = {
    "mid-atlantic": ("NY NJ PA DE MD DC VA WV", True), "mid atlantic": ("NY NJ PA DE MD DC VA WV", True),
    "dmv": ("DC MD VA", True), "tri-state": ("NY NJ CT", True), "new england": ("ME NH VT MA RI CT", True),
    "pacific northwest": ("WA OR ID", True), "bay area": ("CA", True),
    "east coast": (_EAST, False), "eastern": (_EAST, False),
    "northeast": ("ME NH VT MA RI CT NY NJ PA DE MD DC", False),
    "southeast": ("VA NC SC GA FL AL MS TN KY WV", False),
    "south": ("TX OK AR LA MS AL TN KY WV VA NC SC GA FL MD DE DC", False),
    "west coast": ("CA OR WA AK HI", False), "northwest": ("WA OR ID MT WY", False),
    "midwest": ("OH IN IL MI WI MN IA MO ND SD NE KS", False),
    "central": ("ND SD NE KS MN IA MO WI IL IN MI OH OK TX", False),
    "southwest": ("AZ NM TX OK NV", False), "mountain": ("MT ID WY CO UT NV AZ NM", False),
    "west": ("CA OR WA AK HI MT ID WY CO UT NV AZ NM", False),
}
US_REGIONS = {k: set(v[0].split()) for k, v in _REGIONS.items()}
_REGION_RE = re.compile(r"\b(" + "|".join(sorted(map(re.escape, US_REGIONS), key=len, reverse=True)) + r")\b", re.I)


def region_verdict(region: str, home: frozenset[str]) -> str:
    states, tight = _REGIONS[region.lower()]
    if not home:
        return "unclear"
    if home & set(states.split()):
        return "ok" if tight else "unclear"
    return "no"

US_STATES = [
    "Alabama", "Alaska", "Arizona", "Arkansas", "California", "Colorado", "Connecticut", "Delaware", "Florida",
    "Georgia", "Hawaii", "Idaho", "Illinois", "Indiana", "Iowa", "Kansas", "Kentucky", "Louisiana", "Maine",
    "Maryland", "Massachusetts", "Michigan", "Minnesota", "Mississippi", "Missouri", "Montana", "Nebraska",
    "Nevada", "New Hampshire", "New Jersey", "New Mexico", "New York", "North Carolina", "North Dakota", "Ohio",
    "Oklahoma", "Oregon", "Pennsylvania", "Rhode Island", "South Carolina", "South Dakota", "Tennessee", "Texas",
    "Utah", "Vermont", "Virginia", "Washington", "West Virginia", "Wisconsin", "Wyoming",
]
US_STATE_ABBR = ("AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY "
                 "NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY").split()
assert len(US_STATE_ABBR) == len(US_STATES) == 50
US_CITIES = [
    "New York City", "NYC", "New York", "San Francisco", "Bay Area", "SF", "Los Angeles", "LA", "San Diego",
    "San Jose", "Santa Clara", "Sunnyvale", "Mountain View", "Palo Alto", "Menlo Park", "Redwood City", "Oakland",
    "Berkeley", "Seattle", "Bellevue", "Redmond", "Kirkland", "Portland", "Austin", "Dallas", "Houston", "Plano",
    "San Antonio", "Chicago", "Boston", "Cambridge", "Denver", "Boulder", "Colorado Springs", "Atlanta", "Miami",
    "Philadelphia", "Pittsburgh", "Phoenix", "Salt Lake City", "Detroit", "Minneapolis", "Nashville", "Raleigh",
    "Durham", "Charlotte", "St. Louis", "Kansas City", "Omaha", "Honolulu", "Columbus", "Baltimore", "Laurel",
    "Columbia", "Norfolk", "Richmond", "Tampa", "Orlando", "Las Vegas", "Irvine",
]
STATE_ABBR = dict(zip((n.lower() for n in US_STATES), US_STATE_ABBR)) | {"district of columbia": "DC"}
ABBR_STATE = {v: k.title() for k, v in STATE_ABBR.items()} | {"DC": "Washington, DC"}


def _state_of(text: str) -> str | None:
    """'VA', 'Virginia', 'Washington, DC' -> 'VA' / 'VA' / 'DC'."""
    t = text.strip(" .").lower()
    if DC_RE.fullmatch(text.strip()) or re.fullmatch(r"washington\W{0,3}d\.?\s?c\.?", t):
        return "DC"
    if t.upper() in ABBR_STATE:
        return t.upper()
    return STATE_ABBR.get(t)


@lru_cache(maxsize=32)
def home_states(areas: tuple[str, ...], extra: tuple[str, ...] = ()) -> frozenset[str]:
    """The states your areas are in ('Reston, VA' -> VA, 'Washington, DC' -> DC, 'Northern Virginia' -> VA)."""
    out = {s for s in (_state_of(x) for x in extra) if s}
    for a in areas:
        if DC_RE.search(a):
            out.add("DC")
            continue
        m = re.search(r",\s*([A-Za-z .]+)$", a)
        st = _state_of(m.group(1)) if m else None
        if not st:
            st = next((ab for name, ab in STATE_ABBR.items() if re.search(rf"\b{name}\b", a, re.I)), None)
        if st:
            out.add(st)
    return frozenset(out)


def _home_re(home: frozenset[str]) -> re.Pattern | None:
    alts = []
    for ab in sorted(home):
        if ab == "DC":
            alts.append(DC_RE.pattern)
            continue
        name = ABBR_STATE[ab]
        guard = r"(?!\W{0,3}D\.?\s?C\b)" if ab == "WA" else ""      # Washington state, not DC
        alts += [rf"(?<!West )\b{re.escape(name)}\b{guard}(?!\s+Beach)" if ab == "VA" else rf"\b{re.escape(name)}\b{guard}",
                 rf"(?-i:(?<![A-Za-z]){ab}(?![A-Za-z]))"]
    return re.compile("|".join(alts), re.I) if alts else None


US_STATE_RE = re.compile(r"\b(?:" + "|".join(map(re.escape, US_STATES)) + r")\b(?!\W{0,3}D\.?\s?C\b)", re.I)
US_ABBR_RE = re.compile(r"(?<![A-Za-z])(?:" + "|".join(US_STATE_ABBR) + r")(?![A-Za-z])")
US_CITY_RE = re.compile(r"\b(?:" + "|".join(map(re.escape, US_CITIES)) + r")\b", re.I)

FOREIGN = [
    # regions / countries
    "EMEA", "APAC", "LATAM", "Latin America", "Europe", "European Union", "Middle East", "Asia", "Africa",
    "Oceania", "Canada", "Mexico", "Brazil", "Argentina", "Chile", "Colombia", "Peru", "Costa Rica",
    "United Kingdom", "UK", "England", "Scotland", "Ireland", "Germany", "France", "Spain", "Portugal", "Italy",
    "Netherlands", "Belgium", "Switzerland", "Austria", "Sweden", "Norway", "Denmark", "Finland", "Poland",
    "Czech", "Romania", "Hungary", "Greece", "Serbia", "Lithuania", "Latvia", "Estonia", "Ukraine", "Turkey",
    "Israel", "UAE", "United Arab Emirates", "Saudi Arabia", "Qatar", "Kuwait", "Bahrain", "Egypt", "Nigeria",
    "Kenya", "South Africa", "India", "Pakistan", "Bangladesh", "Sri Lanka", "Singapore", "Japan", "Korea",
    "South Korea", "China", "Hong Kong", "Taiwan", "Vietnam", "Viet Nam", "Philippines", "Indonesia",
    "Malaysia", "Thailand", "Australia", "New Zealand",
    # ISO-ish codes seen in ATS data
    "CAN", "IND", "ISR", "BRA", "MEX", "GBR", "DEU", "FRA", "IRL", "CH", "IE", "MX",
    # provinces / Länder
    "Ontario", "Quebec", "British Columbia", "Alberta", "Nova Scotia", "Queensland", "New South Wales",
    "Victoria, Australia", "Western Australia", "Australian Capital Territory", "Bavaria", "Hesse",
    "Baden-Württemberg", "Karnataka", "Haryana", "Maharashtra", "Telangana",
    # cities
    "London", "Dublin", "Paris", "Berlin", "Munich", "Hamburg", "Frankfurt", "Amsterdam", "Madrid", "Barcelona",
    "Lisbon", "Milan", "Rome", "Zurich", "Zürich", "Geneva", "Stockholm", "Copenhagen", "Aarhus", "Oslo",
    "Helsinki", "Warsaw", "Krakow", "Kraków", "Prague", "Bucharest", "Budapest", "Belgrade", "Vilnius", "Riga",
    "Tallinn", "Kyiv", "Istanbul", "Tel Aviv", "Herzliya", "Rehovot", "Haifa", "Dubai", "Abu Dhabi", "Doha",
    "Riyadh", "Kuwait City", "Cairo", "Lagos", "Nairobi", "Cape Town", "Johannesburg", "Bengaluru", "Bangalore",
    "Mumbai", "Delhi", "New Delhi", "Gurugram", "Gurgaon", "Noida", "Hyderabad", "Pune", "Chennai", "Kolkata",
    "Singapore", "Tokyo", "Osaka", "Seoul", "Shanghai", "Beijing", "Shenzhen", "Taipei", "Ho Chi Minh",
    "Hanoi", "Manila", "Jakarta", "Kuala Lumpur", "Bangkok", "Sydney", "Melbourne", "Brisbane", "Perth",
    "Canberra", "Auckland", "Wellington", "Toronto", "Vancouver", "Montreal", "Montréal", "Ottawa", "Calgary",
    "Edmonton", "Waterloo", "Halifax", "Winnipeg", "São Paulo", "Sao Paulo", "Rio de Janeiro", "Mexico City",
    "Guadalajara", "Buenos Aires", "Bogotá", "Bogota", "Medellín", "Santiago", "Lima", "Heredia", "San José, Costa Rica",
]
_FOREIGN_CS = {"UK", "CAN", "IND", "ISR", "BRA", "MEX", "GBR", "DEU", "FRA", "IRL", "CH", "IE", "MX", "UAE",
               "EMEA", "APAC", "LATAM"}
FOREIGN_CS_RE = re.compile(r"(?<![A-Za-z])(?:" + "|".join(sorted(_FOREIGN_CS, key=len, reverse=True)) + r")(?![A-Za-z])")
FOREIGN_CI_RE = re.compile(r"\b(?:" + "|".join(sorted((re.escape(f) for f in FOREIGN if f not in _FOREIGN_CS),
                                                      key=len, reverse=True)) + r")\b", re.I)

VAGUE_RE = re.compile(r"\b\d+\s+locations?\b|\bmultiple locations?\b|\bvarious\b|\bseveral locations\b|"
                      r"\bflexible\b|\bTBD\b|to be determined|\bany location\b", re.I)
_SPLIT_RE = re.compile(r"\s*(?:;|\||/|\n|\bor\b)\s*", re.I)


# ---------------------------------------------------------------- area patterns
@lru_cache(maxsize=32)
def _area_patterns(areas: tuple[str, ...]) -> list[tuple[re.Pattern, str]]:
    pats: list[tuple[re.Pattern, str]] = []
    for a in areas:
        a = a.strip()
        if not a:
            continue
        if DC_RE.fullmatch(a) or re.fullmatch(r"Washington\W{0,3}D\.?\s?C\.?", a, re.I):
            pats.append((DC_RE, "Washington, DC"))
            continue
        m = re.fullmatch(r"(.+?)\s*,\s*([A-Za-z .]+)", a)
        town, state = (m.group(1), m.group(2)) if m else (a, "")
        t = re.escape(town).replace(r"\ ", r"\s+")
        if state:
            ab = _state_of(state)
            st = (r"(?:DC|D\.C\.)" if ab == "DC" else rf"(?:{ab}|{re.escape(ABBR_STATE[ab])})" if ab
                  else re.escape(state))
            pats.append((re.compile(rf"\b{t}\b\W{{0,4}}{st}(?![A-Za-z])", re.I), a))
            pats.append((re.compile(rf"(?<![A-Za-z]){st}\W{{1,4}}{t}\b", re.I), a))   # "US-VA-Reston"
        if not state or town.lower() in _UNAMBIGUOUS:
            pats.append((re.compile(rf"\b{t}\b", re.I), a))
    return pats


def _area_hit(text: str, areas: tuple[str, ...]) -> str | None:
    for rx, name in _area_patterns(areas):
        if rx.search(text):
            return name
    return None


def _clean_scope(seg: str) -> str:
    s = REMOTE_RE.sub(" ", seg)
    s = re.sub(r"[()\[\],:–—-]+", " ", s)
    s = _FILLER_RE.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip(" .")


def _strip_us(s: str) -> str:
    s = US_COUNTRY_CI.sub(" ", s)
    s = US_COUNTRY_CS.sub(" ", s)
    return re.sub(r"[\s,.\-–()]+", " ", s).strip()


def _foreign(s: str) -> str | None:
    m = FOREIGN_CS_RE.search(s) or FOREIGN_CI_RE.search(s)
    return m.group(0) if m else None


def _us_place(s: str) -> str | None:
    m = US_STATE_RE.search(s) or US_CITY_RE.search(s) or US_ABBR_RE.search(s)
    return m.group(0) if m else None


# Phrases in a posting that make an office-listed role worth a closer look.
DESC_REMOTE_RE = re.compile(
    r"\b(?:fully|100%)\s+remote\b|\bremote[- ](?:first|friendly|eligible|ok|okay)\b|\bopen to remote\b|"
    r"\bremote (?:work )?(?:is )?(?:possible|available|an option|considered)\b|"
    r"\bremote (?:within|in|across|from anywhere in) (?:the )?(?:US|U\.S\.|United States)\b|"
    r"\bwork (?:remotely|from anywhere)\b|\b(?:this|the) (?:role|position) (?:is|can be) (?:fully )?remote\b|"
    r"\bcan be (?:done )?remote(?:ly)?\b|\bremote,? (?:US|USA|United States)\b|\bor remote\b", re.I)


# ---------------------------------------------------------------- segment rules
# Each returns (verdict, reason, kind). kind lets the combiner tell a qualifier ("United States" next to
# a list of cities) from a real constraint.
def _remote_segment(seg: str, allow_us_remote: bool, home: frozenset[str] = frozenset()) -> tuple[str, str, str]:
    scope = _clean_scope(seg)
    hr = _home_re(home)
    if hr and hr.search(scope):
        return "ok", f"remote within {hr.search(scope).group(0)}", "ok"
    f = _foreign(scope)
    if f:
        return "no", f"remote outside the US ({f})", "foreign"
    if (US_COUNTRY_CI.search(scope) or US_COUNTRY_CS.search(scope)) and not _strip_us(scope):
        return (("ok", "US remote", "ok") if allow_us_remote else ("no", "US remote not allowed", "place"))
    r = _REGION_RE.search(scope)
    if r:
        return region_verdict(r.group(1), home), f"remote in US {r.group(1)} region", "region"
    p = _us_place(scope)
    if p:
        return "no", f"remote only in {p}", "place"
    if not scope:
        return "unclear", "remote, country not stated", "remote_unscoped"
    return "unclear", f"remote ({scope[:40]})", "unknown"


def _onsite_segment(seg: str, home: frozenset[str] = frozenset()) -> tuple[str, str, str] | None:
    s = seg.strip(" ,.;")
    if not s:
        return None
    if VAGUE_RE.search(s):
        return "unclear", "location not specific", "vague"
    f = _foreign(s)
    if f:
        return "no", f"outside the US ({s[:50]})", "foreign"
    r = _REGION_RE.search(s)
    if r and US_COUNTRY_CI.search(s):
        return region_verdict(r.group(1), home), f"US {r.group(1)} region", "region"
    if not _strip_us(s):
        return "unclear", "United States, no city given", "us_country"
    only = _state_of(_strip_us(s))
    if only and only in home:                       # your own state, no city: could be near you
        return "unclear", f"{ABBR_STATE[only]}, city not given", "home_state"
    return "no", f"on-site/hybrid in {s[:50]}", "place"


def location_verdict(location: str, remote: bool | None = None, onsite_areas: list[str] | tuple = None,
                     allow_us_remote: bool = True, description: str = "",
                     extra_home_states: list[str] | tuple = ()) -> tuple[str, str]:
    """Return ("ok" | "no" | "unclear", reason) for one job."""
    areas = tuple(onsite_areas if onsite_areas is not None else DEFAULT_ONSITE_AREAS)
    home = home_states(areas, tuple(extra_home_states or ()))
    text = (location or "").strip()
    if not text:
        return "unclear", "no location given"
    hit = _area_hit(text, areas)
    if hit:
        return "ok", f"in your area ({hit})"

    segs = []
    for seg in _SPLIT_RE.split(text):
        if not seg.strip():
            continue
        v = _remote_segment(seg, allow_us_remote, home) if REMOTE_RE.search(seg) else _onsite_segment(seg, home)
        if v:
            segs.append(v)
    if not segs:
        return "unclear", "no location given"
    for v, why, kind in segs:
        if v == "ok":
            return v, why

    kinds = {k for _, _, k in segs}
    # "United States" next to named places just qualifies them; on its own it means anywhere in the US.
    if kinds - {"us_country", "vague"}:
        segs = [x for x in segs if x[2] != "us_country"]
    elif "us_country" in kinds and remote and allow_us_remote:
        return "ok", "US remote (job board)"
    # "Remote-Friendly" with no country takes its scope from the other places listed.
    others = [x for x in segs if x[2] != "remote_unscoped"]
    if any(k == "remote_unscoped" for _, _, k in segs) and others and all(k == "foreign" for _, _, k in others):
        return "no", "remote outside the US"

    for v, why, kind in segs:
        if v == "unclear":
            return v, why

    # Everything says no. If a US office listing comes with a posting that talks about remote work, let Claude
    # read it; otherwise drop it here. (The ATS "remote" flag alone isn't trusted: some boards set it on most
    # office roles.)
    us_places = [x for x in segs if x[2] == "place"]
    if us_places and allow_us_remote and description and DESC_REMOTE_RE.search(description):
        m = DESC_REMOTE_RE.search(description)
        return "unclear", f"listed in {text[:40]}, but the posting says \"{m.group(0)}\""
    return segs[0][0], segs[0][1]


def describe_policy(onsite_areas, allow_us_remote: bool = True, extra_home_states=()) -> str:
    areas = ", ".join(onsite_areas) or "(no on-site areas)"
    home = sorted(home_states(tuple(onsite_areas), tuple(extra_home_states or ())))
    scoped = f" (remote scoped to {' or '.join(ABBR_STATE[h] for h in home)} also works)" if home else ""
    return (f"The candidate can only take roles that are on-site or hybrid in: {areas}"
            + (f"; or fully remote from anywhere in the United States{scoped}." if allow_us_remote else
               (f"; or remote scoped to {' or '.join(ABBR_STATE[h] for h in home)}." if home else "."))
            + " They chose these areas themselves, so every one of them is fine even if their home address is "
              "elsewhere; they will not relocate or commute anywhere else.")
