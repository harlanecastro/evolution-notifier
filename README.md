# Evolution Notifier (plugin do WanGP)

Avisa por WhatsApp, pela [Evolution API](https://github.com/EvolutionAPI/evolution-api), **só o dono de cada geração** do WanGP.

## Como funciona
- **Dono** de uma geração é uma **pessoa** ou uma **skill**.
  - **Pessoa:** em cada navegador, escolha quem está usando em **Este navegador**, no topo da aba **Notificações WhatsApp**. A escolha fica salva no navegador, e toda geração enviada dali sai marcada com essa pessoa.
  - **Skill:** o pedido ao WanGP (MCP, `wangp_generate`) leva `"custom_settings": {"notify_owner": "<identificador>"}`.
- **Avisos por dono:** início, progresso a cada X%, conclusão (com o arquivo anexado), falha ou cancelamento, e **agente não conseguiu resolver**.
- **Projetos do Showrunner:** as cenas não avisam a conclusão uma a uma. O aviso "concluída" sai quando o Showrunner **monta uma versão** do projeto, com o vídeo anexado, para os donos marcados nas cenas (`notify_owner`). Gerações avulsas (Gerador de mídia, MCP fora do Showrunner) continuam avisando a cada conclusão.
  - O último é enviado pelo agente da skill quando ele desiste depois de tentar resolver sozinho: `POST /evolution-notifier/alert` com `{"owner": "<identificador>", "text": "..."}` (os clientes das skills fazem isso com o comando `avisar`).
- **Etapas do Showrunner:** cada dono escolhe quais etapas da barra do projeto (Briefing, Planejar, Revisar, Filmar, Editar, Entregar) avisam ao ganhar o ✓. Recebe o dono da produção: a pessoa de "Este navegador" de quem a criou, ou de quem a abriu primeiro quando ela não tinha dono (gravado no documento da produção, `notify_owner`). Entregar avisa quando o projeto chega à etapa de entrega.
- **Horário por dono:** intervalo em que ele pode receber avisos (ex.: 08:00–22:00), com fuso horário. Pode passar da meia-noite. Fora do intervalo, o aviso é descartado e fica só no log. Sem intervalo, recebe a qualquer hora.
- **Sem duplicidade:** cada aviso enviado fica registrado (`sent_ledger.json`, fora do git, sobrevive a reinícios). A mesma tarefa reiniciada ou reenviada não repete início, progresso nem falha por 24 h, e o mesmo arquivo gerado nunca é enviado duas vezes. Se o envio falhar para um número, a nova tentativa vai só para quem ainda não recebeu.
- **Disparadores:** os números que enviam são conectados pela própria aba do plugin, com QR code. Só esses aparecem como opção de envio. Instâncias criadas por outros meios na mesma Evolution não são listadas.

## Instalação
No WanGP: **Apps & PlugIn Manager → Install from URL** → `https://github.com/harlanecastro/evolution-notifier` → reiniciar.

## Configuração
Tudo pela aba **Notificações WhatsApp**:
1. Servidor Evolution (URL e chave de API).
2. Disparador (conectar número pelo QR code).
3. Donos (nome, identificador, tipo, números que recebem, disparador e avisos).

A configuração fica só em `config.json`, na pasta do plugin, que **não é versionado**. O formato está em `config.example.json`, com valores fictícios.
