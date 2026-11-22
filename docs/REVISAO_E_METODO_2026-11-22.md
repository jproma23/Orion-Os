# Revisão do meu trabalho e método novo — 22/11/2026

> Pedido do dono: *"revisse seu trabalho e se especializasse... minimizando os
> erros, priorizando os acertos"*. Este arquivo diz, com fato, onde eu errei
> na semana de 15 a 21/11, o que os robôs de companhia de referência fazem, e
> as regras que passam a valer no meu trabalho no ORION.

## 1. O que eu errei (com fato, sem desculpa)

| # | Erro | Fato que prova |
|---|---|---|
| E1 | **Construí em cima de um robô que funcionava, sem proteger a experiência.** | Em 15/11 o dono disse *"o robô está excelente"* (etiqueta `estavel-2026-11-15`). Depois vieram 7 branches (youtube, gestos, autocura, chegar-perto, puxar-conversa, resposta-rapida, revisao), a consolidação e a consciência: dezenas de commits de capacidade nova. No dia da implantação, o robô não correspondeu. |
| E2 | **Chamei de "aprovado" o que só passou no computador.** | Teste verde não é robô bom. O duble de áudio deixava passar a corrida que dava double free (D12/D13). O `test_voice_core.py` inteiro é PULADO no Windows (sem piper). A suíte do Windows travou e foi abandonada. |
| E3 | **Culpei o hardware com uma leitura só.** | "Roda esquerda com defeito" e "microfone ruim" (21/11). O dono viu as duas rodas girarem no mesmo teste. Encoder em 0 com a roda girando é o teste ou o firmware. Frase descartada é o MEU filtro (`log_prob` -1,0). **Revogado.** |
| E4 | **Eu mesmo deixei o robô surdo.** | Em 5 min ele ouviu 19 vezes e respondeu 1: três portões do Whisper, a palavra de ativação exigida e a sessão contada por janelas (fechava em 2 s). Cada filtro foi posto para resolver um caso; juntos, calaram o robô. |
| E5 | **Implantei à noite, com as máquinas fora da tomada.** | 20/11 21:57 e 21/11 19:21: o Notebook descarregou no meio dos testes. 20/11 ~22h: o Pi foi desligado logo depois de um commit, e o git e o journal corromperam. |
| E6 | **Descuido de processo.** | O push para o branch em checkout atualizou o disco do Pi sem suíte. Um commit de outra IA entrou no robô sem suíte. Mensagens longas e muitos "pode?" gastaram o seu tempo e os seus tokens. |

A raiz de quase todos: **medi o código e não medi a experiência**. O critério
do projeto sempre foi o robô fazendo, com número. Eu troquei isso por pytest.

## 2. O que os robôs de referência fazem

| Robô | O que faz bem | Princípio por trás |
|---|---|---|
| **Anki Vector / Cozmo** | Parece vivo o tempo todo; reage ao toque, ao som e ao rosto na hora; funciona sem nuvem, e a nuvem é só para linguagem natural. | Modelo de emoção + motor de comportamentos + animação. Desenhado com animadores e **testado como personagem**, não como software. Reação local; nuvem só onde não dá para ser local. |
| **Living AI EMO** | Mais de 1000 expressões; reage a som, luz, rosto e toque; fica entediado se ignorado; **volta sozinho para a base** com bateria baixa. | IA embarcada (NPU 1,2 TOPS) para o que precisa ser imediato. Humor que muda com o tempo e se vê no rosto. Automanutenção de energia. |
| **KEYi Loona** | Anda pela casa, brinca, reage a gestos, conversa por LLM; volta à cama de carga a 15%. | Poucas capacidades, sempre confiáveis. LLM para conversar, comportamento local para existir. |
| **Amazon Astro** | Patrulha, vigia, câmera em periscópio, base de carga. | Navegação e energia resolvidas antes de qualquer charme. |

E o que a pesquisa de interação humano-robô repete: **o tempo da reação
manda na interação**. Um robô que demora para mostrar que ouviu faz a pessoa
repetir, reformular ou desistir. Foi exatamente o que aconteceu com o Atom em
21/11. Sinais expressivos (olhar, rosto) fazem a pessoa confiar e antecipar o
que ele vai fazer.

## 3. O Atom comparado

