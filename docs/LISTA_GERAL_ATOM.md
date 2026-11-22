# Lista geral do Atom — tudo o que falta para ele desempenhar bem

> Feita em 22/11/2026 a pedido do dono (*"crie uma lista geral de tudo que
> precisa"*), a partir dos registros (journal, memória, auditorias) e das
> medições de 21–22/11. Foco: **o Atom fazer bem as funções dele**. Outro robô
> e a plataforma modular só depois.
>
> **Prioridade:** P1 = pesa na experiência todo dia · P2 = importante · P3 = depois.
> **Estado:** MEDIDO (com data) · REGISTRADO (está no journal/memória, não medido hoje) · NÃO VERIFICADO.
> Regra do contrato: nada sai desta lista como "feito" sem o aceite do dono no robô.

## 0. Primeiro: medir as funções como estão (sem mudar nada)

| # | Função | Roteiro com o dono | Número |
|---|---|---|---|
| M1 | Conversa por voz | 5 perguntas com "Atom" | % respondidas, 1º sinal, 1ª palavra |
| M2 | Conversa pelo chat | 3 mensagens + "para" no meio de uma resposta longa | tempo; cala e segue de pé? (D13) |
| M3 | Ver e reconhecer | de frente, perto e a 2 m | tempo até dizer o nome |
| M4 | Aula | "me dá uma aula de física" → "chega de aula por hoje" | abre, fecha, tempo (D10) |
| M5 | Andar ⚠️ pode | "anda 30 cm", "gira 90 graus" para os dois lados | distância e ângulo medidos × pedidos |
| M6 | Me siga ⚠️ pode | andar pela sala | segue? a que distância? quantas perdas? |

## 1. Conversa e escuta (P1 — é o que mais pesa)

| Item | Estado | Validar |
|---|---|---|
| Ele "não ouve": descarta muita fala | MEDIDO 21/11: 1 resposta em 19 falas; depois do D18: 6 de 17 | M1 com 5 frases: > 80% |
| Palavra de ativação falha ("Ato", "anoato") | MEDIDO 21/11 no log | detector dedicado (openWakeWord) + medir os falsos aceites/recusas |
| Filtros do Whisper jogam fala fora | MEDIDO 21/11 (confiança −1,0) | gravar janelas reais, rotular, calibrar um filtro por vez |
| Resposta lenta com a IA | MEDIDO 20/11: 3–16 s (com a foto pior) | 1ª palavra < 4 s com IA |
| Reflexo imediato (rosto/cabeça antes da IA) | NÃO EXISTE | 1º sinal < 0,5 s |
| Virar para quem falou (2 mics → direção) | NÃO EXISTE | a cabeça vira para o lado certo em 8 de 10 |
| "Para" pelo chat no meio da fala (D13) | corrigido no código 21/11; NÃO VERIFICADO no robô | M2 |
| "Chega de aula" (D10), "Atom, você tem braços?" (D9), acentos (D11), "último dia antes de hoje" (D8) | corrigidos 21/11; NÃO VERIFICADOS no robô | M1/M4 + 1 pergunta cada |
| "para, para, para" falado (D17) | MEDIDO ao vivo 21/11 19:08: aceito | ✔ falta só o aceite do dono |
| Sem IA (cota/internet) ele não faz nada | REGISTRADO 07/08 | caminho local até as ações e a ficha dele |
| Cota do Gemini (500/dia) | REGISTRADO | contar chamadas/dia no log; reserva local |

## 2. Andar e navegar (P1)

| Item | Estado | Validar |
|---|---|---|
| "Andar 30 cm" não termina (o corpo fica executando ~10 s) | MEDIDO 21/11 17:34 | M5: termina e anda a distância ±10% |
| Roda que só arranca com força alta | MEDIDO 21/11 (TEST_WHEEL: uma roda 0 a 40%, gira a 75%) | **software primeiro:** medir o duty mínimo de arranque de cada roda e compensar (feedforward ks / chute de arranque) |
| Encoder contando 0 com a roda girando (de ré) | MEDIDO 21/11, causa NÃO VERIFICADA | repetir o teste com o dono olhando; revisar o TEST_WHEEL e o firmware antes de tudo |
| Giro à esquerda sai menor que o pedido | REGISTRADO 17/11 (90° vira < 30°) | M5 para os dois lados |
| Bússola oscila com o robô parado | MEDIDO 22/11 07:16 (25°) e 21/11 (41°) | calibrar no robô montado; filtro complementar com giroscópio; "parado = rumo parado" |
| Roda travada vira FALHA honesta (D14) | corrigido 21/11; NÃO VERIFICADO no robô | M5: ver "RODA TRAVADA" e a experiência "falhou" quando acontecer |
| Mapa: o slam_toolbox nunca salva; células iguais às de 31/10 | REGISTRADO 14/11 | mapear, salvar, recarregar, localizar |
| Nomear lugares e "vai pra cozinha" | REGISTRADO 12/11 (pedido) | ida até o cômodo nomeado, 3 de 3 |
| Frente cega (parede rasante, objeto abaixo do LiDAR) | REGISTRADO 15/11 | teste com obstáculo baixo |
| O tranco na roda quando o ESP32 reinicia | MEDIDO 21/11 (no restart) | sugestão de hardware, decisão do dono: pull-down de 10k nos IN |

## 3. Ver e reconhecer (P2)

| Item | Estado | Validar |
|---|---|---|
| Reconhecer de frente à noite demora (D7) | REGISTRADO 20/11 (~29 tentativas); agora o log mostra a distância, o tamanho e o brilho | M3; decidir limiar/luz/cadastro pelo número |
| Me siga não está bom | REGISTRADO 17/11 (sintoma a definir com o dono) | M6 |
| Cabeça treme | REGISTRADO 17/11 (suspeita nº 1: a visão "caçando" o rosto) | teste em MANUAL × com visão |
| Câmera DV20 parou de mandar quadros (14/11) | REGISTRADO; hoje ok (23–35 KB) | o autodiagnóstico avisa; observar |

## 4. Energia e estabilidade (P1)

| Item | Estado | Validar |
|---|---|---|
| Notebook caiu por bateria 2x (20/11 21:57, 21/11 19:21) | MEDIDO | avisar no rosto/fala a 20% (o sistema já informa a carga) |
| Bateria do corpo sem medida | REGISTRADO (o divisor não existe) | divisor no ADC1 ou INA226 (decisão do dono) |
| Quedas/travas por dia | depois do D12/D13: 0 quedas em 21/11 18:57–19:21 | 0 por dia num dia de uso |
| Serviços sobem antes de a hora acertar (D20) | MEDIDO 22/11 (Pi em 21/11 19:24 até 07:16:10) | esperar `time-sync.target` (P3, o dono priorizou as funções) |
| Commit de fora entrando sem suíte | MEDIDO 21/11 (`fa26aad`) | toda mudança passa pela suíte nas 2 máquinas |

## 5. Companhia e iniciativa (P2)

| Item | Estado | Validar |
|---|---|---|
| Puxar conversa com motivo e chegar perto | no código (puxar-conversa, chegar-perto); NÃO VERIFICADO no robô | ver uma iniciativa com motivo dito |
| Caras e gestos (A6: "!", "?", tchau) | parcial 20/11; falta o dono confirmar na tela | 3 caras + "!" no tchau + "?" |
| Recado para nome que não existe (#6 preso) | corrigido no branch 12/11; o recado #6 antigo segue no banco | limpar/corrigir o #6 com o dono |
| Desenhos para o Kamal | o código existe; falta a lista de links do dono | dono manda os links |
| Tela que dorme (3 min) | REGISTRADO: a config promete e o autostart impede | a tela dorme sem ninguém e acorda com gente |

## 6. Segurança (P2)

| Item | Estado | Validar |
|---|---|---|
| Webui sem senha: `/desligar` de fora responde | REGISTRADO 10/11 (CSRF fechado) | decidir com o dono: senha só para desligar/configurar |
| Perto de criança (Kamal, 3 anos) | princípio (ISO 13482) | velocidade menor perto de pessoas; teste com o dono |

## 7. Depois do Atom pronto (P3)

- Plataforma modular: registro de eventos, manifesto, HAL, perfil `robo.yaml` (desenho já levantado em 22/11).
- Base de carga.
- Subir o estado atual para o GitHub.

---
**Ordem sugerida:** §0 (medir M1–M4 hoje) → o que a medição mostrar pior em §1 → §2 (M5/M6 com "pode") → §4 energia → o resto.
