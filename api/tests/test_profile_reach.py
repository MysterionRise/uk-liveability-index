"""A profile weighs what it says in every nation that has it, says where one nation alone has
it, and speaks of nothing that nobody asked for (#369, #370)."""

import logging
import sys
from types import SimpleNamespace

import pytest

from lix_api.agent.messages import MESSAGES
from lix_api.models import ProfileDraft
from lix_api.services.mutations import variants
from lix_api.services.profiles import (
    FRIENDLY_WORDS,
    INCOME_MEASURES,
    INCOME_WISHES,
    PROFILE_INSTRUCTIONS,
    PROFILE_RULES,
    RATIONALE_MAX,
    _counterparts,
    _from_draft,
    _one_nation_note,
    match_rules,
    profile_by_rules,
)
from lix_api.services.scoring import resolve_weights, scores_for
from lix_api.services.text import fold
from lix_api.store import Store
from lix_core.paths import get_project_root

sys.path.insert(0, str(get_project_root() / "api"))  # for evals

BUSES = "we don't drive and want regular buses"
SCHOOL = "a good primary school nearby"
ENGLAND_ONLY = ("primary_school_quality", "gp_quality", "patients_per_gp")
CRIMES = ("crime_violence", "crime_burglary", "crime_asb", "crime_theft")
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
        assert set(_counterparts(cities, "recorded_crime")) == set(CRIMES)
        assert _counterparts(cities, "crime_violence") == ["recorded_crime"]
        assert _counterparts(cities, "noise_exposure") == []

    def test_what_a_draft_set_itself_stays_and_the_larger_of_two_is_copied(self, cities):
        p = drafted(cities, {"council_tax": 2, "domestic_rates": 1.5})
        assert p.indicator_weights == {"council_tax": 2, "domestic_rates": 1.5}
        p = drafted(cities, {"crime_burglary": 1.5, "crime_violence": 2})
        assert p.indicator_weights["recorded_crime"] == 2

        # Whichever comes first
        p = drafted(cities, {"crime_violence": 2, "crime_burglary": 1.5})
        assert p.indicator_weights["recorded_crime"] == 2

    @pytest.mark.parametrize("engine", ["rules", "model"])
    def test_less_of_one_crime_is_not_less_of_all_in_scotland(self, cities, engine):
        """The sentence names burglary alone, and Scotland's one rate has violence in it."""
        words = "burglary doesn't matter to me"
        profile = (
            profile_by_rules(cities, words, "en")
            if engine == "rules"
            else drafted(cities, {"crime_burglary": 0.5}, description=words)
        )
        assert profile.indicator_weights == {"crime_burglary": 0.5}
        assert moved(cities, profile) == {"E", "W", "N", "I"}

    def test_less_of_the_bus_is_less_of_irelands_buses_and_no_less_access(self, cities):
        p = profile_by_rules(cities, "not bothered about buses", "en")
        assert p.indicator_weights == {"connectivity_overall": 0.5, "bus_access": 0.5}
        # A draft that knows them by their name lowers them alone, and the sentence says where
        p = drafted(cities, {"bus_access": 0.5}, "Buses count less.", "we never take the bus")
        assert p.indicator_weights == {"bus_access": 0.5} and moved(cities, p) == {"I"}
        assert p.rationale == "Buses count less. Bus service nearby is scored in Ireland only."

    def test_less_goes_to_what_measures_the_same_thing(self, cities):
        for one, other in (
            ("council_tax", "domestic_rates"), ("wet_days", "rainfall_total"),
            ("income_deprivation", "pobal_deprivation"),
        ):  # fmt: skip
            for measure in (one, other):
                p = drafted(cities, {measure: 0.5}, description="not bothered about any of it")
                assert p.indicator_weights == {one: 0.5, other: 0.5}
        # All crime is each of them, and one that is wanted more is wanted in Scotland too
        p = drafted(cities, {"recorded_crime": 0.5})
        assert p.indicator_weights == {"recorded_crime": 0.5} | dict.fromkeys(CRIMES, 0.5)
        p = drafted(cities, {"crime_burglary": 0.5, "crime_violence": 2})
        assert p.indicator_weights["recorded_crime"] == 2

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

    def test_nor_of_one_that_a_draft_left_at_its_own_weight(self, cities):
        p = drafted(cities, {"primary_school_quality": 1, "house_price": 2})
        assert p.indicator_weights["house_price"] == 2
        assert "scored in" not in p.rationale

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

    def test_less_of_one_thing_is_not_asked_of_all_that_holds_it(self):
        assert self.judge({"crime_burglary": 0.5}).value
        assert self.judge({"connectivity_overall": 0.5, "bus_access": 0.5}).value
        assert not self.judge({"council_tax": 0.5}).value
        assert not self.judge({"bus_access": 0.5}, "Buses count less.").value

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


