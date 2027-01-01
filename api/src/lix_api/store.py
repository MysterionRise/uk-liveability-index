"""In-memory data store the API answers from, loaded once from data/serve/.

Everything is small enough to hold in memory (about 100 MB): per-LSOA features,
postcodes, places, named areas and points of interest, plus a KD-tree per POI
category for nearest-place queries.
"""

import json
import re
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

import numpy as np
import polars as pl
from scipy.spatial import cKDTree

from lix_core.config import SERVE_SCHEMA_VERSION, IndicatorSpec, Preset, ThemeSpec
from lix_core.geo import lonlat_to_working
from lix_core.paths import data_dir
from lix_core.scoring import RANKED_DIGITS

# A name's English form and the other languages' forms, as the pack's columns call them
# The English name, its alternative ("Londonderry" for Derry) and the other languages
NAME_COLUMNS = ("name", "name_alt", "name_cy", "name_gd", "name_ga")

# Counties whose whole name is also a city's or a town's: they take their longer name, so
# the bare one keeps meaning the place, as "Durham" and "Clackmannan" do since the
# pipeline named them (stage/counties.py). A pack that has these names is unchanged (#330)
COUNTY_RENAMES = {
    "Inverness": "Inverness-shire",
    "Dumfries": "Dumfriesshire",
    "Nairn": "Nairnshire",
    "Wigtown": "Wigtownshire",
}
# A part of a council with a smaller share of its residents than this is not a council
# that the county divides, but a border that runs a street inside the council's: the
# smallest real part is 5% (Nairnshire in Highland), the slivers are under 1% (#331)
MIN_COUNTY_PART = 0.02
# How far from a place's point the things called after it are counted, and its residents
NEAR_POINT_M = 2000
# The least share of the build's points per resident that a nation has of a category held for
# it. In data-2026-11.1 those held are at 20% (Wales's other schools) or more, and those not
# (Ireland's schools and well-run pubs) under 1.5%
HELD_RATE = 0.05
# How far a neighbourhood of a place's own name may begin from the place's point and still be
# that place's: to its nearest small area. In the data of 24 December 2026 the farthest right one
# is Tipton's, 1.80 km. The next in reach is Bishopstown's in Cork at 1.90, whose bare name is 420
# people on the city's edge beside Bishopstown A to E. In Great Britain there is none then until
# 4.0 km, and from there on each is another place of the name (Westfield, Poulton, Newbiggin)
NAMESAKE_M = 1850
# "Walgrave & Moulton" and "Sunnyside and Cliftonville" are each of two places
_AND_IN_A_NAME = re.compile(r"\s*(?:&|,|\band\b)\s*")


def names_in(name: str) -> set[str]:
    """The places that a neighbourhood is called after, folded: "Walgrave & Moulton" is two."""
    from lix_api.services.text import fold

    return set(map(fold, _AND_IN_A_NAME.split(name)))


def settle_counties(features: pl.DataFrame) -> pl.DataFrame:
    """The ``county`` column as every scope reads it: a sliver of a council takes the
    county most of the council lives in (one small area of North Somerset made it the
    best council "in Bristol"), and four counties leave their short name to the town."""
    # Three columns of the hundreds: a copy of the whole table is 220 MB at start-up
    lived_in = features.select("lad_cd", "county", "population")
    parts = (
        lived_in.filter(pl.col("county").is_not_null())
        .group_by("lad_cd", "county")
        .agg(pl.col("population").sum())
        .sort("lad_cd", "population", "county", descending=[False, True, False])
        .with_columns(
            (pl.col("population") / pl.col("population").sum().over("lad_cd")).alias("share"),
            pl.col("county").first().over("lad_cd").alias("rest"),
        )
    )
    slivers = parts.filter(pl.col("share") < MIN_COUNTY_PART).select("lad_cd", "county", "rest")
    county = lived_in.join(
        slivers, on=["lad_cd", "county"], how="left", maintain_order="left"
    ).select(pl.coalesce("rest", "county").replace(COUNTY_RENAMES).alias("county"))
    return features.with_columns(county["county"])


