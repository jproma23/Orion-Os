# Análise geral da patrulha — 15/12/2026

Auditoria pedida pelo dono depois das fatias 1–3 do EDR-0039, em três
frentes: navegação/trava no Pi, comportamento/maestro no Pi e
visão/pessoas no Notebook. Este documento registra o que foi achado, o
que foi aplicado nesta rodada e o que ficou para decisão do dono.

## O achado principal

As fatias 1–3 fizeram a **navegação** saber andar, desviar, recuperar e
observar. Mas quem **liga** a patrulha continua sendo a IA estratégica —
e ela tinha três travas que faziam o robô parar depois do primeiro
trecho e ficar parado. O maior problema não estava mais na navegação;
estava no maestro.

1. **"Explorar" repetido era engolido.** A IA só reavalia quando a ação
   muda, e `executar()` publica o comando uma vez por ativação. Trecho
   concluído → navegação pede reconsideração → IA escolhe "explorar"
   outra vez → nada é publicado. O robô ficava parado com a IA
   "decidindo explorar" no dashboard, até o próximo ciclo de consulta
   (600 s, por cota do Gemini). É o sintoma original — "decide ficar
   parado" — agora no nível da missão.
2. **Reconsideração durante a consulta era descartada.** O laço fazia
   `await _consultar()` e depois `clear()` no evento de reconsiderar:
   um pedido que chegasse durante a consulta (até 25 s) era apagado e a
   urgência esperava o ciclo inteiro.
3. **A IA podia matar a missão no meio do trecho.** Sem guarda para
   patrulha em curso, uma ação trivial ("acender luz", "olhar em volta")
   entrava na vaga única da navegação e encerrava o EXPLORE; um "parar"
   consultado durante o Desviar/Recuperar cancelava justamente a
   manobra das fatias 1–2. E a IA nem sabia que existia uma missão: o
   estado da patrulha não entrava no contexto dela.

Achado menor da mesma família: um STOP no meio da pausa Observar deixava
o estado da patrulha velho (`observar`), com a varredura do chão
suspensa para sempre e a cabeça sem dono.

## O que foi aplicado nesta rodada

- `IaEstrategica` assina `navigation.patrulha_estado`: ao receber
  `concluida` ou `parar_seguro`, zera a ação atual se ela era "explorar"
  (repetir a palavra volta a virar comando novo) e pede reconsideração
  imediata.
- O `clear()` do reconsiderar passou para **antes** da consulta.
- Guarda de missão em `_consultar`, no mesmo espírito da guarda de
  FOLLOW: patrulha em curso (andar/varrer, observar, desviar,
  recuperar) não se interrompe por consulta. A IA decide a missão; a
  navegação executa os trechos. Interrupção continua existindo por voz,
  gesto, STOP e segurança.
- O contexto da IA passa a levar `patrulha: estado=... motivo=...`.
- `_segurar_tudo` encerra o estado da patrulha junto com a parada e
  publica a transição.

Nenhuma camada de segurança foi tocada: trava do LiDAR, parada dura,
MANUAL do operador e prioridades do maestro continuam como estavam.

## O que ficou para decisão do dono

- **`AcompanharPessoa` (45) acima da IA (40).** No Observar, ver o dono
  preempta a IA e a missão fica órfã; também há disputa de cabeça entre
  rastreamento e os pans da observação. Opção menos invasiva: baixar
  para 35 — continua protegendo o rastreamento contra Repouso/Ronda e
  para de orfanar a missão. Mexe na escada de prioridades: decisão do
  dono.
- **Horário de silêncio e bateria são só impulso**, não trava: se a IA
  responde "explorar" às 3h ou com bateria crítica, nada veta. Depende
  da pergunta aberta 4 do EDR-0039 (patrulha noturna é o ponto ou não?).
  Bateria crítica sem trava dura é o item mais sério.
- **Atender mata a patrulha** e a retomada é acidental; pelo EDR-0039
  deveria ser pausa com retomada.
- **Fatia 4 (estranho) — a cadeia quase existe, com três furos:**
  sem rostos da família carregados, todo mundo vira "estranho" e a
  Sentinela alerta mesmo assim; o Notebook não sabe que está no
  Observar (a visão disputa a cabeça na pausa e o alerta não carrega
  contexto de patrulha); um único quadro decide "estranho", sem
  confirmação nem tamanho mínimo de rosto, com limiar fixo no código.
  Além disso: foto duplicada (Sentinela + Vigília), registro no diário
  sem foto/hora/lugar, nenhum aviso ao dono fora do robô e fotos sem
  retenção. A fatia 4 deve fechar esses furos, não só ligar o registro.
