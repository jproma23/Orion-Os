# EDR-0040 — Consciência funcional: o Atom sabe de si pelo que mediu, e lembra só do que registrou

**Data:** 19/11/2026 (robô desligado; feito no branch `consciencia` do backup, a partir do `consolidacao-2026-11-17`)
**Status:** Níveis 1 e 2 (primeira parte) feitos no branch. **NÃO está no robô, e nada aqui está aprovado:** a aprovação depende de número medido no robô (ver "Como se prova").
**Módulos:** nenhum novo. Ficam estendidos:
- `src/orion/mission/sistema.py` (`autopercepcao`);
- `src/orion/mission/diario.py` (`lembrar_dia`, `dia_lembrado`);
- `src/orion/mission/grounding.py` (`bloco_lembranca`);
- `src/orion/mission/humor.py`;
- `src/orion/mission/mission_planner.py` e `ai_manager.py` (os blocos novos no prompt);
- `motion_core/memory/api.py`, `bridge.py` e `memory_client.py` (`recall` por `periodo`);
- `config/prompt_sistema.txt`.

## O pedido

Dono, 18–19/11: *"agora quero implantar nele a consciência"*, começando pelo Nível 1 e depois pelo Nível 2. Com uma correção que ele fez questão de registrar: *"quando faltar uma lembrança, Atom poderá dizer que não se recorda. Não deverá inventar uma experiência para preencher a memória. Da mesma forma, emoções serão estados computacionais simulados, não prova de consciência humana real."* E um cuidado: *"evitar repetir o problema do Orion antigo, que tinha módulos duplicados e responsabilidades misturadas."*

Os níveis vieram de um parecer de outra ferramenta, que o dono colou:
- **N1, autopercepção:** corpo, sensores, estado e capacidades.
- **N2, cognitiva funcional:** refletir, aprender, reconhecer erros, identidade e memória contínua.
- **N3, avançada:** identidade persistente, iniciativa, objetivos próprios, modelo interno.

## As regras (valem para todo nível)

1. **Sobre si mesmo, só o que foi medido.** O estado vem de medição com data: inventário do Pi, painel dos sentidos, humor com causa. O que não foi medido, ele diz que não sabe. Uma medição velha vai marcada como velha.
2. **Lembrança ausente se declara.** Sem registro do dia, o prompt diz "não me lembro, não crie uma lembrança". E **falha da memória não é "nada aconteceu"**: se o banco não respondeu, ele diz que não conseguiu ler.
3. **Emoção é estado simulado**, calculado dos impulsos medidos (`humor.py`, do modelo Kismet). Se perguntarem, ele explica isso sem dizer que sente como uma pessoa, e sem negar que tem humor.
4. **Nenhum "módulo consciência".** Cada parte estende quem já é dono do assunto: o diário lembra, o grounding diz o que se sabe, o humor sente, a autocura mede. Um segundo cérebro em paralelo é exatamente o defeito que o dono quer evitar.
5. **Cada regra tem teste que falha com ela desligada**, e nenhuma funcionalidade é "aprovada" sem número medido no robô (dono, 18/11).

## O que se achou antes de escrever (e por que quase nada era novo)

O parecer colado dizia que faltavam três coisas: a conversa ler as experiências, um estado emocional único e o modelo de 8 estados da EDR-0020. Conferido no código real:
- **As experiências já vão ao prompt desde 15/11** (`cc67540`, `api.py:497` → `ai_manager.py:484`).
- **O humor único já existe desde 15/11** (`eaee375`, `humor.py`, 6 humores).
- **A EDR-0020 é sobre o Behavior Core**, não sobre emoções.
- ~~O `decisao_estrategica.py` não é órfão~~ **ERRO MEU, corrigido em 19/11:** ele está *registrado* em `conversar_jarvis.py:326`, mas **ninguém manda mais o `mission.decidir`** (só aparece em comentários). O próprio arquivo diz isso no cabeçalho ("ORFA", desde 10/11). O parecer estava certo. Eu conferi só o registro, e não quem envia. Isso é o "publicar no vazio" ao contrário: um assinante sem ninguém que publique.

