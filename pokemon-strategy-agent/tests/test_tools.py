"""Tests offline: usan una PokeAPI simulada (no hace falta red ni API key)"""
import pytest

from pokemon_agent import tools
from pokemon_agent.pokeapi import PokeAPIClient, PokeAPIError, slugify
from pokemon_agent.tools import TYPES

URL = "https://pokeapi.co/api/v2"

# Relaciones minimas (el resto de tipos queda neutro)
REL = {
    "fire": {"double": ["grass", "ice", "bug", "steel"], "half": ["fire", "water", "rock", "dragon"], "none": []},
    "water": {"double": ["fire", "ground", "rock"], "half": ["water", "grass", "dragon"], "none": []},
    "grass": {"double": ["water", "ground", "rock"], "half": ["fire", "grass", "poison", "flying", "bug", "dragon", "steel"], "none": []},
    "electric": {"double": ["water", "flying"], "half": ["electric", "grass", "dragon"], "none": ["ground"]},
    "ground": {"double": ["fire", "electric", "poison", "rock", "steel"], "half": ["grass", "bug"], "none": ["flying"]},
    "flying": {"double": ["grass", "fighting", "bug"], "half": ["electric", "rock", "steel"], "none": []},
}


def _mon(pid, name, types, stats):
    keys = ["hp", "attack", "defense", "special-attack", "special-defense", "speed"]
    return {
        "id": pid, "name": name, "height": 10, "weight": 100,
        "types": [{"slot": i + 1, "type": {"name": t}} for i, t in enumerate(types)],
        "stats": [{"base_stat": v, "stat": {"name": k}} for k, v in zip(keys, stats)],
        "abilities": [{"ability": {"name": "x"}, "is_hidden": False}],
    }


POKEMON = {
    1: _mon(1, "sparky", ["electric"], [60, 60, 50, 100, 70, 110]),
    2: _mon(2, "blazer", ["fire"], [78, 84, 78, 109, 85, 100]),
    3: _mon(3, "leafy", ["grass"], [80, 82, 83, 100, 100, 80]),
    4: _mon(4, "tidal", ["water"], [79, 83, 100, 85, 105, 78]),
    5: _mon(5, "godbird", ["fire", "flying"], [90, 100, 90, 125, 85, 90]),
    6: _mon(6, "rocky", ["ground"], [90, 120, 130, 45, 65, 55]),
}
LEGENDARY = {5}


class FakeClient(PokeAPIClient):
    def __init__(self):
        super().__init__(http=object())

    def _get(self, path):
        self.stats.network_calls += 1
        kind, _, key = path.partition("/")
        if kind == "type":
            r = REL.get(key, {"double": [], "half": [], "none": []})
            ent = lambda names: [{"name": n} for n in names]
            return {
                "damage_relations": {
                    "double_damage_to": ent(r["double"]), "half_damage_to": ent(r["half"]),
                    "no_damage_to": ent(r["none"]),
                },
                "pokemon": [
                    {"pokemon": {"url": f"{URL}/pokemon/{m['id']}/"}, "slot": 1}
                    for m in POKEMON.values() if key in [t["type"]["name"] for t in m["types"]]
                ],
            }
        if kind == "pokemon":
            ident = int(key) if key.isdigit() else next(
                (i for i, m in POKEMON.items() if m["name"] == key), None)
            if ident not in POKEMON:
                raise PokeAPIError(f"No encontrado: {path}")
            return POKEMON[ident]
        if kind == "pokemon-species":
            return {"generation": {"name": "generation-i"}, "is_legendary": int(key) in LEGENDARY,
                    "is_mythical": False}
        if kind == "generation":
            ids = [1, 2, 3, 4, 5, 6] if key in ("1", "generation-1") else [1, 2]
            return {
                "main_region": {"name": "kanto"},
                "pokemon_species": [{"url": f"{URL}/pokemon-species/{i}/"} for i in ids],
                "moves": [{}] * (10 if key in ("1",) else 5),
                "types": [{"name": "fire"}],
            }
        raise PokeAPIError(path)


@pytest.fixture(autouse=True)
def fake():
    tools.set_client(FakeClient())
    yield
    tools.set_client(None)


def test_slugify():
    assert slugify("Mr. Mime") == "mr-mime"
    assert slugify("Farfetch'd") == "farfetchd"


def test_type_chart_multipliers():
    chart = tools._type_chart()
    assert chart.multiplier("water", ["fire"]) == 2
    assert chart.multiplier("electric", ["ground"]) == 0
    assert chart.multiplier("ground", ["fire", "flying"]) == 0  # inmunidad gana
    assert chart.multiplier("grass", ["fire", "flying"]) == 0.25


def test_pokemon_info_has_weaknesses():
    info = tools.get_pokemon_info("blazer")
    assert info["types"] == ["fire"]
    assert info["weaknesses"]["water"] == 2  # agua > fuego
    assert "grass" not in info["weaknesses"]
    assert info["bst"] == 534


def test_pokemon_info_not_found_returns_error():
    assert "error" in tools.get_pokemon_info("missingno")


def test_type_matchups_invalid_type():
    assert "error" in tools.get_type_matchups("cosmic")
    assert "fire" in tools.get_type_matchups("water")["attacking_super_effective_vs"]


def test_recommend_team_against_water_flying_prefers_electric_or_grass():
    res = tools.recommend_team(team_size=3, opponent_types=["water", "flying"], generations=[1])
    names = [m["name"] for m in res["team"]]
    assert len(names) == 3
    assert "godbird" not in names  # legendario excluido
    assert "sparky" in names  # electrico: super efectivo contra ambos
    assert res["opponent_types_not_covered"] == []


def test_recommend_team_can_include_legendary():
    res = tools.recommend_team(team_size=6, generations=[1], exclude_legendary=False)
    assert "godbird" in [m["name"] for m in res["team"]]


def test_recommend_team_validates_types():
    assert "error" in tools.recommend_team(opponent_types=["cosmic"])


def test_classify_by_type_builds_table():
    res = tools.classify_pokemon(criterion="type", generation=1)
    assert res["total_classified"] == 6
    assert "| Grupo |" in res["markdown_table"]
    assert res["groups"]["Fire"]["count"] == 2


def test_classify_with_type_filter_and_roles():
    res = tools.classify_pokemon(criterion="role", generation=1, type_filter="fire")
    assert res["total_classified"] == 2
    assert tools.classify_pokemon(criterion="nope").get("error")


def test_compare_generations_ranking():
    res = tools.compare_generations(generations=[1, 2, 3], criterion="species_count")
    assert res["winner"] == 1
    assert res["ranking"][0]["species_count"] == 6
    overall = tools.compare_generations(generations=[1, 2], criterion="overall")
    assert overall["winner"] == 1 and "overall_score" in overall["ranking"][0]


def test_compare_generations_invalid_criterion():
    assert "error" in tools.compare_generations(criterion="coolness")


def test_duel_type_advantage():
    res = tools.compare_pokemon_duel("tidal", "blazer")
    assert res["a"]["type_multiplier"] == 2  # agua > fuego
    assert "tidal" in res["verdict"]
    assert "error" in tools.compare_pokemon_duel("tidal", "missingno")


def test_client_cache_counts_hits():
    c = tools.get_client()
    c.get_pokemon_summary(1)
    # FakeClient no usa el cache real; verificamos el cache del cliente genuino
    real = PokeAPIClient(http=object())
    real._cache["pokemon/1"] = POKEMON[1]
    real.get_pokemon(1)
    assert real.stats.cache_hits == 1 and real.stats.network_calls == 0