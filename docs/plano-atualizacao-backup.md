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
cd ~/orion-os && tools/atualizar.sh
```

O script, nesta ordem, parando no primeiro erro:

1. **Confere árvore limpa.** Mudança local não commitada = para e avisa.
   Atualização nunca atropela trabalho do dono.
2. **Backup antes de tocar em qualquer coisa**: pacote datado em
   `~/orion-backups/backup-AAAA-MM-DD-HHMM.tar.gz` com `data/`,
   `config/orion.local.yaml`, `config/secrets.env` e o commit atual
   anotado dentro. Mantém os **últimos 5** pacotes, apaga os mais velhos.
3. **Atualiza só para frente**: `git pull --ff-only`. Se divergiu, para
   e avisa em vez de fazer merge sozinho no robô.
4. **Dependências**: se `requirements` mudou, instala no `.venv` da
   máquina. Sem mudança, não mexe.
5. **Reinicia os serviços** do usuário que existirem
   (`orion-motion`, `orion-mission`, `orion-avatar`) e espera subirem.
6. **Conferência de saúde**: serviço ativo e log recente sem traceback
   novo. Falhou = avisa com o comando de volta, não tenta consertar
   sozinho.

## Voltar atrás (rollback)

```bash
cd ~/orion-os && tools/atualizar.sh --voltar
```

Volta o código para o commit anotado no backup mais recente, restaura
`data/` e configs daquele pacote e reinicia os serviços. O backup
atual é guardado antes da restauração, então voltar também tem volta.

## Backup sem atualizar

```bash
tools/atualizar.sh --backup
```

Só faz o pacote datado. Sugestão de rotina: rodar antes de qualquer
sessão de teste no fim de semana e copiar o pacote mais recente para
um pen drive ou para o celular uma vez por mês. Backup que mora só no
robô protege contra atualização ruim, não contra o SSD morrer.

## O que este plano não faz, de propósito

- **Não atualiza sozinho de madrugada.** Robô que anda não muda de
  código sem o dono do lado, igual ao teste de movimento.
- **Não grava firmware.** ESP32 continua passo manual com o script
  seguro que já existe (`tools/gravar_firmware_seguro.sh`).
- **Não manda backup para a nuvem.** O pacote contém segredos e fotos
  da casa; sair da máquina é decisão do dono, caso a caso.
