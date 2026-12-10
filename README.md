# Mimamori 見守り

*Mimamori* é "cuidar olhando de perto", em japonês: um painel para acompanhar as suas IAs.


Um lugar só para ver e responder todas as sessões do Claude Code (e do Codex e do Gemini) que rodam no seu tmux,
do computador ou do celular. Cada conta ganha um mascote. A página vira app (PWA) e manda aviso quando uma IA
precisa de você.

## O que ele faz
- Lista as sessões do tmux, com estado: trabalhando, parada, **pede você**.
- Mostra a conversa (do transcrito) e a tela; responde, aprova pedido, para, troca o effort e manda anexo.
- Avisos no celular (Web Push, sem serviço de terceiros além do push do navegador).
- Limites (janela de 5 h e semana, lidos do `/usage`) e gasto estimado por conta.
- **Modo ausente:** você sai e a sessão segue sozinha com o que recomendaria, sem aprovar nada perigoso
  (apagar, parar, segredo). Desliga com `MODO AUSENTE: FIM`, com 3 cutucadas sem avanço ou pelo botão.
- **Gêmeas:** uma IA pede algo a outra por `bin/painel-pedir`, numa sessão separada, sem escrever na sua conversa.
- Fixar sessão, silenciar avisos de uma sessão, respostas prontas, atalhos (Ctrl+K, /, Alt+↑/↓, Esc).
- Login próprio: passkey (WebAuthn) ou senha (scrypt), cookie de 90 dias, limite de tentativas.

## Precisa de
- Linux com tmux e Python 3.10+.
- `pip install cryptography` (Web Push e passkey).
- Claude Code (`claude`). Codex e Gemini são opcionais.

## Instalar
```bash
git clone <este repositório> ~/painel && cd ~/painel
cp config.exemplo.json config.json      # suas contas, endereço e fuso
cp perfil.exemplo.json perfil.json      # mascotes, falas e equipe (opcional)
cp rodar.exemplo.sh rodar.sh            # preencha PAINEL_VPS só se for abrir de fora
tmux new -d -s painel ./rodar.sh
```
Sem túnel, abra pelo socket local (por exemplo com um nginx ou `socat` seu) ou rode `python3 painel.py`
para ouvir em `127.0.0.1:18095`. Atenção: em máquina compartilhada, 127.0.0.1 é visível para outros usuários.
Prefira o `--socket` (pasta `run/` com permissão 0700).

## config.json
| Campo | O que é |
|---|---|
| `origem` | Endereço público do painel (ex.: `https://painel.seudominio.com`). O painel recusa POST de outra origem. |
| `fuso` | Fuso das horas na tela. |
| `contas[]` | Uma por conta do Claude: `pasta` (em `~`, ex.: `.claude`), `nome`, `id` (para o `painel-pedir`), `mascote`, `bicho` (nome no aviso). |
| `apelidos` | Nome da sessão tmux → título bonito. |
| `claude` | Comando que abre o Claude Code (ex.: um wrapper seu). |
| `manual` | Arquivo de regras que a sessão gêmea lê primeiro (opcional). |
| `skills` | Pasta das skills, para a página listar. |
| `vapid` | Onde fica a chave do Web Push (padrão `run/vapid.pem`, criada sozinha, 0600). |

Mascotes prontos: `mordomo`, `doce`, `calmo`, `nuvem`, `metal`, `robo` (Codex e Gemini têm os seus).
O `doce` fica bravo quando você some por 10 min ou o limite passa de 85 %.

## perfil.json
Nomes, falas, cenas da tela vazia e a folha "Quem é quem". Falas por estado: `trab`, `pede`, `parada`, `toque`
(e `fera`, só do `doce`). O arquivo é lido a cada pedido: mudou, recarregue a página.

## Acesso de fora (opcional)
1. Um servidor seu com nginx e HTTPS.
2. `rodar.sh` abre `ssh -R 127.0.0.1:18095:run/site.sock` até ele. Tudo que chega pelo `site.sock` exige login.
   O `run/painel.sock` fica só para uso local e para o `painel-pedir`.
3. nginx: `proxy_pass http://127.0.0.1:18095;` com `proxy_set_header X-Real-IP $remote_addr;` e
   `proxy_set_header X-Agentes-Senha "";` em todas as locations.
4. Ponte de senha (opcional): só `location = /entrar/senha` tem `auth_basic` e põe `X-Agentes-Senha: ok`.
   Sem nginx com senha, crie uma senha própria: `python3 entrada.py --senha`.
5. Entre uma vez pela senha e cadastre a passkey em ⋯ → Segurança. Daí em diante, só a passkey.

**Cuidado:** um nginx que aponte o túnel para o `painel.sock` deixa o painel aberto, sem login.

## Avisos no celular
Toque no sino. No iPhone, instale o app antes (Compartilhar → Tela de Início): o iOS só manda push para app instalado.

## Testes
```bash
python3 -m unittest discover -s testes
```
Os `testes/*_real.py` abrem um Chromium pelo Playwright numa instância separada (`PAINEL_SOCK`, `PAINEL_SO`
com uma sessão descartável). Nunca teste ações numa sessão de verdade.

## Variáveis
`PAINEL_SOCK` (outro socket), `PAINEL_SO` (limita as ações a essas sessões), `PAINEL_LIMITES=0` (não mede),
`PAINEL_AVISOS=0` (sem push), `PAINEL_ORIGEM`, `PAINEL_VAPID`, `PAINEL_COOKIE`.

## Cuidados
- Nunca mande `/effort nível` como texto para uma sessão: grava no settings.json de todas as contas. O painel usa o menu.
- Os medidores (`medidor-<conta>`) são sessões ocultas do Claude, paradas, que recebem `/usage` a cada 10 min.
- A tela é mascarada (tokens, chaves, senhas), mas não confie só nisso: não deixe segredo na tela.
