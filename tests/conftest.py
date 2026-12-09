"""The test suite runs against one worked example: a candidate in the Washington, DC area (on-site/hybrid
there, or US remote) who prefers AI labs/startups in finance, healthcare and high tech, $200K+ base and RSUs,
and doesn't want consulting firms. JobPilot itself ships with no such defaults: users set all of this in
config.yaml. Tests that need something else set it explicitly."""
import pytest

from jobpilot import config, llm, location

EXAMPLE_PREFERENCES = {
    "preferred_company_types": ["ai_startup", "ai_lab"],
    "exclude_company_types": ["consulting"],
    "preferred_industries": ["finance", "healthcare", "high_tech"],
    "preferred_min_base_usd": 200_000,
    "prefer_rsus": True,
}


@pytest.fixture(autouse=True)
def worked_example(monkeypatch):
    monkeypatch.setattr(llm, "_consent_override", True)   # consent is tested on its own in test_privacy_consent
    monkeypatch.setattr(location, "DEFAULT_ONSITE_AREAS", list(location.EXAMPLE_DC_AREAS))
    fields = config.LocationPolicy.model_fields
    old_loc = fields["onsite_areas"].default_factory
    fields["onsite_areas"].default_factory = lambda: list(location.EXAMPLE_DC_AREAS)
    pf = config.Preferences.model_fields
    old_pref = {k: (pf[k].default, pf[k].default_factory) for k in EXAMPLE_PREFERENCES}
    for k, v in EXAMPLE_PREFERENCES.items():
        if isinstance(v, list):
            pf[k].default_factory = (lambda v=v: list(v))
        else:
            pf[k].default = v
    for m in (config.LocationPolicy, config.Preferences, config.Targets, config.Settings):
        m.model_rebuild(force=True)
    yield
    fields["onsite_areas"].default_factory = old_loc
    for k, (d, f) in old_pref.items():
        pf[k].default, pf[k].default_factory = d, f
    for m in (config.LocationPolicy, config.Preferences, config.Targets, config.Settings):
        m.model_rebuild(force=True)
