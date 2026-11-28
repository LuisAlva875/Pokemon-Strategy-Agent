"""Configuración del modelo y del entorno

Todo se lee de variables de entorno (o del archivo .env en la raíz del proyecto)
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

# Carga .env desde la raíz del proyecto, sin importar desde dónde se ejecute.
load_dotenv(Path(__file__).resolve().parent.parent / ".env")

# ADK usa la API de Google AI Studio (API key) salvo que se indique Vertex AI.
os.environ.setdefault("GOOGLE_GENAI_USE_VERTEXAI", "FALSE")


@dataclass(frozen=True)
class Settings:
    model: str
    temperature: float
    has_api_key: bool


def get_settings() -> Settings:
    return Settings(
        model=os.getenv("GEMINI_MODEL", "gemini-3.8-flash"),
        temperature=float(os.getenv("AGENT_TEMPERATURE", "0.2")),
        has_api_key=bool(os.getenv("GOOGLE_API_KEY")),
    )
