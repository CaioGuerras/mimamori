# Mimamori 見守り

[English](README.en.md) · **Português**

![Licença MIT](https://img.shields.io/badge/licen%C3%A7a-MIT-blue)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
![1 dependência](https://img.shields.io/badge/depend%C3%AAncias-1%20(cryptography)-green)

**Um painel para ver e responder, do computador ou do celular, as sessões de IA que já rodam no seu tmux.**

![Mimamori no computador: a lista de sessões à esquerda e uma conversa que pede uma decisão à direita](docs/imagens/computador.png)

*Mimamori* é "cuidar olhando de perto", em japonês. O painel lê as sessões do Claude Code, do Codex e do Gemini que
você abriu no tmux, mostra quem precisa de você e manda um aviso no celular. Cada conta ganha um mascote.

> Todas as imagens desta página saem do modo demonstração (`PAINEL_DEMO=1`), com dados de mentira.

## Para quem é

- Para quem deixa várias sessões do Claude Code (ou do Codex e do Gemini) rodando num servidor ou no próprio
  computador, dentro do tmux.
- Para quem quer sair de perto da tela e saber, pelo celular, quando uma IA parou para pedir licença ou fazer uma
  pergunta.
- Para quem usa mais de uma conta e quer ver quanto da janela de 5 horas e da semana já gastou em cada uma.

O Mimamori **não é mais um agente**. Ele não roda IA nenhuma: só olha e responde as sessões que você já usa.

## O que ele faz

### Lista e conversa num lugar só
A lista separa quem **pede você**, quem está trabalhando e quem parou. Abra uma sessão para ler a conversa (do
transcrito) e a tela. Dali você responde, aprova ou recusa um pedido, para a sessão, troca o effort e manda anexo.

![Lista de sessões e conversa no computador](docs/imagens/computador.png)

### No celular, como app
A página vira app (PWA): instale pela tela inicial e use como um app comum.

<p>
<img src="docs/imagens/celular-lista.png" width="260" alt="Lista de sessões no celular">
<img src="docs/imagens/celular-conversa.png" width="260" alt="Uma conversa no celular, com o pedido de licença e os botões Sim e Não">
</p>

### Aviso quando uma IA precisa de você
Aviso por Web Push, mesmo com a página fechada. Você escolhe os tipos: pede você, terminou, Modo ausente e limites.
No iPhone, o aviso chega depois que você instala o app na tela inicial (o iOS só manda push para app instalado).

<p>
<img src="docs/imagens/fluxo.webp" width="260" alt="Animação: chega o aviso, a conversa abre, a resposta Sim é tocada e a sessão termina com 42 testes passando">
<img src="docs/imagens/avisos.png" width="260" alt="Folha de avisos com os tipos ligados e desligados">
</p>

A animação mostra o caminho inteiro: chega o aviso, você abre a sessão, toca em **Sim** e a IA segue. O balão do
aviso no topo da animação foi desenhado pelo script das imagens, porque o navegador sem janela não mostra a
notificação do sistema. O título e o texto são os mesmos que o painel manda.

### Limites e gasto de cada conta
A janela de 5 horas e a da semana de cada conta do Claude (lidas do `/usage`), do Codex e do Gemini, com a hora em
que renovam. O gasto é o equivalente em preço de API, não é cobrança.

![Folha de limites e gasto](docs/imagens/limites.png)

### Modo ausente
Você liga o Modo ausente numa sessão e sai. Daí em diante:

- quando a sessão para, o painel pede que ela siga com o que recomendaria;
- se ela faz uma pergunta, o painel escolhe a opção que ela recomendaria;
- se ela pede licença, o painel aprova **só desta vez**, a não ser que o pedido pareça perigoso (apagar, parar
  serviço, mexer em segredo, publicar). Pedido perigoso é recusado, e a sessão anota o que precisava para você
  decidir depois;
- perto do limite, espera a janela de 5 horas renovar e, na semana, baixa o effort para medium;
- desliga sozinho quando a sessão escreve `MODO AUSENTE: FIM`, depois de 3 cutucadas sem avanço ou quando a sessão
  fecha.

Fora do Modo ausente, nada é aprovado sem você.

![Folha do Modo ausente](docs/imagens/modo-ausente.png)

### Login próprio
Passkey (digital, rosto ou PIN) ou senha. O cookie dura 90 dias e há limite de tentativas.

<img src="docs/imagens/entrar.png" width="260" alt="Tela de entrada com passkey">

### E mais
- **Gêmeas:** uma IA pede algo a outra por `bin/painel-pedir`, numa sessão separada, sem escrever na sua conversa.
- Fixar sessão, silenciar os avisos de uma sessão, respostas prontas e atalhos (Ctrl+K, /, Alt+↑/↓, Esc).

O painel só tem tema escuro.

## Instalar em 5 minutos

Precisa de Python 3.10 ou mais novo. Primeiro, veja o painel funcionando com dados de mentira. O modo demonstração
não precisa de tmux nem de Claude Code, não lê os seus arquivos e não manda aviso:

```bash
git clone https://github.com/CaioGuerras/mimamori.git mimamori && cd mimamori
python3 -m pip install cryptography
PAINEL_DEMO=1 python3 painel.py
# abra http://127.0.0.1:18095
```

Gostou? Agora com as suas sessões. Precisa de Linux com tmux e do Claude Code (`claude`). Codex e Gemini são
opcionais.

```bash
cp config.exemplo.json config.json      # suas contas, endereço e fuso
cp perfil.exemplo.json perfil.json      # mascotes, falas e equipe (opcional)
cp rodar.exemplo.sh rodar.sh            # preencha PAINEL_VPS só se for abrir de fora
tmux new -d -s painel ./rodar.sh
```

O `rodar.sh` sobe o painel nos sockets privados de `run/`. Para abrir no navegador da própria máquina, rode
`python3 painel.py`, que ouve em `127.0.0.1:18095` **sem login**. Atenção: em máquina compartilhada, os outros
usuários também alcançam o `127.0.0.1`. Nesse caso, use só o `--socket` (pasta `run/` com permissão 0700).

## Como funciona

```mermaid
flowchart LR
  T["Sessões no tmux<br/>Claude Code · Codex · Gemini"] -->|tela e transcritos| P["painel.py"]
  P --> L["run/painel.sock<br/>uso local, sem login"]
  P --> S["run/site.sock<br/>tudo exige login"]
  S -->|"túnel ssh -R (opcional)"| N["nginx com HTTPS<br/>no seu servidor"]
  N --> B["Navegador ou app (PWA)"]
  P -->|"Web Push cifrado"| W["Serviço de push<br/>do navegador"]
  W --> B
```

- O `painel.py` lê o registro das sessões do Claude Code, os transcritos e a tela do tmux. Responder é digitar na
  sessão pelo tmux, como você faria.
- Os limites são lidos sem abrir conversa: o `/usage` numa sessão oculta do Claude (`medidor-<conta>`), o
  `codex app-server` e o `agy usage` do Gemini.
- Uma única dependência fora da biblioteca padrão: `cryptography`, para o Web Push e a passkey. Sem Node, sem
  Electron, sem banco de dados.

## Segurança

- **Socket local.** O `run/painel.sock` é só para a sua máquina (pasta 0700). O que vem de fora entra pelo
  `run/site.sock`, e ali tudo exige login.
- **Passkey.** Login por passkey (WebAuthn) ou senha (scrypt). Cookie `__Host-` de 90 dias e limite de tentativas.
- **nginx.** Para abrir fora de casa, um nginx seu com HTTPS recebe o túnel. Os pedidos que mudam algo exigem a
  origem certa e um cabeçalho próprio do painel.
- **O que sai da máquina.** Sem túnel, nada. Com túnel, a página passa pelo seu servidor. O único envio para fora é
  o Web Push, cifrado de ponta a ponta (RFC 8291): o serviço de push do navegador entrega o aviso sem conseguir lê-lo.
- A tela é mascarada (tokens, chaves, senhas), mas não confie só nisso: não deixe segredo na tela.

**Cuidado:** um nginx que aponte o túnel para o `painel.sock` deixa o painel aberto, sem login.

Achou uma falha? Veja [SECURITY.md](SECURITY.md).

## Comparação

Há muitos projetos perto deste. A diferença é de abordagem. Os dados abaixo vêm da página oficial ou do README de
cada projeto, conferidos em 10/12/2026.

| Projeto | O que é | Onde roda | Licença |
|---|---|---|---|
| **Mimamori** | Painel que vigia e responde as sessões de IA que você já roda no tmux. Não roda agente. | Sua máquina Linux; navegador ou PWA no celular | MIT |
| [OpenBot](https://github.com/nightly-labs/openbot) (nightly-labs) | "Local-first desktop workspace for persistent AI teammates": roda Codex, Claude Code, Grok, Gemini, Cursor, OpenCode e outros (por ACP), com pasta própria por agente, navegador embutido e mensagens entre agentes. | App desktop (macOS, Windows, Linux), servidor (VPS ou Docker), app de iPhone e web | PolyForm Noncommercial 1.0.0 (uso comercial com licença à parte; até a 0.1.11, Apache-2.0) |
| [OpenClaw](https://github.com/openclaw/openclaw) | Assistente de IA aberto que roda no seu computador e conversa por Discord, iMessage, Slack, Teams, Telegram, WhatsApp e outros canais. | Seu computador; apps para macOS, iOS, Android, Windows e Linux | MIT |
| [Hermes Agent](https://github.com/NousResearch/hermes-agent) (Nous Research) | Agente que aprende com o uso, com tarefas agendadas e subagentes; fala por Telegram, Discord, Slack, WhatsApp, Signal e e-mail. | Sua máquina, VPS, Docker, SSH ou sandbox na nuvem | MIT |
| Dot (OpenAI) | Agente sempre ligado no ChatGPT, com Slack e Teams. | Nuvem da OpenAI | Serviço pago (planos Pro e Business Premium) |
| Grok Bot | Bots com nome num espaço compartilhado, listados como "Cursor / xAI". | Nuvem do Cursor | Serviço pago (plano do Cursor) |

Fonte do Dot e do Grok Bot: [comparação de agentes pessoais da Every](https://every.to/personal-agents-comparison).
Atenção ao nome: o [OpenBot da CopilotKit](https://github.com/CopilotKit/openbot) é outro projeto, um espaço de
trabalho para "AI coworkers" que você hospeda, com o modelo do app em MIT e uma parte (CopilotKit Intelligence) com
licença à parte.

**Quando usar outro.** Se você quer agentes que trabalham sozinhos, com navegador próprio e uma equipe que conversa
entre si, olhe o OpenBot ou o OpenClaw. Se quer um assistente pessoal pronto, sem servidor seu, olhe o Dot ou o
Grok Bot. O Mimamori serve para quem já roda as próprias sessões no terminal e quer acompanhá-las de longe.

**Painéis parecidos**, que leem as sessões do Claude Code na sua máquina:
[CrewView](https://github.com/ovsec/crewview) (Go, Claude Code e OpenCode),
[codbash, antigo codedash](https://github.com/vakovalskii/codedash) (Node, vários agentes, terminal embutido e
custo),
[claude-session-dashboard](https://github.com/dlupiak/claude-session-dashboard) (Node, só leitura, contexto e custo
estimado) e
[ccboard](https://github.com/FlorianBruniaux/ccboard) (Rust, terminal e web, custo e orçamento).
O Mimamori se diferencia por responder as sessões, por avisar no celular por Web Push e por mostrar o limite do
plano de cada conta.

## Configuração

### config.json
| Campo | O que é |
|---|---|
| `origem` | Endereço público do painel (ex.: `https://painel.exemplo.com`). O painel recusa POST de outra origem. |
| `fuso` | Fuso das horas na tela. |
| `contas[]` | Uma por conta do Claude: `pasta` (em `~`, ex.: `.claude`), `nome`, `id` (para o `painel-pedir`), `mascote`, `bicho` (nome no aviso). |
| `apelidos` | Nome da sessão tmux → título bonito. |
| `claude` | Comando que abre o Claude Code (ex.: um wrapper seu). |
| `manual` | Arquivo de regras que a sessão gêmea lê primeiro (opcional). |
| `skills` | Pasta das skills, para a página listar. |
| `vapid` | Onde fica a chave do Web Push (padrão `run/vapid.pem`, criada sozinha, 0600). |

Mascotes prontos: `mordomo`, `doce`, `calmo`, `nuvem`, `metal`, `robo` (Codex e Gemini têm os seus). Os desenhos
são próprios do projeto. O `doce` fica bravo quando você some por 10 min ou o limite passa de 85 %.

### perfil.json
Nomes, falas, cenas da tela vazia e a folha "Quem é quem". Falas por estado: `trab`, `pede`, `parada`, `toque`
(e `fera`, só do `doce`). O arquivo é lido a cada pedido: mudou, recarregue a página.

### Variáveis
| Variável | O que faz |
|---|---|
| `PAINEL_DEMO=1` | Modo demonstração: dados de mentira (`demo/dados.json`), sem login, sem ler arquivos seus, sem aviso. |
| `PAINEL_DEMO_DADOS` | Outro arquivo de dados para o modo demonstração. |
| `PAINEL_PORTA` | Porta do `python3 painel.py` (padrão 18095). |
| `PAINEL_CONFIG` | Outro `config.json`. |
| `PAINEL_SOCK` | Outro socket. |
| `PAINEL_SO` | Limita as ações a essas sessões. |
| `PAINEL_LIMITES=0` | Não mede limites. |
| `PAINEL_AVISOS=0` | Sem Web Push. |
| `PAINEL_ORIGEM`, `PAINEL_VAPID`, `PAINEL_COOKIE` | Trocam a origem, a chave do push e o nome do cookie. |

## Acesso de fora (opcional)
1. Um servidor seu com nginx e HTTPS.
2. `rodar.sh` abre `ssh -R 127.0.0.1:18095:run/site.sock` até ele. Tudo que chega pelo `site.sock` exige login.
   O `run/painel.sock` fica só para uso local e para o `painel-pedir`.
3. nginx: `proxy_pass http://127.0.0.1:18095;` com `proxy_set_header X-Real-IP $remote_addr;` e
   `proxy_set_header X-Agentes-Senha "";` em todas as locations.
4. Ponte de senha (opcional): só `location = /entrar/senha` tem `auth_basic` e põe `X-Agentes-Senha: ok`.
   Sem nginx com senha, crie uma senha própria: `python3 entrada.py --senha`.
5. Entre uma vez pela senha e cadastre a passkey em ⋯ → Segurança. Daí em diante, só a passkey.

## Perguntas frequentes

**Gasta a minha cota?** A leitura dos limites não abre conversa. As sessões são as suas: o painel só lê e digita
nelas.

**Precisa de servidor?** Não. Sem túnel, o painel funciona só na sua máquina. O servidor com nginx é só para abrir
fora de casa.

**Roda no Mac ou no Windows?** O painel foi feito para Linux com tmux. O modo demonstração roda em qualquer lugar com
Python.

**Tem tema claro?** Ainda não. Só o escuro.

**Dá para testar sem mexer nas minhas sessões?** Sim: `PAINEL_DEMO=1`.

## Testes
```bash
python3 -m pip install cryptography
PAINEL_CONFIG=testes/config.teste.json python3 -m unittest discover -s testes -p 'test_*.py'
```
Os `testes/*_real.py` abrem um Chromium pelo Playwright numa instância separada (`PAINEL_SOCK`, `PAINEL_SO` com uma
sessão descartável). Nunca teste ações numa sessão de verdade. As imagens desta página são refeitas com
`docs/capturar.py`.

## Cuidados
- Nunca mande `/effort nível` como texto para uma sessão: grava no settings.json de todas as contas. O painel usa o
  menu.
- Os medidores (`medidor-<conta>`) são sessões ocultas do Claude, paradas, que recebem `/usage` a cada 10 min.

## Contribuir
Ideias e correções são bem-vindas. Leia o [CONTRIBUTING.md](CONTRIBUTING.md) antes de abrir um PR e siga o [código de conduta](CODE_OF_CONDUCT.md).

## Licença
[MIT](LICENSE). Pode usar, mudar e vender, inclusive em empresa, desde que mantenha o aviso de licença.
