# EDR-0039 — Autocura: ele se conhece, reconhece o que plugam, se conserta e se melhora, sempre com volta

**Data:** 17/11/2026 (robô desligado; feito no branch `autocura` do backup)
**Status:** **Refeito depois da revisão independente de 17/11. NÃO está no robô.** Falta: rodar no Pi, instalar o guarda e o timer (abaixo), `pip install smbus2`, ligar o I2C.
**Módulos:** `src/orion/autocura/` (inventario, dispositivos, mapa, medico, oficina, servico), `tools/guarda_autocura.py`, `tools/autocura.py`, `deploy/systemd/`, `motion_core/__main__.py`, `src/orion/mission/sistema.py`, `ai_manager.py` (`completar`), catálogo de ações faladas, `config/orion.yaml` (`autocura`).

## O pedido

Dono, 17/11: *"vamos fazer auto cura, ele mesmo poderá mexer em seus códigos para atualizar seus sistemas; para isso ele precisa entender todos os sistemas internos dele"*, *"quero colocar um módulo nele tipo um MPU6050 e pedir para ele reconhecer e configurar e ele sozinho fazer"*, *"ou um dispositivo USB"*, *"quero lhe dar poderes sobre seus sistemas"*, *"o robô precisa conhecer todos seus códigos e tudo que ele é capaz de fazer... ele precisa se melhorar"* e *"corrija tudo, inclusive auto atualização de pequenos bugs"*.

## A decisão: o poder em degraus, cada um com volta

| Degrau | O que ele faz sozinho | O que precisa de gente |
|---|---|---|
| 1. Se conhecer (`inventario.py`, `mapa.py`) | a foto dos sistemas tirada do Linux (código, serviços, USB, I2C, seriais, câmeras, temperatura, memória, disco, leitura dos sensores ligados) e o **mapa de si**: cada módulo e o que ele diz ser, e tudo o que ele sabe fazer (ações faladas, ações da IA, comportamentos), lido do próprio código com `ast` | nada |
| 2. Reconhecer módulos (`dispositivos.py`) | varre I2C e USB a cada 10 s; identifica pelo **registro de identidade** do chip; liga sozinho **só o que é só leitura, tem driver e teve a identidade conferida** (hoje: MPU6050) | qualquer coisa que mexa no mundo, ou que ele não conhece |
| 3a. Se consertar (`medico.py`, `oficina.py`) | lê tracebacks do próprio código, pede um diff à IA (com o mapa do código), testa numa cópia; **bug pequeno aplica sozinho, com o robô parado** | conserto que não é pequeno: `tools/autocura.py aprovar <id>`, no Pi |
| 3b. Se melhorar | a experiência que falha ≥ 5 vezes (do banco) vira pedido de melhoria, com o código que a decide; testada igual | **toda** melhoria: `tools/autocura.py aprovar <id>` |

**Bug pequeno** = um arquivo, até 15 linhas, tipo "conserto" (não melhoria), sem mexer em teste e **só dentro de** `src/orion/ensino/`, `src/orion/display/` e `src/orion/mission/`, menos o planejador, os gatilhos, o catálogo de ações, a mídia, a ponta da autocura e o tocador (`PEQUENO_SO_EM` e `NUNCA_SOZINHO` em `oficina.py`). Até 18/11 era uma lista do que **não** podia, e ela esqueceu o LiDAR, a webui e o desligamento (revisão B1): lista do que pode não envelhece com pasta nova. "Parado" = navegação em HOLD **e** nenhum comando de rodas repassado ao corpo no último minuto (B2). E só aplica com o guarda **instalado** no systemd, não só carregado (B3). Liga/desliga em `autocura.aplicar_pequenos_sozinho` (padrão: ligado, a pedido do dono).

## A revisão independente de 17/11 e o que mudou

A primeira versão foi revisada por um agente independente. Ele achou falhas reais, conferidas no código. Todas viraram testes que reproduzem o defeito, conferidos falhando com a trava desligada:

