"""Envios em segundo plano: a geração nunca espera nem quebra por causa do WhatsApp."""
import queue
import threading
import time
import traceback

RETRIES = 2
RETRY_DELAY = 5


class Dispatcher:
    def __init__(self):
        self._jobs: queue.Queue = queue.Queue()
        self._thread = threading.Thread(target=self._run, name="evolution-notifier", daemon=True)
        self._thread.start()

    def submit(self, owner_name: str, event: str, job) -> None:
        """job: função sem argumentos que faz os envios e devolve um resumo curto (ou levanta erro)."""
        self._jobs.put((owner_name, event, job))

    def record(self, owner_name: str, event: str, ok: bool, detail: str) -> None:
        """Nada do que foi enviado é guardado: só uma falha aparece no console do WanGP."""
        if not ok:
            print(f"[evolution-notifier] {event} para {owner_name}: {str(detail)[:300]}")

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
                self.record(owner_name, event, False, f"falha ao enviar: {last_error}")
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
