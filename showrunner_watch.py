"""Aviso de projeto do Showrunner: "concluída" sai quando uma versão do projeto é montada, não a cada cena.

As cenas do Showrunner são gerações do WanGP marcadas com mcp_agent_id "plugin:Showrunner"; o plugin deixa de
avisar a conclusão de cada uma (ver plugin.py). Este módulo escuta os eventos do Showrunner e, quando uma
montagem termina ({"type": "assemble", "state": "done"}), avisa os donos das cenas do projeto, com o vídeo anexado.
"""
import threading
import time
from collections import Counter

from .dispatcher import safe
from .ledger import FOREVER
from .notifications import format_seconds

SETTING_ID = "notify_owner"
ATTACH_TRIES = 60       # o Showrunner é criado na primeira vez que é usado: tenta por até 10 min
ATTACH_INTERVAL = 10


def is_showrunner_task(task: dict | None) -> bool:
    return str((task or {}).get("mcp_agent_id") or "").lower().startswith("plugin:showrunner")


def production_owners(doc: dict) -> list:
    """Donos marcados nas cenas do projeto (custom_settings.notify_owner), do mais frequente ao menos."""
    found = Counter()
    for shot in doc.get("shots") or []:
        settings = ((shot.get("generation") or {}).get("settings") or {})
        owner = str(((settings.get("custom_settings") or {}).get(SETTING_ID) or "")).strip()
        if owner:
            found[owner] += 1
    return [owner for owner, _ in found.most_common()]


class ShowrunnerWatch:
    def __init__(self, notifier):
        self.notifier = notifier
        self.showrunner = None
        self.status = "aguardando o Showrunner"

    def start(self, plugin_manager_getter) -> None:
        """Liga-se ao Showrunner em segundo plano (ele pode ainda não existir quando o WanGP abre)."""
        def attach():
            for _ in range(ATTACH_TRIES):
                try:
                    manager = plugin_manager_getter()
                    plugin = (getattr(manager, "plugins", None) or {}).get("showrunner") if manager else None
                    if plugin is not None:
                        self.showrunner = plugin.showrunner
                        self.showrunner.store.subscribe(self._on_event)
                        self.status = "ligado ao Showrunner"
                        print("[evolution-notifier] avisos de versão montada do Showrunner ligados.")
                        return
                except Exception as exc:
                    self.status = f"erro ao ligar ao Showrunner: {exc}"
                time.sleep(ATTACH_INTERVAL)
            print(f"[evolution-notifier] Showrunner não encontrado: avisos de versão montada desligados ({self.status}).")
        threading.Thread(target=attach, name="evolution-notifier-showrunner", daemon=True).start()

    def _on_event(self, event: dict) -> None:
        if isinstance(event, dict) and event.get("type") == "assemble" and event.get("state") == "done":
            threading.Thread(target=self._assembled, args=(event.get("production"), event.get("path")), daemon=True).start()

    @safe
    def _assembled(self, production_id, rel_path):
        production = self.showrunner.store.get(production_id)
        doc = production.snapshot()
        path = production.resolve(rel_path)
        deliverables = [d for d in doc.get("deliverables") or [] if isinstance(d, dict)]
        version = len(deliverables) or ""
        latest = deliverables[-1] if deliverables else {}
        duration = latest.get("duration_s")
        size = f"{latest.get('width')}x{latest.get('height')}" if latest.get("width") else ""
        details = " · ".join(x for x in (f"{format_seconds(duration)} de vídeo" if duration else "", size) if x)
        title = doc.get("title") or production_id
        for owner_id in production_owners(doc):
            owner = self.notifier.owner(owner_id)
            if owner is None:
                continue
            text = f"🎬 Versão {version} montada: {title} ({owner['name']})" + (f"\n{details}" if details else "")
            self.notifier.notify(owner_id, "completed", text, files_provider=lambda p=path: [str(p)] if p else [],
                                 dedupe_key=f"assemble:{production_id}:{rel_path}", dedupe_ttl=FOREVER)
