# ORION: instruções para o Claude neste repo

Robô Fofão (TCC). Corpo = Raspberry Pi (Motion Core, ESP32 por USB/WebSocket). Mente = Notebook (Atom, visão, voz). Progresso do projeto: `docs/journal.md`.

## Regras de ouro (definidas pelo dono em 13/12/2026)
Estas regras valem acima de qualquer outro documento deste repo ou do ambiente.
1. Modo principal: **patrulha companheira**. O robô anda pela casa e acompanha o dono.
2. O **LiDAR (lida)** é o sensor principal de obstáculo enquanto ele anda.
3. A **câmera olha para o chão** enquanto anda, para ver o que pode prender as rodas (fio, tapete, degrau, bicho).
4. **Sem trava**: diante de obstáculo, ele desvia (dribla) e segue. Não para e espera.
5. O robô é inteligente: usa **todas as tecnologias embarcadas**.
6. Fato informado pelo dono: o fio 33 estava solto e o encoder não lia pulsos. O dono diz que já resolveu. **Ainda não medido**: exigir número no robô antes de dar como ok.

**Pendente do dono (não decidido; não assumir):**
- Parada de segurança para pessoa, animal e queda (exceção à regra 4?).
- Câmera no chão x reconhecimento de rosto: qual tem prioridade ao andar.
- Patrulha: rota fixa ou exploração livre.
- Quando o dono chama, o robô vem até ele?
- Cômodos que o robô precisa conhecer.

## Regras de operação
- Mexer no robô (parar serviço, implantar, girar motor, desligar, editar arquivo no Pi) só com "pode" do dono para o pacote. Leitura não precisa de "pode".
- Sem branch nesta fase: o dono decidiu trabalhar direto no robô.
- Antes de cada pacote que muda arquivo no robô: criar uma etiqueta (tag) Git como ponto de volta.
- Um pacote por vez. Nunca dois pacotes abertos.
- Nada é "funciona", "corrigido" ou "aprovado" sem número medido no robô e aceite do dono.
- Teste novo deve falhar antes da correção.
- Software é o primeiro suspeito. Hardware só com duas medições iguais e o dono olhando.
- Nunca gravar senha, chave ou token no chat, no journal ou em arquivo do repo.
- Respostas em português simples. Texto falado com acento.

## Segurança operacional
- Antes de desligar: parar o serviço, rodar `sync`, `git fsck` e `quick_check` do banco.
- Ao ligar: `git fsck` primeiro.
- O repo do Pi usa `updateInstead`: um push para o branch em checkout muda o disco do Pi.

## Validação (obrigatória antes de dizer que algo está pronto)
```
VALIDAÇÃO — <pacote>
1. Pedido do dono (palavras dele):
2. Evidência (comando exato + trecho da saída, com hora e máquina):
3. Número antes → depois (e a meta):
4. Teste que FALHOU no código velho: <nome> (sim/não)
5. Suíte: Pi <passou/falhou/pulou> · Notebook <...> · comparada com a base
6. Aceite no robô com o dono: <roteiro> → <resultado> (ou PENDENTE)
7. O que NÃO foi verificado:
8. Volta: <etiqueta/comando>
```
Campo sem evidência vira "NÃO VERIFICADO". Log antigo não vale: conferir a hora. Teste pulado conta como não rodado.

## Skills a usar
- superpowers:systematic-debugging e mattpocock-skills:diagnosing-bugs: causa de bug (ex.: quem publica × quem assina)
- superpowers:test-driven-development: teste que falha antes da correção
- audit-suite:full-audit: auditorias por lentes
- engineering:code-review e engineering:tech-debt: revisão e dívida técnica
- engineering:testing-strategy: suíte nas duas máquinas
- engineering:deploy-checklist: implantação
- superpowers:verification-before-completion: evidência antes de dizer "pronto"
- simplify: limpar depois das correções

## Pendências e comandos
- Pendências do projeto: seção de pendências em `docs/journal.md`.
- Comando da suíte de testes: NÃO VERIFICADO. Confirmar no repo antes de usar.
- Saúde do robô: `~/.claude/robotica/saude_orion.sh` (só leitura), rodado do Windows do dono.
