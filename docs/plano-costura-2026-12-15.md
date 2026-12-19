# Costura: ligar memória, IA, consciência e fala (15/12/2026)

Pedido do dono: existem muitas ligações soltas entre memória, IA,
consciência e fala. Podemos corrigir? Sim, em fatias, sem reescrever
o robô. O padrão do defeito é um só: **publicar não falha** - módulo
emite evento que ninguém escuta, outro assina tópico que ninguém
publica, e nada quebra; só fica silenciosamente desconectado.

## Mapa de hoje (tools/auditar_barramento.py, 15/12/2026)

Publicados sem consumidor: `behavior.conselho`, `database.ready`,
`memory.recall_executed`, `voice.transcription_ready`.
Assinados sem produtor local: `behavior.pedir_conselho`,
`karaoke.pedir/parar`, `motion.obstacle_front`, `motion.status`,
`vision.object_detected`, `vision.obstaculo_chao`,
`vision.person_detected`.

Leitura honesta: boa parte é **falso positivo de máquina cruzada** -
visão nasce no Notebook e é repassada ao Pi, conselho nasce no Pi e
quem responde é o Notebook, `motion.status` nasce com nome montado.
Fio solto de verdade nesta lista: `karaoke.pedir/parar` (assinados,
ninguém publica; o caminho real é callback do planner) e os quatro
publicados sem consumidor, que são telemetria falando sozinha.

## Os circuitos que faltam fechar (em ordem)

1. **Memória → decisão.** O diário grava falhas e fatos; a conversa e
   a IA estratégica precisam ler de volta antes de decidir. Sem isso
   ele repete o erro que já registrou.
2. **Quem fala → conversa.** Gravar as vozes da família e ligar a
   identificação ao contexto da conversa, para ele saber com quem
   está falando sem depender só do rosto.
3. **Consciência única.** Estado do mundo, impulsos e maestro leem o
   mesmo retrato: quem está em casa, o que aconteceu hoje, o que ele
   estava fazendo. Hoje cada um enxerga um pedaço.
4. **Fala ↔ ação.** Toda promessa falada tem um executor, e toda ação
   relevante vira relato. Promessa sem executor é recusada na fala,
   não descoberta depois.
5. **Uma montagem de produção só.** Serviço e script de conversa
   ligam as mesmas peças; testar um é testar o outro.
6. **Teste de fio solto no CI local.** A auditoria do barramento vira
   teste com lista de exceções justificadas (máquina cruzada); fio
   novo solto derruba a suíte em vez de dormir no código.

Cada fatia: código, teste, GitHub, revisão do dono, teste no Atom.
Nenhuma fatia mexe em segurança de movimento.