| # | O que estava errado | Como ficou |
|---|---|---|
| A1 | A portaria só lia as linhas `+++` do diff: prefixo diferente de `b/`, renome, apagar arquivo e `pytest.mark.skip` passavam (testado com o `git apply` real) | O diff é lido **pelo git** (`git apply --numstat --summary`). Renome, remoção e mudança de permissão são recusados; linha de teste removida também; teste novo com skip/xfail também; e os testes rodam **antes e depois**: passar menos ou pular mais = recusado (pega o skip disfarçado). A contagem procura o resumo do pytest de baixo para cima (a "última linha" podia ser um aviso, e a trava nunca disparava: achado pelo próprio teste) |
| A2 | O guarda importava o robô: se o conserto quebrasse `src/orion/__init__.py`, o guarda morria junto e o serviço reiniciava para sempre | O guarda é **um arquivo só**, `tools/guarda_autocura.py`, só biblioteca padrão, rodando com o **python do sistema** (não o da `.venv`). `src/orion/__init__.py` virou protegido. Testado com o pacote do robô quebrado de verdade |
| A3 | Processo que sobe e trava nunca se observa: ficava com o código ruim | **Prazo de fora:** timer do systemd a cada 5 min; observação há mais de 15 min sem confirmar = volta e reinicia |
| A4 | "Tenta se consertar" rodava dentro do despacho do barramento: até 12 min com o Motion Core surdo e cego | Consertar e melhorar rodam em **tarefa própria**, um de cada vez |
| A5 | O código da IA roda nos testes antes de qualquer aprovação | Continua rodando (é o teste). Agora **sem rede** quando o Linux deixa (`unshare -rn`), **sem as chaves** no ambiente (só no processo do teste) e com HOME temporário. **Risco que sobra:** o código roda com o usuário do robô e enxerga os arquivos dele |
| A6 | A aprovação era "o criador foi visto na câmera no último minuto": o Kamal falando, o chat da webui (sem senha), a própria IA e um joinha aprovavam | **Nada aprova pela conversa.** As ações faladas de aplicar/descartar e o tópico `sistema.aplicar_conserto` saíram. Só `tools/autocura.py aprovar <id>`, no Pi, por SSH, ou a regra do bug pequeno |
| A7 | Aplicava "a pronta mais recente", não a anunciada | Aprova e aplica **pelo id** |
| A8 | Qualquer traceback no log desfazia um conserto bom | Só conta traceback que passe pelos **arquivos mexidos** |
| A9 | Reiniciava na hora, mesmo andando | Só aplica com a navegação em **HOLD** |
| A10 | O MPU6050 publicava `sensor.imu` a 1 Hz sem ninguém escutar; um teste mexia nos dados reais | A leitura vai para o **inventário**; o teste do guarda usa pasta temporária |

## O que fica de fora (por enquanto)

- **Consertar o código do Notebook** (voz, visão, conversa): o médico lê o log do Pi e a oficina trabalha no repositório do Pi.
- **Módulos que mexem no mundo** (motor, relé, servo): só aviso.
- **I2C do ESP32** (a bússola mora lá): o firmware não tem comando de varredura.
- **Qualidade do conserto**: escrito pelo modelo da conversa (Gemini flash-lite). A trava é a oficina — diff ruim falha no teste e não fica pronto.

## Instalar no Pi

    cd ~/orion-os && .venv/bin/pip install smbus2
    sudo raspi-config nonint do_i2c 0
    mkdir -p ~/.config/systemd/user/orion-motion.service.d
    cp deploy/systemd/orion-motion.service.d/autocura.conf ~/.config/systemd/user/orion-motion.service.d/
    cp deploy/systemd/orion-autocura-guarda.service deploy/systemd/orion-autocura-guarda.timer ~/.config/systemd/user/
    systemctl --user daemon-reload
    systemctl --user enable --now orion-autocura-guarda.timer
    systemctl --user restart orion-motion

Aprovar: `.venv/bin/python tools/autocura.py listar | ver <id> | aprovar <id> | descartar <id>`.
