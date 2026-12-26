# Plano da auditoria do Atom (FASE 0)

**Data:** 25/12/2026. **Branch:** `fix/auditoria-atom` (local, ainda não enviado ao GitHub).
**Base:** junção do código do robô (corpo `4d350fa` + voz `1fa7d86`) com o `master` do GitHub (`c1703a8`).
**Estado:** N2, TCP 5757 e R2 corrigidos no branch. O resto está pendente. Nada foi levado ao robô.
**Arquivo e linha** abaixo são deste branch.

## 1. Resumo

A auditoria é de 09 a 14/11 e a maior parte já foi corrigida no próprio branch dela, que o robô herdou.

| Situação | Itens |
|---|---|
| Já corrigido no código | 45 |
| Ainda vale (todo ou em parte) | 6 |
| Não se aplica mais, por decisão do dono | 3 |
| Itens novos, fora da auditoria | 2 |

"Já corrigido" quer dizer: achei a correção no código e a suíte passa. **No robô: NÃO VERIFICADO.**

## 2. Decisões do dono que prevalecem

Valem sobre o `master`, sobre a auditoria e sobre o EDR-0037.

| Decisão | Data | Onde está |
|---|---|---|
| Velocidade inicial 50%, máxima 70% | 22/11 | `config/orion.yaml:245-246` |
| Sem trava por obstáculo: o LiDAR mede e informa, o robô desvia e segue | 22/11 e 13/12 | `motion_core/navigation/trava_lidar.py:182` |
| Manobra do chão = plano da IA (`PLANO_CHAO`) | 13/12 | `src/orion/vision/obstaculo_chao.py:333`, `motion_core/navigation/navigation_core.py:1242` e `:1596` |
| Plugins do Jarvis fora | 12/12 | pasta apagada neste branch |
| Interface web sem senha | 12/11 | `motion_core/webui/server.py` |

Do `master` entraram os **tetos** de comando (300 cm, 720°, 0,5 m/s). Eles não olham obstáculo: só cortam número exagerado.

## 3. Ainda vale: o que proponho corrigir

| ID | Arquivo e linha | Gravidade | Causa raiz | Correção proposta | Risco | Como vou testar |
|---|---|---|---|---|---|---|
| TCP 5757 (sem ID) | `motion_core/__main__.py:430-442` | Alto | Qualquer aparelho da rede que conecta vira o Notebook e derruba o link verdadeiro | Exigir identificação com segredo vindo de variável de ambiente, antes de trocar o link | Médio: se o segredo faltar numa máquina, a voz perde o corpo. As duas atualizam juntas | Cliente falso conecta e o link verdadeiro continua |
| C6-05 | `src/orion/montagem.py:1023`, `tools/orion_api.py:104` | Médio | API e câmera da porta 8081 abertas na rede, sem identificação | Aceitar só o Pi e a própria máquina. **Precisa de decisão** (pergunta 1) | Médio: pode cortar o acesso do dono à câmera | Pedido de fora é recusado; do Pi passa |
| Perda do Notebook (sem ID) | nenhum assinante de `comm.module_lost` em `motion_core/navigation` nem em `motion_core/behavior` | Médio | O aviso sai, mas ninguém da navegação reage. O EDR-0036 pede "seguro, parado e avisando" | **Precisa de decisão** (pergunta 2) | Médio: conflita com "sem trava" | Derrubar o link no teste e ver a reação escolhida |
| C6-07 (resto) | `motion_core/behavior/cadencia_frames.py:40` | Médio | IP do Notebook escrito no código. A distância do "me siga" já foi corrigida | Ler da configuração, como já faz a webui | Baixo | Teste com endereço da configuração |
| C4-05 (resto) | `firmware/hardware_core/include/pins.h:174` | Médio | Entradas do L298N soltas durante o reset podem dar um tranco | **Precisa de hardware:** resistor de 10k de IN1 a IN4 para o GND | Nenhum no código | Reset com as rodas no ar |
| C5-10 (resto) | `src/orion/mission/decisao_estrategica.py:28`, `src/orion/montagem.py:307`, `src/orion/mission/modulo.py:79` | Baixo | `PonteDecisao` está ligada, mas ninguém envia `mission.decidir` | Remover | Baixo | Suíte inteira |