**O que ele já tem, e muitos desses robôs não têm:** LiDAR 360°, mapa e Nav2,
reconhecimento de rosto, YOLO, memória de longo prazo, aulas no quadro, recados,
diário, humor que muda o rosto e a voz, IA estratégica, seguir pessoa.

**O que falta, e é o que pesa na experiência:**

| Falta | Medido |
|---|---|
| Reação imediata ("ouvi você") | Entre a fala e o primeiro som: 0,6–1,2 s sem IA e **3–16 s com a IA** (20/11). Nada no rosto ou na cabeça antes disso. |
| Escuta que não descarta gente | 1 resposta para 19 falas ouvidas (21/11, antes do D18) |
| Energia sob controle | O Notebook caiu 2x por bateria; o robô não sabe a própria carga (o divisor não existe) e não avisa |
| Menos camadas | Os filtros da escuta e as travas se empilham; cada um nasceu de um caso |

## 4. Regras do meu trabalho daqui para frente

1. **A base estável é sagrada.** A produção só muda por um pacote pequeno, com etiqueta antes e volta em 1 comando. Nada de 7 branches de uma vez.
2. **Aceite é no robô, com você.** Cada mudança vem com um roteiro curto: o que dizer ou fazer, o que ele tem que fazer, e o número. Passou no pytest = pode ir para o robô. Passou no roteiro = aprovado.
3. **Medir a experiência, não só o código.** Cinco números, medidos pelo log todo dia de uso:
   - tempo até o 1º sinal de que ouviu (meta < 0,5 s);
   - tempo até a 1ª palavra (meta < 2 s local, < 4 s com IA);
   - % de falas dirigidas a ele que viram resposta (meta > 80%);
   - quedas ou travas por dia (meta 0);
   - "fez o que pedi" nos pedidos de ação (meta > 90%).
4. **O software é o primeiro suspeito.** Hardware só depois de duas medições iguais, com você olhando.
5. **Tirar antes de pôr.** Capacidade nova só quando os 5 números baterem. Se um filtro cala o robô, o filtro sai ou é recalibrado com número.
6. **Implantação de dia, na tomada, com tempo**, e `sync` + `fsck` antes de desligar.
7. **Uma IA mexe no robô por vez**, e todo commit, de quem for, passa pela suíte nas duas máquinas antes de rodar.
8. **Falar curto.** Um "pode?" por pacote, e não por passo.

## 5. Os próximos pacotes, na ordem (cada um pequeno e aceito no robô)

1. **Linha de base:** um dia de uso normal com os 5 números saindo do log, sem mudar comportamento nenhum. Sem isso, qualquer "melhorou" é opinião.
2. **Reflexo imediato:** quando ele ouve o nome ou percebe fala dirigida a ele, o rosto e a cabeça reagem antes de a IA responder. É o que o Vector e o EMO fazem e o Atom não faz.
3. **Energia:** ler a bateria do Notebook (o sistema já informa) e avisar no rosto e na fala com 20%, antes de cair. Duas quedas na semana, as duas por isso.
4. **Escuta calibrada com número:** contar no log quantas falas reais cada portão descarta e ajustar com você, um portão por vez.
5. Só então: capacidades novas, uma por vez.

Fontes da seção 2: [Vector — behavior tree](https://randym32.github.io/Anki.Vector.Documentation/software-design/Behavior%20tree.html),
[Vector — character study](https://randym32.github.io/Anki.Vector.Documentation/guides/Vector%20character%20study.html),
[Anki: Cozmo a Vector (Design News)](https://www.designnews.com/testing-measurement/from-cozmo-to-vector-how-anki-designs-robots-with-emotional-intelligence),
[EMO (Hackster)](https://www.hackster.io/news/living-ai-s-emo-pet-uses-1-2-tops-of-neural-compute-performance-to-liven-up-your-desk-cc42a5372c04),
[EMO — funções](https://keyirobot.com/blogs/buying-guide/what-does-emo-the-robot-do-a-full-breakdown-of-its-features-functions),
[Astro (TechHive)](https://www.techhive.com/article/579728/amazon-astro-alexa-on-wheels.html),
[Robôs domésticos 2026](https://the-gadgeteer.com/2026/05/20/home-robots-available-2026/),
[Paradigmas de robôs sociais (arXiv)](https://arxiv.org/html/2407.20556v1),
[ELEGNT: movimento expressivo (arXiv)](https://arxiv.org/html/2501.12493v1).
