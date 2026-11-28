"""Tests de la capa HTTP real, con httpx.MockTransport (sin red)"""
import httpx
import pytest

from pokemon_agent.pokeapi import PokeAPIClient, PokeAPIError


def make_client(handler, retries=3):
    http = httpx.Client(transport=httpx.MockTransport(handler))
    return PokeAPIClient(http=http, max_retries=retries)


def test_caches_repeated_requests():
    calls = []

    def handler(req):
        calls.append(req.url.path)
        return httpx.Response(200, json={"id": 25})

    c = make_client(handler)
    c.get_pokemon("Pikachu")
    c.get_pokemon("pikachu")
    assert len(calls) == 1
    assert (c.stats.network_calls, c.stats.cache_hits) == (1, 1)


def test_404_raises_without_retry():
    n = {"c": 0}

    def handler(req):
        n["c"] += 1
        return httpx.Response(404)

    c = make_client(handler)
    with pytest.raises(PokeAPIError):
        c.get_pokemon("missingno")
    assert n["c"] == 1 and c.stats.errors == 1


def test_retries_on_server_error_then_succeeds(monkeypatch):
    monkeypatch.setattr("pokemon_agent.pokeapi.time.sleep", lambda s: None)
    n = {"c": 0}

    def handler(req):
        n["c"] += 1
        return httpx.Response(503) if n["c"] < 3 else httpx.Response(200, json={"ok": 1})

    c = make_client(handler)
    assert c.get_type("fire") == {"ok": 1}
    assert n["c"] == 3


def test_get_generation_accepts_many_formats():
    seen = []

    def handler(req):
        seen.append(req.url.path)
        return httpx.Response(200, json={})

    c = make_client(handler)
    for g in (1, "gen 1", "generation-i", "iv"):
        c.get_generation(g)
    assert seen == [
        "/api/v2/generation/1", "/api/v2/generation/generation-i", "/api/v2/generation/generation-iv"
    ]  # 1 y "gen 1" comparten cache
    with pytest.raises(PokeAPIError):
        c.get_generation(12)
