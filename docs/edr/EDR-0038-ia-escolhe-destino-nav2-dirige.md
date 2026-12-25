# EDR-0038 — A IA escolhe o destino; o Nav2 dirige o corpo

**Data:** 01/11/2026
**Status:** Decidido pelo dono — **nada implementado ainda**
**Módulos:** Mission Core (IA), Motion Core (navegação, Nav2, segurança), Hardware Core (firmware)
**Substitui:** a IA escolhendo manobras com número (`girar_esquerda_graus`, `andar_cm`), testada na sessão de 01/11 de manhã
**Revê:** a decisão de 20/08 "o LiDAR não bloqueia" (`navigation_core.py`, comentário em `_avancar_e_seguro`), só para o caminho de velocidade do Nav2 (item 5)
**Relacionado:** EDR-0022 (IA estratégica), EDR-0027 (o corpo informa e não veta)

> Renumerada de 0037 para 0038 em 01/11 à noite: a 0037 virou o freio de avanço contínuo, commitado no Pi (49e6c55). Esta ainda está só no backup, sem commit.

---

## Contexto

Na manhã de 01/11, a IA foi testada escolhendo manobras com número: "gira 90° à esquerda, porque a frente está curta". O dono cortou esse caminho:

> *"a ia nao precisa fazer manobras isso sai caro, temos que um sistema de navegaçao q informa direto ao corpo os movimentos q devem ser executados"*
> *"a ia so decidir onde ir e o corpo usar os motores e sensores para ir"*

Os motivos:
- **Custo.** O Gemini grátis dá 500 chamadas por dia. Se a IA manobra, ela gasta uma chamada a cada passo.
- **Tempo.** Cada resposta da IA leva de 0,7 s a 2 s, e um robô andando precisa de correção 10 vezes por segundo.
- **Já existe quem faça isso.** O Nav2 está no repositório (`nav2/`) com SLAM, planejador e controlador. E o `CMD_VEL` com PID no firmware ficou pronto em 31/10.

## Decisão

Cada camada faz uma coisa só:

| Camada | Faz | Quando roda |
|---|---|---|
| **IA (Mission Core)** | Escolhe o **destino** com 5 ferramentas de objetivo (abaixo) | Só quando chega um evento de navegação, um comando de voz ou um evento de visão |
| **Nav2 (Motion Core, container)** | Planeja e dirige: costmap com os 360 raios do LiDAR, NavFn, controlador **RPP**, SLAM | ~10 Hz enquanto há um destino |
| **Guarda de segurança (Motion Core)** | Zera o avanço com obstáculo a menos de 50 cm, sem depender do Nav2 nem da IA | Cada `CMD_VEL` e cada varredura do LiDAR |
| **Firmware (ESP32)** | PID das rodas e parada sozinha se o `CMD_VEL` sumir por 0,5 s | Sempre |

### 1. As ferramentas da IA (as únicas que mexem no robô)

| Ferramenta | O que faz |
|---|---|
| `ir_para(local)` | Vai até um **local com nome** salvo no mapa ("cozinha", "base") |
| `ir_para_relativo(dist_m, graus)` | Vai até um ponto em relação ao robô, por exemplo "2 m, 30° à esquerda". O goal sai no frame `base_link` e o Nav2 converte para o mapa. |
| `explorar()` | Escolhe sozinho a próxima fronteira (o limite entre o que já está no mapa e o que não está) e vai até lá |
| `parar()` | Cancela o goal do Nav2 **e** zera a velocidade |
| `voltar_base()` | Equivale a `ir_para("base")` |

A IA **perde** as ferramentas de manobra: girar graus, andar cm, `CMD_VEL`.

### 2. O que a IA recebe de volta

Três eventos no EventBus, publicados pelo Motion Core quando um goal termina:

| Evento | Quando |
|---|---|
| `navigation.chegou` | O Nav2 terminou com sucesso |
| `navigation.bloqueado` `{motivo}` | O Nav2 desistiu porque não há caminho, o robô não sai do lugar ou as manobras de recuperação se esgotaram. O `motivo` vem do código de erro do Nav2. |
| `navigation.falhou` `{motivo}` | O Nav2 caiu, não subiu, o goal foi recusado ou o tempo acabou |

O cancelamento pedido por `parar()` **não** acorda a IA.

