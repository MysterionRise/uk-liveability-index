"""A profile weighs what it says in every nation that has it, says where one nation alone has
it, and speaks of nothing that nobody asked for (#369, #370)."""

import sys
from types import SimpleNamespace

import pytest

from lix_api.agent.messages import MESSAGES
from lix_api.models import ProfileDraft
from lix_api.services.profiles import (
    PROFILE_INSTRUCTIONS,
    RATIONALE_MAX,
    _counterparts,
    _from_draft,
    profile_by_rules,
)
from lix_api.services.scoring import resolve_weights, scores_for
from lix_api.store import Store
from lix_core.paths import get_project_root

sys.path.insert(0, str(get_project_root() / "api"))  # for evals

BUSES = "we don't drive and want regular buses"
SCHOOL = "a good primary school nearby"
ENGLAND_ONLY = ("primary_school_quality", "gp_quality", "patients_per_gp")
LOCALES = ("en", "cy", "gd", "ga")


@pytest.fixture(scope="module")
def cities():
    """The committed six-city pack: every nation, and the labels in four languages."""
    return Store(serve_dir=get_project_root() / "fixtures/demo/serve")


@pytest.fixture(autouse=True)
def judged_on_it(cities, monkeypatch):
    """The evals' check reads the pack the harness runs on."""
    from evals import evaluators

    monkeypatch.setattr(evaluators, "get_store", lambda: cities)


def drafted(store, indicators, rationale="It weighs more.", description=BUSES, locale="en"):
    draft = ProfileDraft(
        preset="balanced", theme_weights={}, indicator_weights=indicators, name="x",
        rationale=rationale,
    )  # fmt: skip
    return _from_draft(store, draft, locale, "model", description=description)


def moved(store, profile) -> set[str]:
    """The nations in which the profile's multipliers move any score."""
    _, themes, multipliers = resolve_weights(
        store, profile.preset, profile.theme_weights, profile.indicator_weights
    )
    _, plain, none = resolve_weights(store, profile.preset, profile.theme_weights)
    with_, without = (scores_for(store, themes, m)["overall"] for m in (multipliers, none))
    differs = (with_ - without).abs() > 0.05
    return set(store.features["nation"].filter(differs.fill_null(False)).to_list())


class TestEveryNation:
    @pytest.mark.parametrize("engine", ["rules", "model"])
    def test_regular_buses_move_scores_in_all_five(self, cities, engine):
        """The bus measure is Ireland's alone, and "overall connectivity", which the rules
        take for a bus, that of England and Wales."""
        profile = (
            profile_by_rules(cities, "regular buses", "en")
            if engine == "rules"
            else drafted(cities, {"bus_access": 2})
        )
        assert moved(cities, profile) == {"E", "W", "S", "N", "I"}
        weighed = {"connectivity_overall", "access_deprivation", "bus_access"}
        assert {profile.indicator_weights[m] for m in weighed} == {2}

    @pytest.mark.parametrize("engine", ["rules", "model"])
    def test_burglary_is_scotlands_crime_rate_and_not_violence(self, cities, engine):
        profile = (
            profile_by_rules(cities, "I hate burglary", "en")
            if engine == "rules"
            else drafted(cities, {"crime_burglary": 2}, description="I hate burglary")
        )
        assert profile.indicator_weights == {"crime_burglary": 2, "recorded_crime": 2}
        assert "S" in moved(cities, profile)

    def test_scotlands_rate_is_each_crime_elsewhere(self, cities):
        crimes = {"crime_violence", "crime_burglary", "crime_asb", "crime_theft"}
        assert set(_counterparts(cities, "recorded_crime")) == crimes
        assert _counterparts(cities, "crime_violence") == ["recorded_crime"]
        assert _counterparts(cities, "noise_exposure") == []

    def test_what_a_draft_set_itself_stays_and_the_larger_of_two_is_copied(self, cities):
        p = drafted(cities, {"council_tax": 2, "domestic_rates": 1.5})
        assert p.indicator_weights == {"council_tax": 2, "domestic_rates": 1.5}
        p = drafted(cities, {"crime_burglary": 1.5, "crime_violence": 2})
        assert p.indicator_weights["recorded_crime"] == 2

    def test_what_is_turned_down_is_turned_down_everywhere(self, cities):
        p = profile_by_rules(cities, "not bothered about buses", "en")
        assert p.indicator_weights["bus_access"] == p.indicator_weights["connectivity_overall"] < 1

    def test_the_sentence_names_what_was_said_and_not_its_copies(self, cities):
        said = profile_by_rules(cities, "I hate burglary", "en").rationale
        assert said == "Starts from Balanced; Burglary weighs more within its theme."

    def test_so_it_does_where_the_rules_stand_in_for_an_empty_draft(self, cities):
        p = drafted(cities, {}, description="I hate burglary")
        assert (p.engine, p.engine_reason, p.name) == ("rules", "model_error", "x")
        assert p.rationale == profile_by_rules(cities, "I hate burglary", "en").rationale
        assert p.indicator_weights["recorded_crime"] == 2


