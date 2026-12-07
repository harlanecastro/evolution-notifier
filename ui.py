"""Interface do plugin (pt-BR): aba de configuração e seletor "Quem está usando este navegador"."""
import base64
import io
import secrets

import gradio as gr
from PIL import Image

from .config_store import EVENT_DEFAULTS, SHOWRUNNER_STAGES, mask_secret, normalize_number, slugify
from .evolution_client import EvolutionClient, EvolutionError, qr_from_response
from .schedule import default_timezone, timezone_choices

OWNER_STATE_KEY = "evolution_notifier_owner"   # chave no state deste navegador (não compartilhada)
BROWSER_STORAGE_KEY = "evolution_notifier_owner"
PLAIN_STORAGE_KEY = "evolution-notifier:owner"  # a mesma escolha, legível pelo script do Showrunner (o gr.BrowserState é cifrado)
REMEMBER_JS = "(owner) => { try { localStorage.setItem(%r, owner || ''); } catch (e) {} }" % PLAIN_STORAGE_KEY
NEW = "__new__"
INSTANCE_PREFIX = "wangp-notifier"

KIND_CHOICES = [("Pessoa (marcada pelo navegador)", "person"), ("Skill (marcada no pedido ao WanGP)", "skill")]


# ------------------------------------------------------------------ seletor do navegador
def person_choices(store):
    return [("— ninguém (sem aviso) —", "")] + [(o["name"], o["id"]) for o in store.owners() if o.get("kind") == "person"]


def build_owner_selector(store):
    """Seletor "Quem está usando este navegador", na aba do plugin; a escolha fica no localStorage do navegador (gr.BrowserState).
    Os eventos são ligados por wire_owner_selector, quando o state da página existe."""
    stored = gr.BrowserState("", storage_key=BROWSER_STORAGE_KEY)
    with gr.Group(elem_classes=["evolution-owner-row", "wangp-ptbr-skip"]):  # já em pt-BR: o tradutor não mexe
        selector = gr.Dropdown(choices=person_choices(store), value="", label="🔔 Quem está usando este navegador",
                               info="Só essa pessoa recebe os avisos das gerações enviadas deste navegador. A escolha fica salva aqui, em cada navegador.",
                               interactive=True)
    return selector, stored


def wire_owner_selector(store, selector, stored, state, main):
    def choose(owner_id, state_value):
        if isinstance(state_value, dict):
            state_value[OWNER_STATE_KEY] = owner_id or ""
        return owner_id or ""

    def restore(owner_id, state_value):
        valid = {value for _, value in person_choices(store)}
        owner_id = owner_id if owner_id in valid else ""
        if isinstance(state_value, dict):
            state_value[OWNER_STATE_KEY] = owner_id
        return gr.update(choices=person_choices(store), value=owner_id)

    selector.change(choose, inputs=[selector, state], outputs=[stored], concurrency_limit=None)
    selector.change(None, inputs=[selector], outputs=None, js=REMEMBER_JS)  # a cópia que o Showrunner lê: dono das produções criadas aqui
    if main is not None:
        main.load(restore, inputs=[stored, state], outputs=[selector], concurrency_limit=None).then(None, inputs=[selector], outputs=None, js=REMEMBER_JS)

# ------------------------------------------------------------------ aba
def _server_choices(store):
    return [("+ Novo servidor", NEW)] + [(s["name"], s["id"]) for s in store.servers()]


def _sender_choices(store, with_new=False, empty_label=None):
    servers = {s["id"]: s["name"] for s in store.servers()}
    choices = [(f"{s['name']} ({servers.get(s['server_id'], '?')})", s["id"]) for s in store.senders()]
    if empty_label is not None:
        choices = [(empty_label, "")] + choices
    return choices


def _owner_choices(store):
    kinds = {"person": "pessoa", "skill": "skill"}
    return [("+ Novo dono", NEW)] + [(f"{o['name']} — {kinds.get(o['kind'], o['kind'])} — id: {o['id']}", o["id"]) for o in store.owners()]


def on_click(button, fn, inputs, outputs, status, busy_text):
    """Mostra "⏳ ..." no status no mesmo instante (primeiro yield) e depois o resultado.
    concurrency_limit=None: as ações do plugin nunca esperam na fila atrás de outras tarefas do WanGP."""
    status_index = outputs.index(status)

    def run(*args):
        first = [gr.update() for _ in outputs]
        first[status_index] = f"⏳ {busy_text}"
        yield first[0] if len(outputs) == 1 else tuple(first)
        yield fn(*args)

    button.click(run, inputs=inputs, outputs=outputs, concurrency_limit=None, show_progress="hidden")