class TestTheNeighboursIncomes:
    """A higher weight on income deprivation favours the better-off areas. Of 48 profiles of
    "Student on a tight budget" the model raised it in 4, and one sentence in five said that
    "lower-income areas" were favoured (#511)."""

    BUDGET = "Student on a tight budget"
    RAISED = {"income_deprivation": 1.5, "pobal_deprivation": 1.5, "house_price": 2}
    SAYS_SO = "Housing costs and council tax are turned up, with lower-income areas also favoured."

    def test_they_are_not_raised_for_a_tight_budget(self, cities, caplog):
        with caplog.at_level(logging.INFO):
            p = drafted(cities, self.RAISED, self.SAYS_SO, self.BUDGET)
        assert p.indicator_weights == {"house_price": 2}
        assert (
            p.rationale == "Starts from Balanced; Typical house price weighs more within its theme."
        )
        assert p.engine == "model" and p.engine_reason is None
        (line,) = [r.getMessage() for r in caplog.records if "nobody asked" in r.getMessage()]
        assert "income_deprivation, pobal_deprivation" in line and "Student" not in line
        # The sentence is written again if it does not name them: they were among its weights
        p = drafted(cities, self.RAISED, "Community and housing count for more.", self.BUDGET)
        assert p.rationale.startswith("Starts from Balanced")

    @pytest.mark.parametrize("measure", ["income_deprivation", "pobal_deprivation"])
    def test_one_of_them_does_not_come_back_as_the_others_counterpart(self, cities, measure):
        p = drafted(cities, {measure: 2, "house_price": 2}, description=self.BUDGET)
        assert p.indicator_weights == {"house_price": 2}
        p = drafted(
            cities, {"income_deprivation": 0.5, "pobal_deprivation": 2}, description=self.BUDGET
        )
        assert p.indicator_weights == {"income_deprivation": 0.5, "pobal_deprivation": 0.5}

    def test_no_other_measure_brings_one_in(self, cities):
        for spec in cities.scored:
            if spec.id not in INCOME_MEASURES:
                assert not INCOME_MEASURES & set(_counterparts(cities, spec.id)), spec.id

    def test_a_draft_of_nothing_else_is_the_rules(self, cities):
        p = drafted(cities, {"income_deprivation": 1.5}, self.SAYS_SO, self.BUDGET)
        rules = profile_by_rules(cities, self.BUDGET, "en")
        assert p.indicator_weights == rules.indicator_weights == {"house_price": 2}
        assert (p.rationale, p.engine_reason) == (rules.rationale, "model_error")

    @pytest.mark.parametrize(
        "locale, sentence, kept",
        [
            ("en", "House prices count more, with low-income neighbourhoods given more weight.", 0),
            ("en", "Housing costs count more, and community deprivation is raised too.", 0),
            ("en", "Housing costs and council tax count more, since money is tight.", 1),
            ("cy", "Mae costau tai yn cyfrif mwy, ac ardaloedd ag incwm isel hefyd.", 0),
            ("cy", "Mae costau tai yn cyfrif mwy, ac ardaloedd llai cefnog hefyd.", 0),
            ("cy", "Mae costau tai yn cyfrif mwy i gefnogi myfyriwr.", 1),
            ("gd", "Tha cosgaisean taigheadais a' cunntadh barrachd, agus sgìrean bochda.", 0),
            ("gd", "Tha cosgaisean taigheadais a' cunntadh barrachd.", 1),
            ("ga", "Tá costais tithíochta níos tábhachtaí, agus ceantair ar ioncam íseal.", 0),
            ("ga", "Tá costais tithíochta níos tábhachtaí.", 1),
        ],
    )
    def test_a_sentence_about_incomes_goes_whatever_was_weighed(
        self, cities, locale, sentence, kept
    ):
        p = drafted(cities, {"house_price": 2}, sentence, self.BUDGET, locale)
        assert (p.rationale == sentence) == bool(kept), p.rationale

    def test_lowering_them_is_allowed(self, cities):
        said = "House prices count more, and community income measures are turned down."
        p = drafted(cities, {"income_deprivation": 0.5, "house_price": 2}, said, self.BUDGET)
        assert p.indicator_weights["income_deprivation"] == 0.5
        assert p.indicator_weights["pobal_deprivation"] == 0.5
        assert p.rationale.endswith("Income deprivation weighs less within its theme.")

    @pytest.mark.parametrize(
        "locale, wish",
        [
            ("en", "a well-off area with good schools"),
            ("en", "somewhere with low unemployment"),
            ("en", "low deprivation"),
            ("cy", "ardal gefnog"),
            ("cy", "llai o ddiweithdra"),
            ("gd", "sgìre bheairteach"),
            ("ga", "i gceantar saibhir"),
            ("ga", "dífhostaíocht íseal"),
        ],
    )
    def test_a_wish_for_a_well_off_area_raises_them(self, cities, locale, wish):
        p = drafted(cities, {"income_deprivation": 1.5}, "Higher incomes count.", wish, locale)
        assert p.indicator_weights == {"income_deprivation": 1.5, "pobal_deprivation": 1.5}
        assert p.rationale.startswith("Higher incomes count.")
        rules = profile_by_rules(cities, wish, locale)
        assert rules.indicator_weights["income_deprivation"] == 2

    def test_unemployment_itself_is_said_to_be_on_the_cards(self, cities):
        """It is not scored, for it goes with income: the wish weighs that."""
        assert "employment_deprivation" not in {i.id for i in cities.scored}
        p = profile_by_rules(cities, "somewhere with low unemployment", "en")
        assert "Employment deprivation is shown on the cards, not scored." in p.rationale

    def test_every_wish_is_turned_round_by_a_negator(self, cities):
        for locale, wishes in INCOME_WISHES.items():
            for wish in wishes:
                assert match_rules(cities, wish, locale).indicators["income_deprivation"] == 2
                avoided = match_rules(cities, f"avoid {wish}", locale).indicators
                assert avoided["income_deprivation"] == 0.5, wish

    @pytest.mark.parametrize(
        "locale, words",
        [
            ("en", "cheap"), ("en", "affordable, on a budget"), ("en", "a tight budget"),
            ("en", "We have little money and two small children"),
            ("en", "I'm on a low income"), ("en", "on unemployment benefit, money is tight"),
            ("en", "we are well off"), ("en", "a culturally rich area"),
            ("cy", "cyllideb dynn"), ("cy", "ychydig o arian"), ("cy", "tai fforddiadwy"),
            ("gd", "buidseat teann"), ("gd", "beagan airgid"),
            ("ga", "buiséad teann"), ("ga", "beagán airgid"),
        ],
    )  # fmt: skip
    def test_little_money_is_no_wish_about_the_neighbours(self, cities, locale, words):
        rules = profile_by_rules(cities, words, locale)
        assert not INCOME_MEASURES & rules.indicator_weights.keys()
        p = drafted(cities, self.RAISED, description=words, locale=locale)
        assert not INCOME_MEASURES & p.indicator_weights.keys()

    def test_no_rule_about_a_life_raises_them(self):
        for rule in PROFILE_RULES:
            assert not INCOME_MEASURES & rule.indicators.keys()


