# Plano: inteligência, memória, aprendizado, internet e expressão

**Data:** 2026-11-15 · **Ponto de partida:** etiqueta `estavel-2026-11-15` (`17de5a6`),
o estado que o dono aprovou ("o robô está excelente").
**Escrito com as máquinas desligadas**, a partir do backup do Windows. Todo
número marcado *(medir)* ainda não foi medido e tem que ser medido na Fase 0
antes de virar decisão.

Pedido do dono, nas palavras dele: *"precisamos de algumas coisas: inteligência,
memória e aprendizado"*, *"o robô precisa fazer buscas na internet também"*,
*"precisa interagir com o meio em que está de forma emotiva, expressiva,
falando e tudo"*.

---

## Situação (15/11, noite): feito no branch, NADA no robô ainda

| Fase | Situação | Commit |
|---|---|---|
| Personalidade (Jarvis original) | feita | `bc17cef` |
| 0 Proteger e medir | **falta**: precisa das máquinas ligadas | — |
| 1 Uma porta | feita: `MemoryAPI.lembrar()` + `bloco_experiencias()` | `cc67540` |
| 2 Ligar nos três + paralelo | feita para conversa e IA estratégica; o "me siga" continua com os episódios (ele precisa deles, não da contagem) | `cc67540` |
| 3 Fechar o ciclo | feita **pela assinatura**: falha nova muda a situação, e o cache pergunta de novo. A coluna `decisao` **não** foi criada | `eb1ae46` |
| 4 Lições | **absorvida pela Fase 1**: a contagem com o último motivo de falha e de acerto já É a lição por regra; uma tabela a mais repetiria o número | — |
| 5 Internet | feita (clima, notícias, Tavily opcional), conferida ao vivo | `cd29a27` |
| 6 Humor e expressão | feita: rosto, voz e tom. **Falta:** gesto de cabeça (os dois donos do pan/tilt) | `eaee375` |
| 7 Provar | falta: depende da Fase 0 | — |

**Conferir no deploy:** `motion.status` não é repassado ao Notebook, então o
susto do rosto (agora escutando esse tópico) pode continuar mudo. Ver o
journal de 15/11 (noite).

## 0. As três regras deste plano

1. **Nenhuma camada nova por cima.** O robô já tem quase todas as peças
   (tabela abaixo). O trabalho é **ligar** e **juntar**, e cada fase remove o
   caminho velho que ela substitui ([[feedback-orion-nao-empilhar-camadas]]).
2. **Nada é ✅ sem número.** Cada fase tem uma medida de antes e de depois.
3. **Proteger o que funciona.** Cada fase é um commit separado, com teste e
   journal. A suíte roda nas duas máquinas, **com o robô fora do ar**. O deploy
   vai por `git fetch` + `merge`, e para voltar atrás basta voltar à etiqueta.

---

## 1. O que já existe (conferido no código em 15/11)

| Papel | Peça | Onde | Estado |
|---|---|---|---|
| Orquestrador | `BehaviorCore`, o maestro: prioridade 10 a 100 | `motion_core/behavior/behavior_core.py` | funciona |
| Vontade própria | `impulsos.py`: solidão, tédio, curiosidade, proteção | `motion_core/behavior/` | ligado em 15/11 |
| Decisão da IA | `IaEstrategica` (a cada 600 s) | `comportamentos.py:367` | funciona; o GOAP está desligado |
| Porta do banco | `MemoryAPI` | `motion_core/memory/api.py` | funciona |
| Fatos das pessoas | `ExtratorFatos` → `conhecimento` | Notebook | escreve pouco e raso |
| Experiências | `experiencias.py` → tabela `experiencias` | Pi | grava |
| Saber / aulas | `saber.py` + `saber_fts` (FTS5) | Pi | funciona |
| Não reperguntar | `memoria_decisoes.py` (24 h) | Pi | funciona |
| Memória do projeto | `mission_memory` + `mission_brain` | tools/ | de bancada |
| Internet | `internet.py`: Wikipédia com procedência | Notebook | funciona, só Wikipédia |
| Rosto | `rosto_estado.py`: 8 expressões | Notebook | reage a eventos |
| Estados | voz (7), navegação (6), maestro | vários | separados |

## 2. Os furos (o que de fato falta)

