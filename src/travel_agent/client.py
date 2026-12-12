"""Small DeepSeek/OpenAI-compatible client; credentials never enter artifacts."""

from dataclasses import dataclass
from pathlib import Path
import os
import time

import requests

from travel_agent.upstream import ROOT


def local_config():
    values = {}
    path = ROOT / ".env"
    if path.is_file():
        for line in path.read_text().splitlines():
            if line.strip() and not line.lstrip().startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip().strip('"').strip("'")
    return {**values, **os.environ}


@dataclass
class ModelConfig:
    model: str = "deepseek-flash"
    base_url: str = "https://api.deepseek.com"
    temperature: float = 0.0
    max_tokens: int = 4096
    timeout: int = 180


class ModelClient:
    def __init__(self, config=None, *, api_key=None):
        local = local_config()
        self.config = config or ModelConfig(model=local.get("DEEPSEEK_MODEL", "deepseek-flash"),
                                           base_url=local.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com"))
        self.api_key = api_key or local.get("DEEPSEEK_API_KEY") or local.get("OPENAI_API_KEY")
        if not self.api_key:
            raise ValueError("Set DEEPSEEK_API_KEY in the environment or the ignored local .env")
        self.session = requests.Session()

    def complete(self, messages, tools):
        payload = {"model": self.config.model, "messages": messages, "tools": tools,
                   "tool_choice": "auto", "temperature": self.config.temperature,
                   "max_tokens": self.config.max_tokens, "thinking": {"type": "disabled"}}
        url = self.config.base_url.rstrip("/") + "/chat/completions"
        for attempt in range(3):
            try:
                response = self.session.post(url, json=payload,
                    headers={"Authorization": "Bearer " + self.api_key, "User-Agent": "AgenticTravel/0.1"},
                    timeout=(15, self.config.timeout))
                if response.status_code in {429, 500, 502, 503, 504} and attempt < 2:
                    time.sleep(2 ** attempt)
                    continue
                if not response.ok:
                    detail = response.text[:700].replace(self.api_key, "[REDACTED]")
                    raise RuntimeError(f"Model API HTTP {response.status_code}: {detail}")
                data = response.json()
                choice = data["choices"][0]
                raw = choice["message"]
                message = {"role": "assistant", "content": raw.get("content")}
                if raw.get("tool_calls"):
                    message["tool_calls"] = raw["tool_calls"]
                return message, {"usage": data.get("usage", {}), "model": data.get("model"),
                                 "finish_reason": choice.get("finish_reason")}
            except (requests.Timeout, requests.ConnectionError,
                    requests.exceptions.ChunkedEncodingError,
                    requests.exceptions.JSONDecodeError):
                if attempt == 2:
                    raise RuntimeError("Model service connection or timeout failure") from None
                time.sleep(2 ** attempt)

    def close(self):
        self.session.close()
