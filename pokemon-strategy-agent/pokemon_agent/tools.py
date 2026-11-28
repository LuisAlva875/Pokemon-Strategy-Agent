"""Tools que el agente puede invocar (consultas, agrupacion, ranking)

Principio de diseno: los CALCULOS los hace el codigo (determinista, barato,
verificable); el modelo se encarga de ENTENDER la pregunta, ELEGIR la tool,
y EXPLICAR el resultado. Asi el LLM no inventa estadisticas.

Las docstrings importan: ADK se las pasa a Gemini como descripcion de la tool.
Todas las tools devuelven dicts serializables; ante un error devuelven
{"error": "..."} para que el modelo pueda corregir o informar al usuario
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict
from typing import Optional

from .pokeapi import (
    MAX_SPECIES_ID,
    PokeAPIClient,
    PokeAPIError,
    id_from_url,
    slugify,
)

# Los 18 tipos "clasicos" (se excluyen 'stellar', 'unknown', 'shadow')
TYPES = [
    "normal", "fire", "water", "electric", "grass", "ice", "fighting", "poison",
    "ground", "flying", "psychic", "bug", "rock", "ghost", "dragon", "dark",
    "steel", "fairy",
]

# ----------------------------------------------------------------------------
# Cliente compartido y tabla de tipos
# ----------------------------------------------------------------------------
_client: PokeAPIClient | None = None
_chart: "TypeChart | None" = None


def get_client() -> PokeAPIClient:
    global _client
    if _client is None:
        _client = PokeAPIClient()
    return _client


def set_client(client: PokeAPIClient | None) -> None:
    """Permite inyectar un cliente (tests) y reinicia la tabla de tipos"""
    global _client, _chart
    _client, _chart = client, None


class TypeChart:
    """Tabla de efectividad entre tipos, construida desde PokeAPI (/type/{x})"""

    def __init__(self, client: PokeAPIClient) -> None:
        raw, errors = client.get_many("type", TYPES)
        if errors:
            raise PokeAPIError(f"No se pudo construir la tabla de tipos: {errors}")
        self._rel: dict[str, dict[str, set[str]]] = {}
        for t in TYPES:
            dr = raw[t]["damage_relations"]
            self._rel[t] = {
                "double": {x["name"] for x in dr["double_damage_to"]},
                "half": {x["name"] for x in dr["half_damage_to"]},
                "none": {x["name"] for x in dr["no_damage_to"]},
            }

    def single(self, attacker: str, defender: str) -> float:
        rel = self._rel[attacker]
        if defender in rel["none"]:
            return 0.0
        if defender in rel["double"]:
            return 2.0
        if defender in rel["half"]:
            return 0.5
        return 1.0

    def multiplier(self, attacker: str, defender_types: list[str]) -> float:
        m = 1.0
        for d in defender_types:
            m *= self.single(attacker, d)
        return m

    def weaknesses(self, types: list[str]) -> dict[str, float]:
        return {a: m for a in TYPES if (m := self.multiplier(a, types)) > 1}

    def resistances(self, types: list[str]) -> dict[str, float]:
        return {a: m for a in TYPES if 0 < (m := self.multiplier(a, types)) < 1}

    def immunities(self, types: list[str]) -> list[str]:
        return [a for a in TYPES if self.multiplier(a, types) == 0]

    def super_effective_targets(self, attacker: str) -> list[str]:
        return sorted(self._rel[attacker]["double"] & set(TYPES))


def _type_chart() -> TypeChart:
    global _chart
    if _chart is None:
        _chart = TypeChart(get_client())
    return _chart


# ----------------------------------------------------------------------------
# Helpers internos
# ----------------------------------------------------------------------------
def _clip(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def _gen_species_ids(generation) -> list[int]:
    gen = get_client().get_generation(generation)
    return sorted(id_from_url(s["url"]) for s in gen["pokemon_species"])


def _resolve_pool(
    candidates: Optional[list[str]],
    generations: Optional[list[int]],
    limit: int,
) -> list:
    """Lista de claves (nombres o ids) a evaluar. Prioridad: candidatos > generaciones"""
    if candidates:
        return list(candidates)[:limit]
    pool: list[int] = []
    for g in generations or [1]:
        pool.extend(_gen_species_ids(g))
    return pool[:limit]


def _role(p: dict) -> str:
    """Heuristica simple de 'rol' a partir de las stats base"""
    s = p["stats"]
    atk, spa, spe = s["attack"], s["special-attack"], s["speed"]
    bulk = s["hp"] + s["defense"] + s["special-defense"]
    top_off = max(atk, spa)
    if bulk >= 270 and top_off < 100:
        return "Tanque / Muro"
    if atk >= 90 and spa >= 90 and abs(atk - spa) < 15:
        return "Atacante mixto"
    if spe >= 100 and top_off >= 80:
        return "Atacante veloz"
    if atk >= 85 and atk >= spa + 15:
        return "Atacante fisico"
    if spa >= 85 and spa >= atk + 15:
        return "Atacante especial"
    if bulk >= 240:
        return "Semi-tanque"
    return "Soporte / Equilibrado"


def _bst_tier(bst: int) -> str:
    if bst >= 600:
        return "Elite (BST >= 600)"
    if bst >= 500:
        return "Alto (500-599)"
    if bst >= 400:
        return "Medio (400-499)"
    return "Bajo (< 400)"


def _speed_tier(speed: int) -> str:
    if speed >= 100:
        return "Rapido (>= 100)"
    if speed >= 70:
        return "Medio (70-99)"
    return "Lento (< 70)"


# ----------------------------------------------------------------------------
# TOOL 1: informacion de un Pokemon
# ----------------------------------------------------------------------------
def get_pokemon_info(name_or_id: str) -> dict:
    """Obtiene la ficha de UN Pokemon: tipos, stats base, habilidades, generacion,
    si es legendario/mitico, y sus debilidades, resistencias e inmunidades

    Args:
        name_or_id: Nombre en ingles (ej. "charizard", "mr mime") o numero de Pokedex
    """
    try:
        client = get_client()
        p = client.get_pokemon_summary(name_or_id)
        species = client.get_species(p["id"])
        chart = _type_chart()
        return {
            **p,
            "generation": species["generation"]["name"],
            "is_legendary": species["is_legendary"],
            "is_mythical": species["is_mythical"],
            "weaknesses": chart.weaknesses(p["types"]),
            "resistances": chart.resistances(p["types"]),
            "immunities": chart.immunities(p["types"]),
        }
    except PokeAPIError as exc:
        return {"error": str(exc)}


# ----------------------------------------------------------------------------
# TOOL 2: matchups de un tipo
# ----------------------------------------------------------------------------
def get_type_matchups(type_name: str) -> dict:
    """Devuelve contra que tipos es fuerte, debil o inutil un tipo cuando ATACA,
    y de que tipos recibe mas o menos dano cuando DEFIENDE

    Args:
        type_name: Uno de los 18 tipos en ingles (fire, water, grass, )
    """
    t = slugify(type_name)
    if t not in TYPES:
        return {"error": f"Tipo invalido '{type_name}'. Opciones: {TYPES}"}
    try:
        chart = _type_chart()
    except PokeAPIError as exc:
        return {"error": str(exc)}
    return {
        "type": t,
        "attacking_super_effective_vs": chart.super_effective_targets(t),
        "attacking_not_very_effective_vs": [d for d in TYPES if chart.single(t, d) == 0.5],
        "attacking_no_effect_vs": [d for d in TYPES if chart.single(t, d) == 0],
        "defending_weak_to": chart.weaknesses([t]),
        "defending_resists": chart.resistances([t]),
        "defending_immune_to": chart.immunities([t]),
    }


# ----------------------------------------------------------------------------
# TOOL 3 (caso de uso 1): equipo recomendado
# ----------------------------------------------------------------------------
_WEIGHTS = {  # stats, ofensiva (typing), defensa (typing), velocidad
    "balanced": (0.35, 0.30, 0.25, 0.10),
    "offensive": (0.30, 0.40, 0.10, 0.20),
    "defensive": (0.30, 0.15, 0.45, 0.10),
}


def _score_candidate(p: dict, chart: TypeChart, opp: list[str], strategy: str) -> dict:
    s = p["stats"]
    bulk = (s["hp"] + s["defense"] + s["special-defense"]) / 450
    stats_n = (
        0.5 * _clip(p["bst"] / 720)
        + 0.25 * _clip(max(s["attack"], s["special-attack"]) / 180)
        + 0.25 * _clip(bulk)
    )
    speed_n = _clip(s["speed"] / 150)

    if opp:
        # Ofensiva: mejor multiplicador STAB contra cada tipo rival (promedio)
        off = sum(max(chart.single(t, o) for t in p["types"]) for o in opp) / len(opp)
        off_n = _clip(off / 2)
        # Defensiva: dano que recibiria de cada tipo rival atacando (promedio)
        dmg = sum(chart.multiplier(o, p["types"]) for o in opp) / len(opp)
        def_n = _clip((2 - dmg) / 2)
    else:
        # Sin rival definido: cobertura generica y solidez defensiva general
        hits = {d for t in p["types"] for d in chart.super_effective_targets(t)}
        off_n = _clip(len(hits) / 9)
        def_n = len([a for a in TYPES if chart.multiplier(a, p["types"]) <= 1]) / len(TYPES)

    w = _WEIGHTS[strategy]
    score = w[0] * stats_n + w[1] * off_n + w[2] * def_n + w[3] * speed_n
    return {
        "pokemon": p,
        "score": score,
        "breakdown": {
            "stats": round(stats_n, 3), "ofensiva": round(off_n, 3),
            "defensa": round(def_n, 3), "velocidad": round(speed_n, 3),
        },
        "weak": chart.weaknesses(p["types"]),
    }


def recommend_team(
    team_size: int = 6,
    opponent_types: Optional[list[str]] = None,
    generations: Optional[list[int]] = None,
    candidates: Optional[list[str]] = None,
    strategy: str = "balanced",
    exclude_legendary: bool = True,
    pool_limit: int = 200,
) -> dict:
    """Arma el mejor equipo de N Pokemon para un combate. Evalua un grupo de
    candidatos (por generacion o lista explicita), puntua stats + ventaja de tipos
    contra el rival + solidez defensiva + velocidad, y elige el equipo evitando
    que todos compartan las mismas debilidades

    Args:
        team_size: Cuantos Pokemon tendra el equipo (1-6 tipico)
        opponent_types: Tipos del rival si se conocen (ej. ["water","flying"])
            Si se omite, se arma un equipo general solido
        generations: Generaciones (1-9) de donde salen los candidatos. Por defecto [1]
        candidates: Lista explicita de Pokemon a considerar (anula 'generations')
        strategy: "balanced", "offensive" o "defensive"
        exclude_legendary: Si es True, excluye legendarios y miticos
        pool_limit: Maximo de candidatos a evaluar (controla llamadas a la API)
    """
    strategy = strategy if strategy in _WEIGHTS else "balanced"
    team_size = int(_clip(team_size, 1, 12))
    opp = [slugify(t) for t in (opponent_types or [])]
    bad = [t for t in opp if t not in TYPES]
    if bad:
        return {"error": f"Tipos rivales invalidos: {bad}. Opciones: {TYPES}"}

    try:
        client = get_client()
        chart = _type_chart()
        pool = _resolve_pool(candidates, generations, pool_limit)
        summaries, errors = client.get_pokemon_summaries(pool)
    except PokeAPIError as exc:
        return {"error": str(exc)}
    if not summaries:
        return {"error": "No se pudo obtener ningun candidato", "details": errors}

    scored = sorted(
        (_score_candidate(p, chart, opp, strategy) for p in summaries),
        key=lambda c: c["score"], reverse=True,
    )

    if exclude_legendary:
        head = scored[: max(30, team_size * 6)]
        species, _ = client.get_many("pokemon-species", [c["pokemon"]["id"] for c in head])
        banned = {
            sid for sid, sp in species.items() if sp["is_legendary"] or sp["is_mythical"]
        }
        scored = [c for c in scored if c["pokemon"]["id"] not in banned]

    # Seleccion voraz con penalizacion por debilidades compartidas / tipos repetidos
    chosen: list[dict] = []
    remaining = list(scored)
    while remaining and len(chosen) < team_size:
        team_weak = Counter(a for m in chosen for a in m["weak"])
        team_typesets = {tuple(sorted(m["pokemon"]["types"])) for m in chosen}

        def adjusted(c: dict) -> float:
            overlap = sum(1 for a in c["weak"] if team_weak.get(a, 0) >= 1)
            quad = sum(1 for m in c["weak"].values() if m >= 4)
            dup = 0.08 if tuple(sorted(c["pokemon"]["types"])) in team_typesets else 0.0
            return c["score"] - 0.03 * overlap - 0.05 * quad - dup

        best = max(remaining, key=adjusted)
        chosen.append(best)
        remaining.remove(best)

    team_weak_count = Counter(a for m in chosen for a in m["weak"])
    covered = {
        o for o in opp
        if any(chart.single(t, o) >= 2 for m in chosen for t in m["pokemon"]["types"])
    }
    return {
        "criteria": {
            "team_size": team_size, "opponent_types": opp, "strategy": strategy,
            "generations": generations or ([] if candidates else [1]),
            "exclude_legendary": exclude_legendary, "pool_evaluated": len(summaries),
        },
        "team": [
            {
                "name": m["pokemon"]["name"], "types": m["pokemon"]["types"],
                "stats": m["pokemon"]["stats"], "bst": m["pokemon"]["bst"],
                "score": round(m["score"], 3), "score_breakdown": m["breakdown"],
                "weak_to": m["weak"],
            }
            for m in chosen
        ],
        "team_shared_weaknesses": {a: n for a, n in team_weak_count.most_common() if n >= 2},
        "opponent_types_hit_super_effectively": sorted(covered),
        "opponent_types_not_covered": sorted(set(opp) - covered),
        "scoring_note": (
            "Puntaje heuristico (stats, ventaja de tipos, defensa, velocidad) "
            "No considera movimientos, habilidades ni objetos"
        ),
        "fetch_errors": errors or None,
    }


# ----------------------------------------------------------------------------
# TOOL 4 (caso de uso 2): agrupar y clasificar
# ----------------------------------------------------------------------------
def classify_pokemon(
    criterion: str = "type",
    names: Optional[list[str]] = None,
    generation: Optional[int] = None,
    type_filter: Optional[str] = None,
    limit: int = 60,
) -> dict:
    """Agrupa Pokemon segun un criterio y devuelve los grupos, estadisticas por
    grupo y una tabla Markdown lista para mostrar

    Args:
        criterion: "type" (tipo primario), "role" (atacante/tanque/),
            "bst_tier" (poder total), "speed_tier" (velocidad)
        names: Lista explicita de Pokemon a agrupar (opcional)
        generation: Generacion (1-9) de donde tomar los Pokemon si no hay 'names'
        type_filter: Limita el conjunto a un tipo (ej. "dragon") (opcional)
        limit: Maximo de Pokemon a procesar (controla llamadas a la API)
    """
    classifiers = {
        "type": lambda p: p["types"][0].capitalize(),
        "role": _role,
        "bst_tier": lambda p: _bst_tier(p["bst"]),
        "speed_tier": lambda p: _speed_tier(p["stats"]["speed"]),
    }
    criterion = slugify(criterion).replace("-", "_")
    if criterion not in classifiers:
        return {"error": f"Criterio invalido. Opciones: {list(classifiers)}"}

    try:
        client = get_client()
        if names:
            pool = list(names)[:limit]
        else:
            ids = _gen_species_ids(generation) if generation else list(range(1, 152))
            if type_filter:
                t = slugify(type_filter)
                if t not in TYPES:
                    return {"error": f"Tipo invalido '{type_filter}'. Opciones: {TYPES}"}
                of_type = {
                    id_from_url(e["pokemon"]["url"]) for e in client.get_type(t)["pokemon"]
                }
                ids = [i for i in ids if i in of_type]
            pool = ids[:limit]
        summaries, errors = client.get_pokemon_summaries(pool)
    except PokeAPIError as exc:
        return {"error": str(exc)}
    if not summaries:
        return {"error": "No se obtuvo ningun Pokemon con esos filtros", "details": errors}

    groups: dict[str, list[dict]] = defaultdict(list)
    for p in summaries:
        groups[classifiers[criterion](p)].append(p)

    rows, out = [], {}
    for g, members in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        avg_bst = round(sum(m["bst"] for m in members) / len(members))
        strongest = max(members, key=lambda m: m["bst"])["name"]
        shown = [m["name"] for m in members][:12]
        out[g] = {"count": len(members), "avg_bst": avg_bst, "strongest": strongest}
        more = f" (+{len(members) - 12} mas)" if len(members) > 12 else ""
        rows.append(
            f"| {g} | {len(members)} | {avg_bst} | {strongest} | {', '.join(shown)}{more} |"
        )
    table = (
        "| Grupo | Cantidad | BST prom. | Mas fuerte | Miembros |\n"
        "|---|---|---|---|---|\n" + "\n".join(rows)
    )
    return {
        "criterion": criterion,
        "total_classified": len(summaries),
        "groups": out,
        "markdown_table": table,
        "fetch_errors": errors or None,
    }


# ----------------------------------------------------------------------------
# TOOL 5 (caso de uso 3): comparar generaciones
# ----------------------------------------------------------------------------
def _norm(values: dict[int, float]) -> dict[int, float]:
    lo, hi = min(values.values()), max(values.values())
    return {k: (v - lo) / (hi - lo) if hi > lo else 1.0 for k, v in values.items()}


def compare_generations(
    generations: Optional[list[int]] = None,
    criterion: str = "overall",
    sample_size: int = 40,
) -> dict:
    """Compara generaciones de Pokemon y las ordena por un criterio de "completitud"

    Metricas calculadas por generacion: cantidad de especies, tipos representados,
    balance de tipos (0-1; 1 = distribucion perfectamente pareja), movimientos
    introducidos y (opcional) BST promedio

    Args:
        generations: Generaciones (1-9) a comparar. Por defecto todas (1-9)
        criterion: "overall" (promedio normalizado de especies + balance de tipos +
            movimientos), "species_count", "type_balance", "moves_introduced"
            o "avg_base_stats" (usa una muestra; mas llamadas a la API)
        sample_size: Pokemon por generacion para 'avg_base_stats'
    """
    gens = sorted(set(generations or range(1, 10)))
    criterion = slugify(criterion).replace("-", "_")
    valid = ["overall", "species_count", "type_balance", "moves_introduced", "avg_base_stats"]
    if criterion not in valid:
        return {"error": f"Criterio invalido. Opciones: {valid}"}

    try:
        client = get_client()
        gen_data = {g: client.get_generation(g) for g in gens}
        species_ids = {
            g: {id_from_url(s["url"]) for s in d["pokemon_species"]} for g, d in gen_data.items()
        }
        # Conteo de Pokemon por tipo dentro de cada generacion (18 llamadas a /type)
        type_raw, errors = client.get_many("type", TYPES)
        if errors:
            raise PokeAPIError(f"Error obteniendo tipos: {errors}")
    except PokeAPIError as exc:
        return {"error": str(exc)}

    per_type: dict[int, Counter] = {g: Counter() for g in gens}
    for t, raw in type_raw.items():
        for entry in raw["pokemon"]:
            pid = id_from_url(entry["pokemon"]["url"])
            if pid > MAX_SPECIES_ID:
                continue
            for g in gens:
                if pid in species_ids[g]:
                    per_type[g][t] += 1

    metrics: dict[int, dict] = {}
    for g in gens:
        counts = per_type[g]
        total = sum(counts.values())
        entropy = -sum((c / total) * math.log(c / total) for c in counts.values()) if total else 0
        metrics[g] = {
            "generation": g,
            "region": (gen_data[g].get("main_region") or {}).get("name"),
            "species_count": len(species_ids[g]),
            "types_represented": len(counts),
            "type_balance": round(entropy / math.log(len(TYPES)), 3),
            "moves_introduced": len(gen_data[g]["moves"]),
            "new_types_introduced": [t["name"] for t in gen_data[g]["types"]],
        }

    if criterion == "avg_base_stats":
        for g in gens:
            ids = sorted(species_ids[g])
            step = max(1, len(ids) // max(1, sample_size))
            sample = ids[::step][:sample_size]
            summaries, _ = client.get_pokemon_summaries(sample)
            metrics[g]["avg_base_stats"] = (
                round(sum(p["bst"] for p in summaries) / len(summaries), 1) if summaries else 0
            )
            metrics[g]["sampled_pokemon"] = len(summaries)

    if criterion == "overall":
        parts = [_norm({g: metrics[g][k] for g in gens})
                 for k in ("species_count", "type_balance", "moves_introduced")]
        for g in gens:
            metrics[g]["overall_score"] = round(sum(p[g] for p in parts) / len(parts), 3)

    key = "overall_score" if criterion == "overall" else criterion
    ranking = sorted(metrics.values(), key=lambda m: m[key], reverse=True)
    return {
        "criterion": criterion,
        "ranking_metric": key,
        "winner": ranking[0]["generation"],
        "ranking": ranking,
        "methodology": (
            "Especies por generacion segun /generation. Balance de tipos = entropia de "
            "Shannon normalizada sobre la distribucion de Pokemon por tipo (un Pokemon "
            "de doble tipo cuenta en ambos). Solo formas base (ids <= 1025)"
        ),
    }


# ----------------------------------------------------------------------------
# TOOL 6 (caso de uso 4, creativo): duelo cara a cara
# ----------------------------------------------------------------------------
def compare_pokemon_duel(pokemon_a: str, pokemon_b: str) -> dict:
    """Simula "en papel" un duelo 1 vs 1 entre dos Pokemon: ventaja de tipos en ambas
    direcciones, quien ataca primero, y cuanto dano relativo se harian segun su
    mejor categoria ofensiva contra la defensa correspondiente del rival

    Args:
        pokemon_a: Nombre o numero del primer Pokemon
        pokemon_b: Nombre o numero del segundo Pokemon
    """
    try:
        client = get_client()
        chart = _type_chart()
        a = client.get_pokemon_summary(pokemon_a)
        b = client.get_pokemon_summary(pokemon_b)
    except PokeAPIError as exc:
        return {"error": str(exc)}

    def pressure(att: dict, dfn: dict) -> dict:
        sa, sd = att["stats"], dfn["stats"]
        physical = sa["attack"] >= sa["special-attack"]
        off = sa["attack"] if physical else sa["special-attack"]
        bulk = sd["hp"] * (sd["defense"] if physical else sd["special-defense"])
        best_type, mult = max(
            ((t, chart.multiplier(t, dfn["types"])) for t in att["types"]), key=lambda x: x[1]
        )
        return {
            "attack_category": "fisico" if physical else "especial",
            "best_stab_type": best_type,
            "type_multiplier": mult,
            "pressure_index": round(off * mult * 1.5 / bulk * 1000, 2),  # 1.5 = STAB
        }

    pa, pb = pressure(a, b), pressure(b, a)
    sa, sb = a["stats"]["speed"], b["stats"]["speed"]
    first = a["name"] if sa > sb else b["name"] if sb > sa else "empate de velocidad"
    ia, ib = pa["pressure_index"], pb["pressure_index"]
    if abs(ia - ib) / max(ia, ib, 1e-9) < 0.10:
        verdict = f"Muy parejo; ventaja leve para quien ataca primero ({first})"
    else:
        verdict = f"Ventaja en papel para {a['name'] if ia > ib else b['name']}"
    return {
        "a": {**{k: a[k] for k in ("name", "types", "stats", "bst")}, **pa},
        "b": {**{k: b[k] for k in ("name", "types", "stats", "bst")}, **pb},
        "moves_first": first,
        "verdict": verdict,
        "caveat": "Modelo simplificado: ignora movimientos reales, habilidades, objetos y nivel",
    }


ALL_TOOLS = [
    get_pokemon_info,
    get_type_matchups,
    recommend_team,
    classify_pokemon,
    compare_generations,
    compare_pokemon_duel,
]