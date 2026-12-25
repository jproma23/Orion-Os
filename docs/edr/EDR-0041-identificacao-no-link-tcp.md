# EDR-0041 — O Notebook se identifica antes de assumir o link com o corpo

**Data:** 25/12/2026
**Status:** feito no branch `fix/auditoria-atom`. **NÃO está no robô.**
**Origem:** auditoria, item "TCP 5757" (sem ID).

## Problema

O Pi aceitava qualquer conexão na porta 5757 e a registrava como `mission_core`. Qualquer aparelho da rede podia tomar o lugar do Notebook: a voz perdia o corpo e o intruso podia comandar as rodas.

## Decisão

As duas pontas provam que conhecem o mesmo segredo **antes** de o link ser registrado.

1. O Pi manda um número aleatório.
2. O Notebook responde com outro número aleatório e uma prova (HMAC-SHA256) calculada com o segredo.
3. O Pi confere e devolve a prova dele. Só então o link é entregue ao Motion Core.

- O segredo vem de `ORION_SEGREDO_LINK`, em `config/secrets.env` (fora do Git), igual nas duas máquinas. Ele nunca passa pela rede.
- Quem não se identifica é desligado, e o link verdadeiro continua.
- **Sem segredo no Pi**, a porta continua aberta como antes, com aviso no log a cada partida. Assim a atualização não deixa o robô mudo.
- **Com segredo só em uma das pontas**, a conexão é recusada com o motivo no log.

## Alternativas consideradas

- **Aceitar só o IP do Notebook:** o IP muda, e um IP pode ser imitado.
- **Mandar a senha na conexão:** quem escuta a rede a copia.
- **TLS:** cobre mais, mas exige certificados nas duas máquinas. Fica para quando houver necessidade.

## Impacto e limites

- As duas máquinas precisam ser atualizadas juntas.
- As ferramentas `cadastrar_dono.py` e `cadastrar_de_fotos.py` também precisam da variável no ambiente.
- As mensagens **não são cifradas**. Quem controla a rede no meio do caminho ainda pode ler ou alterar.