def _ok(text):
    return f"✅ {text}"


def _err(text):
    return f"⚠️ {text}"


def build_tab(store, notifier, dispatcher, browser_section=None):
    with gr.Column(elem_classes=["wangp-ptbr-skip"]):  # interface já em pt-BR: o tradutor não mexe
        _build_tab(store, notifier, dispatcher, browser_section)


def _build_tab(store, notifier, dispatcher, browser_section=None):
    gr.Markdown(
        "### Notificações WhatsApp (Evolution API)\n"
        "Cada geração é marcada com um **dono**: uma **pessoa** (escolhida em **Este navegador**, logo abaixo, em cada navegador) "
        "ou uma **skill** (que informa `custom_settings.notify_owner` no pedido ao WanGP). Só o dono recebe os avisos dela.\n\n"
        "Servidor, chave, instâncias e números ficam só neste PC (config.json do plugin), nunca no código."
    )

    # ------------------------------------------------ este navegador
    if browser_section is not None:
        with gr.Accordion("Este navegador", open=True):
            browser_section()

    # ------------------------------------------------ servidores
    with gr.Accordion("1. Servidores Evolution", open=not store.servers()):
        server_pick = gr.Dropdown(choices=_server_choices(store), value=NEW, label="Servidor")
        with gr.Row():
            server_name = gr.Textbox(label="Nome", placeholder="Ex.: Evolution de casa")
            server_url = gr.Textbox(label="URL base", placeholder="https://evolution.seudominio.com")
            server_key = gr.Textbox(label="Chave de API (global)", type="password", placeholder="Cole a chave aqui")
        with gr.Row():
            server_save = gr.Button("Salvar servidor", variant="primary")
            server_test = gr.Button("Testar servidor")
            server_delete = gr.Button("Excluir servidor", variant="stop")
        server_status = gr.Markdown()

    # ------------------------------------------------ disparadores
    with gr.Accordion("2. Disparadores (números que enviam)", open=bool(store.servers()) and not store.senders()):
        gr.Markdown("Conecte aqui o número que vai **enviar** os avisos. Só os números conectados por este plugin aparecem como opção de envio.")
        with gr.Row():
            new_sender_server = gr.Dropdown(choices=[(s["name"], s["id"]) for s in store.servers()], label="Servidor")
            new_sender_name = gr.Textbox(label="Nome do disparador", placeholder="Ex.: WhatsApp da casa")
            new_sender_btn = gr.Button("Conectar número", variant="primary")
        sender_pick = gr.Dropdown(choices=_sender_choices(store), label="Disparadores deste plugin")
        with gr.Row():
            sender_qr_btn = gr.Button("Mostrar / atualizar QR code")
            sender_state_btn = gr.Button("Ver estado")
            sender_logout_btn = gr.Button("Desconectar")
            sender_delete_confirm = gr.Checkbox(label="Confirmo excluir a instância na Evolution", value=False)
            sender_delete_btn = gr.Button("Excluir disparador", variant="stop")
        sender_qr = gr.Image(label="Escaneie no WhatsApp do celular: Aparelhos conectados → Conectar um aparelho", visible=False, height=320, show_download_button=False)
        sender_status = gr.Markdown()

    # ------------------------------------------------ donos
    with gr.Accordion("3. Donos (pessoas e skills)", open=bool(store.senders())):
        owner_pick = gr.Dropdown(choices=_owner_choices(store), value=NEW, label="Dono")
        with gr.Row():
            owner_name = gr.Textbox(label="Nome", placeholder="Ex.: Harlane, Videomaker")
            owner_slug = gr.Textbox(label="Identificador (usado pelas skills)", placeholder="Ex.: harlane, videomaker")
            owner_kind = gr.Radio(choices=KIND_CHOICES, value="person", label="Tipo")
        with gr.Row():
            owner_numbers = gr.Textbox(label="Números que recebem (um por linha, 55 + DDD + número)", lines=2)
            owner_sender = gr.Dropdown(choices=_sender_choices(store, empty_label="— escolha —"), value="", label="Disparador")
        with gr.Row():
            ev_completed = gr.Checkbox(label="Concluída", value=EVENT_DEFAULTS["completed"])
            ev_attach = gr.Checkbox(label="Anexar o arquivo gerado", value=EVENT_DEFAULTS["attach_file"])
            ev_failed = gr.Checkbox(label="Falha / cancelada", value=EVENT_DEFAULTS["failed"])
            ev_started = gr.Checkbox(label="Início", value=EVENT_DEFAULTS["started"])
            ev_progress = gr.Checkbox(label="Progresso", value=EVENT_DEFAULTS["progress"])
            ev_step = gr.Slider(minimum=5, maximum=50, step=5, value=EVENT_DEFAULTS["progress_step"], label="Progresso a cada (%)")
            ev_agent = gr.Checkbox(label="Agente não conseguiu resolver", value=EVENT_DEFAULTS["agent_failed"],
                                   info="Enviado pelo agente da skill quando ele desiste depois de tentar resolver sozinho.")
        ev_stages = gr.CheckboxGroup(choices=[(label, key) for key, label in SHOWRUNNER_STAGES], value=EVENT_DEFAULTS["showrunner_stages"],
                                     label="Etapas do Showrunner concluídas",
                                     info="Avisa quando a etapa ganha o ✓ na barra do projeto. Vale para as produções criadas (ou abertas pela primeira vez) "
                                          "com esta pessoa em \"Este navegador\". Entregar: quando o projeto chega à etapa de entrega.")
        gr.Markdown("**Horário em que este dono pode receber avisos** (vazio = a qualquer hora; fora do intervalo o aviso é descartado). "
                    "Pode passar da meia-noite, ex.: 22:00 até 07:00.")
        with gr.Row():
            win_start = gr.Textbox(label="A partir de (HH:MM)", placeholder="Ex.: 08:00")
            win_end = gr.Textbox(label="Até (HH:MM)", placeholder="Ex.: 22:00")
            win_tz = gr.Dropdown(choices=timezone_choices(), value=default_timezone(), label="Fuso horário", filterable=True)
        with gr.Row():
            owner_save = gr.Button("Salvar dono", variant="primary")
            owner_test = gr.Button("Enviar teste")
            owner_delete = gr.Button("Excluir dono", variant="stop")
        owner_status = gr.Markdown()

    # ------------------------------------------------ log
    with gr.Accordion("4. Últimos envios", open=False):
        log_refresh = gr.Button("Atualizar")
        log_table = gr.Dataframe(headers=["Hora", "Dono", "Aviso", "Resultado", "Detalhe"], value=dispatcher.log_rows(), interactive=False, wrap=True)

    # ================================================= ações: servidores
    def load_server(server_id):
        server = store.server(server_id) if server_id and server_id != NEW else None
        if server is None:
            return "", "", gr.update(value="", placeholder="Cole a chave aqui"), ""
        return server["name"], server["base_url"], gr.update(value="", placeholder=f"Gravada ({mask_secret(server.get('api_key'))}); deixe vazio para manter"), ""

    def save_server(server_id, name, url, key):
        try:
            saved = store.upsert_server(None if server_id in (None, "", NEW) else server_id, name, url, key)
        except ValueError as exc:
            return gr.update(), gr.update(), gr.update(), _err(exc)
        servers = [(s["name"], s["id"]) for s in store.servers()]
        return (gr.update(choices=_server_choices(store), value=saved["id"]), gr.update(choices=servers),
                gr.update(value="", placeholder=f"Gravada ({mask_secret(saved.get('api_key'))}); deixe vazio para manter"), _ok("Servidor salvo."))

    def test_server(server_id):
        server = store.server(server_id) if server_id and server_id != NEW else None
        if server is None:
            return _err("Salve o servidor antes de testar.")
        try:
            instances = EvolutionClient(server["base_url"], server["api_key"]).fetch_instances()
        except EvolutionError as exc:
            return _err(exc)
        return _ok(f"Servidor respondeu ({len(instances)} instância(s) no total)." )

    def delete_server(server_id):
        if not server_id or server_id == NEW:
            return gr.update(), gr.update(), _err("Escolha um servidor.")
        try:
            store.remove_server(server_id)
        except ValueError as exc:
            return gr.update(), gr.update(), _err(exc)
        return (gr.update(choices=_server_choices(store), value=NEW), gr.update(choices=[(s["name"], s["id"]) for s in store.servers()]),
                _ok("Servidor excluído."))

    server_pick.change(load_server, inputs=[server_pick], outputs=[server_name, server_url, server_key, server_status], concurrency_limit=None)
    on_click(server_save, save_server, [server_pick, server_name, server_url, server_key], [server_pick, new_sender_server, server_key, server_status], server_status, "Salvando o servidor…")
    on_click(server_test, test_server, [server_pick], [server_status], server_status, "Consultando o servidor Evolution…")
    on_click(server_delete, delete_server, [server_pick], [server_pick, new_sender_server, server_status], server_status, "Excluindo…")

    # ================================================= ações: disparadores
    def sender_client(sender_id):
        sender = store.sender(sender_id) if sender_id else None
        if sender is None:
            raise EvolutionError("Escolha um disparador.")
        server = store.server(sender["server_id"])
        if server is None:
            raise EvolutionError("O servidor deste disparador foi removido.")
        return EvolutionClient(server["base_url"], server["api_key"]), sender

    def qr_outputs(data, note):
        image, pairing = qr_from_response(data)
        if image is None:
            return gr.update(visible=False, value=None), note + " Nenhum QR code agora: o número pode já estar conectado (veja o estado)."
        text = note + (f" Código de pareamento: **{pairing}**." if pairing else "")
        try:
            picture = Image.open(io.BytesIO(base64.b64decode(image.split(",", 1)[1])))
        except Exception:
            return gr.update(visible=False, value=None), _err("A Evolution devolveu um QR code ilegível; tente atualizar.")
        return gr.update(visible=True, value=picture), text

    def create_sender(server_id, name):
        server = store.server(server_id) if server_id else None
        if server is None:
            return gr.update(), gr.update(), gr.update(), gr.update(visible=False), _err("Escolha o servidor.")
        if not str(name or "").strip():
            return gr.update(), gr.update(), gr.update(), gr.update(visible=False), _err("Dê um nome ao disparador.")
        instance_name = f"{INSTANCE_PREFIX}-{slugify(name)[:24]}-{secrets.token_hex(3)}"
        try:
            data = EvolutionClient(server["base_url"], server["api_key"]).create_instance(instance_name)
        except EvolutionError as exc:
            return gr.update(), gr.update(), gr.update(), gr.update(visible=False), _err(exc)
        token = data.get("hash") if isinstance(data.get("hash"), str) else ((data.get("hash") or {}).get("apikey") if isinstance(data.get("hash"), dict) else "")
        sender = store.add_sender(name, server_id, instance_name, token or "")
        qr_update, text = qr_outputs(data, _ok("Disparador criado. Escaneie o QR code para conectar o número."))
        choices = _sender_choices(store)
        return (gr.update(choices=choices, value=sender["id"]), gr.update(choices=_sender_choices(store, empty_label="— escolha —")),
                gr.update(value=""), qr_update, text)

    def show_qr(sender_id):
        try:
            client, sender = sender_client(sender_id)
            return qr_outputs(client.connect(sender["instance_name"]), "")
        except EvolutionError as exc:
            return gr.update(visible=False), _err(exc)

    def sender_state(sender_id):
        try:
            client, sender = sender_client(sender_id)
            state = client.connection_state(sender["instance_name"])
        except EvolutionError as exc:
            return gr.update(), _err(exc)
        labels = {"open": "conectado ✅", "connecting": "aguardando o QR code", "close": "desconectado"}
        return (gr.update(visible=False) if state == "open" else gr.update()), f"Estado de **{sender['name']}**: {labels.get(state, state)}"

    def sender_logout(sender_id):
        try:
            client, sender = sender_client(sender_id)
            client.logout(sender["instance_name"])
        except EvolutionError as exc:
            return _err(exc)
        return _ok("Número desconectado. Use \"Mostrar / atualizar QR code\" para conectar de novo.")

    def sender_delete(sender_id, confirmed):
        if not confirmed:
            return gr.update(), gr.update(), gr.update(), _err("Marque a confirmação para excluir.")
        try:
            client, sender = sender_client(sender_id)
            client.delete(sender["instance_name"])
        except EvolutionError as exc:
            return gr.update(), gr.update(), gr.update(), _err(f"{exc} (o disparador continua na lista)")
        store.remove_sender(sender_id)
        return (gr.update(choices=_sender_choices(store), value=None), gr.update(choices=_sender_choices(store, empty_label="— escolha —"), value=""),
                gr.update(value=False), _ok("Disparador excluído."))

    on_click(new_sender_btn, create_sender, [new_sender_server, new_sender_name], [sender_pick, owner_sender, new_sender_name, sender_qr, sender_status], sender_status, "Criando a instância e gerando o QR code (leva uns segundos)…")
    on_click(sender_qr_btn, show_qr, [sender_pick], [sender_qr, sender_status], sender_status, "Pedindo o QR code…")
    on_click(sender_state_btn, sender_state, [sender_pick], [sender_qr, sender_status], sender_status, "Consultando o estado…")
    on_click(sender_logout_btn, sender_logout, [sender_pick], [sender_status], sender_status, "Desconectando…")
    on_click(sender_delete_btn, sender_delete, [sender_pick, sender_delete_confirm], [sender_pick, owner_sender, sender_delete_confirm, sender_status], sender_status, "Excluindo…")

    # ================================================= ações: donos
    def load_owner(owner_id):
        owner = store.owner(owner_id) if owner_id and owner_id != NEW else None
        events = {**EVENT_DEFAULTS, **((owner or {}).get("events") or {})}
        senders = _sender_choices(store, empty_label="— escolha —")
        window = (owner or {}).get("window") or {}
        window_values = (window.get("start") or "", window.get("end") or "", window.get("timezone") or default_timezone())
        if owner is None:
            return ("", "", "person", "", gr.update(choices=senders, value=""), events["completed"], events["attach_file"],
                    events["failed"], events["started"], events["progress"], events["progress_step"], events["agent_failed"],
                    list(events["showrunner_stages"] or []), *window_values, "")
        return (owner["name"], owner["id"], owner["kind"], "\n".join(owner.get("recipients") or []),
                gr.update(choices=senders, value=owner.get("sender_id") or ""), events["completed"], events["attach_file"],
                events["failed"], events["started"], events["progress"], events["progress_step"], events["agent_failed"],
                list(events["showrunner_stages"] or []), *window_values, "")

    def save_owner(owner_id, name, slug, kind, numbers, sender_id, completed, attach, failed, started, progress, step, agent_failed,
                   stages, start, end, tz):
        recipients = [normalize_number(line) for line in str(numbers or "").replace(",", "\n").splitlines() if line.strip()]
        events = {"completed": completed, "attach_file": attach, "failed": failed, "started": started, "progress": progress,
                  "progress_step": int(step), "agent_failed": agent_failed, "showrunner_stages": list(stages or [])}
        window = {"start": start, "end": end, "timezone": tz}
        try:
            saved = store.upsert_owner(None if owner_id in (None, "", NEW) else owner_id, slug, name, kind, recipients, sender_id, events, window)
        except ValueError as exc:
            return gr.update(), gr.update(), _err(exc)
        note = "" if saved.get("sender_id") else " Escolha um disparador para que os avisos sejam enviados."
        hint = (f" Nas skills, envie `custom_settings.notify_owner = \"{saved['id']}\"`." if saved["kind"] == "skill" else
                " Escolha essa pessoa em \"Este navegador\", no topo desta aba, em cada navegador dela (recarregue a página para ela aparecer).")
        return gr.update(choices=_owner_choices(store), value=saved["id"]), gr.update(value=saved["id"]), _ok("Dono salvo." + hint + note)

    def delete_owner(owner_id):
        if not owner_id or owner_id == NEW:
            return gr.update(), _err("Escolha um dono.")
        store.remove_owner(owner_id)
        return gr.update(choices=_owner_choices(store), value=NEW), _ok("Dono excluído.")

    def test_owner(owner_id):
        owner = store.owner(owner_id) if owner_id and owner_id != NEW else None
        if owner is None:
            return _err("Salve o dono antes de testar.")
        try:
            summary = notifier.deliver(owner, f"🔔 Teste do Evolution Notifier do WanGP para {owner['name']}.")
        except Exception as exc:
            dispatcher.record(owner["name"], "teste", False, str(exc))
            return _err(exc)
        dispatcher.record(owner["name"], "teste", True, summary)
        return _ok(f"Teste enviado ({summary}).")

    owner_fields = [owner_name, owner_slug, owner_kind, owner_numbers, owner_sender, ev_completed, ev_attach, ev_failed, ev_started, ev_progress, ev_step,
                    ev_agent, ev_stages, win_start, win_end, win_tz]
    owner_pick.change(load_owner, inputs=[owner_pick], outputs=owner_fields + [owner_status], concurrency_limit=None)
    on_click(owner_save, save_owner, [owner_pick] + owner_fields, [owner_pick, owner_slug, owner_status], owner_status, "Salvando…")
    on_click(owner_delete, delete_owner, [owner_pick], [owner_pick, owner_status], owner_status, "Excluindo…")
    on_click(owner_test, test_owner, [owner_pick], [owner_status], owner_status, "Enviando a mensagem de teste…")

    log_refresh.click(lambda: dispatcher.log_rows(), inputs=None, outputs=[log_table], concurrency_limit=None)