**Regra que este projeto aprendeu sofrendo:** cada evento novo entra **no mesmo commit** que o assinante dele no Mission Core, com um teste que falha se não houver assinante. O `navigation.goal_resultado` de hoje é exatamente o contrário disso (ver abaixo).

### 3. Os 360 raios do LiDAR vão para o Nav2, não para a IA

Os raios alimentam o costmap pelo `bridge_scan_odom`. No prompt da IA, o LiDAR continua só como resumo, para ela conversar ("tem uma parede a 40 cm na minha frente"). Ele não serve para manobrar.

### 4. A parada de segurança continua, e passa a cobrir o Nav2

O LiDAR está no **Pi**, e o firmware do ESP32 não mede distância desde 19/09. Por isso, a parada "do corpo" mora no **Motion Core do Pi**, no caminho por onde passa todo `CMD_VEL`.

**As distâncias são do dono** (01/11): *"distancia laterais 20cm frontal 50cm vale para tras tambem tudo isso auxiliado a camera"*.

| Lado | Distância mínima | O que a guarda faz |
|---|---|---|
| **Frente** | 50 cm | Avanço (`v > 0`): o `v` vira 0. O giro é mantido para o Nav2 conseguir sair. |
| **Trás** | 50 cm | Ré (`v < 0`): o `v` vira 0. A ré é o movimento menos protegido do robô (ver o journal de 30/07). |
| **Laterais** | 20 cm | Corta o giro (`w`) **para o lado** que está perto. Se os dois lados estiverem perto, corta qualquer giro, e o robô ainda pode andar reto para a frente ou de ré. |
| **LiDAR calado por mais de 1 s** | — | `v` e `w` viram 0 |

**As distâncias são medidas da casca do robô, não do centro do LiDAR.** O LiDAR fica no meio do robô, que tem 36 cm de largura entre as rodas. "20 cm de lado" quer dizer 20 cm da lateral do corpo. Falta medir o contorno real do robô (comprimento, largura e onde o LiDAR fica) para converter as distâncias. Essa mesma medida vira o `footprint` do costmap.

**O Nav2 deve respeitar essas distâncias antes da guarda.** O `footprint` e a inflação do costmap são ajustados para o planejador manter 50 cm na frente e atrás e 20 cm dos lados. Assim, a guarda só age quando o Nav2 falha. Se ela disparar com frequência, isso mostra que o costmap está mal ajustado, e não que o robô está seguro.

**A câmera auxilia, mas não é o freio.** O LiDAR enxerga só um plano, na altura em que está montado. A câmera vê o que ele não pega: tampo de mesa, pé de cadeira fino, vidro, degrau e objetos baixos. Ela entra assim:
- o que o YOLO detecta na direção do movimento, perto o bastante (pela caixa no quadro), **reduz a velocidade** e é publicado como obstáculo para o costmap;
- ela **nunca libera** um movimento que o LiDAR bloqueou.

Ela não é o freio principal por dois motivos. Primeiro, roda no Notebook, a ~2 quadros por segundo, e o dado atravessa a rede, então chega atrasado. Segundo, fica no pan/tilt e só ajuda quando está virada para onde o robô anda. Por isso a navegação aponta a câmera para a direção do movimento enquanto há um destino. Isso cria mais um dono da cabeça, e a regra entre os dois precisa ser escrita no passo 2b.

Essa guarda vale para qualquer fonte de velocidade: Nav2, webui ou outra que venha a existir. E o watchdog do firmware (0,5 s sem `CMD_VEL` = parar) continua por baixo.

## O que já existe (conferido no código em 01/11, backup `c3a2cf3`)

**Pronto:**
- **O caminho do destino até as rodas:** `navigation.goal` (x, y em metros no frame `map`) → `motion_core/navigation/nav2_goal.py` → `bridge_goal.py` (HTTP 127.0.0.1:8081) → `NavigateToPose`.
- **O Nav2 configurado** (`nav2/src/orion_nav2/config/nav2_params.yaml`): controlador RPP, `VoxelLayer` lendo `/scan`, NavFn, recuperações (Spin, BackUp, DriveOnHeading, Wait) e `slam_toolbox` em `mapping`.
- **Ligar e desligar:** `gerente_nav2.py` liga o container só quando precisa (225 MB e 15 s para subir) e o mantém vivo durante o goal.
- **A ponte da velocidade:** `bridge_cmd_vel` → `NavigationCore.definir_velocidade` → `CMD_VEL` no firmware (PID, 50 Hz, desde 31/10).

