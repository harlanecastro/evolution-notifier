"""Configuração do plugin, gravada só em config.json na pasta do plugin (fora do git).

Nada de servidor, chave, instância ou número fica no código: tudo vem desta configuração,
preenchida pela aba do plugin.
"""
import copy
import json
import os
import re
import secrets
import threading
import unicodedata

from .schedule import default_timezone, normalize_window

CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")

EVENT_DEFAULTS = {
    "started": False,
    "progress": False,
    "progress_step": 25,
    "completed": True,
    "attach_file": True,
    "failed": True,
    "agent_failed": True,   # o agente da skill tentou resolver sozinho e não conseguiu
    "showrunner_stages": [],  # etapas do Showrunner (brief, planning, review, shooting, editing, delivered) avisadas ao serem concluídas
}

# As etapas do Showrunner, na ordem da barra do projeto: (chave do documento, nome na barra)
SHOWRUNNER_STAGES = [("brief", "Briefing"), ("planning", "Planejar"), ("review", "Revisar"), ("shooting", "Filmar"), ("editing", "Editar"), ("delivered", "Entregar")]

EMPTY_CONFIG = {"servers": [], "senders": [], "owners": []}


def slugify(text: str) -> str:
    text = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return text or "item"


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(4)}"


def mask_secret(value: str) -> str:
    value = str(value or "")
    return ("•" * 8 + value[-4:]) if len(value) > 4 else ("•" * len(value))


def normalize_number(value: str) -> str:
    """Só dígitos (formato internacional sem +), como a Evolution espera."""
    return re.sub(r"\D", "", str(value or ""))


class ConfigStore:
    def __init__(self, path: str = CONFIG_PATH):
        self.path = path
        self._lock = threading.RLock()
        self._data = self._load()

    # ------------------------------------------------------------ leitura/gravação
    def _load(self) -> dict:
        if not os.path.exists(self.path):
            return copy.deepcopy(EMPTY_CONFIG)
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception:
            return copy.deepcopy(EMPTY_CONFIG)
        for key in EMPTY_CONFIG:
            if not isinstance(data.get(key), list):
                data[key] = []
        for owner in data["owners"]:
            owner["events"] = {**EVENT_DEFAULTS, **(owner.get("events") or {})}
            owner.setdefault("window", {"start": "", "end": "", "timezone": default_timezone()})
        return data

    def _save(self) -> None:
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self._data, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    def snapshot(self) -> dict:
        with self._lock:
            return copy.deepcopy(self._data)

    # ------------------------------------------------------------ servidores
    def servers(self) -> list:
        return self.snapshot()["servers"]

    def server(self, server_id: str) -> dict | None:
        return next((s for s in self.servers() if s["id"] == server_id), None)

    def upsert_server(self, server_id: str | None, name: str, base_url: str, api_key: str) -> dict:
        name, base_url, api_key = str(name or "").strip(), str(base_url or "").strip().rstrip("/"), str(api_key or "").strip()
        if not name or not base_url:
            raise ValueError("Preencha o nome e a URL do servidor.")
        if not re.match(r"^https?://", base_url):
            raise ValueError("A URL do servidor deve começar com http:// ou https://.")
        with self._lock:
            current = next((s for s in self._data["servers"] if s["id"] == server_id), None) if server_id else None
            if current is None:
                if not api_key:
                    raise ValueError("Preencha a chave de API do servidor.")
                current = {"id": new_id("srv")}
                self._data["servers"].append(current)
            current["name"], current["base_url"] = name, base_url
            if api_key:  # campo vazio na edição mantém a chave gravada
                current["api_key"] = api_key
            self._save()
            return copy.deepcopy(current)

    def remove_server(self, server_id: str) -> None:
        with self._lock:
            if any(s["server_id"] == server_id for s in self._data["senders"]):
                raise ValueError("Exclua antes os disparadores deste servidor.")
            self._data["servers"] = [s for s in self._data["servers"] if s["id"] != server_id]
            self._save()

    # ------------------------------------------------------------ disparadores (instâncias criadas pelo plugin)
    def senders(self) -> list:
        return self.snapshot()["senders"]

    def sender(self, sender_id: str) -> dict | None:
        return next((s for s in self.senders() if s["id"] == sender_id), None)

    def add_sender(self, name: str, server_id: str, instance_name: str, instance_token: str) -> dict:
        with self._lock:
            item = {"id": new_id("snd"), "name": str(name).strip(), "server_id": server_id,
                    "instance_name": instance_name, "instance_token": instance_token or ""}
            self._data["senders"].append(item)
            self._save()
            return copy.deepcopy(item)

    def remove_sender(self, sender_id: str) -> None:
        with self._lock:
            self._data["senders"] = [s for s in self._data["senders"] if s["id"] != sender_id]
            for owner in self._data["owners"]:
                if owner.get("sender_id") == sender_id:
                    owner["sender_id"] = ""
            self._save()

    # ------------------------------------------------------------ donos (pessoas e skills)
    def owners(self) -> list:
        return self.snapshot()["owners"]

    def owner(self, owner_id: str) -> dict | None:
        return next((o for o in self.owners() if o["id"] == owner_id), None)

    def upsert_owner(self, owner_id: str | None, slug: str, name: str, kind: str, recipients: list, sender_id: str, events: dict,
                     window: dict | None = None) -> dict:
        name = str(name or "").strip()
        slug = slugify(slug or name)
        if not name:
            raise ValueError("Preencha o nome do dono.")
        if kind not in ("person", "skill"):
            raise ValueError("Tipo inválido.")
        numbers = [n for n in (normalize_number(r) for r in recipients) if n]
        if not numbers:
            raise ValueError("Informe pelo menos um número de destino.")
        if any(len(n) < 10 or len(n) > 15 for n in numbers):
            raise ValueError("Número inválido: use o formato internacional, só dígitos (ex.: 55 + DDD + número).")
        window = normalize_window(window)
        with self._lock:
            if sender_id and not any(s["id"] == sender_id for s in self._data["senders"]):
                raise ValueError("Disparador inválido.")
            clash = next((o for o in self._data["owners"] if o["id"] == slug and o["id"] != owner_id), None)
            if clash is not None:
                raise ValueError(f"Já existe um dono com o identificador '{slug}'.")
            current = next((o for o in self._data["owners"] if o["id"] == owner_id), None) if owner_id else None
            if current is None:
                current = {}
                self._data["owners"].append(current)
            current.update({"id": slug, "name": name, "kind": kind, "recipients": numbers, "sender_id": sender_id or "",
                            "events": {**EVENT_DEFAULTS, **(events or {})}, "window": window})
            self._save()
            return copy.deepcopy(current)

    def remove_owner(self, owner_id: str) -> None:
        with self._lock:
            self._data["owners"] = [o for o in self._data["owners"] if o["id"] != owner_id]
            self._save()
