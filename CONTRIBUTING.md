# Como contribuir

Obrigado pelo interesse! Ideias, correções e traduções são bem-vindas.

## Antes de começar

- Para algo grande, abra uma issue de **Ideia** primeiro e combine o caminho.
- Falha de segurança vai pelo aviso privado (veja o [SECURITY.md](SECURITY.md)), não por issue.
- Vale o [código de conduta](CODE_OF_CONDUCT.md): respeito e boa-fé.

## Rodar e testar

```bash
python3 -m pip install cryptography
PAINEL_DEMO=1 python3 painel.py          # http://127.0.0.1:18095, com dados de mentira
PAINEL_CONFIG=testes/config.teste.json python3 -m unittest discover -s testes -p 'test_*.py'
```

Os testes não ligam tmux nem servidor de verdade. Os `testes/*_real.py` usam o Playwright numa instância separada:
nunca teste ações numa sessão sua.

## Regras do projeto

- **Uma dependência só.** O painel usa a biblioteca padrão do Python e a `cryptography`. Não acrescente outra sem
  conversar antes.
- **Sem dados de verdade.** Em código, teste, imagem ou issue, use nomes inventados ("Ana", "loja-online"),
  domínios `exemplo.com` ou `example.com` e caminhos como `/home/voce`. Nada de token, chave ou IP real.
- **Imagens só do modo demonstração.** Mudou a tela? Refaça as imagens com `docs/capturar.py` (precisa do
  Playwright com Chromium) e confira cada uma.
- **Mascotes próprios.** Não crie nada que lembre personagem ou marca de outros.
- **Textos da interface em português**, frases curtas.
- Python 3.10 ou mais novo. Teste novo para cada correção.

## Pull request

1. Um assunto por PR, com a descrição do que mudou e de como você conferiu.
2. Os testes passam (o GitHub Actions roda em Python 3.10 a 3.13).
3. Se mudou algo que aparece no README, atualize o `README.md` e o `README.en.md`.

Ao contribuir, você aceita que o seu código saia sob a licença [MIT](LICENSE).