1. **Quem decide não lê as experiências.** Só o "me siga" consulta
   (`navigation_core.py:1796`). A conversa e a `IaEstrategica` não consultam.
   O "avançar falhou" já se repetiu 17 vezes.
2. **A experiência não sabe quem decidiu.** A tabela tem `situacao`, `resultado`
   e `contexto`, mas não tem a decisão que causou o resultado. Então não dá para
   dizer "essa escolha deu errado".
3. **O cache de decisões aprende a PERGUNTA, não o RESULTADO.** O
   `memoria_decisoes` guarda a resposta por 24 h. Se ela levou a uma falha, o
   robô repete a mesma falha por 24 h. É o furo de aprendizado mais sério.
4. **Ninguém tira lição.** Existem 17 falhas iguais, e não existe uma frase
   "quando X, não faça Y; Z funcionou".
5. **A emoção é só um piscar de olhos.** O rosto reage ao evento por 1 a 3 s,
   e os impulsos (solidão, tédio) **não chegam ao rosto, à voz nem às
   palavras**. Por dentro o robô "sente", por fora não mostra.
6. **A internet é só a Wikipédia.** Ela não responde clima, notícia nem nada
   que não seja verbete.

---

## 3. A pesquisa: o que funciona sem GPU e o que não serve

O que existe de mais forte para "aprender" **sem treinar um modelo** são
técnicas que guardam a experiência em texto e a devolvem ao modelo na hora
certa. Todas cabem no hardware atual:

| Técnica | O que faz | Como entra no ORION |
|---|---|---|
| **Generative Agents** (Park et al., 2023) | A memória ganha nota por **recência + importância + relevância**, e de tempos em tempos o agente **reflete**: resume muitas memórias numa conclusão | A ordem do `lembrar()` (Fase 1) e as lições (Fase 4) |
| **Reflexion** (Shinn et al., 2023) | Depois de falhar, a lição é escrita **em texto** e lida na tentativa seguinte. É "reforço" sem mudar o modelo | Lição por situação que falhou (Fase 4) |
| **ExpeL** (Zhao et al., 2023) | Compara sucessos com falhas e extrai **regras** reutilizáveis | Regra "quando X, Z funcionou" com contagem (Fase 4) |
| **Voyager** (Wang et al., 2023) | O que deu certo vira uma **habilidade guardada** | A tabela `procedimentos` já existe no `saber.py` |
| **Kismet** (Breazeal, MIT) e modelo **PAD** | A emoção é um estado que **sobe com o evento e decai com o tempo**, e governa rosto, voz e postura juntos | O humor (Fase 6) |

**O que NÃO serve, e por quê (já decidido antes, continua valendo):**

