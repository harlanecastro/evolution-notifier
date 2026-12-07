"""Evolution Notifier: avisa por WhatsApp (Evolution API) só o dono de cada geração do WanGP.

O dono viaja com a tarefa na custom setting "notify_owner":
- tarefas da interface recebem o dono escolhido no navegador ("Quem está usando este navegador");
- tarefas de agentes/skills (MCP, API) trazem o próprio valor, ex.: custom_settings.notify_owner = "videomaker".
Servidores, chaves, instâncias e números ficam só em config.json (fora do git), preenchidos pela aba.
"""
import functools
import glob
import json
import os
import threading
import time

import gradio as gr

from shared.utils.plugins import WAN2GPPlugin

from .config_store import ConfigStore
from .dispatcher import Dispatcher, safe
from .ledger import request_fingerprint
from .notifications import Notifier, format_seconds, task_summary, wait_background_saver
from .showrunner_watch import ShowrunnerWatch, is_showrunner_task
from .ui import OWNER_STATE_KEY, build_owner_selector, build_tab, wire_owner_selector

WEB_PATH = "/evolution-notifier"  # POST /evolution-notifier/alert: aviso do agente que não conseguiu resolver

SETTING_ID = "notify_owner"
SETTING_LABEL = "Dono da notificação (evolution-notifier)"
WRAPPED_FLAG = "_evolution_notifier_wrapped"

# Esconde no formulário o campo da custom setting: ele é preenchido sozinho (navegador ou skill).
HIDE_SETTING_JS = """
;(function () {
  try {
    var LABEL = %s;
    function hide(root) {
      (root || document).querySelectorAll('[data-testid="block-info"]').forEach(function (info) {
        if (info.textContent.trim() !== LABEL) return;
        var block = info.closest('.block');
        if (!block || block.dataset.evolutionHidden) return;
        block.dataset.evolutionHidden = '1';
        block.style.display = 'none';
        var row = block.parentElement && block.parentElement.closest('.row');
        if (row && !Array.from(row.querySelectorAll(':scope > .block, :scope > div > .block')).some(function (b) { return b.style.display !== 'none' && b.offsetParent !== null; })) row.style.display = 'none';
      });
    }
    hide();
    new MutationObserver(function () { hide(); }).observe(document.body, { childList: true, subtree: true });
  } catch (e) { console.warn('[evolution-notifier]', e); }
})();
""" % json.dumps(SETTING_LABEL)


def known_model_types() -> list:
    """Model types e arquiteturas conhecidos no disco (defaults/ e finetunes/), para registrar a custom setting em todos."""
    found = set()
    for folder in ("defaults", "finetunes"):
        for path in glob.glob(os.path.join(folder, "*.json")):
            found.add(os.path.splitext(os.path.basename(path))[0])
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    model = (json.load(fh) or {}).get("model") or {}
                if isinstance(model.get("architecture"), str):
                    found.add(model["architecture"])
            except Exception:
                continue
    return sorted(found)


class TaskRun:
    def __init__(self, task_id, owner_id, params):
        self.task_id = task_id
        self.owner_id = owner_id
        self.params = params
        self.started = time.time()
        self.fingerprint = request_fingerprint(params)
        self.outputs = []
        self.showrunner = False       # cena do Showrunner: a conclusão é avisada na versão montada
        self.next_progress = None
        self.step = 25