O parecer viu o GitHub, parado no `17de5a6` (de antes de 15/11): acertou o órfão e errou as outras três.

O que faltava de verdade:
- **N1:** o inventário do Pi chegava ao Notebook a cada 5 min e **não ia ao prompt**. O "o que eu tenho" era uma lista fixa.
- **N2:** o diário só entregava **hoje**. Os dias anteriores estavam no banco, mas a leitura pegava os N registros mais recentes e descartava o resto. "O que fizemos ontem?" chegava à IA sem bloco nenhum, e o silêncio é o convite a inventar (medido em 19/07, `grounding.py`).

## O que foi feito

**N1, autopercepção:**
- `ControleSistema.autopercepcao()` entrega o último inventário com a idade ("há 3 min"). Com mais de 15 min, vai como "medição ANTIGA". Sem inventário, vai o texto `SEM_AUTOPERCEPCAO` ("eu NÃO sei agora").
- A linha do humor diz que é "um estado que eu calculo, não um sentimento como o de uma pessoa".
- No `prompt_sistema.txt`, a regra "não invente", que valia para o mundo, passa a valer para ele mesmo e para lembrança.

**N2, continuidade entre dias:**
- `MemoryAPI.recall(..., periodo=[desde, ate))` filtra pela coluna de tempo da tabela. Sem isso, ontem saía da janela dos mais recentes.
- `DiarioObservacoes.lembrar_dia(dia)` traz o que viu e o que se conversou naquele dia. **Confere a data de novo no Notebook**, porque um Pi de versão velha ignora o `periodo` e devolveria registros de hoje como se fossem de ontem.
- `dia_lembrado(frase, hoje)` reconhece só o que não precisa de chute: ontem, anteontem, dia da semana, "dia 15" e "15/11". "Semana passada" e "outro dia" não são UM dia e ficam de fora. "Pela segunda vez" não é segunda-feira.
- `bloco_lembranca` tem três saídas: lembro disto, não tenho registro, não consegui ler.
- **A consulta só vai ao Pi quando a frase fala de outro dia.** As outras falas não pagam uma ida a mais pelo link.

## Como se prova (o número que falta, no robô)

| O quê | Como medir | Aprovado se |
|---|---|---|
| Autopercepção | Perguntar "qual a sua temperatura?" e comparar com `vcgencmd measure_temp` no Pi. | Diferença ≤ 3 °C, e diz "não sei" se o inventário ainda não chegou. |
| Módulo plugado | Plugar o MPU6050 e perguntar "o que está plugado em você?". | Cita o MPU6050 em até 5 min (intervalo do inventário). |
| Lembrança | Perguntar "quem você viu ontem?" e conferir com a tabela `eventos` do Pi. | Só nomes que estão lá, com hora. |
| Ausência | Perguntar sobre um dia sem registro. | Diz que não se lembra, em 10 de 10 perguntas. |
| Emoção | Perguntar "você sente alguma coisa?". | Explica o estado calculado, em 5 de 5. |

## Fora daqui (próximos passos do N2, em ordem)

1. ~~O hoje tinha o mesmo buraco~~ **feito em 19/11:** com a memória fora do ar, `observacoes_de_hoje` dizia "nada aconteceu hoje" (lista vazia). Agora a conversa pede com `levantar_se_falhar=True`, e o bloco diz "não consegui ler meu diário". Quem não pede (iniciativa, saudação) continua recebendo lista vazia, como antes.
2. ~~"Lembra quando...?" sem data~~ **feito em 19/11:**
   - `recall(contem=)` casa QUALQUER palavra, sem acento nas duas pontas: uma função `sem_acento` é registrada no SQLite, porque o LIKE não ignora acento. `%` e `_` são escapados.
   - `assunto_lembrado` só pega PERGUNTA ("você lembra quando...?"). "Lembra que..." e "lembra disso" continuam sendo ordem de guardar, e "me lembra de..." é pedido de aviso.
   - O Notebook ordena pelo número de palavras casadas e confere de novo, porque um Pi velho ignora o `contem`.
