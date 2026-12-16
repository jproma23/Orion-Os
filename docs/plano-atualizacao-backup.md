# Plano de atualização do Atom com backup (15/12/2026)

Pedido do dono. Regra de ouro: **nenhuma atualização sem um caminho de
volta testado**. O robô tem duas máquinas (Notebook e Raspberry Pi) e
três coisas que não podem se perder: o código (GitHub), os dados da
casa (banco, rostos, fotos, karaokê) e os segredos locais.

## Backup é do que está rodando nas máquinas, não do repositório

Correção do dono (15/12/2026): o GitHub guarda o código publicado,
mas o estado real do robô é o que está rodando no Notebook e no Pi.
Por isso o script roda **em cada máquina** e o pacote de cada uma
inclui, além dos dados: mudanças locais não commitadas (patch),
arquivos novos, banco do SSD e vault quando existirem, unidades
systemd instaladas, versões dos pacotes do venv, quais serviços
estavam de pé e o commit exato. Nome do pacote leva o nome da
máquina, para não misturar backup do Pi com o do Notebook.

## O que é backup de quê

| Coisa | Onde vive | Backup |
|---|---|---|
| Código | GitHub `master` | o próprio git; cada atualização registra o commit anterior |
| Banco da memória | `/mnt/ssd/orion/orion.db` no Pi | cópia no pacote de backup + réplica que já existe |
| Dados locais | `data/` (rostos, sentinela, karaokê, modelos) | pacote de backup |
| Config desta máquina | `config/orion.local.yaml` | pacote de backup |
| Segredos | `config/secrets.env` | pacote de backup **local, nunca vai ao GitHub** |
| Firmware do corpo | `firmware/hardware_core/` | git; gravar é passo separado e manual |

## O ritual de atualização (um comando por máquina)

```bash
cd ~/orion-os && bash tools/atualizar.sh
```

Pi primeiro, depois o Notebook (`~/orion-jarvis`, que puxa do Pi). Na
primeira vez, numa máquina sem o script, copie-o para `~/orion-backups/` e
rode de lá, estando dentro da pasta do projeto.

O script, nesta ordem, parando no primeiro erro:

1. **Confere árvore limpa.** Mudança local não commitada = para e avisa.
2. **Busca a versão nova** sem mexer no código. Se já está nela, sai sem
   fazer backup, para não trocar o ponto de volta. Se divergiu, para.
3. **Backup** em `~/orion-backups/backup-<máquina>-AAAA-MM-DD-HHMMSS.tar.gz`,
   com espaço em disco e banco conferidos. Mantém os **últimos 5**.
4. **Avança só para frente** (`--ff-only`).
5. **Dependências**: se `pyproject.toml` mudou, instala no `.venv`.
6. **Reinicia** os serviços habilitados (`orion-motion`, `orion-mission`,
   `orion-avatar`) e confere por 15 s se ficaram de pé, sem reinício em laço.

## Voltar atrás (rollback)

```bash
cd ~/orion-os && bash ~/orion-backups/atualizar.sh --voltar
```

Para os serviços, volta o código para o commit do último `backup-*`,
restaura `data/` (menos `data/logs`), configs e banco, e religa. O estado
de agora fica antes num pacote `antes-de-voltar-*`; para desfazer, rode
`--voltar` com o caminho dele. Não volta o firmware do ESP32.

## Backup sem atualizar

```bash
bash tools/atualizar.sh --backup
```

Faz um pacote `manual-*`, que não muda o ponto de volta. Sugestão de
rotina: rodar antes de qualquer sessão de teste e copiar o pacote mais
recente para um pen drive uma vez por mês. Backup que mora só no robô
protege contra atualização ruim, não contra o SSD morrer.

## O que este plano não faz, de propósito

- **Não atualiza sozinho de madrugada.** Robô que anda não muda de
  código sem o dono do lado, igual ao teste de movimento.
- **Não grava firmware.** ESP32 continua passo manual com o script
  seguro que já existe (`tools/gravar_firmware_seguro.sh`).
- **Não manda backup para a nuvem.** O pacote contém segredos e fotos
  da casa; sair da máquina é decisão do dono, caso a caso.
