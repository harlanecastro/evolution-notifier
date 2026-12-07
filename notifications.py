"""Monta as mensagens em pt-BR e envia para os números do dono pelo disparador dele."""
import os
import time

from .config_store import ConfigStore
from .dispatcher import Dispatcher
from .evolution_client import EvolutionClient, EvolutionError
from .ledger import DEFAULT_TTL, FOREVER, SentLedger, files_fingerprint
from .schedule import describe, is_open

MEDIA_MAX_BYTES = 16 * 1024 * 1024      # até aqui vai como vídeo/imagem/áudio
DOCUMENT_MAX_BYTES = 100 * 1024 * 1024  # até aqui vai como documento; acima, só texto
SAVER_WAIT_SECONDS = 900

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
VIDEO_EXT = {".mp4", ".mkv", ".webm", ".mov", ".avi"}
AUDIO_EXT = {".wav", ".mp3", ".flac", ".m4a", ".ogg", ".aac", ".opus"}

EVENT_LABELS = {"started": "início", "progress": "progresso", "completed": "concluída", "failed": "falha",
                "canceled": "cancelada", "agent_failed": "agente não resolveu", "test": "teste",
                "stage_brief": "etapa Briefing", "stage_planning": "etapa Planejar", "stage_review": "etapa Revisar",
                "stage_shooting": "etapa Filmar", "stage_editing": "etapa Editar", "stage_delivered": "etapa Entregar"}


