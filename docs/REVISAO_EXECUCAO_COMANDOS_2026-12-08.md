# Por que o ORION não executa os comandos corretamente — revisão de código

**Data:** 08/12/2026. **Feita:** sem o robô ligado (Pi e Notebook fora do
alcance, Tailscale do Pi sem resposta). Tudo aqui vem de ler o código real nos
dois repositórios locais — clone WSL (`~/orion-os`, branch `desviar-seguro`
→ esta revisão) e backup Windows (`ORION_backup/repo`, branch
`consolidacao-2026-11-26`) — e o `docs/journal.md`. **Nada foi medido no robô
hoje.** Onde este documento diz "corrige", leia-se "existe um conserto
escrito e testado no Linux (WSL), e ele ainda não foi aceito no robô" — pelo
contrato (Parte E), isso é **NÃO VERIFICADO** até o aceite com o dono.

Objetivo do dono: entender a fundo por que o robô não executa os comandos
certos. Este documento é essa investigação, não uma lista de consertos para
aplicar agora.

---

## 1. Arquitetura: quem faz o quê

```
 PESSOA FALA
     │
     ▼
┌─────────────────────────── NOTEBOOK ───────────────────────────┐
│  ESP32 ouvidos (I2S) → Whisper (transcrição) → VoiceCore        │
│                                   │                             │
│                                   ▼                             │
│                     ModuloMissao.processar(texto)               │
│                     (src/orion/mission/modulo.py)                │
│                                   │                             │
│                     MissionPlanner.processar()                  │
│            (src/orion/mission/mission_planner.py, 1936 linhas)   │
│                                   │                             │
│              chama a IA (Gemini) com o prompt do sistema         │
│              + o catálogo de ações (acoes_faladas.py)            │
│                                   │                             │
│         IA responde texto. Se começar com `#acao:nome arg`,      │
│         _cumprir_acao_pedida() despacha a ação                   │
│                                   │                             │
└───────────────────────────────────┼─────────────────────────────┘
                                     │ comm.send("hardware_core", {...})
                                     │ (ComunicacaoService, TCP)
                                     ▼
