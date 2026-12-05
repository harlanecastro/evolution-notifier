"""Registro dos avisos já enviados, para nunca mandar o mesmo aviso duas vezes.

Fica em sent_ledger.json na pasta do plugin (fora do git) e sobrevive a reinícios do WanGP.
Cada aviso tem uma chave:
- concluída: o(s) arquivo(s) gerado(s), então o mesmo arquivo nunca é enviado de novo;
- início, progresso, falha, cancelada: a "impressão digital" do pedido (modelo, prompt, resolução, seed…),
  então a mesma tarefa reiniciada ou reenviada não repete o aviso dentro de 24 h;
- agente não resolveu: o texto do aviso, dentro de 24 h.
"""
import hashlib
import json
import os
import threading
import time

LEDGER_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sent_ledger.json")
DEFAULT_TTL = 24 * 3600
FOREVER = None
KEEP_SECONDS = 30 * 24 * 3600  # entradas mais velhas que isso são apagadas

FINGERPRINT_KEYS = ("model_type", "prompt", "alt_prompt", "negative_prompt", "resolution", "video_length", "duration_seconds",
                    "num_inference_steps", "seed", "guidance_scale", "image_mode", "image_prompt_type", "video_prompt_type",
                    "audio_prompt_type", "custom_settings")


def digest(value) -> str:
    return hashlib.sha1(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]


def request_fingerprint(params: dict) -> str:
    """Igual para a mesma tarefa reiniciada ou reenviada (ignora client_id, ids e caminhos temporários)."""
    return digest({k: (params or {}).get(k) for k in FINGERPRINT_KEYS})


def files_fingerprint(paths) -> str:
    return digest(sorted(os.path.normcase(os.path.abspath(p)) for p in paths if p))


class SentLedger:
    def __init__(self, path: str = LEDGER_PATH):
        self.path = path
        self._lock = threading.Lock()
        self._data = self._load()

    def _load(self) -> dict:
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save(self) -> None:
        now = time.time()
        self._data = {k: v for k, v in self._data.items() if isinstance(v, (int, float)) and now - v < KEEP_SECONDS}
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self._data, fh)
        os.replace(tmp, self.path)

    def claim(self, owner_id: str, key: str, ttl: float | None = DEFAULT_TTL) -> bool:
        """Reserva o envio. False se esse aviso já foi enviado (ou está sendo) para esse dono."""
        full = f"{owner_id}|{key}"
        now = time.time()
        with self._lock:
            sent = self._data.get(full)
            if sent is not None and (ttl is None or now - sent < ttl):
                return False
            self._data[full] = now
            self._save()
            return True

    def release(self, owner_id: str, key: str) -> None:
        """Desfaz a reserva quando o envio falhou, para poder tentar de novo depois."""
        with self._lock:
            if self._data.pop(f"{owner_id}|{key}", None) is not None:
                self._save()