def media_type(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    if ext in IMAGE_EXT:
        return "image"
    if ext in VIDEO_EXT:
        return "video"
    if ext in AUDIO_EXT:
        return "audio"
    return "document"


def format_seconds(seconds: float) -> str:
    seconds = int(max(0, seconds))
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    return f"{h}h{m:02d}m{s:02d}s" if h else (f"{m}m{s:02d}s" if m else f"{s}s")


def short_prompt(prompt: str, limit: int = 120) -> str:
    text = " ".join(str(prompt or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def task_summary(params: dict) -> str:
    parts = []
    if params.get("model_type"):
        parts.append(f"Modelo: {params['model_type']}")
    details = [str(params[k]) for k in ("resolution",) if params.get(k)]
    if params.get("video_length"):
        details.append(f"{params['video_length']} quadros")
    if details:
        parts.append(" · ".join(details))
    if params.get("prompt"):
        parts.append(f"Prompt: {short_prompt(params['prompt'])}")
    return "\n".join(parts)


class Notifier:
    def __init__(self, store: ConfigStore, dispatcher: Dispatcher, ledger: SentLedger | None = None):
        self.store = store
        self.dispatcher = dispatcher
        self.ledger = ledger or SentLedger()

    # ------------------------------------------------------------ resolução
    def owner(self, owner_id: str) -> dict | None:
        return self.store.owner(owner_id) if owner_id else None

    def wants(self, owner: dict | None, event: str) -> bool:
        if not owner:
            return False
        events = owner.get("events") or {}
        if event.startswith("stage_"):  # etapa do Showrunner: marcada na lista do dono
            return event[len("stage_"):] in (events.get("showrunner_stages") or [])
        if event == "agent_failed":  # o agente de uma skill desistiu: sempre avisado
            return True
        return event == "test"  # início, progresso, conclusão e falha de cada geração não são mais avisados: só as etapas do Showrunner

    def _route(self, owner: dict):
        sender = self.store.sender(owner.get("sender_id") or "")
        if sender is None:
            raise EvolutionError("Dono sem disparador conectado: escolha um disparador na aba do plugin.")
        server = self.store.server(sender["server_id"])
        if server is None:
            raise EvolutionError("O servidor do disparador foi removido.")
        return EvolutionClient(server["base_url"], server["api_key"]), sender

    # ------------------------------------------------------------ envio
    def deliver(self, owner: dict, text: str, files: list | None = None, numbers: list | None = None) -> str:
        """Envia já (na thread de quem chama). Devolve um resumo para o log."""
        client, sender = self._route(owner)
        sent = 0
        for number in (owner.get("recipients") or []) if numbers is None else numbers:
            attached = False
            for path in files or []:
                if not path or not os.path.isfile(path):
                    continue
                size = os.path.getsize(path)
                if size <= MEDIA_MAX_BYTES:
                    client.send_media(sender["instance_name"], sender.get("instance_token"), number, path, media_type(path), text if not attached else "")
                elif size <= DOCUMENT_MAX_BYTES:
                    client.send_media(sender["instance_name"], sender.get("instance_token"), number, path, "document", text if not attached else "")
                else:
                    client.send_text(sender["instance_name"], sender.get("instance_token"), number,
                                     f"{text}\n\n(O arquivo {os.path.basename(path)} tem {size // (1024 * 1024)} MB, grande demais para o WhatsApp.)")
                attached = True
            if not attached:
                client.send_text(sender["instance_name"], sender.get("instance_token"), number, text)
            sent += 1
        return f"{sent} número(s)" + (f", {len([f for f in files or [] if f])} arquivo(s)" if files else "")

    def notify(self, owner_id: str, event: str, text: str, files_provider=None, wait_for=None,
               dedupe_key: str | None = None, dedupe_ttl: float | None = DEFAULT_TTL, dedupe_by_files: bool = False) -> None:
        """Agenda um aviso. files_provider: função que devolve os arquivos na hora do envio.
        wait_for: função que espera o WanGP terminar de gravar os arquivos (roda na thread de envio).
        dedupe_key: chave do aviso no registro de enviados (o mesmo aviso nunca sai duas vezes).
        dedupe_by_files: a chave passa a ser os arquivos gerados (aviso de concluída)."""
        owner = self.owner(owner_id)
        if not self.wants(owner, event):
            return
        label = EVENT_LABELS.get(event, event)
        if not is_open(owner.get("window")):
            # Fora do intervalo de horário do dono: descartado, só registrado no log.
            self.dispatcher.record(owner["name"], label, True, f"ignorado: fora do horário ({describe(owner.get('window'))})")
            return

        def job():
            if wait_for is not None:
                wait_for()
            files = files_provider() if files_provider is not None else None
            if dedupe_key:
                if dedupe_by_files and files:
                    key, ttl = f"{event}:files:{files_fingerprint(files)}", FOREVER
                else:
                    key, ttl = f"{event}:{dedupe_key}", dedupe_ttl
            if files and not event.startswith("stage_") and not (owner.get("events") or {}).get("attach_file"):
                files = None  # o vídeo da entrega sempre vai anexado
            if not dedupe_key:
                return self.deliver(owner, text, files)
            # Um registro por número: numa nova tentativa, só recebe quem ainda não recebeu.
            sent, skipped, errors = [], 0, []
            for number in owner.get("recipients") or []:
                item = f"{key}|{number}"
                if not self.ledger.claim(owner_id, item, ttl):
                    skipped += 1
                    continue
                try:
                    self.deliver(owner, text, files, numbers=[number])
                    sent.append(number)
                except Exception as exc:
                    self.ledger.release(owner_id, item)  # não foi enviado: pode tentar de novo
                    errors.append(str(exc))
            if errors:
                raise EvolutionError(errors[0])
            if not sent:
                return "ignorado: este aviso já foi enviado"
            return f"{len(sent)} número(s)" + (f", {len(files)} arquivo(s)" if files else "") + (f", {skipped} já tinha(m) recebido" if skipped else "")

        self.dispatcher.submit(owner["name"], label, job)


def wait_background_saver(gen: dict | None):
    """Espera o gravador em segundo plano do WanGP terminar (quando a opção de salvar em segundo plano está ligada)."""
    def wait():
        saver = (gen or {}).get("background_saver")
        if saver is None or not hasattr(saver, "pending"):
            return
        deadline = time.time() + SAVER_WAIT_SECONDS
        while time.time() < deadline:
            try:
                if not saver.pending():
                    return
            except Exception:
                return
            time.sleep(1)
    return wait
