"""#228: a reference to something larger than one small area was profiled as one small area
inside it, while compare_areas and rank_areas score the larger area itself. A neighbourhood, or a
town in one, has a card of its own now (#256, `test_whole.py`). A council's is still of one small
area, and the profile and the explanation say so and give its own score, the figure that the other
two show."""

from lix_api.services.areas import area_profile
from lix_api.services.compare import compare_areas
from lix_api.services.explain import explain_score
from lix_api.services.ranking import rank_areas
from lix_api.services.search import named_area, resolve_area, resolve_lsoa, search_place


def test_a_council_is_named_with_the_score_compare_gives_it(store):
    ref, code = "Brighton and Hove", "E06000043"
    profile = area_profile(store, ref)
    named = profile.resolved_from
    assert named and (named.kind, named.code) == ("lad", code)
    # The profile itself is of one small area inside it
    assert (profile.level, profile.code, profile.centre_part) == ("lsoa", profile.lsoa21cd, None)
    inside = store.features.filter(store.features["lad_cd"] == code)
    assert profile.lsoa21cd in inside["lsoa21cd"].to_list()
    # Its own score is the one a comparison shows for the same reference
    compared = compare_areas(store, [ref, "LS6 3HN"]).areas[0]
    assert (compared.level, compared.code) == ("lad", code)
    assert named.overall == compared.overall
    # ... and the explanation says the same
    assert explain_score(store, ref).resolved_from == named


def test_the_weighting_asked_for_is_the_weighting_of_both_scores(store):
    plain = area_profile(store, "Brighton and Hove")
    family = area_profile(store, "Brighton and Hove", preset="family")
    assert family.resolved_from.overall != plain.resolved_from.overall
    compared = compare_areas(store, ["Brighton and Hove", "Hanover"], preset="family").areas[0]
    assert family.resolved_from.overall == compared.overall


def test_a_small_area_named_as_itself_has_nothing_to_add(store):
    for ref in ("LS6 3HN", "E01000001"):  # a postcode, a small area's own code
        assert area_profile(store, ref).resolved_from is None
        assert explain_score(store, ref).resolved_from is None
        assert resolve_area(store, ref)[1] is None


def test_resolve_lsoa_is_unchanged_and_named_area_is_compares_rule(store):
    for ref in ("Headingley", "E02000001", "Brighton and Hove", "LS6 3HN"):
        assert resolve_lsoa(store, ref) == resolve_area(store, ref)[0]
    suburb = search_place(store, "Headingley", limit=1)[0]
    assert named_area(store, suburb) == ("msoa", "E02000001")
    postcode = search_place(store, "LS6 3HN", limit=1)[0]
    assert named_area(store, postcode) is None


# ---------------------------------------------------------------- found by the v0.7.2 pass


def test_a_council_is_profiled_by_a_small_area_inside_it(store, monkeypatch):
    """A council with no point of its own takes its namesake place's small area ("Leeds"
    the city). The first namesake was taken wherever it was: "Croydon" was profiled as a
    village of that name in Cambridgeshire, and the card then called it one small area of
    Croydon, with the borough's score. 24 of 481 council names on the full pack."""
    from lix_api.models import Place
    from lix_api.services import areas, search, whole
    from lix_api.services.scoring import resolve_weights

    council = Place(kind="lad", name="Cardiff", code="W06000015")
    elsewhere = Place(kind="place", name="Cardiff", lsoa21cd="E01000007", detail="Bristol")
    at_home = Place(kind="place", name="Cardiff", lsoa21cd="W01001880", detail="Cardiff")
    inside = {"W01001880", "W01001881"}

    monkeypatch.setattr(search, "search_place", lambda *a, **k: [council, elsewhere, at_home])
    assert search.resolve_area(store, "Cardiff")[0] == "W01001880"
    # No namesake inside: the council's most populous small area, never the one elsewhere
    monkeypatch.setattr(search, "search_place", lambda *a, **k: [council, elsewhere])
    assert search.resolve_area(store, "Cardiff")[0] in inside
    # And nothing says "one small area of X" about a small area that is not in X
    _, themes, multipliers = resolve_weights(store)

    def named(code):
        card = whole.card_of(store, code, council, themes, multipliers)
        return areas.resolved_from(store, council, code, card)

    assert named("E01000007") is None
    assert named("W01001880").code == "W06000015"


def test_a_neighbourhood_goes_by_its_own_name(store):
    """ "Edinburgh as a whole scores 63" was the score of the one neighbourhood the city's
    point falls in. The score is that neighbourhood's, so the name is too, and the city is named
    beside it: Brighton's point is in Hanover."""
    brighton = area_profile(store, "Brighton")
    assert (brighton.level, brighton.neighbourhood) == ("msoa", "Hanover")
    named = brighton.resolved_from
    assert (named.kind, named.name, named.code) == ("place", "Brighton", brighton.code)
    assert named.overall is None and named.themes == {}
    # Where the neighbourhood has the name, or was asked for by its code, there is no other
    for ref in ("Headingley", "E02000002"):
        assert area_profile(store, ref).resolved_from is None


def test_a_ranking_scores_a_neighbourhood_whole_whatever_the_scope_cuts(store):
    """A circle that takes in one small area of a neighbourhood ranked the neighbourhood
    by that small area alone: "Guiseley East & South" 75 in a ranking near Headingley, 70
    on its own card. A row is the neighbourhood's own score, to the same two decimals a
    comparison gives it."""
    whole = {
        a.code: a.overall
        for a in compare_areas(store, ["E02000001", "E02000002", "Hanover", "Cathays"]).areas
    }
    # 300 m around Leeds 044A takes in one of Headingley's two small areas
    near = rank_areas(store, within="E01000001", radius_km=0.3, level="msoa").results
    assert [r.code for r in near] == ["E02000001"]
    assert near[0].overall == whole["E02000001"]
    # Unscoped, every neighbourhood's row is the comparison's figure, digit for digit
    for row in rank_areas(store, level="msoa", limit=50).results:
        if row.code in whole:
            assert row.overall == whole[row.code], row.code
    # The urban filter keeps or drops a neighbourhood whole: a row is never its urban part
    for urban in (True, False):
        for row in rank_areas(store, level="msoa", urban=urban, limit=50).results:
            if row.code in whole:
                assert row.overall == whole[row.code], (urban, row.code)


def test_a_small_area_has_one_score_to_one_decimal_everywhere(store):
    profile = area_profile(store, "LS6 3HN")
    compared = compare_areas(store, ["LS6 3HN", "Hanover"]).areas[0]
    assert (compared.level, compared.code) == ("lsoa", profile.lsoa21cd)
    assert compared.overall == profile.overall
    ranked = rank_areas(store, level="lsoa", limit=50).results
    assert next(r for r in ranked if r.code == profile.lsoa21cd).overall == profile.overall