class TestTheCommunityTheme:
    """What it scores is the residents' income and health, and it goes with house prices. Of 100
    profiles for "We have little money and two small children" 93 raised it (#511)."""

    FAMILY, STUDENT = "We have little money and two small children", "Student on a tight budget"

    def draft(
        self, store, themes, words, rationale="It counts more.", preset="family", locale="en"
    ):
        draft = ProfileDraft(
            preset=preset, theme_weights=themes, indicator_weights={}, name="x",
            rationale=rationale,
        )  # fmt: skip
        return _from_draft(store, draft, locale, "model", description=words)

    @pytest.mark.parametrize("words, preset", [(FAMILY, "family"), (STUDENT, "balanced")])
    def test_little_money_does_not_raise_it(self, cities, caplog, words, preset):
        with caplog.at_level(logging.INFO):
            p = self.draft(
                cities, {"housing": 2, "community": 1.5}, words,
                "Housing counts more, and the community a little.", preset,
            )  # fmt: skip
        assert p.theme_weights == {"housing": 2} and p.engine_reason is None
        assert "Community" not in p.rationale and p.rationale.startswith("Starts from ")
        (line,) = [r.getMessage() for r in caplog.records if "nobody asked" in r.getMessage()]
        assert line.endswith(": community")

    def test_it_goes_back_to_the_presets_own_weight(self, cities):
        """A half for a young professional, and not to 1."""
        assert cities.presets["young_professional"].themes["community"] == 0.5
        for raised in (0.75, 1, 2):
            p = self.draft(
                cities, {"housing": 2, "community": raised}, self.STUDENT,
                preset="young_professional",
            )  # fmt: skip
            assert p.theme_weights == {"housing": 2}
            _, themes, _ = resolve_weights(cities, p.preset, p.theme_weights)
            assert themes["community"] == 0.5

    def test_lowering_it_is_allowed_and_may_be_said(self, cities):
        said = "Housing counts more, and community is eased off since it matters less here."
        p = self.draft(cities, {"housing": 2, "community": 0.5}, self.STUDENT, said)
        assert p.theme_weights == {"housing": 2, "community": 0.5} and p.rationale == said

    @pytest.mark.parametrize(
        "locale, sentence",
        [
            ("en", "Housing counts more, with community raised a little."),
            ("cy", "Mae tai yn cyfrif mwy, a'r gymuned hefyd."),
            ("gd", "Tha taigheadas a' cunntadh barrachd, agus a' choimhearsnachd."),
            ("ga", "Tá tithíocht níos tábhachtaí, agus an pobal freisin."),
        ],
    )
    def test_a_sentence_does_not_say_it_when_nothing_was_raised(self, cities, locale, sentence):
        p = self.draft(cities, {"housing": 2}, self.STUDENT, sentence, locale=locale)
        assert p.theme_weights == {"housing": 2} and p.rationale != sentence

    @pytest.mark.parametrize(
        "locale, wish",
        [
            ("en", "We have little money and two small children, and wellbeing matters"),
            ("en", "a healthy community"), ("en", "somewhere with low unemployment"),
            ("en", "a well-off area"), ("cy", "cymuned"), ("cy", "ardal gefnog"),
            ("gd", "coimhearsnachd"), ("ga", "pobal"),
        ],
    )  # fmt: skip
    def test_a_wish_for_it_lets_the_draft_stand(self, cities, locale, wish):
        said = "Community counts more."
        p = self.draft(cities, {"community": 1.5}, wish, said, locale=locale)
        assert p.theme_weights == {"community": 1.5} and p.rationale.startswith(said)

    def test_a_wish_for_the_theme_is_none_for_what_they_earn(self, cities):
        draft = ProfileDraft(
            preset="balanced", theme_weights={"community": 1.5}, name="x",
            indicator_weights={"income_deprivation": 2, "house_price": 2},
            rationale="Community counts more, with higher incomes.",
        )  # fmt: skip
        p = _from_draft(cities, draft, "en", "model", description="wellbeing, cheap")
        assert p.theme_weights == {"community": 1.5}
        assert p.indicator_weights == {"house_price": 2}
        assert "incomes" not in p.rationale and "Community" in p.rationale

    @pytest.mark.parametrize(
        "locale, words",
        [
            ("en", FAMILY), ("en", STUDENT), ("en", "cheap"), ("en", "I'm a community nurse"),
            ("en", "near the community college"), ("cy", "cyllideb dynn"),
            ("gd", "buidseat teann"), ("ga", "buiséad teann"),
        ],
    )  # fmt: skip
    def test_the_rules_do_not_raise_it_either(self, cities, locale, words):
        assert "community" not in profile_by_rules(cities, words, locale).theme_weights
        assert all("community" not in rule.themes for rule in PROFILE_RULES)