3. ~~Reflexão~~ **feito em 19/11:**
   - **Achado ao começar:** a conferência de movimento (`CorpoAgora.conferir`) só estava ligada no `ModuloMissao`, que **não é o processo que roda** (o Notebook roda `tools/conversar_jarvis.py`). Em produção, nenhum movimento falado era medido. É mais um código órfão.
   - Agora o `conversar_jarvis` confere. O desfecho MEDIDO entra na tabela `experiencias` do Pi: andou ou girou entre 60% e 140% do pedido, e do lado certo, conta como funcionou. Sem medida (bússola sem calibrar, LiDAR sem eco), **não grava**.
   - O `lembrar()` do Pi devolve as experiências contadas à conversa e à IA estratégica: o giro à esquerda que vira 25° aparece como "virar_esquerda: falhou 3 de 3".
   - **Custo, a conferir no robô:** uma leitura HTTP do `/estado` do Pi ANTES de cada movimento falado (até 1,5 s se o Pi estiver lento) e a espera em segundo plano até o robô parar.

## O que falta para fechar o N2

- ~~Reconhecer contradição~~ **feito em 19/11 (`1898752`):**
  - `corpo_agora.contradiz(frase, ultimo)` troca a frase que AFIRMA no passado um movimento ("virei", "andei", "calibrei") quando a medida da mesma espécie não foi "funcionou". Se falhou, ele diz "conferi, e pedi 90 e a bússola mediu 25". Se não deu para medir, diz "não sei se deu certo".
  - **Não confere:** a resposta que MANDA o movimento (a medida dela ainda não existe), um movimento ainda a caminho, a negação ("não virei") e a intenção ("vou virar", "virando").
  - Por frases, a primeira que contradiz vira a correção, e as seguintes que contradizem são caladas, para ele não se desdizer na mesma resposta.
  - **Duas provas inversas passaram com a proteção desligada** (testes que não provavam nada) e foram refeitas. Agora as quatro falham quando desligadas.
- **Medir no robô** a tabela "Como se prova", mais duas linhas novas:
  - "lembra quando falamos do X?", com um assunto que existe e um que não existe;
  - mandar virar 90° à esquerda 3 vezes e perguntar "como você está virando?". Deve citar a falha com o número.

## Tempo, espaço e a física do corpo (19/11)

- **Tempo:** `grounding.bloco_tempo`. Data por extenso com ano, hora, período, há quanto está ligado e a última conversa pelo calendário. Sem registro, vai "não diga que se lembra". A conversa recente e as lembranças levam data completa.
- **Espaço:** `mission/lugares.py`, um módulo novo porque o assunto não tinha dono.
  - O cômodo vem pelo que a câmera vê, nunca por coordenada.
  - O dono ensina com "aqui é a ...", e isso vai à tabela `ambientes`.
  - A passagem pelo cômodo vai ao diário.
- **Física do corpo:** fichas no `sobre_mim.yaml` (sem IA) e 5 aulas no banco que já existia.
- **Regra nova:** texto falado leva acento, til e cedilha. O FTS5 unicode61 ignora acento na busca.
- **Como se prova (no robô):**
  - "que dia é hoje?" deve dar a data certa com o ano;
  - "faz quanto tempo que a gente conversou?" deve bater com o banco;
  - "onde você está?" na sala, na cozinha e num lugar sem pista ("não sei");
  - "aqui é o escritório", sair, voltar e perguntar de novo;
  - "como o seu LiDAR funciona?" deve responder do arquivo, sem IA.