**Falta ou está errado:**

| # | Problema | Onde |
|---|---|---|
| a | **`navigation.goal_resultado` não tem assinante nenhum.** A IA nunca fica sabendo se chegou ou falhou. | `nav2_goal.py:127` |
| b | O resultado sai só como `completado` / `falhou` / `timeout`. O `error_code` e o feedback do Nav2 (distância restante, recuperações) são jogados fora, então não dá para separar *bloqueado* de *falhou*. | `bridge_goal.py`, `enviar_goal` |
| c | **Só a webui publica `navigation.goal`.** A IA não tem como pedir um destino. | `webui/server.py:903` |
| d | O goal é sempre no frame `map`. Não aceita `base_link`, e por isso o `ir_para_relativo` ainda não é possível. | `bridge_goal.py` |
| e | **`URL_CANCELAR` foi definida e nunca é usada.** Um `STOP` mandado ao firmware para as rodas, mas o Nav2 continua mandando `CMD_VEL` e o robô volta a andar. | `nav2_goal.py:32` |
| f | **O caminho do `CMD_VEL` não confere o LiDAR.** Com o Nav2 dirigindo, hoje **não existe** parada a 50 cm. A trava provada em 31/10 vale só para os comandos de distância (`_avancar_e_seguro`). | `navigation_core.py:847` |
| g | **O mapa nunca é salvo** (`mode: mapping`, sem `map_file_name`). Locais com nome não sobrevivem a um reinício. | `nav2_params.yaml` |
| h | Não existe exploração por fronteira no Nav2. Para o `explorar()`, falta o `explore_lite` (m-explore-ros2) ou um seletor de fronteira simples. | — |
| i | **Ainda há outros pilotos:** o EXPLORE e o FOLLOW caseiros do `navigation_core`, as manobras do GOAP, os impulsos e a IA estratégica com ações de manobra. Se continuarem ligados junto com o Nav2, a briga volta (ver "dois donos", journal de 28/07). | `navigation_core.py`, `behavior/` |
| j | **Nunca foi registrado um teste do Nav2 de ponta a ponta no chão:** goal → caminho → `CMD_VEL` → rodas → `completado`. | — |

| k | **A ponte `/scan` + `/odom` é a de agosto e nunca foi reescrita.** A "ponte nova" de 31/10 foi só a do `cmd_vel`. Problemas: (1) o Nav2 recebe **12 raios** (um por setor de 30°) e não os 360. Com isso o SLAM não tem forma de sala para casar. (2) Cada raio usa o ângulo do **início** do setor, e não o do centro, o que gera 15° de erro. (3) Setor sem eco tem `distancia_cm: null`, e o `float(None)` dentro do timer **provavelmente derruba o nó** (a conferir no log do container). (4) A `/odom` vem da `posicao` da fusão. Conferir se ela já integra os encoders ou se ainda são passos comandados (a "odometria mentirosa" de 30/07). | `nav2/src/orion_nav2/orion_nav2/bridge_scan_odom.py` |

## O plano externo de 01/11, conferido contra o código

O dono trouxe o PDF *"Plano de implementação: navegação autônoma do ORION pela casa"* (Fases 0 a 7). A arquitetura dele é a mesma desta EDR. Abaixo está o que ele traz de novo e onde ele erra sobre o robô real.

**O que ele erra (o robô já é diferente):**
- **O LiDAR não é LD06, é STL-50B2.** O driver `ldlidar_stl_ros2` **não serve**: o cabeçalho `54 2C` do LD06 não aparece em taxa nenhuma (bancada de 15/09). Continua o parser próprio (`motion_core/lidar/stl50b2.py`). O "ângulo 0 apontar para a frente" já é resolvido em software (`angulo_frente_graus: 345`) e conferido pelo teste da caixa (passo 1b).
- **Encoder por PCNT, ligação por USB serial e ROS 2 Humble já existem** (`encoder_pcnt.h`, `hardware_core.port` por by-id, `nav2/Dockerfile`).
- **O Mission Core roda no Pi, não no Notebook** (EDR-0036). No Notebook ficam a visão e a voz.
- **O PID roda a 50 Hz, não a 100 Hz**, e foi medido entregando 96–102% do pedido (31/10). Não precisa mudar.
- **Medidas que já existem:** chassi de 39 × 30 × 45 cm, roda de 60 mm e redução 1:168 medidas pelo dono em 31/10; bitola efetiva de 0,27 m. Faltam a **posição e a altura do LiDAR** e a **distância de frenagem**.
- **Distâncias de segurança:** o plano sugere desacelerar a 50 cm e parar a 20 cm, só na frente. **Valem as do dono** (item 4): parar a 50 cm na frente e atrás e a 20 cm nos lados. Do plano, aproveita-se a ideia de uma **zona de desacelerar além dos 50 cm** (por exemplo, a 80 cm), a confirmar no teste de frenagem.