class TestFriendlyNeighbours:
    """Nothing in the index measures them. The Community theme did for it, which is of incomes
    and health, and somebody who asked for good neighbours was sent to the better-off areas."""

    SAID = {locale: MESSAGES[locale]["profile_friendly_note"] for locale in LOCALES}

    def test_the_words_are_read_and_weigh_nothing(self, cities):
        assert len(set(self.SAID.values())) == 4
        for locale, wishes in FRIENDLY_WORDS.items():
            for wish in wishes:
                matches = match_rules(cities, wish, locale)
                assert matches.friendly and not matches.theme_deltas, wish
                assert not matches.indicators and not matches.hits, wish
                assert not match_rules(cities, f"not bothered about {wish}", locale).friendly

    @pytest.mark.parametrize(
        "locale, words",
        [
            ("en", "a friendly community"), ("en", "good neighbours"),
            ("cy", "mewn cymuned gyfeillgar"), ("gd", "nàbaidhean math"), ("ga", "pobal cairdiúil"),
        ],
    )  # fmt: skip
    def test_alone_it_changes_no_weight_and_is_named(self, cities, locale, words):
        rules = profile_by_rules(cities, words, locale)
        assert (rules.theme_weights, rules.indicator_weights) == ({}, {})
        assert rules.rationale.endswith(self.SAID[locale])
        # And of a draft that raised the theme for it
        draft = ProfileDraft(
            preset="balanced", theme_weights={"community": 2}, indicator_weights={}, name="x",
            rationale="Friendly areas count more.",
        )  # fmt: skip
        p = _from_draft(cities, draft, locale, "model", description=words)
        assert (p.theme_weights, p.indicator_weights) == ({}, {})
        assert p.rationale == rules.rationale

    def test_with_a_tight_budget(self, cities):
        words = "Little money, two small children, and we'd like friendly neighbours"
        rules = profile_by_rules(cities, words, "en")
        assert rules.theme_weights == {"housing": 2.5}
        assert rules.rationale == (
            "Starts from Family with children; Housing & affordability counts more, and Typical "
            f"house price weighs more within its theme. {self.SAID['en']}"
        )

        def drafted(sentence, **themes):
            draft = ProfileDraft(
                preset="family", theme_weights={"housing": 2} | themes, indicator_weights={},
                name="x", rationale=sentence,
            )  # fmt: skip
            return _from_draft(cities, draft, "en", "model", description=words)

        own = "Housing counts more, since money is tight."
        p = drafted(own)
        assert p.theme_weights == {"housing": 2} and p.rationale == f"{own} {self.SAID['en']}"
        for sentence, themes in (
            ("Housing and the community count more.", {"community": 1.5}),
            ("Housing counts more, and so do friendly areas.", {}),
            ("Housing counts more, " + "and more " * 16 + "still.", {}),  # no room for the other
        ):
            p = drafted(sentence, **themes)
            assert p.theme_weights == {"housing": 2}
            assert p.rationale == (
                f"Starts from Family with children; Housing & affordability counts more. "
                f"{self.SAID['en']}"
            )

    @pytest.mark.parametrize(
        "words",
        ["I'm a community nurse", "a family-friendly area", "a well-off area", "wellbeing",
         "Student on a tight budget", "not bothered about good neighbours"],
    )  # fmt: skip
    def test_nothing_is_said_where_nobody_asked(self, cities, words):
        assert self.SAID["en"] not in profile_by_rules(cities, words, "en").rationale
        own = "House prices weigh more, in family-friendly areas."
        assert drafted(cities, {"house_price": 2}, own, words).rationale == own

    @pytest.mark.parametrize("locale", LOCALES)
    def test_the_sentence_is_whole_whatever_goes_with_it(self, cities, locale):
        """One place, 200 characters: what one nation alone has, what the cards show, and this."""
        friendly = FRIENDLY_WORDS[locale][0]
        for preset in cities.presets:
            for more in (
                "", "hills", "good primary school", "hills, good primary school, gp",
                "no schools, pubs, sunshine, broadband, a good primary school",
            ):  # fmt: skip
                p = profile_by_rules(cities, f"{preset}, {friendly}, {more}", locale)
                assert len(p.rationale) <= RATIONALE_MAX and p.rationale.endswith(self.SAID[locale])
                rest = p.rationale.removesuffix(self.SAID[locale]).rstrip()
                one_nation = _one_nation_note(cities, p.indicator_weights, locale, 0)
                assert rest.endswith("."), rest
                assert rest.removesuffix(one_nation).rstrip().endswith("."), rest
                if locale == "en":  # there is always room for both
                    assert one_nation in rest