┌──────────────────────────────── PI ─────────────────────────────┐
│   ComunicacaoService RECEBE em "mission_core" e REPASSA           │
│   automaticamente para "hardware_core" (rota, não lógica)          │
│   src/orion/communication/service.py                              │
│                                   │                             │
│        2 PORTEIROS podem recusar antes de repassar:                │
│        - dono_cabeca.motivo_recusa (só cabeça do operador manda)   │
│        - trava_lidar.motivo_recusa (obstáculo medido)              │
│                                   │                             │
│   motion_core (navigation_core.py, 2294 linhas; behavior/*)        │
│   decide FOLLOW, EXPLORE, GOTO, desvio — e manda comandos           │
│   próprios também, pelo mesmo link "hardware_core"                  │
└───────────────────────────────────┼─────────────────────────────┘
                                     │ WebSocket (ponte_corpo_ws.py)
                                     ▼
┌────────────────────────────── ESP32 (corpo) ──────────────────────┐
│  command_executor.h: traduz COMMAND em ação nos motores/servos.     │
│  Dá ACK (reconheceu) e, depois, telemetria (estado, em_movimento).   │
│  NÃO VETA comando por segurança (EDR-0027: "o Mega mede e informa,  │
│  não opina" — quem decide é o Pi, antes de mandar)                  │
└───────────────────────────────────────────────────────────────────┘
```

Três processos, três linguagens (Python/Python/C++), ligados por dois
enlaces (Notebook↔Pi por TCP, Pi↔ESP32 por WebSocket). Cada ponto de emenda
já causou bug real neste projeto — é onde vou olhar com mais cuidado.

---

## 2. O caminho de um comando, passo a passo

1. **Catálogo fechado** — `src/orion/mission/acoes_faladas.py`. 18 ações
   possíveis, cada uma com `nome`, `descricao` (o texto que a IA lê),
   `entrega` (quem executa: hardware/cabeca/navegacao/midia/recado/...) e o
   que fazer. A IA **nunca manda comando cru** — só escolhe um `nome` deste
   catálogo, escrevendo `#acao:nome argumento` no início da resposta. Nome
   fora do catálogo não vira nada (`extrair()`, linha 737).
   - Isso é bem guardado: `_conferir_catalogo()` (linha 611) roda **no
     import** e derruba a subida se uma ação tiver `entrega` inválida,
     pan/tilt fora dos limites do servo, número sem teto, etc.
   - **Achado real já corrigido** (comentário na linha 74-78): em 22/11 às
     07:51:16 o modelo escreveu `"acao:andarparafrente 100..."` (sem `#`, sem
     `_`) e isso foi **falado em voz alta** sem executar nada. O regex e o
     casamento por nome ficaram tolerantes a isso.

2. **Despacho** — `MissionPlanner._cumprir_acao_pedida()`
   (`mission_planner.py:1337`). Separa a ação do que deve ser FALADO, decide
   se foi **pedida de fato** (`_pediu_de_fato`, evita narrar ações que a IA
   decidiu por conta própria), despacha por tipo de entrega, e **trata toda
   falha dizendo a verdade** — se o callback não existir (`_SemCaminho`) ou
   explodir, o robô diz "não consegui fazer isso agora" em vez de ficar
   quieto. Isso é o contrário do defeito mais comum do projeto (publicar no
   vazio); aqui está bem resolvido.

3. **Hardware** — `_despachar_comando()` → `ModuloMissao._enviar_comando_hardware()`
   (`modulo.py:153`). Se for um comando de movimento, passa por
   `CorpoAgora.conferir()` (`corpo_agora.py`), que mede a distância pelo
   LiDAR **antes e depois** e grava se o movimento "funcionou" ou "falhou"
   de verdade (60%–140% do pedido) — e não só se o ACK voltou. Isso resolve
   a "odometria mentirosa" (a pose vinha de passos comandados, não medidos)
   para o relato da conversa.

4. **O enlace até o ESP32** — `comm.send("hardware_core", mensagem)`. O
   Notebook manda para o Pi; o Pi **repassa automaticamente** (roteamento
   por `_rotas`, não por lógica de aplicação — `communication/service.py`)
   para o ESP32. Dois porteiros no Pi podem recusar antes de repassar
   (`motion_core/__main__.py:533-538`):
   - `dono_cabeca.motivo_recusa` — só entrega `SET_PAN_TILT` que tenha a
     assinatura do árbitro da cabeça (resolve o "dois donos", ver §3.3);
   - `trava_lidar.motivo_recusa` — obstáculo medido pelo LiDAR. A recusa
     chega ao Notebook como excepción com o texto `"obstaculo a X cm"`, que
     o `mission_planner.py:1485` reconhece e fala para a pessoa (em vez de
     silenciosamente "não consegui").

5. **O firmware** — `firmware/hardware_core/include/command_executor.h`.
   Traduz `MOVE_DISTANCE`/`TURN_LEFT`/`TURN_RIGHT`/... em chamadas ao
   `MotorManager`, muda o estado para `EXECUTING_MISSION` e devolve `true`
   (ACK) ou `false` (NACK, comando desconhecido). **Desde a EDR-0027 o
   firmware não veta nada por segurança — só informa; quem decide é o Pi.**

---

## 3. Proteções que já existem (e funcionam bem no código)

- **3.1 Catálogo fechado + conferência no import** (§2.1): uma ação mal
  formada não sobe o robô.
- **3.2 `CorpoAgora.conferir`**: mede com o LiDAR, não confia só no ACK.
- **3.3 `DonoDaCabeca`** (`motion_core/behavior/dono_cabeca.py`): árbitro de
  prioridade+posse para os servos de pan/tilt. Resolve o problema histórico
  "dois donos" (visão e navegação mandavam no mesmo servo por caminhos
  independentes, sem se falar — medido em 15/11: a cabeça trocou de dono 5
  vezes em 30 s). Hoje **todo mundo pede**, e só o árbitro no Pi decide.
- **3.4 GOAP com efeito-é-intenção, não promessa** (`behavior/goap.py`): o
  planejador aceita que uma ação declare um efeito que ela só *tenta*
  produzir (`virar_esquerda` promete `frente_livre`, mas pode falhar) — e
  isso é deliberado, documentado na linha 39-45 do arquivo. O que evita a
  "promessa vazia" (efeito que nada mede, e o planejador acha que já
  resolveu) é `conferir_modelo()`, que roda no import e **derruba a subida**
  se algum efeito ou objetivo usar um predicado que `estado_de()` não sabe
  produzir. **Isto não é bug — é um mecanismo de segurança já funcionando.**

---

## 4. Dois bugs CONFIRMADOS NO CÓDIGO que ainda estão na versão que roda no
    robô hoje

O Pi está em `volta-antes-coragem` (**36876cc**, de 22/11) — anterior aos
dois consertos abaixo. Então, **enquanto esses branches não forem aceitos**,
estes dois defeitos continuam valendo no robô de verdade.

### 4.1 — "Me siga" manda a cabeça para o centro e a pessoa some do quadro

`motion_core/navigation/navigation_core.py:1696` (código de HOJE, o mesmo
que está em produção):

```python
await self._event_bus.publish(
    "motion.pan_tilt", {"pan": 0.0, "tilt": FOLLOW_TILT_GRAUS, "origem": "navegacao"}
)
```

`iniciar_follow()` centraliza a cabeça (`pan=0`) ao começar o "me siga". Se a
pessoa não estava exatamente na frente do robô naquele instante, ela sai do
quadro da câmera assim que a cabeça se move — e o FOLLOW procura por até
20 s e desiste **calado** (achado real em 22/11, pelo chat: "a cabeça
'navegação' assume (antes: 'visão')" e a pessoa sai do quadro).

**Conserto escrito** (branch `siga-me`/`siga-me-nb`, dentro de
`consolidacao-2026-11-26` no backup Windows): mantém o `pan` como estava
(só ajusta o `tilt`), e o Pi passa a repassar `navigation.target_lost` para
alguém falar em voz alta (antes só existia memória/webui como assinante —
"publicar no vazio" pela 4ª vez neste projeto). Suíte no Linux: 2226
passam, 0 falhas. **No robô: NÃO IMPLANTADO, portanto NÃO VERIFICADO.**

### 4.2 — O ACK não significa "terminei": o comando seguinte pode sair por
    cima de um giro ainda em curso

Achado em 22/11 (desvio da câmera do chão) e corrigido/explicado de verdade
em 26/11. A causa, confirmada em dois arquivos:

**No firmware** (`firmware/hardware_core/include/command_executor.h:143-158`):

```cpp
// O ESTADO NAO MUDA se ainda ha perigo detectado (2026-07-29). Um giro
// durante um obstaculo e uma MANOBRA de contorno: OBSTACLE_DETECTED
// continua sendo a verdade [...]
if (!_safety.pararAtivo()) {
  _estados.transicionarPara(Estado::EXECUTING_MISSION);
}
```

Um `TURN_LEFT`/`TURN_RIGHT` **só** entra em `EXECUTING_MISSION` se não
houver uma parada de segurança ativa. Isso é correto para o caso que o
comentário descreve — mas tem uma consequência que ninguém tinha escrito
antes de 26/11: **enquanto o giro estiver rodando sob essa condição, o
estado telemetrado pode nunca sair de `IDLE`.**

**No Pi** (`motion_core/navigation/navigation_core.py:775-796`, a versão
ANTIGA de `_aguardar_movimento_terminar` esperava só pelo campo `estado`):
se o estado nunca muda para `EXECUTING_MISSION`, a espera **devolve na
hora**, achando que o giro já acabou — e manda o próximo comando
(`MOVE_DISTANCE`, o trecho reto do desvio, ou o avanço do EXPLORE) **por
cima do giro que ainda estava rodando**. Resultado medido: os 40 cm do
desvio saíam **para a frente**, na mesma direção do obstáculo que o robô
devia estar contornando (achado de 22/11).

**Onde isso afeta, de verdade, no código de hoje** (não só no desvio):
`_aguardar_movimento_terminar` é uma função ÚNICA, chamada em 4 lugares —
`_desviar` (o passo de lado quando a câmera vê obstáculo baixo),
`_girar_explore` e `_avancar_explore` (o "mapear a casa" autônomo). **Os
três dependiam do mesmo relógio errado.**

**Conserto** (`desviar-seguro`, commit `0eb3b07`, HEAD deste branch): a
espera passa a usar a telemetria `em_movimento` (booleano real, vindo do
`MotorManager::emMovimento()` do firmware — `firmware/hardware_core/src/main.cpp:172`
→ `ponte_corpo_ws.py:346` → `navigation_core.py:487`), que reflete se os
motores estão girando de fato, e não o estado de missão. Tem teste que
falha no código velho. Suíte no Linux: 2227 passam, 0 falhas. **No robô:
NÃO IMPLANTADO, portanto NÃO VERIFICADO.**

---

## 5. Um risco encontrado agora, ainda NÃO confirmado em uso real

Lendo o despacho de **ações falada em sequência**
(`mission_planner.py:1485-1497`, "AÇÕES EM SEQUÊNCIA", achado real de 22/11:
"pode vir direto" virou `olhar_esquerda` + `andar_para_frente`, e a segunda
ação só foi FALADA, não feita — já corrigido para executar as duas em
ordem): cada ação despachada em sequência só espera o **ACK** de
`comm.send` (`_despachar_comando` → `_enviar_comando_hardware` →
`comm.send`), não a telemetria `em_movimento`. **Não existe, no caminho da
fala, nenhum equivalente ao `_aguardar_movimento_terminar` do §4.2.**

Ou seja: se a IA responder em uma única fala algo como `#acao:virar_esquerda`
seguido de `#acao:andar_para_frente 100` (os dois marcadores são cumpridos
em ordem, no mesmo turno), o segundo comando pode ser mandado ao ESP32
**antes** do giro terminar de girar fisicamente — pela mesma razão do §4.2:
o ACK só confirma que o comando chegou.

**Isto é uma leitura de código, não uma medição.** Não tenho evidência de
que isso já aconteceu por voz (o caso medido em 22/11 foi dentro do EXPLORE
e do desvio, que já usavam `_aguardar_movimento_terminar` — só que com o
relógio errado). Fica registrado como hipótese a testar, não como defeito
confirmado.

---

## 6. Bugs do mesmo tema, já corrigidos E implantados antes (histórico, não
    confundir com o §4)

Para não misturar "aberto" com "resolvido de verdade", uma lista curta do
que o journal mostra como já aceito no robô:

| Bug | Causa | Commit/branch | Status |
|---|---|---|---|
| "para" comia a frase inteira | atalho de emergência casava a palavra "para" dentro de qualquer frase | `b6126ff`/`68e935a`, 05/08 e 21-22/11 | Aceito no robô |
| SEGV "ele desconectou" | duas falas simultâneas fechavam o mesmo stream de áudio 2x (`sd.stop`+`sd.wait`) | `fb4b7da`, 21/11 | Aceito no robô |
| Socket zumbi deixava o robô surdo | reconexão vazava socket + tarefa (`_descartar_link_anterior` não existia) | 14/08 | Aceito no robô |
| `SCAN_FRONT` dava ACK e não fazia nada | firmware ACKava comando desconhecido antes de checar se existia | C4-01, 10/11 | Aceito no robô (firmware) |
| Mentor calado (404 silencioso) | fallback escondia o erro; sintoma aparecia na máquina errada | 33h sem detectar | Aceito no robô |
| Whisper inventava frases | 6→50 invenções bloqueadas por 3 portões | antes de 21/11 | Aceito no robô |
| Roda esquerda "sem defeito" | conclusão de hardware tirada de 1 leitura — revogada pelo dono | 22/11 | Revogada; causa real era o teste/firmware |

---

## 7. Por que, então, "o robô não executa os comandos corretamente" — a
    resposta curta

Pelo que o código mostra, **a causa não é um defeito único**: é que os dois
consertos que mexem direto em "o robô faz o que foi mandado" (§4.1 e §4.2)
**existem, estão testados no Linux, e nunca foram aceitos no robô**. O Pi
roda uma versão de 22/11 que tem os dois problemas. Qualquer coisa que
dependa de FOLLOW ou de uma manobra giro+avanço (desvio, "mapear a casa")
está sujeita a eles **hoje**.

Isso é consistente com o padrão que o próprio contrato registra: o projeto
sabe caçar e corrigir esses bugs (os comentários no código são a prova — "a
odometria mentirosa", "publicar no vazio", "promessa vazia" são nomeados e
guardados por teste), mas o passo que falta sistematicamente é a
**Parte B do contrato, etapas 5 e 6: implantar e aceitar no robô**. O
método novo de 22/11 (base estável sagrada, aceite NO ROBÔ) existe
justamente por causa disso.

---

## 7B. Voz e visão: o que a leitura mostrou

Pedido do dono para continuar a revisão. Li `src/orion/voice/voice_core.py`
(1038 linhas), `transcricao.py`, `src/orion/vision/pan_tilt.py`,
`vision_core.py`, `modulo.py` e `obstaculo_chao.py`. **Diferente do §4, não
achei nenhum bug NOVO e confirmado aqui** — o que apareceu foi mecanismo já
corrigido no passado (e presente no código de hoje) e um ponto que amplia o
alcance do bug do §4.2.

### 7B.1 — Voz: as camadas que decidem se uma fala vira comando

Antes de qualquer fala chegar ao catálogo de ações, ela passa por
`VoiceCore._motivo_para_descartar()` (`voice_core.py:861`), que filtra:

- **vazio** — transcrição em branco (achado 20/09: ia para a IA e o Gemini
  recusava com 400, porque não aceita turno de usuário vazio);
- **alucinação** — o Whisper repetindo um trecho em laço (`_parece_alucinacao`,
  linha 772) — a versão atual ancora em QUALQUER posição da frase, não só no
  começo (bug antigo: 27 laços no log, só 6 eram pegos);
- **eco** — a própria fala do robô voltando pelo microfone
  (`_eh_eco_da_propria_fala`, linha 830), por sobreposição de palavras
  (≥70%), não igualdade de texto.

Essas três camadas são bem documentadas, testadas e **já corrigidas no
passado** (cada uma tem a data e o log do achado real no comentário). Não
encontrei indício de que alguma esteja descartando comando válido hoje — mas
também não testei ao vivo.

**Único ponto a registrar:** a confiança do Whisper (`transcricao.py`,
`LOG_PROB_THRESHOLD_PADRAO`) tem uma "folga pelo nome" — se a transcrição
contém o nome do robô, um limiar MAIS BAIXO é aceito (`_folga_pelo_nome`,
linha 130). Isso é ajuste fino de produção (14/11), não bug — mas é um
limiar numérico que decide se uma fala real é ouvida ou jogada fora
silenciosamente como "descartado por confiança". Se o robô voltar a "não
responder" sem travar, **este é o primeiro lugar a medir** (quantas
descartadas por confiança no log), antes de suspeitar de outra coisa — é
exatamente o padrão que o `21/11` already mostrou (D18).

### 7B.2 — Visão: a cabeça (pan/tilt) já tem dono único, de verdade

O problema histórico "dois donos" (visão mandava `SET_PAN_TILT` direto,
por fora de qualquer árbitro) **está resolvido na base atual**, e não só na
intenção:

- `vision_core.py` publica um evento LOCAL `motion.pan_tilt` (para o avatar
  espelhar a cabeça na tela);
- `src/orion/vision/modulo.py:350` (`_mover_servos`) é quem de fato manda ao
  Pi — e manda como **pedido** (`motion.cabeca_pedido`, com
  `origem: "visao"`), não como comando direto. Tem limitador de taxa (máx.
  1 a cada 150 ms) e só manda se o ângulo mudou ≥1 grau;
- Do lado do Pi, `dono_cabeca.py` decide aceitar ou recusar por prioridade
  (visão = 50, abaixo do operador/conversa/varredura) e posse (4 s depois do
  último pedido aceito);
- `pan_tilt.py: CalculadoraPanTilt.sincronizar()` corrige a posição ASSUMIDA
  quando outro dono moveu a cabeça — sem isso, a correção partiria de uma
  base errada e a cabeça "pularia" (bug real de 29/07, descrito no próprio
  código).

**Isto é uma arquitetura corrigida, não uma suspeita.** Pelo código, hoje só
existe um caminho até o servo, com um árbitro no meio. Não testei no robô,
mas não há mais o atalho direto que causava o problema original.

### 7B.3 — O obstáculo do CHÃO (câmera) alimenta o MESMO bug do §4.2

`src/orion/vision/obstaculo_chao.py`: quando a câmera vê algo baixo demais
para o LiDAR (a 45 cm) e a IA decide "parar", o código manda
`{"acao": "DESVIAR", "lado": ..., "mm": ...}` para `comandar_navegacao`
(linha ~277) — que é exatamente a função `_desviar()` do §4.2, a mesma que
usa `_aguardar_movimento_terminar()`. **Ou seja: o bug do ACK-não-é-fim-do-movimento
não é só do EXPLORE autônomo — também afeta todo desvio disparado pela
câmera do chão durante uma caminhada pedida por voz.** Isso não é um bug
novo, é o mesmo do §4.2 com mais um gatilho confirmado que passa por ele.

O próprio comentário do arquivo já registra um risco conhecido e não
testado: o lado do desvio ("DIREITA"/"ESQUERDA") é o lado **na imagem**, que
pode não ser o lado do robô se a cabeça estiver virada (pan ≠ 0) no
instante da decisão — o código loga o pan para permitir conferir isso depois,
mas não corrige automaticamente. Fica registrado como risco de leitura, não
como defeito confirmado.

---

## 8. Tabela-resumo

| # | O que | Onde no código | No robô hoje (36876cc) | Conserto existe? |
|---|---|---|---|---|
| 4.1 | FOLLOW centraliza a cabeça e perde a pessoa | `navigation_core.py:1696` | **Presente** | Sim, branch `siga-me` — NÃO implantado |
| 4.2 | Comando seguinte sai por cima de giro em curso (desvio + EXPLORE) | `command_executor.h:155` + `navigation_core.py` (antiga `_aguardar_movimento_terminar`) | **Presente** | Sim, `desviar-seguro` 0eb3b07 — NÃO implantado |
| 5 | Ações falada em sequência não esperam telemetria, só ACK | `mission_planner.py:1485` | Hipótese, não medida | Não existe ainda |
| 3.3 | "Dois donos" do pan/tilt | `dono_cabeca.py` | **Já resolvido e deployado?** ver nota | — |
| 7B.1 | Confiança do Whisper descarta fala real silenciosamente | `transcricao.py` (`LOG_PROB_THRESHOLD_PADRAO`) | Mecanismo já ajustado; sem indício de regressão | — (medir no log se "não responde" voltar) |
| 7B.3 | Desvio por obstáculo do chão usa o mesmo caminho do §4.2 | `obstaculo_chao.py` → `_desviar()` | **Presente** (mesmo bug do 4.2, outro gatilho) | Mesmo de 4.2 — NÃO implantado |

**Nota sobre 3.3:** o `dono_cabeca.py` e sua ligação em `__main__.py` fazem
parte da base de 22/11 (`volta-antes-coragem`), então, pelo código, já
deveria estar ativo no robô. Isto eu não testei agora — fica como
NÃO VERIFICADO, e não como "funciona".

---

## 9. O que este documento NÃO prova

- Não fiz nenhuma medição no robô (ele está desligado/fora de alcance).
- Não confirmei que o Pi está mesmo em `36876cc` neste momento — é o último
  estado conhecido, registrado em 22/11.
- Não testei o risco do §5 em uso real.
- Os números de suíte (2226/2227 passam) são do WSL (Linux), não do Pi nem
  do Notebook — pelo contrato, isso ainda não é "aprovado".

## 10. Sugestão de ordem (não é pedido de autorização — é leitura do que o
     código mostra como mais barato de validar primeiro)

1. Quando o Pi/Notebook ligarem: `git fsck` nas duas, conferir branch e
   commit reais (Etapa 0 do plano de 26/11).
2. Rodar a suíte inteira nas duas máquinas para os branches `desviar-seguro`
   e `consolidacao-2026-11-26` (ainda sem implantar).
3. Aceite no robô, comando por comando, dos itens 4.1 e 4.2 — são os dois
   com evidência de código mais forte e testes que já provam a causa.
4. Só depois, pensar no risco do §5 (ações encadeadas por voz) com um teste
   novo que o force a acontecer.

---

*Co-Authored-By: Claude Sonnet 5 <noreply@anthropic.com>*
