# EDR-0039 — Autocura: ele se conhece, reconhece o que plugam e se conserta, sempre com volta

**Data:** 17/11/2026 (robô desligado, feito no branch `autocura` do backup)
**Status:** **Implementado no branch, NÃO no robô.** Falta: rodar no Pi, instalar o guarda no systemd, `pip install smbus2`.
**Módulos:** `src/orion/autocura/` (novo), `tools/guarda_autocura.py` (novo), `motion_core/__main__.py`, `src/orion/mission/sistema.py` (novo), `ai_manager.py` (`completar`), catálogo de ações faladas.

## O pedido

Dono, 17/11: *"vamos fazer auto cura, ele mesmo poderá mexer em seus códigos para atualizar seus sistemas; para isso ele precisa entender todos os sistemas internos dele"*, *"quero colocar um módulo nele tipo um MPU6050 e pedir para ele reconhecer e configurar e ele sozinho fazer"*, *"ou um dispositivo USB"*, *"quero lhe dar poderes sobre seus sistemas"*. Já era pedido desde 24/07 (memória "robô auto-atualizável"), nunca desenhado.

## A decisão: o poder em degraus, cada um com volta

| Degrau | O que ele faz sozinho | O que precisa de gente |
|---|---|---|
| 1. Se conhecer (`inventario.py`) | foto dos sistemas tirada do Linux: código (branch, commit, o que está sem commit), serviços, USB (do `/sys`), I2C, seriais, câmeras, temperatura, memória, disco. A cada 5 min e quando pedem ("como você está por dentro?") | nada |
| 2. Reconhecer módulos (`dispositivos.py`) | varre I2C e USB a cada 10 s; identifica pelo **registro de identidade** do chip (0x68: MPU6050 tem WHO_AM_I = 0x68, o relógio DS3231 não); avisa o que chegou e saiu; **liga sozinho só o que é SÓ LEITURA, tem driver e teve a identidade conferida** (hoje: MPU6050 → `sensor.imu`) | qualquer coisa que mexa no mundo, ou que ele não conhece |
| 3. Se consertar (`medico.py`, `oficina.py`, `guarda.py`) | lê tracebacks do PRÓPRIO código no log; pede um diff à IA (prompt de trabalho, sem persona); confere o diff; aplica numa **cópia** (`git worktree`, branch `autocura/<id>`); roda os testes que falam do que mudou | **aplicar** — só com o criador (relação `criador` na família) visto pela câmera no último minuto |

## As travas (cada uma com teste que falha sem ela)

- **O que ele não mexe**: `src/orion/autocura/`, `tools/guarda_autocura.py` (tirar a própria trava), `config/secrets*`, `firmware/` (gravar é físico e já derrubou o ESP32), `data/`, `.git`, `deploy/`. Só `.py`, no máximo 4 arquivos e 120 linhas, e **nenhuma linha de teste apagada** (acrescentar teste pode).
- **Sem teste que cubra o conserto, ele não fica pronto.** Conserto sem prova é palpite.
- **Testado numa base, aplicado na mesma**: se o código mudou depois do teste (`HEAD` ≠ base), ele não aplica — pede para testar de novo.
- **Cada erro ganha uma tentativa** (`tentados.json`): não queima a cota de 500/dia repetindo o mesmo pedido.
- **Aprovação pela câmera, não pela voz**: o Kamal também fala.
- **O guarda** (`tools/guarda_autocura.py`, `ExecStartPre=-` do `orion-motion`) só usa a biblioteca padrão: funciona mesmo que o código novo nem importe. Cada partida conta uma tentativa; passou de 3 sem confirmar → volta.
- **Doente mas de pé**: passados 5 min, se apareceu traceback novo no log desde a partida → volta e reinicia; senão confirma.
- **Volta com `git reset --keep`, nunca `--hard`**: o trabalho do dono sem commit fica. Se alguém mexeu no código depois do conserto, o guarda **não volta nada** (e diz).
- **Avisos falados** pelo Notebook (`sistema.aviso`), nunca de madrugada (`horario_silencio`).

## O que fica de fora (por enquanto)

- **Consertar o código do Notebook** (voz, visão, conversa): o médico lê o log do Pi e a oficina trabalha no repositório do Pi. O caminho para o Notebook é o mesmo (`git fetch pi` + merge), mas o reinício de lá precisa do seu próprio guarda.
- **Módulos que mexem no mundo** (motor, relé, servo): só aviso. Ligar sozinho seria mexer no corpo sem ninguém mandar.
- **I2C do ESP32** (a bússola mora lá): o firmware não tem comando de varredura. O degrau 2 enxerga o I2C do **Pi**.
- **Qualidade do conserto**: escrito pelo modelo da conversa (Gemini flash-lite). A trava é a oficina — o diff ruim falha no teste e não fica pronto.

## Instalar no Pi

    cd ~/orion-os && .venv/bin/pip install smbus2
    sudo raspi-config nonint do_i2c 0          # liga o I2C do Pi, se estiver desligado
    mkdir -p ~/.config/systemd/user/orion-motion.service.d
    printf '[Service]\nExecStartPre=-%s/.venv/bin/python %s/tools/guarda_autocura.py\n' ~/orion-os ~/orion-os \
      > ~/.config/systemd/user/orion-motion.service.d/autocura.conf
    systemctl --user daemon-reload && systemctl --user restart orion-motion
