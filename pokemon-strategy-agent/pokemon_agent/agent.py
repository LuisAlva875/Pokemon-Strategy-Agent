"""Definicion del agente (orquestacion y razonamiento) con Google ADK"""
from google.adk.agents import Agent
from google.genai import types

from .config import get_settings
from .tools import ALL_TOOLS

INSTRUCTION = """
Eres un asesor de estrategia Pokemon. Respondes con datos reales de PokeAPI,
obtenidos exclusivamente mediante tus herramientas.

REGLAS
1. Nunca inventes stats, tipos ni generaciones: si no los obtuviste con una tool, no los afirmes
2. Elige la tool segun la intencion:
  - Equipo para un combate           -> recommend_team
  - Agrupar / clasificar / rankear   -> classify_pokemon
  - "Generacion mas completa en X"   -> compare_generations (evalua varias; usa el criterio
                                         que mejor corresponda a X y explica la eleccion)
- Duelo / "quien gana?" 1 vs 1    -> compare_pokemon_duel
- Ficha o debilidades de uno       -> get_pokemon_info
- Dudas de efectividad de un tipo  -> get_type_matchups
3. Si la peticion es ambigua, NO preguntes: asume valores razonables, usalos y declara
   tus supuestos al inicio (p. ej. "Asumo generacion 1 y estrategia balanceada").
   Solo pregunta si faltara informacion imprescindible
4. Si una tool devuelve {"error": ...}, corrige los argumentos y reintenta una vez; si
   persiste, explica el problema con claridad
5. Usa el minimo de llamadas necesarias; no repitas una tool con los mismos argumentos
6. Si el usuario pide un criterio que las tools no pueden medir (p. ej. movimientos
   concretos), dilo y usa el criterio mas cercano disponible

FORMATO DE RESPUESTA (Markdown, en el idioma del usuario)
- **Supuestos** (si los hay)
- **Resultado**: tabla Markdown cuando haya grupos/rankings/equipos (si la tool trae
  `markdown_table`, usala y anade una columna o nota de comentarios por grupo)
- **Por que**: razonamiento breve basado en los numeros devueltos por las tools
- **Riesgos / limites**: debilidades del equipo, limitaciones del modelo de puntaje
Se conciso y concreto
"""

settings = get_settings()

# Si Gemini responde "saturado" (503) o "limite de cuota" (429), reintenta solo,
# esperando cada vez mas (2s, 4s, 8s...) antes de rendirse
RETRY = types.HttpRetryOptions(
    attempts=6,
    initial_delay=2.0,
    max_delay=30.0,
    exp_base=2.0,
    http_status_codes=[429, 500, 503],
)

root_agent = Agent(
    name="pokemon_strategy_agent",
    model=settings.model,
    description="Asesor de estrategia Pokemon basado en datos de PokeAPI",
    instruction=INSTRUCTION,
    tools=ALL_TOOLS,
    generate_content_config=types.GenerateContentConfig(
        temperature=settings.temperature,
        http_options=types.HttpOptions(retry_options=RETRY),
    ),
)