class TestAWishThatIsDenied:
    """ "I can't afford a wealthy area" raised the incomes, as if it were one (#511)."""

    DENIED = [
        ("en", "I can't afford {}"), ("en", "We could never afford {}"),
        ("en", "{} is out of my reach"), ("en", "{} is too expensive for us"),
        ("en", "priced out of {}"), ("en", "{} isn't for me"),
        ("en", "{} is something that we cannot afford"),
        ("en", "{} is not what I want"),
        ("en", "I don't want to live in {}"),  # the negator is six words before it
        ("en", "it doesn't have to be {}"), ("en", "We are not looking to move to {}"),
        ("cy", "Ni allaf fforddio {}"), ("cy", "Mae {} yn rhy ddrud i ni"),
        ("cy", "Does dim angen i mi fyw mewn {}"), ("cy", "Alla i ddim fforddio {}"),
        ("gd", "Chan urrainn dhomh {} a phàigheadh"), ("gd", "Tha {} ro dhaor dhomh"),
        ("gd", "Chan eil mi ag iarraidh fuireach ann an {}"),
        ("ga", "Níl mé in acmhainn {}"), ("ga", "Tá {} ró-dhaor dúinn"),
        ("ga", "Tá {} ródhaor dom"), ("ga", "Níl mé ag iarraidh cónaí i {}"),
        ("en", "{} we will never be able to afford"), ("en", "{} would be way beyond our budget"),
        ("en", "{} is not something I need"), ("en", "{} is not needed"),
        ("cy", "{} na allaf ei fforddio"), ("gd", "{} nach urrainn dhomh a phàigheadh"),
        ("ga", "{} nach féidir liom a íoc"),
        # With an adverb between them, or where it is
        ("en", "{} is unfortunately out of reach"), ("en", "{} has become too expensive"),
        ("en", "{} in London is too expensive for us"), ("en", "{} near work isn't affordable"),
        ("en", "{} with a garden is not something we can afford"),
        ("en", "{} near London is something we can't afford"),
        ("cy", "Mae {} yn anffodus yn rhy ddrud"), ("cy", "Mae {} yn Llundain yn rhy ddrud"),
        ("cy", "Mae {} y tu hwnt i'n cyllideb"), ("gd", "Tha {} air fàs ro dhaor"),
        ("gd", "Tha {} an Lunnainn ro dhaor"), ("ga", "Tá {} éirithe ródhaor"),
        ("ga", "Tá {} i mBaile Átha Cliath ródhaor"), ("ga", "{} nach bhfuil ag teastáil uaim"),
        ("en", "We can't afford {} but would love to"),
        # Whatever else stands in the clause, a concession before it too
        ("en", "although {} is too expensive"), ("en", "even if {} is out of reach"),
        ("cy", "hyd yn oed os yw {} yn rhy ddrud"),
        ("en", "{} here isn't for us"), ("en", "{} nowadays is not for me"),
        ("en", "{} here is too expensive"), ("en", "{} these days is unaffordable"),
        ("en", "{} anywhere near London is too expensive"), ("en", "{} in London we can't afford"),
        ("en", "{} is sadly something we can't afford"), ("en", "{} is over our budget"),
        ("cy", "Mae {} bellach yn rhy ddrud"), ("gd", "Tha {} a-nis ro dhaor"),
        ("ga", "Tá {} anois ródhaor"),
    ]  # fmt: skip

    @pytest.mark.parametrize("locale, words", DENIED)
    def test_moves_nothing(self, cities, locale, words):
        """In any form of its first word: "i gceantar saibhir" is a "ceantar saibhir"."""
        for table in (INCOME_WISHES, FRIENDLY_WORDS):
            for wish in (form for w in table[locale] for form in variants(fold(w), locale)):
                said = words.format(wish)
                matches = match_rules(cities, said, locale)
                assert "income_deprivation" not in matches.indicators, said
                assert not matches.friendly, said

    @pytest.mark.parametrize(
        "locale, words",
        [
            ("en", "a wealthy area as the rent is too expensive here"),
            ("en", "a wealthy area near friends who can't afford a car"),
            ("en", "a wealthy area and a garden that we can't afford here"),
            ("en", "a wealthy area instead of here where it is too expensive"),
            ("en", "a wealthy area near a station that is too expensive"),
            ("en", "a wealthy area in Leeds as London has become too expensive"),
            ("en", "a wealthy area in Leeds now London is too expensive"),
            ("en", "a wealthy area in Leeds is ideal and Surrey is too expensive"),
            ("cy", "ardal gefnog ger gorsaf sy'n rhy ddrud"),
            ("cy", "ardal gefnog yn y de ond mae Llundain yn rhy ddrud"),
            ("gd", "sgìre bheairteach faisg air stèisean a tha ro dhaor"),
            ("ga", "ceantar saibhir gar do stáisiún atá ródhaor"),
        ],
    )  # fmt: skip
    def test_money_refused_for_something_else_moves_nothing_either(self, cities, locale, words):
        """Which of the two is too dear, no list of words can say: each of three had refusals that
        were read as wishes. A wish passed over does less harm than one turned round."""
        assert "income_deprivation" not in match_rules(cities, words, locale).indicators

    def test_a_draft_that_raises_them_for_it_is_held_to_that(self, cities):
        words = "I can't afford a wealthy area"
        p = drafted(cities, {"income_deprivation": 2, "house_price": 2}, description=words)
        assert p.indicator_weights == {"house_price": 2}

    @pytest.mark.parametrize(
        "locale, words",
        [
            ("en", "I can afford a wealthy area"), ("en", "a wealthy area that I can afford"),
            ("en", "a wealthy area with no crime that I can afford"),
            ("en", "I don't drive and want a wealthy area"),
            ("en", "I can't drive so I want a wealthy area"),
            ("en", "I can't stand the noise of traffic in a wealthy area"),
            ("en", "not near a main road in a wealthy area"),
            ("en", "not too expensive a flat in a posh area"),
            ("en", "not a deprived area"), ("en", "away from deprived areas"),
            # What is denied after it is something else...
            ("en", "a wealthy area where a car is not needed"),
            ("en", "a wealthy area with parking not needed"),
            ("en", "a wealthy area I don't know but can afford"),
            ("en", "a wealthy area even if we can't afford a house there yet"),
            ("en", "a wealthy area with cheap rent not what we pay now"),
            ("gd", "sgìre bheairteach far nach urrainn càraichean a dhol"),
            # ...or that it is out of reach
            ("en", "a wealthy area that isn't out of reach"),
            ("en", "a wealthy area not beyond my budget"),
            ("en", "a wealthy area in Leeds is not out of reach"),
            ("en", "a wealthy area is hardly too expensive for us"),
            ("cy", "Nid yw ardal gefnog yng Nghaerdydd yn rhy ddrud"),
            ("en", "a wealthy area that is not unaffordable"),
            ("en", "a wealthy area that wasn't too expensive"),
            ("cy", "ardal gefnog mewn tref nad yw'n rhy ddrud"),
            ("cy", "ardal gefnog sydd ddim yn rhy ddrud"),
            ("cy", "ardal gefnog heb fod yn rhy ddrud"),
            ("cy", "Nid yw ardal gefnog yn rhy ddrud i ni"),
            ("gd", "sgìre bheairteach nach eil ro dhaor"),
            ("gd", "Chan eil sgìre bheairteach ro dhaor dhuinn"),
            ("ga", "ceantar saibhir nach bhfuil ródhaor"),
            ("ga", "ceantar saibhir nach bhfuil torannach"),
            ("ga", "Níl ceantar saibhir ródhaor dúinn"),
            # Two that deny each other
            ("en", "we're not priced out of wealthy areas"),
            ("en", "I'm not unable to afford a wealthy area"),
            ("en", "I can't live without a wealthy area"),
            ("en", "I don't want too expensive a wealthy area"),
            ("en", "a wealthy area is not something I can live without"),
            ("cy", "Alla i ddim byw heb ardal gefnog"),
            ("ga", "Ní féidir liom maireachtáil gan cheantar saibhir"),
            # ...and one that is taken back
            ("en", "a wealthy area is not necessary but would be nice"),
            ("en", "I don't live in a wealthy area but want to"),
            ("en", "not a flat in a wealthy area but a house in one"),
            ("en", "We can't move to a wealthy area soon enough"),
            ("en", "not only a wealthy area"), ("cy", "nid yn unig ardal gefnog"),
            ("gd", "chan e a-mhàin sgìre bheairteach"), ("ga", "ní hamháin ceantar saibhir"),
            ("cy", "Rydyn ni eisiau ardal gefnog heb drosedd"),  # "ni" is "we" here
            ("gd", "sgìre bheairteach gun eucoir"), ("ga", "ceantar saibhir gan coireacht"),
        ],
    )  # fmt: skip
    def test_a_negator_of_something_else_leaves_it(self, cities, locale, words):
        assert match_rules(cities, words, locale).indicators["income_deprivation"] == 2

    def test_whoever_does_not_want_it_has_a_wish_for_less(self, cities):
        for words in (
            "I don't want a wealthy area",
            "I not only dislike a posh area, I hate it",
        ):
            assert match_rules(cities, words).indicators["income_deprivation"] == 0.5, words

    def test_a_plain_word_keeps_its_own_negators(self, cities):
        """Somebody who can't get to a supermarket wants one."""
        found = match_rules(cities, "I can't get to a supermarket").indicators
        assert found["supermarket_distance"] == 2