**O que ele traz e entra nesta EDR:**
1. **Calibração da odometria com trena:** reta de 2 m (diâmetro efetivo), 10 voltas no lugar (bitola efetiva) e quadrado de 1 m nos dois sentidos. *Aceite:* menos de 2 cm de erro em 2 m e menos de 5° em 10 voltas.
2. **Teste do giro:** com o robô girando devagar, as paredes têm que ficar paradas no mapa. Valida a odometria e o LiDAR juntos.
3. **Mapa feito uma vez, guiado pela webui** a até 0,15 m/s, fechando o loop. Salvar nos dois formatos, `locais.yaml` com poses nomeadas gravadas pela webui, e **keepout** (áreas proibidas pintadas no mapa: escada, vidro, tapete). Depois disso, AMCL com a pose inicial na `base`.
4. **RPP com `use_rotate_to_heading`, redução de velocidade perto de obstáculo e `velocity_smoother`.**
5. **Watchdog do firmware de 500 → 300 ms.** É uma linha (`CMD_VEL_TIMEOUT_MS`).
6. **Modos sem IA a cada passo:** passeio (sorteia um ponto livre), patrulha (`FollowWaypoints` sobre `locais.yaml`) e exploração (`m-explore-ros2`). Mais duas ferramentas: `ir_ate_objeto(rotulo)` (ângulo vindo da câmera + distância vinda do LiDAR) e o evento `VIU(rotulo, ângulo)`.
7. **Teste das camadas de segurança:** com o robô andando, desligar o Notebook, depois matar o Nav2, depois tirar a serial. *Aceite:* ele para em menos de 0,5 s em cada caso.
8. **Ambientes em ordem crescente**, sempre começando a 0,10 m/s com o dono ao lado: rodas no ar → chão livre → corredor → cômodo com móveis → obstáculos baixos → casa inteira.

**O que ele pede e o robô ainda não tem como dar:**
- **`BATERIA_BAIXA` / voltar para a base sozinho:** o robô **não mede a bateria**, porque o divisor de tensão nunca foi montado. Primeiro vem o divisor (dois resistores num ADC do ESP32).
- **Para-choque com microswitch** (a camada mais barata que funciona sem Pi): é uma compra, que vai para a lista de materiais.

## Alternativas consideradas

- **A IA manobrando com números** (o caminho de 01/11 de manhã). Recusada pelo dono por causa do custo e da demora.
- **Um navegador reativo caseiro (VFH) no lugar do Nav2.** Recusado: seria mais um piloto escrito do zero, sem mapa, num projeto cujo defeito recorrente é justamente ter pilotos demais. O Nav2 já está montado e é o padrão da área.
- **Nav2 sempre ligado.** Recusado em 20/09 por causa da RAM. O "sob demanda" fica, e os 15 s de subida só pesam no primeiro destino depois de um tempo parado.

## Consequências

- A IA passa a gastar **uma chamada por destino** em vez de uma por manobra.
- O robô só navega para nomes depois que existir um **mapa salvo**. Até lá, só valem `ir_para_relativo` e `explorar`.
- A guarda de 50 cm do item 4 **revê a decisão de 20/08** ("nada de sistema bloqueante") para o caminho da velocidade. O dono pediu isso explicitamente em 01/11: *"a parada de segurança local (<50 cm) continua no corpo, independente de tudo"*. O Nav2 continua desviando antes. A guarda só age se ele falhar.

## Ordem de execução (cada passo só vale com número medido)