## 4. Itens novos, fora da auditoria

| ID | Arquivo e linha | Gravidade | Causa raiz | Correção proposta | Risco | Como vou testar |
|---|---|---|---|---|---|---|
| N1: 0 vozes da família | leitura em `src/orion/voice/identificador_locutor.py:117`; gravação só em `src/orion/montagem.py:738-751` | Médio | **Confirmada.** O robô lê `embedding_voz`, mas o código que ele roda nunca grava. No banco: 3 pessoas, 3 com rosto, 0 com voz. O cadastro ("grava a voz de...") só existia no `master` | Levar o cadastro, já presente neste branch. Criar o teste que falta, acentuar as falas e avisar no log quem está sem voz | Baixo. Cada pessoa precisa falar com o robô para cadastrar | Cadastrar, recarregar e conferir 1 voz. No robô: cadastrar o dono e ver "1 voz" no log |
| N2: pergunta que não apareceu no log | `src/orion/voice/vad.py:88-91`; uso em `src/orion/voice/voice_core.py:485` | Alto | **Provável.** O corte de som é 2,5 vezes o ruído da sala. Com a sala em 0,032, sobe para 0,08, e a fala abaixo disso é descartada só em log DEBUG, que está desligado | 1) registrar o descarte no log; 2) decidir por trechos de 100 ms, e não pela média da janela de 3 s, que dilui um "Atom" curto; 3) ajustar o fator com medida | Médio: corte baixo demais faz o Whisper rodar com ruído | Teste com sala 0,032 e fala de 0,05 a 0,07, que hoje falha. No robô: 10 frases, contar quantas viram resposta (meta > 80%) |

**Evidência do N2** (máquina da voz, 25/12):
- Nas quatro últimas partidas, a primeira janela passou (0,030 a 0,036), porque o piso de ruído ainda era zero. Depois dela, silêncio no log.
- De 17:31:12 a 17:52:39 o áudio continuou chegando, mas só 3 janelas passaram, todas acima de 0,14 e sem texto.
- O detector real, com sala simulada em 0,032, descartou falas de 0,037 a 0,070 e ouviu a partir de 0,084.
- Metade das falas entendidas tinha volume até 0,044 (11/12), 0,084 (12/12), 0,070 (13/12) e 0,089 (19/12).
- **NÃO VERIFICADO:** o volume da pergunta do dono. Ela não ficou registrada.

## 5. Não se aplica mais

| ID | Gravidade original | Por quê |
|---|---|---|
| C1-04 = C2-10, ré manual sem proteção | Crítico | O dono tirou a trava. `trava_lidar.py:182` só observa. **Não vou religar** |
| C1-08, TEST_WHEEL fora da trava e traseira cega | Baixo | Mesma decisão. O sentido ainda é registrado em `trava_lidar.py:110` |
| C5-07, plugins com `exec` | Crítico se rodasse | Pasta apagada aqui. No código do robô ela existe, com 0 plugins ativos |

O freio do EDR-0037 e o giro de 37,5 cm da auditoria caem pela mesma decisão.

## 6. Já corrigido (prova no código)

### Críticos
| ID | Problema | Prova |
|---|---|---|
| C1-01 | STOP não cancelava o Nav2 | `motion_core/navigation/nav2_goal.py:72` |
| C1-02 = C5-01 | "Para" falado não avisava a navegação | `motion_core/__main__.py:515` |
| C1-03 | STOP esperava o EXPLORE | `motion_core/navigation/navigation_core.py:1320` |
| C5-02 | STOP esperava a memória | `src/orion/mission/mission_planner.py:770`, antes da linha 830 |

