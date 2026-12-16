#!/usr/bin/env bash
# Atualizacao do Atom com backup e caminho de volta.
# Plano completo: docs/plano-atualizacao-backup.md
#
# Uso:
#   tools/atualizar.sh            backup + pull + dependencias + reinicia + confere
#   tools/atualizar.sh --backup   so o pacote de backup datado
#   tools/atualizar.sh --voltar   restaura codigo e dados do backup mais recente
set -euo pipefail

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PASTA_BACKUPS="${ORION_BACKUPS:-$HOME/orion-backups}"
MANTER=5
cd "$RAIZ"

dizer() { echo "[atualizar] $*"; }
morrer() { echo "[atualizar] PAROU: $*" >&2; exit 1; }

fazer_backup() {
    # BACKUP DO QUE ESTA RODANDO NESTA MAQUINA, nao do repositorio
    # (dono, 2026-12-15). O GitHub guarda o codigo publicado; o estado
    # real do robo inclui mudanca local nao commitada, banco no SSD,
    # vault, unidades systemd instaladas, versoes do venv e quais
    # servicos estavam de pe. E isso que entra no pacote.
    mkdir -p "$PASTA_BACKUPS"
    local carimbo pacote commit palco
    carimbo="$(date +%Y-%m-%d-%H%M%S)"
    pacote="$PASTA_BACKUPS/backup-$(hostname)-$carimbo.tar.gz"
    commit="$(git rev-parse HEAD)"
    palco="$(mktemp -d)"
    mkdir -p "$palco/estado"
    echo "$commit" > "$palco/.orion-commit-backup.txt"
    {
        echo "maquina: $(hostname)"
        echo "data: $(date -Is)"
        echo "commit: $commit"
        echo "branch: $(git branch --show-current)"
        echo "--- git status ---"
        git status --porcelain || true
        echo "--- servicos orion ---"
        systemctl --user list-units 'orion-*' --no-legend 2>/dev/null || echo "(sem systemd de usuario)"
        echo "--- processos python do orion ---"
        pgrep -af 'motion_core|conversar_jarvis|python -m orion' || true
    } > "$palco/estado/estado.txt"
    # Mudanca local nao commitada e o que mais se perde numa atualizacao.
    git diff > "$palco/estado/mudancas-locais.patch" || true
    git diff --cached > "$palco/estado/mudancas-preparadas.patch" || true
    git ls-files --others --exclude-standard > "$palco/estado/arquivos-novos.txt" || true
    [ -x .venv/bin/pip ] && .venv/bin/pip freeze > "$palco/estado/venv-pacotes.txt" 2>/dev/null || true
    if [ -d "$HOME/.config/systemd/user" ]; then
        mkdir -p "$palco/estado/systemd"
        cp "$HOME"/.config/systemd/user/orion-*.service "$palco/estado/systemd/" 2>/dev/null || true
    fi
    # Banco e vault moram fora da arvore, no SSD do Pi (config/orion.yaml).
    if [ -f /mnt/ssd/orion/orion.db ]; then
        mkdir -p "$palco/ssd"
        if command -v sqlite3 >/dev/null; then
            sqlite3 /mnt/ssd/orion/orion.db ".backup '$palco/ssd/orion.db'" || cp /mnt/ssd/orion/orion.db "$palco/ssd/"
        else
            cp /mnt/ssd/orion/orion.db "$palco/ssd/"
        fi
    fi
    [ -d /mnt/ssd/orion/obsidian_vault ] && cp -r /mnt/ssd/orion/obsidian_vault "$palco/ssd/" 2>/dev/null || true
    local itens=()
    [ -d data ] && itens+=(data)
    [ -f config/orion.local.yaml ] && itens+=(config/orion.local.yaml)
    [ -f config/secrets.env ] && itens+=(config/secrets.env)
    tar -czf "$pacote" -C "$palco" . -C "$RAIZ" ${itens[@]+"${itens[@]}"} \
        || { rm -rf "$palco"; morrer "backup falhou, nada foi atualizado"; }
    rm -rf "$palco"
    dizer "backup da maquina feito: $pacote (commit ${commit:0:7})"
    ls -t "$PASTA_BACKUPS"/backup-*.tar.gz 2>/dev/null | tail -n +$((MANTER + 1)) \
        | while read -r velho; do rm -f "$velho"; done
    echo "$pacote"
}

