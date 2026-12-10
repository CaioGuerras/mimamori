# Segurança

## Como avisar uma falha

Não abra issue pública. Use o aviso privado do GitHub: aba **Security** → **Report a vulnerability**.
Conte o que você achou, como repetir e o que alguém de fora consegue fazer com isso. Respondemos assim que der.

Não mande dados de verdade no aviso: nada de nome de sessão, endereço, token ou chave.

## O que conta como falha

- Entrar no painel pelo `site.sock` sem login, ou passar do limite de tentativas.
- Fazer o painel agir (responder, aprovar, parar) a partir de outra origem (CSRF).
- Ler o conteúdo de um aviso do Web Push sem a chave do aparelho.
- Ler ou gravar arquivo fora das pastas do painel (por exemplo, pelo anexo).
- Segredo que aparece na tela ou num aviso apesar da máscara.

## O que já é assim de propósito

- `python3 painel.py` (porta 127.0.0.1) e o `run/painel.sock` não pedem login: são só para a sua máquina.
- Um nginx que aponte o túnel para o `painel.sock` deixa o painel aberto. Aponte sempre para o `site.sock`.
- O Modo ausente aprova sozinho os pedidos de licença que não parecem perigosos. Ligue só onde aceitar isso.

## Versões

Só a versão mais nova do `main` recebe correção.

---

# Security (English)

Do not open a public issue. Use GitHub's private report: **Security** tab → **Report a vulnerability**. Tell us
what you found, how to reproduce it and what an outsider can do with it. Do not send real data (session names,
addresses, tokens or keys). Only the latest `main` gets fixes.
