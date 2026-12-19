# EDR-0039 — Patrulha autônoma: andar é a missão, parar é a exceção

**Data:** 15/12/2026
**Status:** **Proposto pelo dono, aguardando implementação.** Este documento
registra a estratégia antes de mexer no código, para a implementação não
voltar a otimizar para "ficar parado e seguro".
**Módulos:** Motion Core (`navigation_core.py`, `desvio_local.py`,
`varredura_andar.py`, `trava_lidar.py`, `comportamentos.py`), visão no
Notebook (`obstaculo_chao.py`, reconhecimento de pessoas), `orion.yaml`
**Relacionado:** EDR-0022 (IA estratégica), EDR-0027 (o corpo informa, não
veta), EDR-0036 (divisão Notebook/Pi), EDR-0037 (freio de avanço contínuo).
O número 0038 fica reservado para a EDR da navegação pelo Nav2, como o
EDR-0037 já anunciava.

---

## Decisão

O Atom passa a ter uma **missão contínua de patrulha**: andar sozinho pela
casa, fazer varredura, mapear o ambiente e registrar pessoas estranhas.
Parar deixa de ser o resultado padrão de qualquer dúvida e passa a ser só
uma de quatro respostas possíveis, nesta ordem de preferência:

1. **continuar** andando, porque o caminho está livre;
2. **reduzir e olhar**, porque algo está se aproximando;
3. **desviar**, porque há obstáculo, mas há lado livre;
4. **parar**, só quando continuar ou desviar seria inseguro.

Em uma frase do dono (15/12/2026): não é um bug, é estratégia errada — hoje
as travas de segurança fazem o robô querer ficar parado em vez de andar.

## Motivação

O hardware já está montado para patrulhar, e cada sensor enxerga uma parte
que o outro não vê:

- **LiDAR no alto da cabeça** (45 cm do chão, `chassi.lidar_altura_m`):
  varre 360°, mede distância e alimenta o mapeamento. É cego para tudo que
  fica abaixo do plano dele: tapete enrolado, fio, brinquedo, pé de móvel.
- **Webcam baixa, perto das rodas, no pan/tilt**: enxerga o chão à frente
  das rodas e, levantando a cabeça, as pessoas. A visão computacional já
  funciona, incluindo reconhecer quem é da casa.

Para mapear, o robô tem que ser autônomo de verdade: andar sozinho,
realizar a varredura e patrulhar a casa registrando pessoas estranhas. Um
robô que decide ficar parado não mapeia, não patrulha e não registra nada.

## O que já existe — e por que ele fica parado

Nada aqui parte do zero. As peças existem, mas cada uma decide sozinha e
quase todas só sabem dizer "para":

- **Varredura ao andar** (`varredura_andar.py`): andando, abaixa a cabeça
  (-25°) e varre centro, esquerda, centro, direita com o pan/tilt.
- **Obstáculo no chão** (`obstaculo_chao.py`): o detector local acha algo
  diferente do piso e a IA decide **PARAR ou SEGUIR**. Se parar, manda
  `HOLD` para a navegação — sem desvio, sem retomada. A patrulha morre ali.
- **Desvio local** (`desvio_local.py`): o EXPLORE avança o que cabe e gira
  para a direção mais aberta pelo LiDAR, mas exige o limite de 50 cm mais
  um passo mínimo para avançar. Sem direção com esse espaço, publica
  obstáculo e **devolve a decisão à IA**, que pode escolher repouso.
- **Ronda** (`comportamentos.py`): olha em volta **parado**. Não é patrulha
  andando, e não há missão contínua que a retome depois de um bloqueio.
- **Trava do LiDAR** (`trava_lidar.py`): desde 14/11 está em "só avisa"
  (`bloquear: false`, decisão do dono). Ou seja, o robô parado de hoje não
  é culpa de uma trava só: é a soma de vetos e de decisões que premiam
  parar, porque parar nunca é punido e andar sempre pode dar errado.

O defeito de estratégia é esse: **não existe um dono da missão**. Cada
camada pode encerrar o movimento, e nenhuma é responsável por retomá-lo.

## A estratégia

### 1. Patrulha é uma missão com estados, não uma sequência de pedidos

Um único dono da missão de patrulha, no Pi (Motion Core), com estados
explícitos. Sair de um estado sempre leva a outro estado da missão — nunca
a "acabou, decide aí" — exceto por ordem do operador, bateria, horário de
silêncio ou risco real.

| Estado | O que faz | Sai quando |
|---|---|---|
| **Andar e varrer** | Avança devagar; LiDAR mapeando; cabeça baixa varrendo o chão e os lados com o pan/tilt | algo se aproxima, chega a hora de observar, ou a missão é interrompida |
| **Observar** | Para por pouco tempo, levanta a cabeça, olha para os lados e para a frente; registra pessoas, inclusive estranhas | terminou de olhar → volta a andar |
| **Desviar** | Reduz ou para curto, olha para a frente e para os lados, escolhe o lado livre e contorna | caminho livre de novo → volta a andar |
| **Recuperar** | Bloqueado de verdade: olha os lados, recua um pouco se a ré estiver livre, gira para a direção mais aberta e tenta de novo | achou saída → volta a andar; esgotou as tentativas → para e avisa |
| **Parar seguro** | Para de verdade e avisa o motivo | o motivo passou ou o operador mandou |

