import os
import json
import logging
from google import genai
from google.genai import types

from src.core.secretos import obtener_secreto

from sqlalchemy.engine import Engine
from src.adapters.outbound.database.postgres_model_config_repository import PostgresModelConfigRepository

logger = logging.getLogger(__name__)

class LLMTranslationAdapter:
    def __init__(self, db_engine: Engine, config_code: str = "translator_v1"):
        self.config_repo = PostgresModelConfigRepository(db_engine)
        self.config = self.config_repo.get_config_by_code(config_code)
        
        self.provider = self.config["provider"].lower()
        self.model_name = self.config["model_name"]
        self.extra_params = self.config["extra_params"]

        self.last_prompt_tokens = 0
        self.last_output_tokens = 0
        self.last_total_tokens = 0
        
        print(f"⚙️ [AI Config Loaded] Proveedor: {self.provider} | Modelo: {self.model_name} | Params: {self.extra_params}")

        if self.provider == "gemini":
            api_key = obtener_secreto("GEMINI_API_KEY", obligatorio=False) or os.getenv("GOOGLE_API_KEY")
            self.client = genai.Client(api_key=api_key) if api_key else genai.Client()

        elif self.provider == "openai":
            from openai import OpenAI
            self.client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

    def traducir_y_normalizar_detecciones(self, detecciones: list) -> list:
        """Toma las detecciones de YOLO y las traduce usando el proveedor y modelo configurados en BD."""
        if not detecciones:
            return []
        
        objetos_unicos = list(set([d["objeto"] for d in detecciones]))
        print(f"🤖 [LLM Translation] Términos únicos a traducir: {objetos_unicos}")
        
        prompt = f"""
        Traduce al español los siguientes términos en inglés de visión artificial (YOLO) al contexto rural/agrícola en Colombia.
        Devuelve ÚNICAMENTE un JSON plano donde la clave sea el término en inglés y el valor su traducción en español. Sin texto adicional ni markdown.
        Términos: {objetos_unicos}
        Ejemplo: {{"potted plant": "Planta en matera", "vase": "Envase o florero"}}
        """

        try:
            texto_respuesta = ""
            
            if self.provider == "gemini":
                temperature = self.extra_params.get("temperature", 0.1)

                try:
                    token_info = self.client.models.count_tokens(
                        model=self.model_name,
                        contents=prompt
                    )
                    self.last_prompt_tokens = getattr(token_info, "total_tokens", 0)
                except Exception:
                    self.last_prompt_tokens = len(prompt.split())

                response = self.client.models.generate_content(
                    model=self.model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        temperature=temperature
                    )
                )
                texto_respuesta = response.text.strip()

                uso = getattr(response, "usage_metadata", None)
                if uso:
                    self.last_prompt_tokens = getattr(uso, "prompt_token_count", self.last_prompt_tokens)
                    self.last_output_tokens = getattr(uso, "candidates_token_count", 0)
                    self.last_total_tokens = getattr(uso, "total_token_count", self.last_prompt_tokens + self.last_output_tokens)
                else:
                    self.last_output_tokens = max(1, len(texto_respuesta) // 4)
                    self.last_total_tokens = self.last_prompt_tokens + self.last_output_tokens
                
            elif self.provider == "openai":
                temperature = self.extra_params.get("temperature", 0.1)
                max_tokens = self.extra_params.get("max_output_tokens", 1024)
                
                response = self.client.chat.completions.create(
                    model=self.model_name,
                    messages=[{"role": "user", "content": prompt}],
                    temperature=temperature,
                    max_tokens=max_tokens,
                    response_format={"type": "json_object"}
                )
                texto_respuesta = response.choices[0].message.content.strip()

            print(f"🤖 [LLM Translation] Respuesta cruda de la API: {texto_respuesta}")
            
            if texto_respuesta.startswith("```json"):
                texto_respuesta = texto_respuesta[7:]
            if texto_respuesta.endswith("```"):
                texto_respuesta = texto_respuesta[:-3]
            texto_respuesta = texto_respuesta.strip()

            traducciones = json.loads(texto_respuesta)
            print(f"🤖 [LLM Translation] Traducciones parseadas: {traducciones}")
            
            for det in detecciones:
                objeto_ingles = det["objeto"]
                if objeto_ingles in traducciones:
                    det["objeto_espanol"] = traducciones[objeto_ingles]
                else:
                    det["objeto_espanol"] = objeto_ingles
            return detecciones
            
        except Exception as e:
            print(f"❌ [LLM Translation Error] Falló la traducción con LLM: {str(e)}")
            for det in detecciones:
                det["objeto_espanol"] = det["objeto"]
            return detecciones