### Altos
| ID | Problema | Prova |
|---|---|---|
| C1-05 = C4-03 | Homem-morto renovado por qualquer comando | `firmware/hardware_core/src/main.cpp:453` |
| C4-01 = C5-03 | ACK para comando desconhecido | `main.cpp:363`; `src/orion/mission/acoes_faladas.py:475` |
| C4-02 | Motor sem teto de força | `motor_manager.h:131` (75%; 100% só por 400 ms na partida, `:216`) |
| C2-01 | Ângulo errado no /scan | `nav2/src/orion_nav2/orion_nav2/bridge_scan_odom.py:172` |
| C2-02 | LiDAR mudo parecia vivo | `motion_core/webui/server.py:1223` |
| C2-03 | Bússola congelada | `bussola_manager.h:96` e `:246` |
| Ponte do Nav2 (sem ID) | Leitura vazia matava a ponte | `bridge_scan_odom.py:79`; reinício em `nav.launch.py:77` |
| C6-01 | Pi não sabia da cabeça | `motion_core/__main__.py:1060` |
| C6-03 | Duas falas ao mesmo tempo derrubavam o processo | `src/orion/voice/sintese.py:45` e `:166` |
| C6-04 | Outro site podia mandar no robô | `motion_core/webui/server.py:284` (sem senha é decisão do dono) |
| C6-06 | Dependências não declaradas | `pyproject.toml:14` e `:41-43` |
| C6-08 | README com partida errada | `README.md:193` |
| A1 | IA prendia o barramento; sem prazo | `src/orion/mission/ponte_conversa.py:86`, `ponte_conselho.py:52`, `ai_manager.py:370` |
| A2 | Envio sem prazo | `src/orion/communication/transport.py:57` |

### Médios
| ID | Problema | Prova |
|---|---|---|
| C1-06 = A3 | Mensagem ruim matava a recepção | `src/orion/communication/service.py:194` e `:403` |
| C1-07 | Nav2 pegava o volante uma vez só | `bridge_cmd_vel.py:120-136` |
| C2-04 | Bússola tardia girava a pose | `motion_core/navigation/fusao_sensores.py:436` |
| C2-05 | Corpo e LiDAR errados no Nav2 | `nav2_params.yaml:76`, `nav.launch.py:83` |
| C2-06 | Leitura velha do LiDAR | `motion_core/lidar/stl50b2.py:203` |
| C2-07 | Distância sem descontar o corpo | `motion_core/behavior/estado_do_mundo.py:122` |
| C4-04 | Relé no GPIO 2 impedia o boot | `pins.h:201` (GPIO 17) |
| C4-06 | Quadro serial apertado | `framing.h:32` (768 bytes) |
| C4-07 | Firmware sem versão | `protocolo.h:24` |
| C4-08 | Ouvidos surdos sem Wi-Fi; gravação sem senha | `firmware/ouvidos_esp32/src/main.cpp:145` e `:158` |
| C5-04 | "Quero parar de fumar" virava ordem | `mission_planner.py:1340` |
| C5-05 | Cota gasta à toa | `mission_planner.py:623-640` |
| C5-08 | Busca travava o Pi | `motion_core/memory/bridge.py:138` |
| C5-09 | Planejador ignorava ações permitidas | `motion_core/behavior/comportamentos.py:954` |
| C6-02 | Cabeça recusada era repassada | `motion_core/__main__.py:508` |
| C6-09 | ARQUITETURA desatualizada | `ARQUITETURA.txt:233` |
| A4 | Falsa perda do corpo | `service.py:162` e `:402` |
| A5 | Resultado do Nav2 no vazio | `navigation_core.py:462` |

### Baixos
| ID | Problema | Prova |
|---|---|---|
| C2-08 | Comentários e documentos do sensor | `bridge_scan_odom.py:5` (conferi só esse arquivo) |
| C2-09 | Nomes de referencial do slam | A própria auditoria viu que os padrões coincidem; nada a corrigir |
| C5-06 | Lista de plugins vazia | Saiu junto com os plugins |
| C5-11 | Tarefa solta sem referência | `src/orion/kernel/tarefas.py:28` |
| C6-10 | Documento citava arquivos que não existem | `docs/ESTADO_DOS_MODULOS.md:110-112` |
| A6 | Protocolo incompatível sem aviso | `motion_core/webui/server.py:1289` |
| A7 | Cancelamento matava o barramento | `src/orion/kernel/event_bus.py:109` |
| Encoder (sem ID) | Leitura podia pular 30 mil pulsos | `encoder_pcnt.cpp:82-90` |
| Chaves mortas (sem ID) | `security` prometia proteção | Marcada como não implementada em `config/orion.yaml` |

## 7. Testes antes de começar