1. **Ao ligar:** conferir o que a sessão de 01/11 deixou (commits até `a8ec775` no Pi), se o container do Nav2 sobe, se o `/scan` chega no costmap e se o RPP está ativo.
1b. **Teste da caixa: o LiDAR sabe o que é frente, trás e lado?** Fazer antes de qualquer guarda, e repetir **toda vez que o LiDAR for desmontado, girado ou trocado**.

   **Por que existe.** O LiDAR mede em relação à marca dele mesmo, não à do robô. Quem diz onde fica a frente é o `angulo_frente_graus` do `orion.yaml`, hoje 345, medido em 31/10. Até 31/10 esse número era *suposto* (90°), e a trava de colisão vigiava as costas do robô sem ninguém perceber. Basta remontar o LiDAR um pouco girado para o erro voltar, também calado.

   **Como fazer.** Robô parado, motores com o relé desligado, sala com pelo menos 1 m livre em volta. Pôr uma caixa a ~30 cm de cada lado, **um lado de cada vez**, e olhar o mapa do LiDAR na webui e o retrato do mundo:

   | Caixa em | A webui tem que mostrar | O retrato e a guarda têm que dizer |
   |---|---|---|
   | Frente (lado da câmera) | um ponto perto em ~90° | frente ~30 cm |
   | Trás | um ponto perto em ~270° | trás ~30 cm |
   | Esquerda do robô (olhando de trás dele, na direção da câmera) | um ponto perto em ~0° | esquerda ~30 cm |
   | Direita do robô | um ponto perto em ~180° | direita ~30 cm |

   **Aceite:** os 4 lados aparecem no lugar certo, e a distância lida fica a ±3 cm da medida com trena (da casca do robô até a caixa).

   **Se der errado:**
   - A caixa aparece **girada**, por exemplo na frente mas mostrada a 60°: corrigir o `angulo_frente_graus` pela diferença e repetir.
   - Esquerda e direita aparecem **trocadas**: o sentido do giro está invertido. Corrigir no gerenciador do LiDAR e repetir.
   - A distância está errada por um **fator fixo**, como o 4x de antes: rever a escala do driver (`ESCALA_DISTANCIA`).
   - A distância está errada por um **valor fixo**, por exemplo sempre 18 cm a mais: é a diferença entre o centro do LiDAR e a casca. Corrigir o contorno medido do robô.

   Registrar o resultado no journal **com os números**, porque é ele que prova que a guarda vigia o lado certo.

1c. **Reescrever a ponte `/scan` + `/odom`** (falha k): passar os 360 raios a partir de `raios_cm`, com "sem eco" virando `inf`, nunca uma exceção; a `/odom` vindo dos pulsos dos encoders; e um frame `laser` com a posição medida do LiDAR. *Aceite:* `ros2 topic hz /scan` estável e o teste do giro (as paredes paradas numa volta completa).
1d. **Calibração da odometria com trena** (plano externo, item 1). *Aceite:* menos de 2 cm em 2 m e menos de 5° em 10 voltas.

2. **Guarda de segurança no `CMD_VEL`** (falha f): 50 cm na frente e atrás, 20 cm nos lados, medidos da casca. Primeiro, porque protege todo o resto. Antes, medir o contorno do robô e a posição do LiDAR. *Aceite:* obstáculo a 40 cm na frente com `CMD_VEL` de `v = 0,2` → as rodas não avançam (encoder parado). Mesmo teste de ré. Obstáculo a 15 cm à esquerda com `w` para a esquerda → o robô não gira.
2b. **Câmera auxiliando:** a navegação aponta o pan/tilt para a direção do movimento, e as detecções do YOLO entram no costmap e reduzem a velocidade. *Aceite:* uma cadeira com pés finos, que o LiDAR mal vê, é contornada ou faz o robô reduzir.
3. **`parar()` cancela o Nav2** (falha e). *Aceite:* goal em andamento + `parar()` → o robô para e não volta a andar em 5 s.
4. **Eventos `chegou` / `bloqueado` / `falhou` com assinante na IA** (falhas a e b). *Aceite:* teste que falha sem o assinante, e um goal de verdade gera o evento certo.
5. **Teste do Nav2 no chão com o dono** (falha j), com goal relativo de 1 m (falha d). *Aceite:* o robô chega a até 15 cm do ponto, com o resultado `chegou` no log.
6. **Ferramentas da IA** (falha c), começando por `ir_para_relativo` e `parar`. Tirar dela as ferramentas de manobra.
7. **Salvar o mapa e criar os locais com nome** (falha g), depois `ir_para` e `voltar_base`.
8. **`explorar()`** (falha h).
9. **Desligar os pilotos concorrentes** (falha i). O Nav2 vira o único dono do movimento autônomo, e o joystick da webui continua como o modo manual.
