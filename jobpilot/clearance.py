"""Security-clearance requirements in a posting.

`clearance_requirement(description)` returns (kind, level, evidence):
  kind  "active"      the candidate must ALREADY hold a clearance to be considered
        "obtainable"  eligibility / willingness to obtain one is enough
        "preferred"   a plus, not required
        "none"        explicitly not required
        None          no clear statement (Claude reads the posting)
  level "ts_sci" | "top_secret" | "secret" | "public_trust" | "any"

Built for precision: the free check only says "active" on clear wording ("Active TS/SCI clearance",
"Must have: Security Clearance", a bare "TS/SCI Clearance" under a requirements heading). Anything with an
"or eligibility to obtain" alternative, a "preferred / a plus" qualifier, or a nice-to-have heading is not
treated as required. What it can't settle, Claude's `clearance` field decides after scoring.
Pure standard library.
"""
from __future__ import annotations

import re

LEVELS = ["none", "public_trust", "secret", "top_secret", "ts_sci"]
LEVEL_NAMES = {"ts_sci": "TS/SCI", "top_secret": "Top Secret", "secret": "Secret", "public_trust": "Public Trust",
               "any": "security"}

# Is this clause about a personal security clearance at all?
_TERM = re.compile(
    r"TS\s*/\s*SCI|TS-SCI|\bSCI\b|top[- ]secret|polygraph|\bpoly\b|public trust|security clearances?|"
    r"government (?:security )?clearance|\b(?:US|U\.S\.|DoD|DOE|federal|GOV|government)\b[^.;]{0,30}\bclearance|"
    r"\b(?:active|current|existing|high-level) clearance|\bclearances? (?:is |are )?(?:required|preferred|mandatory)|"
    r"\bclearance a plus|\bDV\b|\bSC clearance|habilitation|Reliability Status|\bTS (?:security )?clearance|"
    r"\b(?:secret|confidential|confidentiel\S*)\b[\w\s-]{0,20}clearance|\bclearance\b", re.I)
# ...but not these (legal clearance, rack clearances, security-staff duties)
_NOT_PERSONAL = re.compile(
    r"trademark|regulatory|antitrust|service clearances|clearance (?:risk|search|requests?|strateg)|"
    r"industrial security|clearance (?:lifecycle|tracking|application|program|process(?:ing)?)|collateral|"
    r"accreditation|reinvestigation|navigate the|manage .{0,20}clearances|familiarity with|knowledge of|"
    r"experience (?:with|in|developing|managing)|including familiarity|hands-on experience|running clearances|"
    r"service clearance|rack|containment|more information about", re.I)

_DISQUALIFY = re.compile(r"(?:will not|won't|cannot|can't) be considered|not be considered", re.I)
_CONDITIONAL = re.compile(r"\bmay require|\bsome (?:\w+ ){0,2}(?:assignments|portfolios|roles|accounts|engagements)\b|"
                          r"should (?:specific|certain) .{0,30}require|if required|where required|depending on|"
                          r"relevant for only|for (?:some|certain) roles|vary by", re.I)
_NONE = re.compile(r"\bno (?:security )?clearance\b|clearance (?:is |are )?not required|\bnot require (?:a|an|any) "
                   r"(?:security )?clearance|without (?:an? )?(?:active )?clearance|do(?:n't| not) (?:currently )?hold|"
                   r"not currently hold|has lapsed|previous (?:government )?(?:security )?clearance", re.I)
_PREFERRED = re.compile(r"prefer\w*|\ba plus\b|\bplus\b|nice[- ]to[- ]have|\bbonus\b|desir\w*|advantage\w*|"
                        r"benefici\w*|\basset\b|not (?:required|necessary|mandatory)|\bideally\b|helpful|"
                        r"is welcome|strong preference|will also be considered|encouraged", re.I)
_OR_OBTAIN = re.compile(r"\bor\s+(?:\w+\s+){0,2}?(?:eligib\w*|willing\w*|abilit\w*|able to|apply)", re.I)
_OBTAIN = re.compile(r"eligib\w*|willing\w*|abilit\w* (?:and willingness )?to (?:obtain|apply)|able to obtain|"
                     r"\bobtain\b|to apply", re.I)
_HOLDING = re.compile(r"(?<!obtain and )(?<!obtain/)\b(?:active|current(?:ly)?|existing|possess\w*|hold|holds|holding)\b",
                      re.I)
_STARTS_ELIGIBLE = re.compile(r"^\W*(?:[\w ]{0,25}:\s*)?(?:eligib|abilit|able\b|willing)", re.I)
_REQUIRED = re.compile(r"\b(?:active|current(?:ly)?|existing|possess\w*|hold|holds|must have|must hold|"
                       r"must possess|maintain|upon hire|mandatory|required|requires?|is needed|"
                       r"at the time of application)\b", re.I)
_EXPLICIT_REQ = re.compile(r"\b(?:required|requires?|must|mandatory|is needed)\b", re.I)

_HEAD_PREFERRED = re.compile(r"nice|prefer|bonus|plus|\bvalue\b|ideally|strong candidates may also|desir|asset|"
                             r"exceptions?", re.I)
_HEAD_REQUIRED = re.compile(r"requir|must|minimum|basic|qualif|what we look for|looking for|you have|you'll need|"
                            r"you will need|bring|seeking|thrive|good fit|please note|security", re.I)
