"""Capa de acceso a datos: wrapper de PokeAPI (https://pokeapi.co/api/v2)

Responsabilidades:
  * Hacer las peticiones HTTP (con reintentos y timeout)
  * Cachear en memoria para no repetir llamadas (PokeAPI pide hacerlo)
  * Contar llamadas de red vs. aciertos de caché (para el reporte del README)
  * Reducir las respuestas enormes de la API a resúmenes compactos
    (importante: menos datos = menos tokens enviados al modelo)
"""
from __future__ import annotations

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Iterable

import httpx

BASE_URL = "https://pokeapi.co/api/v2"
STAT_ORDER = ["hp", "attack", "defense", "special-attack", "special-defense", "speed"]
# Los ids <= 1025 son especies "base"; los mayores son formas alternativas
MAX_SPECIES_ID = 1025

_ROMAN = {1: "i", 2: "ii", 3: "iii", 4: "iv", 5: "v", 6: "vi", 7: "vii", 8: "viii", 9: "ix"}


class PokeAPIError(Exception):
    """Error al consultar PokeAPI (no encontrado, red caída, etc.)"""


@dataclass
class CallStats:
    network_calls: int = 0
    cache_hits: int = 0
    errors: int = 0


def slugify(value: Any) -> str:
    """'Mr. Mime' -> 'mr-mime', 'Farfetch'd' -> 'farfetchd'."""
    text = str(value).strip().lower()
    text = re.sub(r"[.'’:]", "", text)
    return re.sub(r"[\s_]+", "-", text)


def id_from_url(url: str) -> int:
    return int(url.rstrip("/").split("/")[-1])


def summarize_pokemon(raw: dict) -> dict:
    """Respuesta cruda de /pokemon/{x} -> resumen compacto."""
    stats = {s["stat"]["name"]: s["base_stat"] for s in raw["stats"]}
    ordered = {k: stats.get(k, 0) for k in STAT_ORDER}
    return {
        "id": raw["id"],
        "name": raw["name"],
        "types": [t["type"]["name"] for t in sorted(raw["types"], key=lambda t: t["slot"])],
        "stats": ordered,
        "bst": sum(ordered.values()),  # Base Stat Total
        "height_m": raw["height"] / 10,
        "weight_kg": raw["weight"] / 10,
        "abilities": [a["ability"]["name"] for a in raw["abilities"]],
    }


class PokeAPIClient:
    def __init__(
        self,
        base_url: str = BASE_URL,
        timeout: float = 15.0,
        max_retries: int = 3,
        http: httpx.Client | None = None,
    ) -> None:
        self.base_url = base_url
        self.max_retries = max_retries
        self._http = http or httpx.Client(
            timeout=timeout,
            headers={"User-Agent": "pokemon-strategy-agent/1.0 (academic project)"},
        )
        self._cache: dict[str, dict] = {}
        self._lock = threading.Lock()
        self.stats = CallStats()

    # ---------- núcleo HTTP ----------
    def _get(self, path: str) -> dict:
        with self._lock:
            if path in self._cache:
                self.stats.cache_hits += 1
                return self._cache[path]

        url = f"{self.base_url}/{path}"
        last_exc: Exception | None = None
        for attempt in range(self.max_retries):
            try:
                resp = self._http.get(url)
                if resp.status_code == 404:
                    raise PokeAPIError(f"No encontrado en PokeAPI: '{path}'")
                resp.raise_for_status()
                data = resp.json()
                with self._lock:
                    self.stats.network_calls += 1
                    self._cache[path] = data
                return data
            except PokeAPIError:
                with self._lock:
                    self.stats.errors += 1
                raise
            except httpx.HTTPError as exc:  # red, timeout, 5xx -> reintentar
                last_exc = exc
                time.sleep(0.5 * 2**attempt)

        with self._lock:
            self.stats.errors += 1
        raise PokeAPIError(f"Fallo de red consultando '{path}': {last_exc}")

    @staticmethod
    def _key(key: Any) -> str:
        return str(key) if isinstance(key, int) else slugify(key)

    # ---------- endpoints ----------
    def get_pokemon(self, name_or_id: Any) -> dict:
        return self._get(f"pokemon/{self._key(name_or_id)}")

    def get_pokemon_summary(self, name_or_id: Any) -> dict:
        return summarize_pokemon(self.get_pokemon(name_or_id))

    def get_species(self, name_or_id: Any) -> dict:
        return self._get(f"pokemon-species/{self._key(name_or_id)}")

    def get_type(self, name: str) -> dict:
        return self._get(f"type/{slugify(name)}")

    def get_generation(self, generation: Any) -> dict:
        """Acepta 1..9, 'generation-i', 'gen 3', 'iv', etc."""
        text = slugify(generation).replace("generation-", "").replace("gen-", "").replace("gen", "")
        if text.isdigit():
            n = int(text)
            if n not in _ROMAN:
                raise PokeAPIError(f"Generación fuera de rango (1-9): {generation}")
            return self._get(f"generation/{n}")
        return self._get(f"generation/generation-{text.strip('-')}")

    # ---------- utilidades por lotes ----------
    def get_many(
        self, endpoint: str, keys: Iterable[Any], workers: int = 8
    ) -> tuple[dict[Any, dict], dict[Any, str]]:
        """Descarga varios recursos en paralelo. Devuelve (resultados, errores)"""
        keys = list(keys)

        def one(k: Any):
            try:
                return k, self._get(f"{endpoint}/{self._key(k)}"), None
            except PokeAPIError as exc:
                return k, None, str(exc)

        results: dict[Any, dict] = {}
        errors: dict[Any, str] = {}
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for k, data, err in pool.map(one, keys):
                if err:
                    errors[k] = err
                else:
                    results[k] = data
        return results, errors

    def get_pokemon_summaries(self, keys: Iterable[Any]) -> tuple[list[dict], dict]:
        keys = list(keys)
        raw, errors = self.get_many("pokemon", keys)
        return [summarize_pokemon(raw[k]) for k in keys if k in raw], errors

    def reset_stats(self) -> None:
        self.stats = CallStats()