class EvolutionNotifierPlugin(WAN2GPPlugin):
    def __init__(self):
        super().__init__()
        self.name = "Evolution Notifier"
        self.description = "Avisos de geração por WhatsApp (Evolution API), só para o dono de cada geração."
        self.store = ConfigStore()
        self.dispatcher = Dispatcher()
        self.notifier = Notifier(self.store, self.dispatcher)
        self.showrunner_watch = ShowrunnerWatch(self.notifier)
        self._runs = {}               # task_id -> TaskRun
        self._configs_task = {}       # id(configs) -> task_id (metadata de cada saída)
        self._local = threading.local()
        self._lock = threading.Lock()
        self._installed = False
        self._selector_built = False

    # ------------------------------------------------------------ registro
    def setup_ui(self):
        for name in ("add_video_task", "generate_media", "record_file_metadata", "get_gen_info", "app"):
            self.request_global(name)
        self.request_component("state")
        self.request_component("main")
        model_types = known_model_types()
        if model_types:
            self.register_custom_settings(model_types, [{
                "id": SETTING_ID, "label": SETTING_LABEL, "name": "Notify owner", "type": "text", "default": "",
            }])
        self.register_data_hook("before_metadata_save", self._on_metadata)
        self.add_custom_js(HIDE_SETTING_JS)
        try:  # dono de cada produção do Showrunner, para os avisos de etapa concluída
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "showrunner_owner.js"), "r", encoding="utf-8") as fh:
                self.add_custom_js(fh.read())
        except Exception as exc:
            print(f"[evolution-notifier] dono das produções do Showrunner desligado: {exc}")
        self.add_tab(tab_id="evolution_notifier", label="Notificações WhatsApp", component_constructor=self._build_tab)
        self.register_web_app(WEB_PATH, self._create_web_app)

    def post_ui_setup(self, components):
        if self._installed:  # a aba Edit chama de novo
            return {}
        self._installed = True
        self._wire_selector()
        self._wrap("add_video_task", self._wrap_add_video_task)
        self._wrap("generate_media", self._wrap_generate_media)
        self._wrap("record_file_metadata", self._wrap_record_file_metadata)
        self.showrunner_watch.start(lambda: getattr(getattr(self, "app", None), "plugin_manager", None))
        return {}

    def _wrap(self, name, factory):
        original = getattr(self, name, None)
        if not callable(original):
            print(f"[evolution-notifier] {name} indisponível: avisos desta etapa desligados.")
            return
        if getattr(original, WRAPPED_FLAG, False):
            return
        wrapped = factory(original)
        setattr(wrapped, WRAPPED_FLAG, True)
        self.set_global(name, wrapped)
        setattr(self, name, wrapped)

    def _create_web_app(self):
        from .webapp import create_app
        return create_app(self.notifier, self.showrunner_watch)

    # ------------------------------------------------------------ interface
    def _build_tab(self):
        build_tab(self.store, self.notifier, self.dispatcher, browser_section=self._build_selector)

    def _build_selector(self):
        """"Quem está usando este navegador", na aba do plugin. Os eventos precisam do state da página: ligados aqui se ele já
        existe, senão no post_ui_setup (a ordem entre a aba e o post_ui_setup depende do WanGP)."""
        self._selector = build_owner_selector(self.store)
        self._selector_built = True
        self._wire_selector()

    @safe
    def _wire_selector(self):
        if getattr(self, "_selector_wired", False) or not getattr(self, "_selector", None) or getattr(self, "state", None) is None:
            return
        selector, stored = self._selector
        wire_owner_selector(self.store, selector, stored, self.state, getattr(self, "main", None))
        self._selector_wired = True

    # ------------------------------------------------------------ marcação do dono
    def _wrap_add_video_task(self, original):
        @functools.wraps(original)
        def add_video_task(**inputs):
            self._tag_ui_task(inputs)
            return original(**inputs)
        return add_video_task

    @safe
    def _tag_ui_task(self, inputs):
        if inputs.get("client_id"):  # Deepy, MCP e API trazem o próprio dono
            return
        state = inputs.get("state")
        owner = state.get(OWNER_STATE_KEY) if isinstance(state, dict) else None
        custom = dict(inputs.get("custom_settings") or {})
        if owner:
            custom[SETTING_ID] = owner
        else:
            custom.pop(SETTING_ID, None)  # nunca herda o dono de configurações carregadas de outro vídeo
        inputs["custom_settings"] = custom or None

    # ------------------------------------------------------------ eventos da geração
    def _wrap_generate_media(self, original):
        @functools.wraps(original)
        def generate_media(task, send_cmd, *args, **kwargs):
            run = self._begin(task)
            if run is None:
                return original(task, send_cmd, *args, **kwargs)
            self._local.task_id = run.task_id
            state = kwargs.get("state")
            try:
                result = original(task, self._progress_send_cmd(run, send_cmd), *args, **kwargs)
            except Exception as exc:
                self._finish(run, state, False, str(exc) or exc.__class__.__name__)
                self._cancel_others(run, state)
                raise
            finally:
                self._local.task_id = None
            aborted = bool(self._gen(state).get("abort"))
            self._finish(run, state, result is True and not aborted, "interrompida pelo usuário" if aborted else "a geração não foi concluída")
            return result
        return generate_media

    def _gen(self, state):
        try:
            return self.get_gen_info(state) if state is not None else {}
        except Exception:
            return {}

    @safe
    def _begin(self, task):
        params = (task or {}).get("params") or {}
        owner_id = ((params.get("custom_settings") or {}).get(SETTING_ID) or "").strip()
        owner = self.notifier.owner(owner_id)
        if owner is None:
            return None
        run = TaskRun(task.get("id"), owner_id, params)
        run.showrunner = is_showrunner_task(task)
        events = owner.get("events") or {}
        step = int(events.get("progress_step") or 25)
        run.next_progress = max(1, min(step, 99)) if events.get("progress") else None
        run.step = max(1, min(step, 99))
        with self._lock:
            self._runs[run.task_id] = run
        self.notifier.notify(owner_id, "started", f"▶️ Geração iniciada ({owner['name']})\n{task_summary(params)}", dedupe_key=run.fingerprint)
        return run

    def _progress_send_cmd(self, run, send_cmd):
        if run.next_progress is None:
            return send_cmd

        @functools.wraps(send_cmd)
        def wrapped(cmd, *args, **kwargs):
            if cmd == "progress":
                self._on_progress(run, args[0] if args else kwargs.get("data"))
            return send_cmd(cmd, *args, **kwargs)
        return wrapped

    @safe
    def _on_progress(self, run, data):
        # Passos de denoising chegam como [(passo, total), texto, total] (sem unidade extra).
        if not isinstance(data, (list, tuple)) or len(data) != 3 or not isinstance(data[0], (list, tuple)):
            return
        step, total = data[0]
        if not total:
            return
        pct = int(100 * step / total)
        if run.next_progress is None or pct < run.next_progress or pct >= 100:
            return
        reached = pct - pct % run.step
        run.next_progress = reached + run.step
        owner = self.notifier.owner(run.owner_id)
        self.notifier.notify(run.owner_id, "progress", f"⏳ {reached}% ({owner['name'] if owner else run.owner_id})\n{task_summary(run.params)}",
                             dedupe_key=f"{run.fingerprint}:{reached}")

    def _release(self, run):
        with self._lock:
            self._runs.pop(run.task_id, None)

    def _outputs_then_release(self, run):
        """Chamado na thread de envio, depois do gravador em segundo plano terminar."""
        def provide():
            self._release(run)
            return list(run.outputs)
        return provide

    @safe
    def _finish(self, run, state, success, reason):
        owner = self.notifier.owner(run.owner_id)
        name = owner["name"] if owner else run.owner_id
        elapsed = format_seconds(time.time() - run.started)
        if success and run.showrunner:  # cena de um projeto: o aviso sai quando a versão é montada
            self._release(run)
            return
        if success and self.notifier.wants(owner, "completed"):
            # O registro continua aberto até o envio: com o gravador em segundo plano, os arquivos chegam depois.
            self.notifier.notify(run.owner_id, "completed", f"✅ Geração concluída em {elapsed} ({name})\n{task_summary(run.params)}",
                                 files_provider=self._outputs_then_release(run), wait_for=wait_background_saver(self._gen(state)),
                                 dedupe_key=run.fingerprint, dedupe_by_files=True)
            return
        self._release(run)
        if not success:
            self.notifier.notify(run.owner_id, "failed", f"❌ Geração falhou após {elapsed} ({name}): {reason}\n{task_summary(run.params)}",
                                 dedupe_key=run.fingerprint)

    @safe
    def _cancel_others(self, run, state):
        """Uma tarefa com erro faz o WanGP limpar a fila inteira: avisa os donos das outras."""
        queue = list((self._gen(state) or {}).get("queue") or [])
        for item in queue:
            if not isinstance(item, dict) or item.get("id") == run.task_id:
                continue
            params = item.get("params") or {}
            owner_id = ((params.get("custom_settings") or {}).get(SETTING_ID) or "").strip()
            if self.notifier.owner(owner_id):
                self.notifier.notify(owner_id, "canceled", f"⚠️ Geração cancelada: a fila foi limpa por erro em outra tarefa.\n{task_summary(params)}",
                                     dedupe_key=request_fingerprint(params))

    # ------------------------------------------------------------ arquivos gerados
    @safe
    def _on_metadata(self, configs, **kwargs):
        task_id = getattr(self._local, "task_id", None)
        if task_id is not None and isinstance(configs, dict):
            with self._lock:
                self._configs_task[id(configs)] = task_id
        return configs

    def _wrap_record_file_metadata(self, original):
        @functools.wraps(original)
        def record_file_metadata(video_path, configs, *args, **kwargs):
            result = original(video_path, configs, *args, **kwargs)
            self._collect_output(video_path, configs, kwargs.get("output_role", "final"))
            return result
        return record_file_metadata

    @safe
    def _collect_output(self, video_path, configs, output_role):
        with self._lock:
            task_id = self._configs_task.pop(id(configs), None)
            run = self._runs.get(task_id) if task_id is not None else None
        if run is None or output_role != "final":
            return
        paths = video_path if isinstance(video_path, (list, tuple)) else [video_path]
        run.outputs.extend(p for p in paths if isinstance(p, str))
