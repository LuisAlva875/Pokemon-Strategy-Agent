"""CLI del Pokemon Strategy Agent.

Uso:
    python main.py                      # chat interactivo
    python main.py --ask "pregunta"     # una sola pregunta
    python main.py --demo               # corre los 4 casos de uso y muestra metricas
    python main.py --demo --verbose     # ademas muestra cada tool que invoca el modelo
"""
from __future__ import annotations

import argparse
import asyncio
import inspect
import sys
from dataclasses import dataclass

from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from pokemon_agent.agent import root_agent
from pokemon_agent.config import get_settings
from pokemon_agent.tools import get_client

APP_NAME, USER_ID, SESSION_ID = "pokemon_strategy", "student", "session-1"

DEMO_PROMPTS = [
    # 1) Equipo recomendado
    "Quiero un equipo de 4 Pokémon de la generación 1 para enfrentar a un rival "
    "que usa tipos agua y volador. Prefiero una estrategia equilibrada.",
    # 2) Agrupar y clasificar
    "Agrupa los Pokémon de la generación 2 según su rol de combate y muéstrame la tabla.",
    # 3) Generación más completa
    "¿Cuál es la generación de Pokémon más completa en términos de variedad de tipos? "
    "Compara al menos las generaciones 1, 2, 3 y 4.",
    # 4) Caso propio: duelo
    "¿Quién ganaría en un duelo, Gengar o Alakazam? Explica por qué.",
]


@dataclass
class Usage:
    prompt: int = 0
    output: int = 0
    total: int = 0
    llm_calls: int = 0
    tool_calls: int = 0

    def add(self, meta) -> None:
        if meta is None:
            return
        self.llm_calls += 1
        self.prompt += meta.prompt_token_count or 0
        self.output += meta.candidates_token_count or 0
        self.total += meta.total_token_count or 0


def short_error(exc: BaseException) -> str:
    """Resume un error enorme en una linea legible."""
    text = str(exc).replace("\n", " ")
    hint = ""
    if "503" in text or "UNAVAILABLE" in text:
        hint = " -> Google esta saturado; espera un minuto y reintenta."
    elif "429" in text or "RESOURCE_EXHAUSTED" in text:
        hint = " -> Limite de uso del plan gratis; espera un minuto."
    elif "404" in text or "NOT_FOUND" in text:
        hint = " -> Revisa GEMINI_MODEL en tu .env."
    return f"{type(exc).__name__}: {text[:300]}{hint}"


async def ask_safe(runner: Runner, question: str, usage: Usage, verbose: bool) -> str:
    try:
        return await ask(runner, question, usage, verbose)
    except Exception as exc:  # noqa: BLE001 - queremos seguir con los demas casos
        return f"[ERROR] No se pudo responder esta pregunta.\n{short_error(exc)}"


async def ask(runner: Runner, question: str, usage: Usage, verbose: bool) -> str:
    message = types.Content(role="user", parts=[types.Part(text=question)])
    final = ""
    async for event in runner.run_async(
        user_id=USER_ID, session_id=SESSION_ID, new_message=message
    ):
        usage.add(event.usage_metadata)
        for call in event.get_function_calls() or []:
            usage.tool_calls += 1
            if verbose:
                print(f"  [tool] {call.name}({dict(call.args or {})})", file=sys.stderr)
        if event.is_final_response() and event.content and event.content.parts:
            final = "".join(p.text or "" for p in event.content.parts)
    return final


def print_metrics(usage: Usage) -> None:
    s = get_client().stats
    print("\n" + "=" * 60)
    print("MÉTRICAS DE LA SESIÓN")
    print(f"  Llamadas al modelo : {usage.llm_calls}")
    print(f"  Tool calls         : {usage.tool_calls}")
    print(f"  Tokens prompt      : {usage.prompt}")
    print(f"  Tokens respuesta   : {usage.output}")
    print(f"  Tokens totales     : {usage.total}")
    print(f"  PokeAPI (red)      : {s.network_calls}  | caché: {s.cache_hits}  | errores: {s.errors}")
    print("=" * 60)


async def main() -> None:
    parser = argparse.ArgumentParser(description="Pokémon Strategy Agent (Google ADK + Gemini)")
    parser.add_argument("--ask", help="Hace una sola pregunta y termina")
    parser.add_argument("--demo", action="store_true", help="Ejecuta los 4 casos de uso")
    parser.add_argument("--verbose", action="store_true", help="Muestra las tools invocadas")
    args = parser.parse_args()

    settings = get_settings()
    if not settings.has_api_key:
        sys.exit("Falta GOOGLE_API_KEY. Copia .env.example a .env y agrega tu API key.")

    service = InMemorySessionService()
    created = service.create_session(app_name=APP_NAME, user_id=USER_ID, session_id=SESSION_ID)
    if inspect.isawaitable(created):  # en versiones recientes es async
        await created
    runner = Runner(agent=root_agent, app_name=APP_NAME, session_service=service)
    usage = Usage()
    print(f"Modelo: {settings.model}\n")

    if args.demo:
        for i, q in enumerate(DEMO_PROMPTS, 1):
            print(f"\n### Caso {i}\n> {q}\n")
            print(await ask_safe(runner, q, usage, args.verbose))
        print_metrics(usage)
    elif args.ask:
        print(await ask_safe(runner, args.ask, usage, args.verbose))
        print_metrics(usage)
    else:
        print("Chat interactivo. Escribe 'salir' para terminar.\n")
        while True:
            try:
                q = input("Tú > ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if q.lower() in {"salir", "exit", "quit"}:
                break
            if q:
                print("\n" + await ask_safe(runner, q, usage, args.verbose) + "\n")
        print_metrics(usage)


if __name__ == "__main__":
    asyncio.run(main())