Rodados em 25/12 no Windows (WSL, Python 3.13), em cópias. **Pi e Notebook: NÃO VERIFICADO.**

| Código | Passaram | Falharam | Avisos do ruff |
|---|---|---|---|
| Corpo, como está no robô | 2249 | **32** | 316 |
| Voz, como está no robô | 2268 | 0 | 370 |
| Este branch | 2338 | 0 | 226 |

- Depois da última rodada mudei só uma linha: o aviso por e-mail voltou a desligado, como está no robô.
- Pelo menos uma das 32 falhas do corpo vem dos plugins do Jarvis. Não analisei as 32 uma a uma, mas nenhuma acontece neste branch.
- **Firmware do corpo:** compila com a plataforma `espressif32@6.5.0` (RAM 15,5%, flash 68,3%). Com a versão mais nova instalada aqui (54.03.21), **não compila**.
- O mypy ainda não foi rodado.

## 8. Não verificado

- Firmware do ESP32: **resolvido**. O log do Pi mostra `0.1.0-fase2+b2ff377` (16:36:36 de 25/12). Não perguntei direto à placa.
- Qual firmware está nos ouvidos (C4-08).
- Qualquer item em movimento, no chão.
- A leitura foi parcial: não li inteiros o `docs/journal.md`, todos os EDRs nem todo o código. Conferi os pontos ligados a cada item.

## 9. Ordem proposta depois do OK

1. N2 (o robô não ouve)
2. TCP 5757
3. C6-05 e perda do Notebook, conforme as respostas
4. N1 e C6-07
5. C5-10

Um commit por item, com teste que falha antes. Depois, Pull Request **sem merge**. Nada vai ao robô sem outro "pode".

## 10. Perguntas ao dono

1. **Porta 8081 (C6-05):** fecho para aceitar só o Pi, ou deixo aberta como está? Recomendo fechar.
2. **Notebook sumiu da rede:** o robô para e avisa (EDR-0036), ou continua a patrulha só com o LiDAR ("sem trava")? Recomendo terminar o movimento, parar e avisar, porque sem o Notebook ele não vê o chão.
3. **Fora da auditoria:** posso fixar a plataforma do firmware em `6.5.0`? Sem isso, ele pode deixar de compilar em outra máquina.

O EDR-0034 (modo manual × pausa) segue pendente. Nenhum item acima depende dele.

## 11. O que está com problema no robô (25/12, 18:36 a 18:50, só leitura)

Objetivo do dono: andar liso, guiado pelo LiDAR e pela webcam.

| ID | Problema | Gravidade | Evidência | Impede de andar liso? |
|---|---|---|---|---|
| R1 | Bússola oscila com o robô parado e se declara válida | Alto | 25 leituras em 25 s: de 12° a 149°, `rumo_valido` sempre verdadeiro. Avisos em 13, 19, 20 e 25/12 | **Sim** |
| R2 | O firmware usa essa bússola para manter a reta, sem filtro | Alto | `motor_manager.h:533-536`: puxa o desvio em 1 s e corrige até 40% da velocidade. O Pi já a ignora (`fusao_sensores.py:431`) | **Sim, provável.** Falta medir a reta no chão |
| R3 | Exploração desiste no primeiro passo: "frente sem medida" | Alto | 2 de 3 tentativas hoje (16:47 e 17:43); 12 vezes desde 13/12. `desvio_local.py:296` no robô | **Sim** |
| R4 | Obstáculo no chão encerra a patrulha | Alto | 17:30:45: a webcam viu, o `DESVIAR` foi recusado (54 cm à frente) e ele ficou parado | **Sim** |
| R5 | Anda em trechos curtos e lentos | Médio | 17:29 a 17:30: trechos de 11 a 30 cm, cerca de 3 cm/s contando as pausas | **Sim** |
| R6 | "Me siga" não achou a pessoa | Médio | 18:20:47: 20 s com velocidade zero. A IA respondeu "não posso girar", cercado de obstáculos | Em parte |
| R7 | O que a webcam vê não entra no mapa do Nav2 | Médio | `nav2_params.yaml:92`: só `scan` | **Sim**, para o objetivo final |
| R8 | Nav2 acusa colisão logo ao sair | Médio | 19/12: "collision ahead", giro e ré abortados. Causa não investigada | **Sim**, quando usa o Nav2 |
| R9 | Ouvidos caem e voltam | Médio | 3 quedas em 1 h (18:05, 18:23, 18:25), de 5 a 40 s | Não |
| R10 | Log do corpo enche com o LiDAR | Baixo | 5530 linhas em 2 h; arquivo com 69 MB | Não |
| R11 | Envio para ligação já morta | Baixo | 1619 falhas de heartbeat hoje, quando o Notebook saiu | Não |
| R12 | "Vá em frente": gira e volta ao mesmo lugar, sem avisar | Alto | 19:05:39 e 19:06:24: 50 cm pedidos com obstáculo a 29 e 28 cm; virou, "recusado - obstaculo a 50 cm", desvirou. Lado aceito com 35 cm, mas o desvio pedia 58 | **Sim** |

