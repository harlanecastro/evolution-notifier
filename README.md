# Evolution Notifier (plugin do WanGP)

Avisa por WhatsApp, pela [Evolution API](https://github.com/EvolutionAPI/evolution-api), **só o dono de cada geração** do WanGP.

## Como funciona
- **Dono** de uma geração é uma **pessoa** ou uma **skill**.
  - **Pessoa:** em cada navegador, escolha quem está usando no seletor abaixo do botão **Generate**. A escolha fica salva no navegador, e toda geração enviada dali sai marcada com essa pessoa.
  - **Skill:** o pedido ao WanGP (MCP, `wangp_generate`) leva `"custom_settings": {"notify_owner": "<identificador>"}`.
- **Avisos por dono:** início, progresso a cada X%, conclusão (com o arquivo anexado) e falha ou cancelamento.
- **Disparadores:** os números que enviam são conectados pela própria aba do plugin, com QR code. Só esses aparecem como opção de envio. Instâncias criadas por outros meios na mesma Evolution não são listadas.

## Instalação
No WanGP: **Apps & PlugIn Manager → Install from URL** → `https://github.com/harlanecastro/evolution-notifier` → reiniciar.

## Configuração
Tudo pela aba **Notificações WhatsApp**:
1. Servidor Evolution (URL e chave de API).
2. Disparador (conectar número pelo QR code).
3. Donos (nome, identificador, tipo, números que recebem, disparador e avisos).

A configuração fica só em `config.json`, na pasta do plugin, que **não é versionado**. O formato está em `config.example.json`, com valores fictícios.