class TestOneNationAlone:
    def test_the_measures_are_these(self, cities):
        """A new one is found by the note itself; this says for which it is read below."""
        alone = [
            i.id
            for i in cities.scored
            if len({n for m in (i.id, *_counterparts(cities, i.id))
                    for n in cities.applicable[m]}) == 1
        ]  # fmt: skip
        assert set(alone) == set(ENGLAND_ONLY)

    @pytest.mark.parametrize("engine", ["rules", "model"])
    def test_the_sentence_says_so(self, cities, engine):
        profile = (
            profile_by_rules(cities, SCHOOL, "en")
            if engine == "rules"
            else drafted(cities, {"primary_school_quality": 2}, "Primary schools count for more.")
        )
        assert profile.indicator_weights["primary_school_quality"] == 2
        assert moved(cities, profile) == {"E"}
        assert profile.rationale.endswith("Good primary schools nearby is scored in England only.")
        if engine == "model":
            assert profile.rationale.startswith("Primary schools count for more. ")

    def test_a_sentence_that_leaves_no_room_for_it_gives_way(self, cities):
        long = "Good schools close to home count for more, " + "and more, " * 14 + "for the child."
        assert 170 < len(long) <= RATIONALE_MAX
        p = drafted(cities, {"primary_school_quality": 2}, long)
        assert "scored in England only" in p.rationale and p.rationale.startswith("Starts from")

    @pytest.mark.parametrize("locale", LOCALES)
    def test_it_fits_in_every_language_with_all_that_can_be_said(self, cities, locale):
        """All three at once with a measure that is only shown on the cards."""
        labels = cities.manifest["i18n"].get(locale, {}).get("indicators", {})
        for n in (1, 2, 3):
            weighed = dict.fromkeys(ENGLAND_ONLY[:n], 2)
            p = drafted(cities, weighed, "", "hills, beaches, schools and a doctor", locale)
            assert len(p.rationale) <= RATIONALE_MAX and p.rationale.endswith(".")
            first = labels.get(ENGLAND_ONLY[0], {}).get("label", "Good primary schools nearby")
            assert first in p.rationale, (locale, n)
        nation = {"en": "England", "cy": "Lloegr", "gd": "Sasainn", "ga": "Sasana"}[locale]
        assert nation in p.rationale
        assert "profile_one_nation_note" in MESSAGES[locale]

    def test_nothing_is_said_of_a_measure_that_several_have(self, cities):
        for measure in ("house_price", "bus_access", "crime_burglary", "sunshine"):
            assert " only" not in drafted(cities, {measure: 2}).rationale, measure

    @pytest.mark.parametrize("locale", LOCALES)
    def test_every_multiplier_of_the_rules_reaches_or_is_named(self, cities, locale):
        """What the evals ask of a model's profile, of each word the rules know."""
        from evals.evaluators import MultipliersReach
        from evals.harness import Trace

        from lix_api.services.profiles import _phrase_table

        def reaches(profile):
            state = profile.model_dump(mode="json")
            return MultipliersReach().evaluate(
                SimpleNamespace(output=Trace(reply=profile.rationale, state=state))
            )

        phrases = [phrase for phrase, _ in _phrase_table(cities, locale)]
        assert len(phrases) > 100
        for phrase in phrases:
            told = reaches(profile_by_rules(cities, phrase, locale))
            assert told.value, (phrase, told.reason)


class TestTheCheckOfTheEvals:
    def judge(self, weights, reply="It weighs more.", locale="en"):
        from evals.evaluators import MultipliersReach
        from evals.harness import Trace

        state = {"indicator_weights": weights, "locale": locale}
        return MultipliersReach().evaluate(SimpleNamespace(output=Trace(reply=reply, state=state)))

    def test_what_a_model_used_to_give_fails(self):
        told = self.judge({"bus_access": 2})
        assert not told.value and "nothing in ['E', 'N', 'S', 'W']" in told.reason
        told = self.judge({"primary_school_quality": 2})
        assert not told.value and "one nation has primary_school_quality" in told.reason

    def test_a_whole_group_and_a_named_measure_pass(self):
        group = dict.fromkeys(("bus_access", "connectivity_overall", "access_deprivation"), 2)
        assert self.judge(group).value
        said = "Good primary schools nearby is scored in England only."
        assert self.judge({"primary_school_quality": 2}, said).value
        assert self.judge({"sunshine": 2, "primary_school_quality": 1}).value

    def test_every_profile_case_is_held_to_it(self):
        from evals.evaluators import MultipliersReach, evaluators_for

        assert any(isinstance(e, MultipliersReach) for e in evaluators_for({}, "profile"))
        assert not any(isinstance(e, MultipliersReach) for e in evaluators_for({}, "chat"))


class TestNothingUnasked:
    """#370: a student was told that "the wish about neighbours' backgrounds was left out",
    and others that hills and beaches are not scored: the prompt's own rule and examples."""

    def test_a_measure_that_only_the_sentence_names_is_not_said(self, cities):
        """The words of a recorded run of 23 December, for someone who named no hills."""
        said = "Climate counts for more; the wish for quiet streets and hills is not scored here."
        p = drafted(cities, {"sunshine": 2}, said, "I have a sun deficit")
        assert "hills" not in p.rationale and "Sunshine" in p.rationale

    def test_one_that_was_asked_for_is(self, cities):
        said = "Sunshine counts for more; hills are not scored."
        p = drafted(cities, {"sunshine": 2}, said, "I need sun, and hills to walk")
        assert p.rationale.startswith(said)

    def test_the_prompt_gives_leave_only_where_there_was_such_a_wish(self):
        text = " ".join(PROFILE_INSTRUCTIONS.split())
        assert "only then may the rationale say that one wish was left out" in text
        assert "never of a rule or an example from these instructions" in text