Sem problema: os dois serviços ativos, 0 reinícios, nenhum serviço com falha, Pi sem queda de energia (`0x0`) e a 49,6 °C.

O `master` já traz proposta para R3 e R4 (EDR-0039) e ela está neste branch. **No robô: NÃO VERIFICADO.**
O firmware também mudou no branch (STOP e calibração); a correção de R2 está no branch, sem gravar na placa.
O teste da roda esquerda depois do conserto do fio está pendente: precisa do dono olhando.

## 12. Andamento

| Item | Estado | Prova |
|---|---|---|
| N2 | Instalado no Notebook em 26/12 09:09 (commit 04c22d2, etiqueta `volta-antes-n2-26-12`); aceite do dono PENDENTE | 2 testes falharam no código velho e passam agora. Suíte no WSL: 2357 passaram, 0 falharam |
| TCP 5757 | Corrigido no branch (EDR-0041); robô PENDENTE | No código velho um estranho era aceito como Notebook; agora é recusado e o link verdadeiro continua. 7 testes novos. Suíte no WSL: 2364 passaram, 0 falharam. **Só protege depois de criar `ORION_SEGREDO_LINK` nas duas máquinas** |
| R2 | Corrigido no branch, com o "pode" do dono de 25/12; placa NÃO gravada; robô PENDENTE | `filtro_bussola.h`: a bússola só entra na reta depois de 12 s parada dentro de 6°. Com as 25 leituras reais de 25/12 ela fica fora o tempo todo. 2 testes falharam antes e passam agora. Compila com `espressif32@6.5.0` (RAM 15,6%, flash 68,3%). Suíte no WSL: 2366 passaram, 0 falharam. O motivo da oscilação (R1) segue aberto |
| R12 | Corrigido no branch; robô PENDENTE | O trecho lateral cabe no espaço medido depois do giro, ele tenta seguir em frente uma vez e, se não der, a voz diz a distância. 6 testes falharam no código velho e passam agora. Suíte no WSL: 2372 passaram, 0 falharam |
| Demora da voz | Rosto trocado no Notebook em 26/12 com o OK do dono; IA e som descartado ABERTOS | Rosto leve no lugar do Firefox: Whisper + locutor 2,77 → 2,40 s (8 medidas cada). Falas reais de 26/12: transcrever 1,5 a 1,8 s (25/12: 3,2). IA: 0,6 a 5 s com a mesma frase, com erros 503 e estouros de tempo do Google; ping 28 ms sem perda. 4 gravações com fala (09:01:49 a 09:02:01) não chegaram ao Whisper: ver N2 |
| Ordens simples sem IA | No branch; robô PENDENTE | "Anda 30 cm para frente", "gira 45 graus", "me siga" e a data mal transcrita não esperam a IA. Só quando a frase inteira é o pedido (`casar_ordem_clara`). 23 testes; o código velho não tem a função (falha no import). Suíte no WSL: 2395 passaram, 0 falharam |
| **ALERTA: disco do Notebook** | ABERTO, investigar primeiro | 26/12 09:18: "Input/output error" ao ler o journal e ao executar `/usr/bin/systemctl`; câmera sem sinal às 09:17:46; depois o SSH recusou conexão. Causa NÃO VERIFICADA. Antes de instalar qualquer coisa lá: `git fsck` e estado do disco |
| Demais | Pendente | |
