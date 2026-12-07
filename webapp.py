"""Rota HTTP para o agente de uma skill avisar que não conseguiu resolver um problema.

POST /evolution-notifier/alert  {"owner": "videomaker", "text": "..."}
Servida pelo próprio WanGP (register_web_app), atrás da autenticação dele quando ativada.
Só envia para donos cadastrados e só se o dono tiver o aviso "Agente não conseguiu resolver" ligado.
"""
from fastapi import FastAPI
from fastapi.responses import JSONResponse

from .ledger import digest
from .schedule import describe, is_open

MAX_TEXT = 2000


def create_app(notifier, showrunner_watch=None):
    app = FastAPI(title="Evolution Notifier", docs_url=None, redoc_url=None, openapi_url=None)

    @app.post("/showrunner-owner")
    async def showrunner_owner(payload: dict):
        """Dono de uma produção do Showrunner: a pessoa de "Este navegador" de quem a criou (force) ou a abriu primeiro."""
        production = str((payload or {}).get("production") or "").strip()
        owner_id = str((payload or {}).get("owner") or "").strip()
        if not production or notifier.owner(owner_id) is None or showrunner_watch is None:
            return JSONResponse({"ok": False, "detail": "produção ou dono desconhecido"}, status_code=400)
        result = showrunner_watch.set_owner(production, owner_id, bool((payload or {}).get("force")))
        return result or JSONResponse({"ok": False, "detail": "não foi possível gravar o dono"}, status_code=409)

    @app.post("/alert")
    async def alert(payload: dict):
        owner_id = str((payload or {}).get("owner") or "").strip()
        text = str((payload or {}).get("text") or "").strip()[:MAX_TEXT]
        owner = notifier.owner(owner_id)
        if owner is None:
            return JSONResponse({"ok": False, "detail": f"dono '{owner_id}' não cadastrado no plugin"}, status_code=404)
        if not text:
            return JSONResponse({"ok": False, "detail": "texto vazio"}, status_code=400)
        if not notifier.wants(owner, "agent_failed"):
            return {"ok": True, "detail": "aviso 'Agente não conseguiu resolver' desligado para este dono"}
        if not is_open(owner.get("window")):
            notifier.notify(owner_id, "agent_failed", text)  # registra no log como descartado
            return {"ok": True, "detail": f"fora do horário do dono ({describe(owner.get('window'))}): aviso descartado"}
        notifier.notify(owner_id, "agent_failed", f"🤖 O agente não conseguiu resolver sozinho ({owner['name']})\n{text}",
                        dedupe_key=digest(text))
        return {"ok": True, "detail": "aviso agendado"}

    return app