- **Treinar ou fazer LoRA num modelo local:** o dono cancelou em 06/08 ("o pc
  não aguenta"), e o Ollama travou o Notebook em 05/08.
- **Banco vetorial (Chroma, Qdrant):** foi feito para milhões de documentos, e
  aqui são centenas. O FTS5 já está no mesmo arquivo. Se um dia não bastar, o
  `sqlite-vec` entra no mesmo banco.
- **Aprendizado por reforço que treina pesos:** precisa de milhares de
  tentativas, e o robô tem dezenas por dia, sem simulador.
- **Busca do Google pelo Gemini ("grounding"):** **não existe no plano
  gratuito**. Só os planos pagos têm, com 5.000 buscas por mês nos modelos
  Gemini 3 e US$ 14 por 1.000 depois disso.

---

## 4. As fases

### Fase 0: proteger e medir (máquinas ligadas, sem mudar código)

- Copiar o `orion.db` com `sqlite3 .backup` (seguro com o robô no ar), a pasta
  `~/orion-jarvis` do Notebook e as configurações locais para o backup.
- Criar a etiqueta `estavel-2026-11-15` também no Pi e no Notebook.
- **Medir a linha de base** *(medir)*:
  - experiências por `situacao` × `resultado`
  - **taxa de repetição**: depois de uma falha, quantas vezes a mesma
    situação falha de novo em 1 h
  - linhas em `conhecimento` e em `procedimentos`
  - chamadas à IA por dia, e quantas decisões vieram do cache
  - tempo de cada passo da resposta (ouvir, memória, IA, voz)

### Fase 1: uma porta só para lembrar

Criar **`MemoryAPI.lembrar(situacao, pessoa_id=None, texto=None, limite=3)`**.
Ela devolve, num pacote só:

- as experiências parecidas, com contagem ("falhou 17 de 20 vezes")
- as lições daquela situação (Fase 4; vazio até lá)
- os fatos da pessoa
- o saber que serve para o caso (o `saber_buscar` que já existe)

A ordem segue a de Generative Agents: o mais recente e o que mais se repete
vêm primeiro, cortado em **3 linhas no máximo**, porque cada linha gasta
cota e tempo.

**Removido:** a consulta própria do "me siga" (`experiencias_recentes`) passa a
usar o `lembrar()`.
**Testes:** banco temporário injetado. **Nenhum teste grava em
`/mnt/ssd`** (lição de 07/08).

### Fase 2: ligar a porta nos três que decidem

| Quem decide | Como recebe |
|---|---|
| `IaEstrategica` (Pi) | chamada direta, no mesmo processo |
| Conversa (Notebook) | **junto** com o `memory.context` que já é chamado, sem uma ida a mais ao Pi |
| "Me siga" | já recebe pela Fase 1 |

**Junto com isto:** as 5 consultas que a conversa faz ao Pi uma de cada vez
(`mission_planner.py:700-790`) passam a ser feitas **ao mesmo tempo**. Assim a
memória nova não deixa a resposta mais lenta.
**Conferir que não ficou órfão:** fazer `grep` de quem chama o `lembrar` fora
dos testes e ver no log real que o bloco chega ao prompt.

### Fase 3: fechar o ciclo (decidiu → aconteceu → anotou)

- Coluna nova em `experiencias`: `decisao` (texto: quem decidiu e o quê, por
  exemplo `ia:explorar`, `impulso:olhar_em_volta`, `cache:observar`,
  `pessoa:me_siga`). É um `ALTER TABLE ... DEFAULT ''`, e as linhas antigas
  continuam valendo.
- **O cache aprende o RESULTADO:** se a decisão guardada no
  `memoria_decisoes` levou a uma falha, chamar `esquecer(chave)`. Na vez
  seguinte o robô pergunta de novo, levando a falha junto no contexto.

### Fase 4: tirar lições (Reflexion + ExpeL)

- Quando a mesma situação falha **3 vezes ou mais**, nasce uma **lição** em
  `procedimentos`, com contagem e data: "avançar com obstáculo a menos de
  20 cm: falhou 17 de 20; girar à direita funcionou 3 de 3".
- A primeira versão é **por regra, sem IA** (zero cota). Uma frase melhor
  escrita pela IA fica para depois, numa chamada só por lição, guardada.
- **A lição mostra sempre o número e a data**, nunca opinião. Se faz 7 dias
  que ela não ganha evidência nova, ela expira. Memória errada não pode virar
  certeza.

### Fase 5: internet além da Wikipédia

Um roteador dentro do `internet.py` que já existe, com a mesma regra de
**procedência colada**:

| Pergunta | Fonte | Chave? | Custo |
|---|---|---|---|
| "o que é X" | Wikipédia (já existe) | não | grátis |
| clima, chuva | Open-Meteo | não | grátis |
| notícias | RSS (G1, Agência Brasil) | não | grátis |
| qualquer outra | **Tavily** (1.000 créditos/mês grátis) ou Brave (US$ 5/mês de crédito) | sim | grátis até o limite |

- Contador mensal no banco. O robô para de usar a busca paga **antes** do
  limite e diz por quê.
- A chave vai no `config/secrets.env`, **e nunca é colada no chat**.
- O resultado entra na memória como `conhecimento` com a URL e a data, para
  ele não buscar a mesma coisa duas vezes.

### Fase 6: humor e expressão (rosto, voz, palavras e corpo)

O **humor** é um estado só, que sobe com o evento e decai com o tempo
(modelo PAD do Kismet). Ele também é a **máquina de estados legível** que o
dono pediu: "estou animado porque o Kamal chegou".

- **De onde vem:** dos impulsos (solidão, tédio, curiosidade, proteção) e dos
  eventos (pessoa reconhecida, susto, falha, elogio). **Toda emoção tem uma
  causa registrada.** Emoção sem causa observada não entra.
- **Para onde vai, pelo mesmo número:**
  - **rosto:** a expressão fica enquanto o humor durar, e não só 3 s
  - **voz:** a velocidade e o ritmo do Piper mudam (`length_scale`,
    `noise_scale`): mais rápido animado, mais lento sonolento
  - **palavras:** uma linha no prompt, "você está curioso porque...". **Essa
    linha substitui** o bloco "o que eu estou sentindo" que já vai para a IA
    estratégica, e não fica somada a ele
  - **corpo:** um gesto de cabeça no pan/tilt (inclinar quando curioso, baixar
    quando triste), **respeitando** [[feedback-orion-cabeca-segurar]] e os dois
    donos do pan/tilt ([[project-orion-pantilt-dois-donos]])
- **Limite:** agir e mostrar pode; **narrar o que sente sem ninguém perguntar
  não** ([[feedback-orion-agir-sem-pedir]], [[project-orion-narracao-nao-pedida]]).
- **Proposta do dono ainda em aberto, que entra aqui:** guardar o que ele viu
  (a infiltração, com a foto e a data) e voltar para conferir depois da chuva.

### Fase 7: provar (o número para a banca)

| Medida | Antes (Fase 0) | Meta |
|---|---|---|
| repetição da mesma falha em 1 h | *(medir)* | cair pela metade |
| decisões que usaram memória | 0 fora do "me siga" | todas |
| chamadas à IA por dia | *(medir)* | não subir |
| tempo do `lembrar()` | n/a | < 50 ms |
| tempo até a primeira frase | *(medir)* | não piorar |
| humor sem causa registrada | n/a | 0 |

---

## 5. Ordem e tamanho

| Fase | Esforço | Mexe no comportamento? |
|---|---|---|
| 0 Proteger e medir | 1 sessão curta | não |
| 1 Uma porta | 1 sessão | não (só o "me siga" troca de caminho) |
| 2 Ligar nos três + paralelo | 1 sessão | sim: a IA passa a ver experiências |
| 3 Fechar o ciclo | meia sessão | sim: o cache esquece o que falhou |
| 4 Lições | 1 sessão | sim |
| 5 Internet | 1 sessão (+ a chave do Tavily pelo dono) | sim |
| 6 Humor e expressão | 2 sessões | sim, é a mais visível |
| 7 Provar | contínuo | não |

Cada fase: commit → suíte nas duas máquinas (robô fora do ar) → deploy por
git → conversa de teste em linguagem natural ([[feedback-orion-testar-via-comando-natural]])
→ journal com o número.

## 6. Riscos e como cada um é barrado

| Risco | Barreira |
|---|---|
| A resposta fica mais lenta | uma ida só ao Pi, consultas em paralelo, até 3 linhas, medir antes e depois |
| Gastar a cota do Gemini | as lições saem por regra; nenhuma chamada nova por turno |
| Memória errada dita com certeza | sempre com número e data; a lição expira |
| Código órfão / publicar no vazio | `grep` de quem chama + conferir no log real |
| Prompt empilhado | cada bloco novo substitui um velho, apontado nesta lista |
| Teste gravando no banco de produção | o banco é injetado, nunca o padrão |
| Estragar o estado bom | uma fase por commit; voltar à etiqueta `estavel-2026-11-15` |

## Referências

- Park et al., *Generative Agents: Interactive Simulacra of Human Behavior*, 2023
- Shinn et al., *Reflexion: Language Agents with Verbal Reinforcement Learning*, 2023
- Zhao et al., *ExpeL: LLM Agents Are Experiential Learners*, 2023
- Wang et al., *Voyager: An Open-Ended Embodied Agent with LLMs*, 2023
- Breazeal, *Designing Sociable Robots* (Kismet), MIT Press, 2002
- Busca do Google pelo Gemini: [preços oficiais](https://ai.google.dev/gemini-api/docs/pricing),
  [5.000 buscas por mês](https://discuss.ai.google.dev/t/grounding-with-google-search-5-000-free-prompts-month-is-the-quota-scoped-per-project-or-per-billing-account/134866)
- Busca para agentes: [comparação de 2026](https://parallel.ai/articles/best-free-web-search-api.md),
  [Tavily x Brave](https://dev.to/build996/tavily-vs-brave-vs-exa-free-search-apis-for-ai-agents-59m1)