### 2. Cada sensor com o seu papel, ao mesmo tempo

- **Andando:** a webcam olha o chão com o pan/tilt (centro, esquerda,
  centro, direita, como a varredura atual já faz) e também os lados. É ela
  que vê o que o LiDAR, no alto, não vê.
- **LiDAR detectou objeto muito próximo:** a cabeça levanta e olha para a
  frente e para os lados, para a visão confirmar o que é aquilo antes da
  manobra. LiDAR mede distância; câmera diz o que é.
- **Observar pessoas** acontece em paradas curtas e periódicas, com a
  cabeça levantada — não dá para reconhecer rosto com a cabeça no chão, e
  não dá para ver o chão com a cabeça levantada. A patrulha alterna os
  dois olhares de propósito, em vez de um dono da cabeça brigar com o outro.

### 3. Quem decide o desvio

A decisão tem duas camadas, e misturar as duas é parte do problema atual:

- **Manobra imediata é local e determinística, no Pi.** Desviar de um
  obstáculo a meio metro não pode esperar uma IA remota responder: a
  arquitetura é offline-first e tudo que mantém o robô seguro roda local
  (EDR-0021, EDR-0036). O Pi já tem os dados: setores do LiDAR, corredor da
  largura do corpo (`desvio_local.py`) e o lado do obstáculo no chão
  (`Achado.x` em `obstaculo_chao.py`).
- **A IA decide o semântico e o estratégico:** o que é o obstáculo (sapato
  pode contornar, fio não pode passar por cima, pessoa não se contorna
  encostando), se a pessoa é estranha e o que registrar, e para onde
  patrulhar em seguida. Quando houver tempo e ambiguidade, é ela quem diz
  se desvia e como; a manobra em si continua sendo executada localmente.

O que a IA **não** faz mais na patrulha: decidir cada giro, nem encerrar a
missão escolhendo repouso porque o caminho fechou. Caminho fechado é
problema do estado **Recuperar**, não motivo para dormir.

### 4. Zonas em vez de trava binária

Trava de um número só produz dois comportamentos: anda ou congela. A
patrulha usa zonas, com os números atuais do `orion.yaml` como ponto de
partida — são os números já medidos e decididos pelo dono, não valores
novos inventados neste documento:

- **Livre:** anda na velocidade de patrulha (hoje teto de 30%,
  `max_speed_percent`, até o teste de frenagem medido do EDR-0037).
- **Aproximação:** algo entrou na faixa de decisão (hoje o limite de
  50 cm da trava/desvio). Reduz, levanta a cabeça, olha frente e lados.
- **Desvio:** há obstáculo no corredor, mas há lado livre. Contorna pelo
  lado mais aberto, sem exigir um passo inteiro folgado para começar a
  manobra — girar e avançar curto também são movimento válido.
- **Parada dura:** obstáculo dentro do raio de segurança (hoje 25 cm do
  LiDAR), pessoa ou animal muito perto, LiDAR sem leitura recente,
  comando do operador ou bateria no fim. Aqui para mesmo, e avisa.

Nenhum número novo entra no código sem medição no chão, com trena, como o
projeto já faz. Este EDR muda a estratégia; os limiares continuam vindo do
`config/orion.yaml` (regra 6 do `ARQUITETURA.txt`).

### 5. Bloqueado não encerra a missão

Hoje, sem direção livre, o EXPLORE encerra e devolve a decisão. Na
patrulha, bloqueado entra em **Recuperar**:

1. para curto e olha para os dois lados com a câmera;
2. recua um pouco, **só se a ré estiver livre** no LiDAR (a ré é o
   movimento menos protegido do robô);
3. gira para a direção mais aberta medida pelo LiDAR;
4. tenta avançar de novo, já varrendo o chão;
5. repete um número limitado de vezes, marcando o lugar como difícil para
   não insistir no mesmo vão;
6. só então para, registra o que viu e avisa — com o motivo, para o dono
   saber onde ele travou e por quê.

O mesmo vale para o obstáculo no chão: em vez de `HOLD` definitivo, a
visão informa **o que é e de que lado está**, a navegação pausa, desvia
para o lado oposto ao obstáculo e retoma a patrulha. `HOLD` continua
existindo para pessoa, animal e risco de enroscar ou quebrar — mas como
pausa com retomada, não como fim da missão.

### 6. Pessoas estranhas

Patrulhar inclui registrar quem não é da casa, usando o reconhecimento que
já funciona: no estado **Observar**, rosto desconhecido vira registro com
foto, hora e lugar aproximado, e aviso ao dono pelos canais que já existem.
Pessoa conhecida é cumprimentada como hoje. A patrulha não persegue
ninguém: registra, avisa e segue a missão, salvo ordem contrária do dono.

