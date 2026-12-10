#!/bin/bash
# Painel das IAs: servidor nos sockets privados de run/ e, se você quiser abrir fora de casa, um túnel reverso até
# um servidor seu com nginx (ver README, "Acesso de fora").
#   run/painel.sock = uso local, sem login (só o seu usuário lê a pasta run/).
#   run/site.sock   = o que o túnel publica; tudo ali exige login (passkey ou a ponte de senha do nginx).
# Copie para rodar.sh, preencha as 3 variáveis e rode numa sessão tmux: tmux new -d -s painel ./rodar.sh
cd "$(dirname "$0")"
VPS="${PAINEL_VPS:-}"            # ex.: usuario@meu-servidor   (vazio = sem túnel, só local)
VPS_PORTA="${PAINEL_VPS_PORTA:-22}"
PORTA_REMOTA="${PAINEL_PORTA_REMOTA:-18095}"   # a porta que o nginx do servidor usa no proxy_pass
python3 painel.py --socket &
SRV=$!
trap 'kill $SRV' EXIT
if [ -z "$VPS" ]; then wait $SRV; exit; fi
while true; do
  ssh -N -o BatchMode=yes -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -o ServerAliveCountMax=3 \
      -o StreamLocalBindUnlink=yes -p "$VPS_PORTA" \
      -R 127.0.0.1:"$PORTA_REMOTA":"$PWD/run/site.sock" "$VPS"
  echo "$(date '+%F %T') túnel caiu; nova tentativa em 20 s"
  sleep 20
done
