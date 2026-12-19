# Auditoria multiagente estilo ECC (15/12/2026)

Quatro frentes em paralelo com o checklist ECC adaptado: correção,
segurança, fio solto, promessa sem executor, teste faltando.
Somente leitura na auditoria; correções abaixo já aplicadas.

## Corrigido nesta rodada
- Laços que morriam calados: visão, voz e descanso de tela agora
  capturam exceção, logam e continuam.
- Retenção de fotos da sentinela: default 200 no código (era 0).
- WebUI: /log e /api/conversas agora exigem o mesmo acesso dos
  comandos quando a senha estiver ligada.

## Achados que ficam, por ordem de ataque
1. Movimento: frente cega fura a folga com bloquear=false; desvio
   gira sem conferir raio de varredura; patrulha presa em desviar;
   giro de calibração sem prazo duro; teto de 30% só no Python,
   firmware aceita 100%.
2. Missão/IA: cota furável por reconsiderar sem teto; Atender mata
   a patrulha em vez de pausar; AcompanharPessoa 45 acima da IA 40
   (decisão do dono); silêncio/bateria só impulso; histórico único
   para todas as pessoas.
3. Visão/voz/tela: vigia do chão e karaokê ainda podem morrer sem
   registro; processo do tocador pode ficar órfão.
4. Infra: WebUI sem senha por padrão (decisão do dono); dependências
   sem versão/lockfile; validação de config cobre 10 campos; 25
   chaves mortas; sem CI no remoto (permissão de workflows).

## Limpo verificado
Nenhum órfão novo além das exceções justificadas; promessa sem
executor com guarda; nenhum segredo literal; SQL da memória valida
schema; senha com compare_digest e cookie httponly.
