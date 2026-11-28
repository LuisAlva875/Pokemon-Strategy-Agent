# Pokemon Strategy Agent

Agente que responde preguntas de estrategia sobre Pokemon usando datos reales de PokeAPI y un modelo de Gemini. Esta hecho en Python con Google ADK y se usa desde la terminal.

La idea es simple: el modelo entiende la pregunta y decide que herramienta usar, el codigo hace los calculos con datos de PokeAPI, y el modelo al final explica el resultado.

## Framework elegido: Google ADK

Elegi ADK por tres razones:

- Python es con lo que trabajo normalmente (en VS Code), asi que me dejaba concentrarme en la logica del agente y no en aprender otro lenguaje.
- ADK convierte funciones normales de Python (con type hints y docstring) en tools sin escribir codigo extra.
- Encaja con el problema: pocas tools bien definidas y un agente que decide cual llamar.

## Como esta armado

```
Tu pregunta
   |
   v
main.py (CLI) --> Runner de ADK --> Agente (agent.py) --> Gemini
                                         |
                                         | decide que tool usar
                                         v
                                   tools.py (6 tools, calculos en codigo)
                                         |
                                         v
                              pokeapi.py (HTTP, cache, reintentos)
                                         |
                                         v
                                https://pokeapi.co/api/v2
```

| Archivo | Que hace |
|---|---|
| `pokemon_agent/pokeapi.py` | Capa de datos. Hace las peticiones, reintenta si falla, guarda en cache, descarga en paralelo y cuenta las llamadas |
| `pokemon_agent/tools.py` | Las 6 tools: consultas, agrupacion y ranking. Aqui estan los calculos |
| `pokemon_agent/agent.py` | Define el agente de ADK: instrucciones, tools y reintentos del modelo |
| `pokemon_agent/config.py` | Lee el modelo y la API key desde variables de entorno |
| `main.py` | La CLI: chat, pregunta unica o demo con los 4 casos. Al final imprime tokens y llamadas |
| `tests/` | 18 tests que corren sin internet ni API key |
| `.env.example` | Plantilla de configuracion sin secretos |

La decision principal fue que **el modelo no calcula nada**: las estadisticas, los multiplicadores de tipo y los rankings salen del codigo. Asi el modelo no puede inventar numeros y todo se puede verificar a mano.

## Instalacion y ejecucion