reiniciar_servicos() {
    local servico
    for servico in orion-motion orion-mission orion-avatar; do
        if systemctl --user list-unit-files "$servico.service" >/dev/null 2>&1 \
           && systemctl --user is-enabled "$servico.service" >/dev/null 2>&1; then
            dizer "reiniciando $servico"
            systemctl --user restart "$servico.service" || morrer "$servico nao subiu; volte com: tools/atualizar.sh --voltar"
        fi
    done
}

conferir_saude() {
    sleep 5
    local servico
    for servico in orion-motion orion-mission orion-avatar; do
        if systemctl --user is-enabled "$servico.service" >/dev/null 2>&1; then
            systemctl --user is-active --quiet "$servico.service" \
                || morrer "$servico caiu depois da atualizacao; volte com: tools/atualizar.sh --voltar"
            dizer "$servico ativo"
        fi
    done
}

case "${1:-}" in
    --backup)
        fazer_backup >/dev/null
        ;;
    --voltar)
        ultimo="$(ls -t "$PASTA_BACKUPS"/backup-*.tar.gz 2>/dev/null | head -1 || true)"
        [ -n "$ultimo" ] || morrer "nenhum backup em $PASTA_BACKUPS"
        dizer "guardando o estado atual antes de voltar"
        fazer_backup >/dev/null
        commit="$(tar -xzOf "$ultimo" ./.orion-commit-backup.txt 2>/dev/null || tar -xzOf "$ultimo" .orion-commit-backup.txt)"
        dizer "voltando codigo para ${commit:0:7} e restaurando dados de $ultimo"
        git checkout --quiet "$commit" || morrer "nao consegui voltar o codigo"
        tar -xzf "$ultimo" --exclude=./.orion-commit-backup.txt \
            --exclude=.orion-commit-backup.txt \
            --exclude=./estado --exclude=estado \
            --exclude=./ssd --exclude=ssd -C "$RAIZ"
        if tar -tzf "$ultimo" | grep -q '^./ssd/orion.db$'; then
            # Banco com WAL: parar o servico antes de trocar o arquivo,
            # senao corrompe (revisao 2026-12-15).
            systemctl --user stop orion-motion.service 2>/dev/null || true
            mkdir -p /mnt/ssd/orion 2>/dev/null || true
            tar -xzf "$ultimo" -C /tmp ./ssd/orion.db 2>/dev/null \
                && cp /tmp/ssd/orion.db /mnt/ssd/orion/orion.db 2>/dev/null \
                && rm -f /mnt/ssd/orion/orion.db-wal /mnt/ssd/orion/orion.db-shm \
                || dizer "banco do backup ficou em /tmp/ssd/orion.db (sem permissao no SSD)"
        fi
        reiniciar_servicos
        conferir_saude
        dizer "voltou. Para atualizar de novo: git checkout master && tools/atualizar.sh"
        ;;
    "")
        if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
            morrer "ha mudancas locais nao commitadas; commite ou guarde antes de atualizar"
        fi
        fazer_backup >/dev/null
        antes="$(git rev-parse HEAD)"
        git pull --ff-only || morrer "pull nao foi so para frente; resolva a divergencia a mao"
        depois="$(git rev-parse HEAD)"
        if [ "$antes" = "$depois" ]; then
            dizer "ja estava na versao mais nova (${depois:0:7})"
            exit 0
        fi
        dizer "atualizado ${antes:0:7} -> ${depois:0:7}"
        if git diff --name-only "$antes" "$depois" | grep -qE 'requirements|pyproject'; then
            if [ -x .venv/bin/pip ]; then
                dizer "dependencias mudaram, instalando"
                .venv/bin/pip install -q -r requirements.txt 2>/dev/null \
                    || .venv/bin/pip install -q -e . \
                    || morrer "instalacao de dependencias falhou; volte com: tools/atualizar.sh --voltar"
            fi
        fi
        reiniciar_servicos
        conferir_saude
        dizer "pronto. Se algo estranho acontecer: tools/atualizar.sh --voltar"
        ;;
    *)
        morrer "uso: tools/atualizar.sh [--backup|--voltar]"
        ;;
esac
