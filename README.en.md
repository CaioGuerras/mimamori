# Mimamori 見守り

**English** · [Português](README.md)

![MIT license](https://img.shields.io/badge/license-MIT-blue)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
![1 dependency](https://img.shields.io/badge/dependencies-1%20(cryptography)-green)

**A dashboard to watch and answer, from your computer or your phone, the AI sessions that already run in your tmux.**

![Mimamori on a computer: the session list on the left and a conversation that asks for a decision on the right](docs/imagens/computador.png)

*Mimamori* means "watching over someone" in Japanese. The dashboard reads the Claude Code, Codex and Gemini sessions
that you opened in tmux, shows which ones need you and sends a notification to your phone. Each account gets a
mascot.

> All the images on this page come from demo mode (`PAINEL_DEMO=1`), with made-up data. The interface is in
> Portuguese.

## Who it is for

- People who keep several Claude Code sessions (or Codex and Gemini sessions) running on a server or on their own
  computer, inside tmux.
- People who want to step away from the screen and know, on the phone, when an AI stopped to ask for permission or
  to ask a question.
- People who use more than one account and want to see how much of the 5-hour window and of the week each one has
  used.

Mimamori is **not another agent**. It does not run any AI: it only watches and answers the sessions you already use.

## What it does

### List and conversation in one place
The list separates the sessions that **need you**, the ones that are working and the ones that stopped. Open a
session to read the conversation (from the transcript) and the screen. From there you can answer, approve or deny a
request, stop the session, change its effort and send attachments.

![Session list and conversation on a computer](docs/imagens/computador.png)

### On the phone, as an app
The page installs as an app (PWA): add it to the home screen and use it like any other app.

<p>
<img src="docs/imagens/celular-lista.png" width="260" alt="Session list on a phone">
<img src="docs/imagens/celular-conversa.png" width="260" alt="A conversation on a phone, with the permission request and the Yes and No buttons">
</p>

### A notification when an AI needs you
Notifications by Web Push, even with the page closed. You choose the types: needs you, finished, Away mode and
limits. On iPhone, notifications arrive after you add the app to the home screen (iOS only sends push to installed
apps).

<p>
<img src="docs/imagens/fluxo.webp" width="260" alt="Animation: a notification arrives, the conversation opens, Yes is tapped and the session ends with 42 tests passing">
<img src="docs/imagens/avisos.png" width="260" alt="Notification sheet with the types switched on and off">
</p>

The animation shows the whole path: the notification arrives, you open the session, tap **Yes** and the AI goes on.
The notification banner at the top of the animation was drawn by the image script, because a headless browser does
not show system notifications. The title and the text are the same ones the dashboard sends.

### Limits and spend of each account
The 5-hour window and the weekly window of each Claude account (read from `/usage`), of Codex and of Gemini, with
the time they reset. The spend is the API-price equivalent, not a bill.

![Limits and spend sheet](docs/imagens/limites.png)

### Away mode
You switch on Away mode in a session and leave. From then on:

- when the session stops, the dashboard asks it to go on with what it would recommend;
- if it asks a question, the dashboard picks the option it would recommend;
- if it asks for permission, the dashboard approves it **this time only**, unless the request looks dangerous
  (deleting, stopping a service, touching secrets, publishing). A dangerous request is denied, and the session
  writes down what it needed so you can decide later;
- near the limit, it waits for the 5-hour window to reset and, for the weekly limit, lowers the effort to medium;
- it switches itself off when the session writes `MODO AUSENTE: FIM`, after 3 nudges with no progress or when the
  session closes.

Outside Away mode, nothing is approved without you.

![Away mode sheet](docs/imagens/modo-ausente.png)

### Its own login
Passkey (fingerprint, face or PIN) or password. The cookie lasts 90 days and failed attempts are limited.

<img src="docs/imagens/entrar.png" width="260" alt="Sign-in screen with passkey">

### And more
- **Twins:** one AI asks another for something through `bin/painel-pedir`, in a separate session, without writing in
  your conversation.
- Pin a session, mute the notifications of one session, quick replies and shortcuts (Ctrl+K, /, Alt+↑/↓, Esc).

The dashboard only has a dark theme.

## Install in 5 minutes

You need Python 3.10 or newer. First, see the dashboard working with made-up data. Demo mode does not need tmux or
Claude Code, does not read your files and does not send notifications:

```bash
git clone https://github.com/CaioGuerras/mimamori.git mimamori && cd mimamori
python3 -m pip install cryptography
PAINEL_DEMO=1 python3 painel.py
# open http://127.0.0.1:18095
```

Like it? Now with your own sessions. You need Linux with tmux and Claude Code (`claude`). Codex and Gemini are
optional.

```bash
cp config.exemplo.json config.json      # your accounts, address and time zone
cp perfil.exemplo.json perfil.json      # mascots, lines and team (optional)
cp rodar.exemplo.sh rodar.sh            # fill in PAINEL_VPS only to open it from outside
tmux new -d -s painel ./rodar.sh
```

`rodar.sh` starts the dashboard on the private sockets in `run/`. To open it in a browser on the same machine, run
`python3 painel.py`, which listens on `127.0.0.1:18095` **without login**. Note: on a shared machine, other users can
also reach `127.0.0.1`. In that case, use only `--socket` (the `run/` folder has permission 0700).

## How it works

```mermaid
flowchart LR
  T["Sessions in tmux<br/>Claude Code · Codex · Gemini"] -->|screen and transcripts| P["painel.py"]
  P --> L["run/painel.sock<br/>local use, no login"]
  P --> S["run/site.sock<br/>everything needs login"]
  S -->|"ssh -R tunnel (optional)"| N["nginx with HTTPS<br/>on your server"]
  N --> B["Browser or app (PWA)"]
  P -->|"encrypted Web Push"| W["Browser's<br/>push service"]
  W --> B
```

- `painel.py` reads the Claude Code session registry, the transcripts and the tmux screen. Answering means typing in
  the session through tmux, as you would.
- Limits are read without opening a conversation: `/usage` in a hidden Claude session (`medidor-<account>`),
  `codex app-server` and Gemini's `agy usage`.
- A single dependency outside the standard library: `cryptography`, for Web Push and passkeys. No Node, no Electron,
  no database.

## Security

- **Local socket.** `run/painel.sock` is only for your machine (folder 0700). What comes from outside enters through
  `run/site.sock`, and there everything needs login.
- **Passkey.** Login by passkey (WebAuthn) or password (scrypt). A 90-day `__Host-` cookie and a limit on attempts.
- **nginx.** To open it away from home, an nginx of yours with HTTPS receives the tunnel. Requests that change
  something need the right origin and a header of the dashboard's own.
- **What leaves the machine.** Without a tunnel, nothing. With a tunnel, the page goes through your server. The only
  thing sent outside is Web Push, encrypted end to end (RFC 8291): the browser's push service delivers the
  notification without being able to read it.
- The screen is masked (tokens, keys, passwords), but do not rely only on that: do not leave secrets on screen.

**Caution:** an nginx that points the tunnel at `painel.sock` leaves the dashboard open, without login.

Found a flaw? See [SECURITY.md](SECURITY.md).

## Comparison

There are many projects close to this one. The difference is in approach. The data below comes from each project's
official page or README, checked on 10 December 2026.

| Project | What it is | Where it runs | License |
|---|---|---|---|
| **Mimamori** | A dashboard that watches and answers the AI sessions you already run in tmux. It does not run agents. | Your Linux machine; browser or PWA on the phone | MIT |
| [OpenBot](https://github.com/nightly-labs/openbot) (nightly-labs) | "Local-first desktop workspace for persistent AI teammates": runs Codex, Claude Code, Grok, Gemini, Cursor, OpenCode and others (through ACP), with a folder per agent, a built-in browser and messages between agents. | Desktop app (macOS, Windows, Linux), server (VPS or Docker), iPhone app and web | PolyForm Noncommercial 1.0.0 (commercial use needs a separate license; up to 0.1.11, Apache-2.0) |
| [OpenClaw](https://github.com/openclaw/openclaw) | Open-source AI assistant that runs on your computer and talks through Discord, iMessage, Slack, Teams, Telegram, WhatsApp and other channels. | Your computer; apps for macOS, iOS, Android, Windows and Linux | MIT |
| [Hermes Agent](https://github.com/NousResearch/hermes-agent) (Nous Research) | Agent that learns from use, with scheduled tasks and subagents; talks through Telegram, Discord, Slack, WhatsApp, Signal and e-mail. | Your machine, a VPS, Docker, SSH or a cloud sandbox | MIT |
| Dot (OpenAI) | Always-on agent in ChatGPT, with Slack and Teams. | OpenAI's cloud | Paid service (Pro and Business Premium plans) |
| Grok Bot | Named bots in a shared space, listed as "Cursor / xAI". | Cursor's cloud | Paid service (Cursor plan) |

Source for Dot and Grok Bot: [Every's personal agents comparison](https://every.to/personal-agents-comparison).
Mind the name: [CopilotKit's OpenBot](https://github.com/CopilotKit/openbot) is a different project, a self-hosted
workspace for "AI coworkers", with the app template under MIT and one part (CopilotKit Intelligence) under a
separate license.

**When to use something else.** If you want agents that work on their own, with their own browser and a team that
talks among itself, look at OpenBot or OpenClaw. If you want a ready-made personal assistant, with no server of your
own, look at Dot or Grok Bot. Mimamori is for people who already run their own sessions in the terminal and want to
follow them from a distance.

**Similar dashboards**, which read Claude Code sessions on your machine:
[CrewView](https://github.com/ovsec/crewview) (Go, Claude Code and OpenCode),
[codbash, formerly codedash](https://github.com/vakovalskii/codedash) (Node, several agents, built-in terminal and
cost),
[claude-session-dashboard](https://github.com/dlupiak/claude-session-dashboard) (Node, read-only, context and
estimated cost) and
[ccboard](https://github.com/FlorianBruniaux/ccboard) (Rust, terminal and web, cost and budget).
Mimamori differs by answering the sessions, by notifying the phone through Web Push and by showing each account's
plan limit.

## Configuration

### config.json
| Field | What it is |
|---|---|
| `origem` | Public address of the dashboard (e.g. `https://painel.exemplo.com`). The dashboard refuses POSTs from another origin. |
| `fuso` | Time zone for the times on screen. |
| `contas[]` | One per Claude account: `pasta` (in `~`, e.g. `.claude`), `nome`, `id` (for `painel-pedir`), `mascote`, `bicho` (name in the notification). |
| `apelidos` | tmux session name → display title. |
| `claude` | Command that opens Claude Code (e.g. a wrapper of yours). |
| `manual` | Rules file that the twin session reads first (optional). |
| `skills` | Skills folder, for the page to list. |
| `vapid` | Where the Web Push key lives (default `run/vapid.pem`, created automatically, 0600). |

Ready-made mascots: `mordomo`, `doce`, `calmo`, `nuvem`, `metal`, `robo` (Codex and Gemini have their own). The
drawings belong to the project. `doce` gets angry when you are away for 10 min or the limit goes above 85 %.

### perfil.json
Names, lines, empty-screen scenes and the "Who is who" sheet. Lines per state: `trab`, `pede`, `parada`, `toque`
(and `fera`, only for `doce`). The file is read on every request: change it and reload the page.

### Variables
| Variable | What it does |
|---|---|
| `PAINEL_DEMO=1` | Demo mode: made-up data (`demo/dados.json`), no login, no reading of your files, no notifications. |
| `PAINEL_DEMO_DADOS` | Another data file for demo mode. |
| `PAINEL_PORTA` | Port for `python3 painel.py` (default 18095). |
| `PAINEL_CONFIG` | Another `config.json`. |
| `PAINEL_SOCK` | Another socket. |
| `PAINEL_SO` | Limits actions to these sessions. |
| `PAINEL_LIMITES=0` | Does not measure limits. |
| `PAINEL_AVISOS=0` | No Web Push. |
| `PAINEL_ORIGEM`, `PAINEL_VAPID`, `PAINEL_COOKIE` | Change the origin, the push key and the cookie name. |

## Access from outside (optional)
1. A server of yours with nginx and HTTPS.
2. `rodar.sh` opens `ssh -R 127.0.0.1:18095:run/site.sock` to it. Everything that arrives through `site.sock` needs
   login. `run/painel.sock` stays for local use and for `painel-pedir`.
3. nginx: `proxy_pass http://127.0.0.1:18095;` with `proxy_set_header X-Real-IP $remote_addr;` and
   `proxy_set_header X-Agentes-Senha "";` in every location.
4. Password bridge (optional): only `location = /entrar/senha` has `auth_basic` and sets `X-Agentes-Senha: ok`.
   Without nginx with a password, create the dashboard's own password: `python3 entrada.py --senha`.
5. Sign in once with the password and register the passkey in ⋯ → Segurança. From then on, only the passkey.

## FAQ

**Does it use my quota?** Reading the limits does not open a conversation. The sessions are yours: the dashboard
only reads them and types in them.

**Do I need a server?** No. Without a tunnel, the dashboard works only on your machine. The server with nginx is only
for opening it away from home.

**Does it run on macOS or Windows?** The dashboard was made for Linux with tmux. Demo mode runs anywhere with Python.

**Is there a light theme?** Not yet. Only dark.

**Can I try it without touching my sessions?** Yes: `PAINEL_DEMO=1`.

## Tests
```bash
python3 -m pip install cryptography
PAINEL_CONFIG=testes/config.teste.json python3 -m unittest discover -s testes -p 'test_*.py'
```
`testes/*_real.py` open Chromium through Playwright in a separate instance (`PAINEL_SOCK`, `PAINEL_SO` with a
throwaway session). Never test actions on a real session. The images on this page are rebuilt with
`docs/capturar.py`.

## Cautions
- Never send `/effort level` as text to a session: it writes to the settings.json of every account. The dashboard
  uses the menu.
- The meters (`medidor-<account>`) are hidden Claude sessions, idle, that receive `/usage` every 10 min.

## Contributing
Ideas and fixes are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a PR, and follow the [code of conduct](CODE_OF_CONDUCT.md).

## License
[MIT](LICENSE). You may use, change and sell it, including at a company, as long as you keep the license notice.