Necesitas Python 3.10 o superior y una API key de Gemini (gratis en https://aistudio.google.com/apikey).

Abre la carpeta que contiene `main.py` directamente en VS Code (si queda una carpeta dentro de otra con el mismo nombre, entra a la de adentro). Luego, en la terminal:

```
python -m venv .venv
.venv\Scripts\activate          # en Mac/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

Copia `.env.example` como `.env` y pega tu API key:

```
GOOGLE_API_KEY=tu_api_key
GEMINI_MODEL=gemini-3.8-flash
```

Variables disponibles:

| Variable | Para que sirve | Valor por defecto |
|---|---|---|
| `GOOGLE_API_KEY` | API key de Gemini (obligatoria) | ninguno |
| `GEMINI_MODEL` | Modelo a usar | `gemini-3.8-flash` |
| `AGENT_TEMPERATURE` | Temperatura del modelo | `0.2` |

El archivo `.env` tiene prioridad sobre el valor por defecto del codigo. Nunca lo subas ni lo incluyas en la entrega.

Para correrlo:

```
python main.py                                   # chat interactivo
python main.py --ask "Quien gana, Gengar o Alakazam?"
python main.py --demo --verbose                  # los 4 casos, mostrando que tools usa el modelo
python -m pytest -q                              # tests (no necesitan API key)
```

Al terminar, `main.py` imprime un resumen con llamadas al modelo, tool calls, tokens y llamadas a PokeAPI.

## Casos de uso

| # | Caso | Tool principal | Como razona |
|---|---|---|---|
| 1 | Equipo recomendado para un combate | `recommend_team` | Puntua cada candidato (stats, ventaja de tipos contra el rival, defensa y velocidad) y arma el equipo evitando debilidades repetidas |
| 2 | Agrupar y clasificar | `classify_pokemon` | Agrupa por tipo, rol, poder total (BST) o velocidad y devuelve una tabla en Markdown |
| 3 | Generacion mas completa | `compare_generations` | Compara generaciones por cantidad de especies, balance de tipos (entropia), movimientos nuevos o BST promedio |
| 4 | Propio: duelo 1 contra 1 | `compare_pokemon_duel` | Ventaja de tipos en los dos sentidos, quien ataca primero y un indice de presion ofensiva contra la defensa del rival |

Ademas hay dos tools de apoyo: `get_pokemon_info` (ficha y debilidades de un Pokemon) y `get_type_matchups` (efectividad de un tipo).

Preguntas de ejemplo (son las mismas de `--demo`):

1. "Quiero un equipo de 4 Pokemon de la generacion 1 para enfrentar a un rival de tipo agua y volador, con estrategia equilibrada."
2. "Agrupa los Pokemon de la generacion 2 segun su rol de combate y muestrame la tabla."
3. "Cual es la generacion mas completa en variedad de tipos? Compara al menos las generaciones 1, 2, 3 y 4."
4. "Quien ganaria en un duelo, Gengar o Alakazam?"

### Supuestos que tome

- "El equipo mas fuerte" es una heuristica con pesos que se pueden ver en `_WEIGHTS` de `tools.py`. No es una simulacion de combate: no considera movimientos, habilidades, objetos ni niveles.
- Por defecto los candidatos salen de la generacion 1. Evaluar los mas de 1000 Pokemon seria demasiadas llamadas, asi que el grupo de candidatos esta limitado (`pool_limit`).
- Los legendarios y miticos se excluyen por defecto en los equipos.
- "Mas completa" no tiene una unica definicion, asi que el criterio es explicito (por defecto balance de tipos) y el agente tiene que decir cual uso.
- Los roles (fisico, especial, tanque, etc.) son una regla simple sobre las stats base.
- Solo se cuentan las formas base (ids hasta 1025), no formas regionales ni megaevoluciones.

## Uso de IA

### Donde use IA y por que

- **En el producto:** Gemini interpreta la pregunta, elige la tool y redacta la explicacion final.
- **En el desarrollo:** use Claude para generar el primer borrador del proyecto y para resolver los errores que fueron saliendo al ejecutarlo. Lo use porque me ahorraba arrancar de cero y me permitia dedicar el tiempo a ejecutar, revisar y entender lo que salia.

### Que acepte y que cambie

- **Acepte tal cual:** la separacion en capas (`pokeapi`, `tools`, `agent`), las 6 tools, la heuristica de puntaje y de roles, y los tests.
- **Cambie despues de ejecutarlo de verdad:** el modelo por defecto (ver error 1), los reintentos automaticos contra Gemini y el manejo de errores en `main.py` para que un caso fallido no tumbe toda la demo (error 2).
- **Revise a mano** las respuestas de los 4 casos contra los datos (tipos, stats e indice del duelo) y encontre los problemas de los errores 3 y 4.

### Errores relevantes y como se resolvieron

| # | Error | Tipo | Que consulte | Como se resolvio |
|---|---|---|---|---|
| 1 | `404 gemini-2.5-flash no longer available to new users` | Dependencia externa cambiante: modelo retirado | Pegue el traceback completo a Claude. El propio mensaje de la API sugeria usar `gemini-3.8-flash` | Cambie `GEMINI_MODEL` en mi `.env` a `gemini-3.8-flash` y actualice el valor por defecto en el codigo. Hubo que editar el `.env` tambien porque tiene prioridad sobre el valor por defecto |
| 2 | `503 UNAVAILABLE high demand` (se cayo el caso 2) | Disponibilidad de un servicio externo | Pegue el traceback. Me explicaron que era una saturacion temporal de Google y no un fallo de mi codigo | Agregue reintentos automaticos con espera creciente (6 intentos para errores 429, 500 y 503) y `main.py` ahora captura el error por caso, asi la demo ya no se cae. Despues de eso la demo completo los 4 casos |
| 3 | Gemini exagera o se equivoca al redactar (dice que algo "garantiza el K.O." o que tres Pokemon "superan" 130 de velocidad cuando dos tienen exactamente 130) | Veracidad de la salida del LLM | Revise las respuestas contra los datos de las tools y le consulte a Claude como separar lo que viene de las tools de lo que agrega el modelo | Mitigado con revision manual: los numeros son correctos, la redaccion es la que falla. Queda pendiente endurecer las instrucciones para que no afirme nada que no devuelva una tool |
| 4 | Equipo del caso 1 con 3 Pokemon electricos y la misma debilidad a Tierra | Limitacion de la heuristica | Lo vi al revisar la salida del caso 1 y lo consulte | Documentado como mejora, no corregido. La penalizacion por debilidades compartidas es pequena frente al puntaje por ventaja de tipos |

### Otros riesgos y mitigacion

| Riesgo | Mitigacion |
|---|---|
| El modelo inventa stats o tipos | Las instrucciones prohiben afirmar datos sin tool y los calculos estan en codigo |
| Argumentos invalidos en las tools | Validacion de tipos y criterios; las tools devuelven `{"error": ...}` en lugar de lanzar excepciones |
| Demasiadas llamadas a PokeAPI | Cache en memoria, grupo de candidatos limitado y descarga paralela con maximo 8 hilos |
| Respuestas enormes que gastan tokens | Cada Pokemon se reduce a unos pocos campos y las listas de miembros se recortan |
| Criterios ambiguos ("completa", "fuerte") | El criterio sale explicito en la respuesta (`methodology`, `scoring_note`) y el agente declara sus supuestos |
| Fuga de la API key | `.env` esta en `.gitignore` y solo se entrega `.env.example` |

### Resumen de prompts y enfoque

Un solo prompt de sistema, corto, con cuatro partes: reglas de veracidad (nunca inventar datos), una tabla de intencion a tool, una politica ante preguntas ambiguas (asumir valores razonables y declararlos en vez de preguntar) y el formato de salida (supuestos, resultado en tabla, por que, riesgos). Temperatura baja (0.2) para que sea mas estable.

### Modelo elegido y por que

`gemini-3.8-flash`. Es un modelo rapido y barato, suficiente para elegir tools y redactar explicaciones, y es el que la propia API recomendo cuando `gemini-2.5-flash` dejo de estar disponible para mi cuenta. Se puede cambiar con `GEMINI_MODEL`.

### Uso de tokens y llamadas a PokeAPI

Medido con `python main.py --demo` (los 4 casos, 27 nov 2026):

| Metrica | Valor |
|---|---|
| Llamadas al modelo | 8 (2 por caso: elegir la tool y redactar) |
| Tool calls | 4 (una por caso) |
| Tokens de entrada | 38,890 |
| Tokens de respuesta | 3,046 |
| Tokens totales | 43,494 |
| Llamadas de red a PokeAPI | 305 |
| Aciertos de cache | 20 |
| Errores de PokeAPI | 0 |

El total es mayor que entrada mas respuesta por unos 1,500 tokens, probablemente por razonamiento interno del modelo. Cada llamada manda en promedio unos 4,900 tokens de entrada porque reenvia las instrucciones, la definicion de las 6 tools y el historial. La mayoria de las llamadas a PokeAPI vienen de los casos 2 (100 Pokemon) y 3 (generaciones y los 18 tipos).

### Mejoras que haria

- Endurecer las instrucciones para que el modelo no afirme nada que no venga de una tool (error 3).
- Subir la penalizacion por debilidades compartidas o limitar cuantos Pokemon del mismo tipo entran al equipo (error 4).
- Reducir los tokens de entrada: instrucciones mas cortas y menos campos por tool.
- Incluir movimientos y habilidades (endpoints `/move` y `/ability`) para una evaluacion mas realista.
- Cache persistente en disco y control explicito de la tasa de peticiones a PokeAPI.
- Memoria entre preguntas (por ejemplo "ahora cambialo a estrategia ofensiva") y un conjunto de preguntas de referencia para medir la calidad.
- Exponer el agente como endpoint HTTP y soportar formas regionales y megaevoluciones.

## Limitaciones conocidas

- Los tests automaticos usan una PokeAPI simulada. La integracion real con Gemini y PokeAPI la verifique corriendo `python main.py --demo`.
- Los nombres de modelo cambian con el tiempo: si `GEMINI_MODEL` da error 404, usa el que indique el mensaje de error.
- Google puede responder 503 en horas de mucha demanda. El agente reintenta, pero si sigue saturado conviene esperar unos minutos.
- El puntaje del equipo, los roles y el indice del duelo son heuristicas sobre stats base, no simulaciones de combate.