## Alternativas consideradas

- **Só religar a trava do LiDAR (`bloquear: true`).** Volta a bater menos,
  mas volta também a prender o robô num vão de 1 m recusando até giro, que
  foi o motivo de desligar em 14/11. Trava binária é o problema, não a
  solução.
- **Deixar a IA remota decidir cada manobra.** Latência, cota de chamadas e
  dependência de internet no laço de segurança. Viola o offline-first e já
  produziu o robô parado esperando decisão.
- **Nav2/SLAM como dono da patrulha desde já.** O mapeamento por fronteiras
  existe e é o caminho para mapear a casa inteira, mas é pesado de RAM,
  liga só quando precisa e já falhou com "Failed to make progress" preso
  entre tapete e pano. A patrulha local por estados é o degrau que falta
  entre o EXPLORE atual e o Nav2: ela anda, desvia e se recupera sem o
  container. Quando o Nav2 estiver dirigindo, ele entra como quem escolhe
  o destino; os estados de desvio e recuperação continuam valendo por
  baixo dele.
- **Não fazer nada e aceitar o robô parado.** Rejeitada pelo dono: robô
  parado não mapeia, não patrulha e não registra estranho.

## Impacto

- **Código:** nasce o dono da missão de patrulha no Motion Core, reusando
  `desvio_local.py` e `varredura_andar.py`; `obstaculo_chao.py` passa a
  informar lado e tipo para a navegação desviar e retomar, em vez de só
  `HOLD`; o EXPLORE bloqueado passa a recuperar em vez de encerrar.
- **Config:** limiares novos, se houver, entram no `orion.yaml` com o
  motivo e a medição ao lado, como o arquivo já faz.
- **Comportamento:** o Atom anda mais e para menos. Isso aumenta desgaste,
  consumo de bateria e chance de encostar em móvel durante o ajuste — é o
  risco aceito de um robô que patrulha, controlado por velocidade baixa,
  parada dura perto e teste com o dono ao lado.
- **Segurança:** nenhuma camada de parada dura é removida. O que muda é
  que, antes de parar de vez, o robô tenta reduzir, olhar, desviar e se
  recuperar. Em dúvida entre encostar e parar, para.

## Plano de implementação, em fatias

Cada fatia entra com teste unitário e só vai para o chão com o dono ao
lado, em sessão de fim de semana, um comportamento por vez:

1. **Recuperação no EXPLORE:** bloqueado olha os lados, recua se a ré
   estiver livre, gira para a direção mais aberta e tenta de novo, com
   limite de tentativas. É a fatia que destrava o "ficou parado".
2. **Obstáculo no chão com desvio e retomada:** a visão informa lado e
   tipo; a navegação desvia para o lado oposto e retoma, em vez de `HOLD`
   definitivo.
3. **Estados de patrulha:** andar/varrer, observar pessoas em paradas
   curtas, desviar, recuperar e parar seguro, com um dono só da missão e
   da cabeça em cada estado.
4. **Registro de estranho na patrulha:** rosto desconhecido no estado
   Observar vira registro e aviso, sem perseguir.
5. **Ligação com o mapeamento:** a patrulha alimenta e usa o mapa; Nav2
   entra como escolha de destino quando estiver ligado.

## Testes

Unitários, antes de qualquer coisa no chão:

1. EXPLORE bloqueado com ré livre → recua, gira para o lado mais aberto e
   tenta de novo; não encerra devolvendo a decisão.
2. EXPLORE bloqueado com ré ocupada → não recua; gira ou para e avisa.
3. Recuperação esgota as tentativas → para uma vez, com motivo registrado,
   sem laço infinito de giro.
4. Obstáculo no chão à esquerda → desvio para a direita e retomada da
   patrulha; pessoa no chão à frente → parada dura, sem desvio encostando.
5. LiDAR sem leitura recente andando → parada dura, como hoje.
6. Observar termina → volta a andar sozinho, sem esperar a IA mandar.

Teste real, com o dono ao lado e o MANUAL à mão, a 30%:

1. Corredor com uma caixa baixa no chão, fora do plano do LiDAR: ele vê
   com a webcam, desvia e continua a patrulha.
2. Vão estreito onde hoje ele fica parado: ele se recupera sozinho ou
   para uma vez só, dizendo onde travou.
3. Pessoa desconhecida no caminho durante o Observar: registra e avisa,
   sem perseguir e sem travar a missão.

## Perguntas abertas

1. De quanto em quanto tempo, ou a cada quantos metros, ele para para
   observar pessoas? Começar com um valor no `orion.yaml` e ajustar vendo
   ele andar em casa.
2. Recuar na recuperação: quantos centímetros são seguros na casa real,
   medidos com trena atrás dele?
3. Estranho registrado: avisa na hora, fala alguma coisa, ou só registra
   para o dono ver depois?
4. Horário de patrulha: vale o horário de silêncio atual (22h–7h) também
   para patrulhar, ou patrulha noturna é justamente o ponto?
