"""Envios em segundo plano: a geração nunca espera nem quebra por causa do WhatsApp."""
import collections
import queue
import threading
import time
import traceback
from datetime import datetime

RETRIES = 2
RETRY_DELAY = 5
LOG_SIZE = 50


class Dispatcher:
    def __init__(self):
        self._jobs: queue.Queue = queue.Queue()
        self.log = collections.deque(maxlen=LOG_SIZE)
        self._log_lock = threading.Lock()
        self._thread = threading.Thread(target=self._run, name="evolution-notifier", daemon=True)
        self._thread.start()

    def submit(self, owner_name: str, event: str, job) -> None:
        """job: função sem argumentos que faz os envios e devolve um resumo curto (ou levanta erro)."""
        self._jobs.put((owner_name, event, job))

    def record(self, owner_name: str, event: str, ok: bool, detail: str) -> None:
        with self._log_lock:
            self.log.appendleft({"time": datetime.now().strftime("%d/%m %H:%M:%S"), "owner": owner_name,
                                 "event": event, "ok": ok, "detail": str(detail)[:300]})

    def log_rows(self) -> list:
        with self._log_lock:
            return [[r["time"], r["owner"], r["event"], "ok" if r["ok"] else "erro", r["detail"]] for r in self.log]

    def _run(self) -> None:
        while True:
            owner_name, event, job = self._jobs.get()
            last_error = None
            for attempt in range(RETRIES + 1):
                try:
                    summary = job()
                    self.record(owner_name, event, True, summary or "enviado")
                    last_error = None
                    break
                except Exception as exc:  # erro de envio nunca sobe para a geração
                    last_error = str(exc) or exc.__class__.__name__
                    if attempt < RETRIES:
                        time.sleep(RETRY_DELAY)
            if last_error is not None:
                self.record(owner_name, event, False, last_error)
                print(f"[evolution-notifier] falha ao enviar '{event}' para {owner_name}: {last_error}")
            self._jobs.task_done()


def safe(fn):
    """Envolve callbacks dos ganchos: qualquer erro do plugin é só registrado no console."""
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception:
            print("[evolution-notifier] erro interno:\n" + traceback.format_exc())
            return None
    return wrapper
