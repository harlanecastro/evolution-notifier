"""Aviso de projeto do Showrunner: "concluída" sai quando uma versão do projeto é montada, não a cada cena.

As cenas do Showrunner são gerações do WanGP marcadas com mcp_agent_id "plugin:Showrunner"; o plugin deixa de
avisar a conclusão de cada uma (ver plugin.py). Este módulo escuta os eventos do Showrunner e, quando uma
montagem termina ({"type": "assemble", "state": "done"}), avisa os donos das cenas do projeto, com o vídeo anexado.
"""
import json
import threading
import time
from collections import Counter

from .config_store import SHOWRUNNER_STAGES
from .dispatcher import safe
from .ledger import FOREVER
from .notifications import format_seconds

SETTING_ID = "notify_owner"
ATTACH_TRIES = 60       # o Showrunner é criado na primeira vez que é usado: tenta por até 10 min
ATTACH_INTERVAL = 10


def is_showrunner_task(task: dict | None) -> bool:
    return str((task or {}).get("mcp_agent_id") or "").lower().startswith("plugin:showrunner")


def production_owners(doc: dict) -> list:
    """O dono da produção (quem a criou, ou a abriu primeiro, com uma pessoa em "Este navegador"), depois os donos marcados
    nas cenas do projeto (custom_settings.notify_owner), do mais frequente ao menos."""
    found = Counter()
    first = str(doc.get(SETTING_ID) or "").strip()
    for shot in doc.get("shots") or []:
        settings = ((shot.get("generation") or {}).get("settings") or {})
        owner = str(((settings.get("custom_settings") or {}).get(SETTING_ID) or "")).strip()
        if owner:
            found[owner] += 1
    return list(dict.fromkeys([*([first] if first else []), *(owner for owner, _ in found.most_common())]))


def stages_done(before: str | None, after: str | None) -> list:
    """As etapas que ganharam o ✓ na barra do projeto ao passar de `before` para `after` (a barra marca as etapas antes da atual);
    a entrega conta como concluída quando o projeto chega a ela."""
    keys = [key for key, _ in SHOWRUNNER_STAGES]
    if before not in keys or after not in keys:
        return []
    start, end = keys.index(before), keys.index(after)
    done = keys[start:end] if end > start else []
    if after == "delivered" and end > start:
        done.append("delivered")
    return done


class ShowrunnerWatch:
    def __init__(self, notifier):
        self.notifier = notifier
        self.showrunner = None
        self.status = "aguardando o Showrunner"
        self._stages = {}             # production_id -> última etapa vista
        self._stage_lock = threading.Lock()

    def start(self, plugin_manager_getter) -> None:
        """Liga-se ao Showrunner em segundo plano (ele pode ainda não existir quando o WanGP abre)."""
        def attach():
            for _ in range(ATTACH_TRIES):
                try:
                    manager = plugin_manager_getter()
                    plugin = (getattr(manager, "plugins", None) or {}).get("showrunner") if manager else None
                    if plugin is not None:
                        self.showrunner = plugin.showrunner
                        self._remember_stages()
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
        if isinstance(event, dict) and event.get("type") == "doc" and event.get("production"):
            self._stage_check(event["production"])

    # ------------------------------------------------------------ etapas do projeto
    @safe
    def _remember_stages(self) -> None:
        """A etapa de cada produção ao ligar: a próxima mudança é comparada com ela (nada é avisado pelo que já estava feito)."""
        store = self.showrunner.store
        for production_id in store.ids():
            try:
                stage = json.loads((store.root / production_id / "production.json").read_text(encoding="utf-8")).get("stage")
            except Exception:
                continue
            with self._stage_lock:
                self._stages.setdefault(production_id, stage)

    @safe
    def _stage_check(self, production_id: str) -> None:
        """Cada mudança do documento: quando a etapa avança, avisa as etapas que ganharam o ✓ (a primeira leitura só guarda a etapa)."""
        production = self.showrunner.store.get(production_id)
        stage = production.doc.get("stage")  # só a etapa: este evento chega a cada mudança do documento
        with self._stage_lock:
            before = self._stages.get(production_id)
            self._stages[production_id] = stage
        if before is None or before == stage:
            return
        done = stages_done(before, stage)
        if done:
            threading.Thread(target=self._stages_done, args=(production_id, production.snapshot(), done), daemon=True).start()

    @safe
    def _stages_done(self, production_id: str, doc: dict, done: list) -> None:
        labels = dict(SHOWRUNNER_STAGES)
        keys = [key for key, _ in SHOWRUNNER_STAGES]
        title = doc.get("title") or production_id
        stage = doc.get("stage")
        following = labels.get(stage) if stage in keys and stage != "delivered" else ""
        for owner_id in production_owners(doc):
            owner = self.notifier.owner(owner_id)
            if owner is None:
                continue
            for key in done:
                if key == "delivered":  # a entrega leva o vídeo pronto: a última versão montada
                    video = self._latest_video(production_id, doc)
                    text = f"🎬 Pronto para entrega: {title}" + (f"\n{video[1]}" if video and video[1] else "")
                    self.notifier.notify(owner_id, "stage_delivered", text, files_provider=lambda v=video: [v[0]] if v else [],
                                         dedupe_key=f"stage:{production_id}:delivered:{video[0] if video else ''}", dedupe_ttl=FOREVER)
                    continue
                text = f"✅ Etapa concluída: {labels[key]}\n{title}" + (f"\nAgora: {following}" if following else "")
                self.notifier.notify(owner_id, f"stage_{key}", text, dedupe_key=f"stage:{production_id}:{key}", dedupe_ttl=FOREVER)

    def _latest_video(self, production_id: str, doc: dict):
        """A última versão montada da produção: (arquivo, resumo), ou None."""
        deliverables = [d for d in doc.get("deliverables") or [] if isinstance(d, dict) and d.get("path")]
        if not deliverables:
            return None
        latest = deliverables[-1]
        path = self.showrunner.store.get(production_id).resolve(latest["path"])
        if path is None or not path.is_file():
            return None
        duration = latest.get("duration_s")
        size = f"{latest.get('width')}x{latest.get('height')}" if latest.get("width") else ""
        details = " · ".join(x for x in (f"Versão {len(deliverables)}", f"{format_seconds(duration)} de vídeo" if duration else "", size) if x)
        return str(path), details

    @safe
    def set_owner(self, production_id: str, owner_id: str, force: bool = False) -> dict:
        """Grava o dono da produção (quem a criou com uma pessoa em "Este navegador"); force=False: só quando ela ainda não tem dono."""
        if self.showrunner is None:
            return {"ok": False, "detail": "o Showrunner ainda não está ligado"}
        production = self.showrunner.store.get(production_id)
        with production.lock:
            current = str(production.doc.get(SETTING_ID) or "")
            if current and not force:
                return {"ok": True, "owner": current, "changed": False}
            production.doc[SETTING_ID] = owner_id
            production.save()
        with self._stage_lock:
            self._stages.setdefault(production_id, production.snapshot().get("stage"))
        return {"ok": True, "owner": owner_id, "changed": True}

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