def to_bng(lon: float, lat: float) -> tuple[float, float]:
    """WGS84 → the working CRS the pack's coordinates (``pwc_x``, POI x/y) are in."""
    x, y = lonlat_to_working([lon], [lat])
    return float(x[0]), float(y[0])


class SchemaMismatch(RuntimeError):
    """The data pack is from another layout than this release reads."""


def schema_problem(found, needed: int) -> str:
    """What to do about a pack of schema ``found`` when ``needed`` is read: the remedy
    depends on which of the two is newer. ``make data-download`` follows the checkout's
    schema, so for a pack newer than the app it would fetch the same pack again (#326)."""
    if isinstance(found, int) and found > needed:
        return (
            f"Data pack schema v{found} is newer than this release reads (v{needed}): update "
            "the app to the newest release (README.md, Upgrading), or take a pack of schema "
            f"v{needed} (make data-download DATA_TAG=<a data release of schema {needed}>, "
            "listed in docs/data-releases.md)"
        )
    return (
        f"Data pack schema v{found} is older than this release reads (v{needed}): make down, "
        "make data-download, make up"
    )


@dataclass(eq=False)  # one is only itself, so that what is worked out for it can be kept
class Store:
    serve_dir: Path = field(default_factory=lambda: data_dir("serve"))
    score_cache: dict = field(default_factory=dict, repr=False)
    # What ``known`` has counted: each name is one scan of the points of interest
    called_after: dict = field(default_factory=dict, repr=False)
    known_places: dict = field(default_factory=dict, repr=False)
    # The rules engine's phrase table per locale (services.profiles), built on first use
    profile_tables: dict = field(default_factory=dict, repr=False)
    # How far a measure's figures lie apart, by its column (services.conditions.spread_of)
    spreads: dict = field(default_factory=dict, repr=False)

    @cached_property
    def manifest(self) -> dict:
        manifest = json.loads((self.serve_dir / "manifest.json").read_text())
        version = manifest.get("schema_version", 1)
        if version != SERVE_SCHEMA_VERSION:
            raise SchemaMismatch(schema_problem(version, SERVE_SCHEMA_VERSION))
        return manifest

    @property
    def geography(self) -> dict:
        return self.manifest["geography"]

    @cached_property
    def nation_names(self) -> dict[str, str]:
        return {code: n["name"] for code, n in self.geography["nations"].items()}

    @cached_property
    def nation_aliases(self) -> dict[str, str]:
        """Each nation's folded name in every language the pack knows, and the other
        names people use for it ("Republic of Ireland", "ROI"), → its code ("alba" → S),
        for exact matching: a nation is never a fuzzy search result."""
        from lix_api.services.text import fold

        out: dict[str, str] = {}
        for code, nation in self.geography["nations"].items():
            names = (nation.get("names") or {}).values()
            for name in (nation["name"], *names, *nation.get("aliases", [])):
                out[fold(name)] = code
        return out

    @cached_property
    def scope_aliases(self) -> dict[str, tuple[str, ...]]:
        """Every folded name a scope can be given → the nations it means: a nation's
        names and aliases, and a country's ("UK", "United Kingdom" → England, Wales,
        Scotland, Northern Ireland)."""
        from lix_api.services.text import fold

        out: dict[str, tuple[str, ...]] = {a: (code,) for a, code in self.nation_aliases.items()}
        active = set(self.geography.get("active") or self.geography["nations"])
        for country in self.geography.get("countries", {}).values():
            nations = tuple(n for n in country.get("nations", []) if n in active)
            if not nations:
                continue
            names = (country.get("names") or {}).values()
            aliases = country.get("aliases", [])
            for name in (country.get("name"), country.get("short"), *names, *aliases):
                if name:
                    out.setdefault(fold(name), nations)
        return out

    @cached_property
    def headline_rules(self) -> dict[str, str]:
        """Nation → the base of its headline percentile ("all" or "nation"), from the
        manifest; "all" for a pack made before nations could opt in (#147)."""
        return {
            code: n.get("headline_within", "all") for code, n in self.geography["nations"].items()
        }

    @cached_property
    def region_councils(self) -> dict[str, set[str]]:
        """Folded region name → the council codes in it ("london" → the 33 boroughs), so a
        region works as a scope ("Clapham, London")."""
        from lix_api.services.text import fold

        out: dict[str, set[str]] = {}
        pairs = self.features.select("rgn_nm", "lad_cd").unique()
        for region, lad in pairs.iter_rows():
            if region:
                out.setdefault(fold(region), set()).add(lad)
        return out

    @cached_property
    def region_names(self) -> dict[str, str]:
        """Folded region name → the name as the pack spells it."""
        from lix_api.services.text import fold

        return {fold(r): r for r in self.features["rgn_nm"].unique().to_list() if r}

    @cached_property
    def _county_pairs(self) -> list[tuple[str, str, str]]:
        """(county, council code, nation) for every county and council that share a small
        area. A county is a set of small areas (the features' ``county``): most councils
        lie in one, and the Tees divides Stockton-on-Tees between two. A pack from before
        the column has the councils' own county (Ireland's), read the same way."""
        if "county" in self.features.columns:
            pairs = self.features.select("county", "lad_cd", "nation").unique()
        elif "county" in self.areas.columns:
            pairs = self.areas.filter(pl.col("level") == "lad").select(
                "county", pl.col("code").alias("lad_cd"), "nation"
            )
        else:
            return []
        return [row for row in pairs.iter_rows() if row[0]]

    @cached_property
    def county_councils(self) -> dict[str, set[str]]:
        """Folded county name → the codes of the councils with a small area in it
        (Dublin's four, Devon's ten)."""
        from lix_api.services.text import fold

        out: dict[str, set[str]] = {}
        for county, code, _ in self._county_pairs:
            out.setdefault(fold(county), set()).add(code)
        return out

    @cached_property
    def county_names(self) -> dict[str, str]:
        """Folded county name → the name as the pack spells it."""
        from lix_api.services.text import fold

        return {fold(county): county for county, _, _ in self._county_pairs}

    @cached_property
    def county_council(self) -> dict[str, str]:
        """Folded county name → the code of the council that is all of it and nothing more:
        Orkney is Orkney Islands, and the City of Glasgow is Glasgow City."""
        from lix_api.services.text import fold

        if "county" not in self.features.columns:  # a pack from before the column
            return {}
        small_areas = self.features.select("county", "lad_cd").drop_nulls()
        in_council = small_areas.group_by("lad_cd").len("whole")
        only = small_areas.group_by("county").agg(pl.len(), pl.col("lad_cd").unique())
        only = only.filter(pl.col("lad_cd").list.len() == 1).explode("lad_cd")
        whole = only.join(in_council, on="lad_cd").filter(pl.col("len") == pl.col("whole"))
        return {fold(c): code for c, code in whole.select("county", "lad_cd").iter_rows()}

    @cached_property
    def county_nations(self) -> dict[str, set[str]]:
        """Folded county name → the nations it lies in."""
        from lix_api.services.text import fold

        out: dict[str, set[str]] = {}
        for county, _, nation in self._county_pairs:
            out.setdefault(fold(county), set()).add(nation)
        return out

    @cached_property
    def council_names_folded(self) -> set[str]:
        """Every council's name, folded: what a county's name is checked against."""
        from lix_api.services.text import fold

        return {fold(n) for n in self.features["lad_nm"].unique().to_list() if n}

    @cached_property
    def council_codes(self) -> dict[str, str]:
        """Every council's folded name, in every language → its code."""
        from lix_api.services.text import fold

        lads = self.areas.filter(pl.col("level") == "lad").select("code", *self.area_name_columns)
        return {fold(name): row[0] for row in lads.iter_rows() for name in row[1:] if name}

    @cached_property
    def city_councils(self) -> dict[str, str]:
        """The folded name of each city that has a council to itself, under a longer name →
        the council's code: Edinburgh's is City of Edinburgh."""
        from lix_api.services.search import town_of
        from lix_api.services.text import fold

        cities = self.places.filter(pl.col("place_type") == "City")["name"]
        cities = {fold(name) for name in cities}
        lads = self.areas.filter(pl.col("level") == "lad").select("name", "code")
        named = {fold(town_of(name)): code for name, code in lads.iter_rows()}
        return {name: code for name, code in named.items() if name in cities}

    @cached_property
    def joined_names(self) -> re.Pattern:
        """The councils, counties and regions with an "and" in their names, as they are written
        with "&", and Armagh City without its "City". Not every "&": three thousand
        neighbourhoods have one of their own, and the search is measured by their letters."""
        names = {*self.council_codes, *self.county_names, *self.region_councils}
        forms = []
        for name in sorted((n for n in names if " and " in n), key=len, reverse=True):
            parts = [r"\W+".join(part.split()) for part in name.split(" and ")]
            forms.append(r"\s*&\s*".join(parts).replace(r"\W+city", r"(?:\W+city)?"))
        return re.compile(rf"\b(?:{'|'.join(forms) or '(?!)'})\b", re.IGNORECASE)

    @cached_property
    def whole_names(self) -> frozenset[str]:
        """Every place's and area's folded name, for whether words name something whole."""
        return frozenset(self.place_search_names) | frozenset(self.area_search_names)

    @cached_property
    def town_names(self) -> frozenset[str]:
        """Every city's and town's folded name: an address may give one as its post town."""
        from lix_api.services.text import fold

        towns = self.places.filter(pl.col("place_type").is_in(["City", "Town"]))
        return frozenset(fold(name) for name in towns["name"])

    @cached_property
    def town_parts(self) -> dict[str, tuple[str, list[str]]]:
        """Neighbourhood code → the town it carries the name of and the council's other
        neighbourhoods that do: "Exmouth Brixington" is one of five of Exmouth."""
        from lix_api.services.text import fold

        council_of = dict(self.features.select("lsoa21cd", "lad_cd").iter_rows())
        kinds: dict[tuple[str | None, str], set[str]] = {}
        for name, kind, area in self.places.select("name", "place_type", "lsoa21cd").iter_rows():
            kinds.setdefault((council_of.get(area), fold(name)), set()).add(kind)
        towns: dict[tuple[str, str], list[tuple[str, str]]] = {}
        named = self.features.select("msoa21cd", "msoa_name", "lad_cd").unique("msoa21cd")
        for code, name, council in named.drop_nulls().sort("msoa_name").iter_rows():
            words = name.split()
            # The longest that is a place of this council: "Pembroke Dock" is no part of
            # Pembroke, nor "Stamford Hill" of the Stamford in another county
            for n in range(len(words), 0, -1):
                town = " ".join(words[:n]).rstrip(" ,-")
                kind = kinds.get((council, fold(town)), set())
                if n < len(words) and kind & {"City", "Town"}:
                    towns.setdefault((council, town), []).append((code, name))
                if kind & {"City", "Town", "Village"}:
                    break
        return {
            code: (town, [name for other, name in parts if other != code])
            for (_, town), parts in towns.items()
            if len(parts) > 1
            for code, _ in parts
        }

    @cached_property
    def applicable(self) -> dict[str, list[str]]:
        """Scored indicator → the nations it is built for (the manifest's coverage)."""
        scored = set(self.manifest["scored_indicators"])
        return {
            i["id"]: list(i.get("coverage") or [])
            for i in self.manifest["indicators"]
            if i["id"] in scored
        }

    @cached_property
    def theme_gaps(self) -> dict[str, list[str]]:
        """Nation → themes it declares it cannot cover (shown as limited data)."""
        return {
            code: list(n.get("theme_gaps") or []) for code, n in self.geography["nations"].items()
        }

    @cached_property
    def indicators(self) -> dict[str, IndicatorSpec]:
        # The manifest dumps the computed unit_code beside the fields; the strict model
        # recomputes it
        return {
            i["id"]: IndicatorSpec.model_validate({k: v for k, v in i.items() if k != "unit_code"})
            for i in self.manifest["indicators"]
        }

    @cached_property
    def themes(self) -> dict[str, ThemeSpec]:
        return {k: ThemeSpec.model_validate(v) for k, v in self.manifest["themes"].items()}

    @cached_property
    def presets(self) -> dict[str, Preset]:
        return {k: Preset.model_validate(v) for k, v in self.manifest["presets"].items()}

    @property
    def default_preset(self) -> str:
        return self.manifest["default_preset"]

    @cached_property
    def scored(self) -> list[IndicatorSpec]:
        return [self.indicators[i] for i in self.manifest["scored_indicators"]]

    @cached_property
    def features(self) -> pl.DataFrame:
        features = pl.read_parquet(self.serve_dir / "lsoa_features.parquet")
        return settle_counties(features) if "county" in features.columns else features

    @cached_property
    def ranked(self) -> pl.DataFrame:
        """Each area's nation, its urban/rural class, and its scores in whole hundredths, as the
        page's file has them (``compact_scores`` of the build): the map ranks those. By the full
        figure an area with the wet days of many others but for the last digits of a sum got 70 on
        its card where the map says 85 (#608). Rounded once: a card compares an area in every
        measure."""
        hundredths = ((pl.col(f"n__{spec.id}") * 100).round() for spec in self.scored)
        scores = ((h / 100).round_sig_figs(RANKED_DIGITS) for h in hundredths)
        return self.features.select("nation", "ruc_class", *scores)

    @cached_property
    def neighbourhoods(self) -> pl.DataFrame:
        """A row per neighbourhood with the features of a small area (``services.whole``)."""
        from lix_api.services.whole import neighbourhoods

        return neighbourhoods(self.features)

    @cached_property
    def neighbourhood_index(self) -> dict[str, int]:
        return {code: i for i, code in enumerate(self.neighbourhoods["msoa21cd"].to_list())}

    @cached_property
    def neighbourhood_of(self) -> pl.Series:
        """The row in ``neighbourhoods`` of each small area."""
        codes = self.features["msoa21cd"]
        return codes.replace_strict(self.neighbourhood_index, return_dtype=pl.UInt32)

    @cached_property
    def neighbourhoods_ranked(self) -> pl.DataFrame:
        """``ranked`` among them."""
        from lix_api.services.whole import neighbourhoods_ranked

        return neighbourhoods_ranked(self)

    @cached_property
    def base_features(self) -> pl.DataFrame:
        """Features without the default preset's scores, for re-scoring with any weights."""
        return self.features.select(
            pl.exclude(r"^theme__.*$", r"^theme_pct__.*$", r"^theme_pct_nation__.*$",
                       r"^theme_pct_ruc_class__.*$", r"^theme_pct_all__.*$",
                       r"^theme_coverage__.*$", "overall", "overall_pct",
                       "overall_pct_nation", "overall_pct_ruc_class", "overall_pct_all",
                       "coverage", "band", "headline_within")
        )  # fmt: skip

    @cached_property
    def lsoa_index(self) -> dict[str, int]:
        return {code: i for i, code in enumerate(self.features["lsoa21cd"].to_list())}

    @cached_property
    def wider_areas(self) -> dict[str, tuple[str, int]]:
        """Every neighbourhood and council that is more than one small area → its level, and the
        row of ``features`` of one of its small areas: what has a card besides those."""
        columns = self.features.select("msoa21cd", "lad_cd")
        return {
            code: (level, i)
            for level, column in (("msoa", "msoa21cd"), ("lad", "lad_cd"))
            for i, code in enumerate(columns[column].to_list())
            if code and code not in self.lsoa_index
        }

    @cached_property
    def lsoa_tree(self) -> cKDTree:
        """Population-weighted centroids on the working grid, for nearest-area lookups."""
        f = self.features
        return cKDTree(np.column_stack([f["pwc_x"].to_numpy(), f["pwc_y"].to_numpy()]))

    def known(self, name: str, row: int) -> tuple[int, int]:
        """How well the place in a row of ``places`` is known by a name: the points of
        interest within ``NEAR_POINT_M`` of it that have the name in theirs ("Portobello
        Library"), and the residents of the small areas centred as near."""
        if (name, row) not in self.known_places:
            if name not in self.called_after:
                # "King's Heath" and "Kings Heath Library"
                word = re.escape(name).replace("\\ ", " ").replace("'", "['’]?")
                named = self.pois.filter(pl.col("name").str.contains(rf"\b{word}\b"))
                self.called_after[name] = named.select("x", "y").to_numpy()
            x, y = to_bng(self.places["lon"][row], self.places["lat"][row])
            after = np.hypot(*(self.called_after[name] - (x, y)).T) <= NEAR_POINT_M
            near = self.lsoa_tree.query_ball_point((x, y), NEAR_POINT_M)
            people = self.features["population"][near].sum() if near else 0
            self.known_places[name, row] = int(after.sum()), int(people or 0)
        return self.known_places[name, row]

    @cached_property
    def postcodes(self) -> pl.DataFrame:
        return pl.read_parquet(self.serve_dir / "postcodes.parquet")

    @cached_property
    def places(self) -> pl.DataFrame:
        return pl.read_parquet(self.serve_dir / "places.parquet")

    @cached_property
    def areas(self) -> pl.DataFrame:
        """The neighbourhoods, councils, regions and nations. The pack has no row for Northern
        Ireland's neighbourhoods, which are its small areas (#352): they are put in here, or
        no search finds one by the name a ranking gives it."""
        areas = pl.read_parquet(self.serve_dir / "areas.parquet")
        listed = areas.filter(pl.col("level") == "msoa")["code"]
        missing = self.features.filter(~pl.col("msoa21cd").is_in(listed.implode()))
        # Only where the two are one: a neighbourhood of several has a box of its own
        missing = missing.filter(pl.col("msoa21cd") == pl.col("lsoa21cd"))
        rows = missing.select(
            pl.col("msoa21cd").alias("code"),
            pl.col("msoa_name").alias("name"),
            pl.lit("msoa").alias("level"),
            pl.lit(1).alias("lsoas"),
            *(c for c in areas.columns if c in missing.columns),
        )
        return pl.concat([areas, rows], how="diagonal_relaxed") if rows.height else areas

    @cached_property
    def labelled_areas(self) -> dict[str, list[tuple[str, int]]]:
        """Each neighbourhood's and small area's folded name, in every language → its level
        and the row of ``features`` that has it: what a printed label is read by."""
        from lix_api.services.text import fold

        out: dict[str, list[tuple[str, int]]] = {}
        own = (self.features["msoa21cd"] == self.features["lsoa21cd"]).to_list()
        for level, code, column in (
            ("msoa", "msoa21cd", "msoa_name"),
            ("lsoa", "lsoa21cd", "lsoa21nm"),
        ):
            forms = [column, *(f"{column}_{lang}" for lang in ("cy", "gd", "ga"))]
            forms = [c for c in forms if c in self.features.columns]
            seen = set()
            for i, (area, *names) in enumerate(self.features.select(code, *forms).iter_rows()):
                if area in seen or (level == "lsoa" and own[i]):
                    continue
                seen.add(area)
                for name in {fold(n) for n in names if n}:
                    out.setdefault(name, []).append((level, i))
        return out

    @cached_property
    def place_councils(self) -> list[tuple[str, str]]:
        """The (code, name) of the council each row of ``places`` stands in, by its small area:
        the gazetteer spells seventeen of them another way ("City of Southampton", where the
        areas have "Southampton"), and one list of results had both."""
        columns = ("lsoa21cd", "lad_cd", "lad_nm")
        council = {a: (code, name) for a, code, name in self.features.select(columns).iter_rows()}
        rows = self.places.select("lsoa21cd", "local_authority").iter_rows()
        return [council.get(area) or ("", name) for area, name in rows]

    @cached_property
    def other_councils(self) -> dict[str, str]:
        """A place's id → the council that the gazetteer has for it, where its point falls in
        the next one's small area: a village on a border is looked for in either."""
        from lix_api.services.text import fold

        rows = self.places.select("place_id", "local_authority").iter_rows()
        out = {}
        for (place, name), (code, _) in zip(rows, self.place_councils, strict=True):
            said = self.council_codes.get(fold(name or ""))
            if said and said != code:
                out[place] = said
        return out

    @cached_property
    def own_neighbourhoods(self) -> dict[str, str]:
        """A place's id → the neighbourhood that has exactly its name, where the place's point
        lies in another: Dalkeith's is in Eskbank and Newbattle, and the one called Dalkeith is
        next to it (#565). It is of the same council, the only one there of that name, and
        within ``NAMESAKE_M``. A place that the neighbourhood around its point names as well is
        there: Moulton is in Walgrave & Moulton, and what is called Moulton is Moulton Park at
        the edge of Northampton. Worked out once for all places, for every look-up asks."""
        from lix_api.services.text import fold

        columns = ("msoa_name", "msoa21cd", "lad_cd")
        name_of, area_of, council_of = (self.features[c].to_list() for c in columns)
        folded = {name: fold(name) for name in set(name_of) if name}
        called: dict[tuple[str, str], dict[str, list[int]]] = {}
        for i, name in enumerate(name_of):
            if name:
                areas = called.setdefault((council_of[i], folded[name]), {})
                areas.setdefault(area_of[i], []).append(i)
        centres = self.features.select("pwc_x", "pwc_y").to_numpy()
        out = {}
        # The English names come first in `place_search_names`, a row of the places each
        rows = self.places.select("place_id", "lsoa21cd", "lon", "lat").iter_rows()
        for (place, small, lon, lat), name in zip(rows, self.place_search_names, strict=False):
            i = self.lsoa_index.get(small)
            areas = called.get((council_of[i], name), {}) if i is not None else {}
            if len(areas) != 1 or area_of[i] in areas:
                continue
            if name in names_in(name_of[i] or ""):
                continue
            [(area, members)] = areas.items()
            if np.hypot(*(centres[members] - to_bng(lon, lat)).T).min() <= NAMESAKE_M:
                out[place] = area
        return out

    @cached_property
    def place_name_columns(self) -> list[str]:
        """The places' name columns the search reads: English, then each language's form."""
        return [c for c in NAME_COLUMNS if c in self.places.columns]

    @cached_property
    def place_search_names(self) -> list[str]:
        """Every place name folded, column after column (``""`` where a place lacks a
        form), so index ``i`` names column ``i // places.height`` of row ``i % height``."""
        from lix_api.services.text import fold

        out: list[str] = []
        for column in self.place_name_columns:
            out += [fold(n) if n else "" for n in self.places[column].to_list()]
        return out

    @cached_property
    def postcode_groups(self) -> dict[str, dict[str, dict]]:
        """Postcode districts ("LS6") and sectors ("LS6 3") derived from the postcode
        table: each with its postcode count, the mean point, the bounding box and the
        area its mean point's nearest postcode sits in (#193). Ireland has no open
        postcodes, so the groups are the UK's."""
        from lix_api.services.search import postcode_groups

        return postcode_groups(self.postcodes)

    @cached_property
    def council_names(self) -> dict[str, dict[str, str]]:
        """Each council's English name → its Welsh, Gaelic and Irish forms where the areas
        table has them, for search results' detail lines."""
        lads = self.areas.filter(pl.col("level") == "lad")
        forms = [c for c in ("name_cy", "name_gd", "name_ga") if c in lads.columns]
        out: dict[str, dict[str, str]] = {}
        for row in lads.select("name", *forms).iter_rows(named=True):
            out[row["name"]] = {c[-2:]: row[c] for c in forms if row.get(c)}
        return out

    @cached_property
    def repeated_areas(self) -> set[tuple[str, str, str]]:
        """Areas whose name repeats within their council (search shows their code)."""
        from lix_api.services.search import repeated_area_names

        return repeated_area_names(self.areas, self.features)

    @cached_property
    def area_name_columns(self) -> list[str]:
        return [c for c in NAME_COLUMNS if c in self.areas.columns]

    @cached_property
    def area_search_names(self) -> list[str]:
        """Every area name folded, column after column, like ``place_search_names``."""
        from lix_api.services.text import fold

        out: list[str] = []
        for column in self.area_name_columns:
            out += [fold(n) if n else "" for n in self.areas[column].to_list()]
        return out

    @cached_property
    def areas_called(self) -> dict[str, list[int]]:
        """Folded area name → where ``area_search_names`` has it."""
        out: dict[str, list[int]] = {}
        for i, name in enumerate(self.area_search_names):
            if name:
                out.setdefault(name, []).append(i)
        return out

    @cached_property
    def pois(self) -> pl.DataFrame:
        return pl.read_parquet(self.serve_dir / "pois.parquet")

    @staticmethod
    def _with_hygiene(pubs: pl.DataFrame) -> pl.DataFrame:
        """Each pub as well_run, rated_lower or no_rating, by its last result (docs/methodology.md):
        the one rule for the category of well-run pubs and for the counts beside a list of pubs,
        which said 17 and 26 of one place (#686). The number comes first. Without one the mark of
        Scotland's pass stands, and its "false" is a fail only in a pack that has marked every 4
        and 5 as well run. One built before #570 denies the mark to an old result and to a pub that
        waits for its first: of 859 such pubs in Scotland 186 had failed."""
        rating = pl.col("detail").str.json_path_match("$.rating").cast(pl.Float64, strict=False)
        mark = pl.col("detail").str.json_path_match("$.well_run")
        doubtful = pubs.select(((rating >= 4) & (mark == "false")).any()).item()
        return pubs.with_columns(
            pl.when(rating >= 4).then(pl.lit("well_run"))
            .when(rating < 4).then(pl.lit("rated_lower"))
            .when(mark == "true").then(pl.lit("well_run"))
            .when((mark == "false") & (not doubtful)).then(pl.lit("rated_lower"))
            .otherwise(pl.lit("no_rating"))
            .alias("hygiene")
        )  # fmt: skip

    @cached_property
    def poi_trees(self) -> dict[str, tuple[cKDTree, pl.DataFrame]]:
        """A KD-tree per category, and one for the well-run pubs alone, so a nearest query
        over them finds every one within reach rather than a share of the nearest pubs."""
        trees = {}
        for (category,), df in self.pois.partition_by("category", as_dict=True).items():
            if category == "pub":
                df = self._with_hygiene(df)
            xy = np.column_stack([df["x"].to_numpy(), df["y"].to_numpy()])
            trees[category] = (cKDTree(xy), df)
            if category == "pub":
                well_run = df.filter(pl.col("hygiene") == "well_run")
                if well_run.height:
                    xy = np.column_stack([well_run["x"].to_numpy(), well_run["y"].to_numpy()])
                    trees["well_run_pub"] = (cKDTree(xy), well_run)
        return trees

    @cached_property
    def poi_nations(self) -> dict[str, set[str]]:
        """The nations each category of places is held for. The pack doesn't say, and a nation
        without a source still has a few points nearest to one of its small areas, from just
        over a border (19 of Northern Ireland's schools are Ireland's by that count). So a
        nation counts as held when it has at least ``HELD_RATE`` of the build's points per
        resident."""
        nation = self.features["nation"].to_numpy()
        people = dict(self.features.group_by("nation").agg(pl.col("population").sum()).iter_rows())
        held: dict[str, set[str]] = {"well_run_pub": set()} if "pub" in self.poi_trees else {}
        for category, (tree, _) in self.poi_trees.items():
            _, nearest = self.lsoa_tree.query(tree.data)
            expected = tree.n / sum(people.values())
            held[category] = {
                n for n, residents in people.items()
                if (nation[nearest] == n).sum() >= HELD_RATE * expected * residents
            }  # fmt: skip
        return held

    def warm(self) -> "Store":
        """Load everything up front so the first request isn't slow."""
        for attr in (
            "manifest", "features", "ranked", "lsoa_index", "wider_areas", "postcodes", "places",
            "areas", "place_search_names", "area_search_names", "own_neighbourhoods",
        ):  # fmt: skip
            getattr(self, attr)
        self.poi_nations  # noqa: B018 (and the trees it reads)
        return self


_store: Store | None = None


def get_store() -> Store:
    global _store
    if _store is None:
        _store = Store()
    return _store


def set_store(store: Store) -> None:
    """Swap the store (tests point it at fixture data)."""
    global _store
    _store = store