_HEAD_DUTY = re.compile(r"responsib|you will:|you'll do|what you'll do|in this role|about the role|the role\b|"
                        r"key responsibilities|day to day", re.I)

# Sentence/clause boundaries. A period only ends a sentence after a lowercase letter or digit, so "U.S." and
# "i.e." don't split.
_CLAUSE_SPLIT = re.compile(r";|(?<=[a-z0-9])\.\s+|,\s*(?=(?:[Ww]ith a|[Pp]referabl|[Ii]deally|and ideally|but\b))")
_PAREN = re.compile(r"\(([^()]*)\)")
_BARE_OK = re.compile(r"clearance|TS\s*/\s*SCI|top[- ]secret|polygraph", re.I)


def level_of(text: str) -> str:
    if re.search(r"TS\s*/\s*SCI|TS-SCI|\bSCI\b|poly|\bDV\b|\bQ clearance|DOE Q", text, re.I):
        return "ts_sci"
    if re.search(r"top[- ]secret|\bTS\b", text, re.I):
        return "top_secret"
    if re.search(r"\bsecret\b|\bSC\b", text, re.I):
        return "secret"
    if re.search(r"public trust", text, re.I):
        return "public_trust"
    return "any"


def _rank(level: str) -> int:
    return LEVELS.index(level) if level in LEVELS else 1      # "any" ~ the lowest real clearance


def satisfies(held: str, required_level: str) -> bool:
    if held == "none":
        return False
    return _rank(held) >= _rank(required_level)


def _classify_clause(clause: str, heading: str, bare_ok: bool = True) -> str | None:
    if not _TERM.search(clause) or _NOT_PERSONAL.search(clause):
        return None
    if _DISQUALIFY.search(clause):
        return "active"
    if _NONE.search(clause):
        return "none"
    if _CONDITIONAL.search(clause):
        return "preferred"
    if _PREFERRED.search(clause):
        return "preferred"
    if _OR_OBTAIN.search(clause) or _STARTS_ELIGIBLE.search(clause):
        return "obtainable"
    if _OBTAIN.search(clause) and not _HOLDING.search(clause):
        return "obtainable"
    if heading and _HEAD_PREFERRED.search(heading) and not _EXPLICIT_REQ.search(clause):
        return "preferred"
    if _REQUIRED.search(clause):
        return "active"
    # A bare item ("TS/SCI Clearance") takes its meaning from the section it's in. Asides in parentheses
    # ("(DV)", "(i.e. Top Secret)") never do.
    if not bare_ok or not _BARE_OK.search(clause) or len(clause.split()) < 2:
        return None
    if heading and _HEAD_DUTY.search(heading) and not _HEAD_REQUIRED.search(heading):
        return None
    if heading and _HEAD_REQUIRED.search(heading):
        return "active"
    return None


def _headings(lines: list[str]) -> list[str]:
    """For each line, the nearest heading-like line above it (short, not a bullet, no closing period)."""
    out, current = [], ""
    for line in lines:
        out.append(current)
        s = line.strip()
        if 0 < len(s) < 70 and not s.startswith(("•", "-", "*", "·")) and not s.endswith("."):
            current = s
    return out


_STRENGTH = {"active": 4, "obtainable": 3, "preferred": 2, "none": 1}


def classify_line(line: str, heading: str = "") -> list[tuple[str, str]]:
    """[(kind, clause)] for one line. Parenthetical asides qualify the line ("(preferred but not required)")
    or name a level ("(TS/SCI required)"), but never count as a bare requirement on their own."""
    parens = _PAREN.findall(line)
    main = _PAREN.sub(" ", line)
    # "(preferred but not required)" / "(mandatory)" with no clearance term of its own applies to the line
    line_pref = any(_PREFERRED.search(p) and not _TERM.search(p) for p in parens)
    line_req = any(re.search(r"\b(?:mandatory|required)\b", p, re.I) and not _PREFERRED.search(p)
                   and not _TERM.search(p) for p in parens)
    out = []
    for clause in _CLAUSE_SPLIT.split(main):
        kind = _classify_clause(clause, heading)
        if kind and line_pref and kind in ("active", "obtainable"):
            kind = "preferred"
        if kind == "obtainable" and line_req and not (_OR_OBTAIN.search(clause) or _OBTAIN.search(clause)):
            kind = "active"
        if kind:
            out.append((kind, clause))
    for p in parens:
        kind = _classify_clause(p, heading, bare_ok=False)
        if kind:
            out.append((kind, p))
    return out


def clearance_requirement(description: str) -> tuple[str | None, str, str]:
    """Strongest clearance requirement stated in the posting: (kind, level, evidence)."""
    lines = (description or "").split("\n")
    heads = _headings(lines)
    best: tuple[str | None, str, str] = (None, "", "")
    for line, head in zip(lines, heads):
        if not _TERM.search(line):
            continue
        for kind, clause in classify_line(line, head):
            level = level_of(clause) if kind != "none" else ""
            if best[0] is None or _STRENGTH[kind] > _STRENGTH[best[0]] or (
                    kind == best[0] == "active" and _rank(level) > _rank(best[1])):
                best = (kind, level, line.strip().lstrip("•-*· ")[:160])
    return best


def describe(held: str) -> str:
    return ("The candidate does not hold a security clearance." if held == "none"
            else f"The candidate holds an active {LEVEL_NAMES.get(held, held)} clearance.")
