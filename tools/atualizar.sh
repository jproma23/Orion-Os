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
    mkdir -p "$PASTA_BACKUPS"
    local carimbo pacote commit
    carimbo="$(date +%Y-%m-%d-%H%M)"
    pacote="$PASTA_BACKUPS/backup-$carimbo.tar.gz"
    commit="$(git rev-parse HEAD)"
    local itens=()
    [ -d data ] && itens+=(data)
    [ -f config/orion.local.yaml ] && itens+=(config/orion.local.yaml)
    [ -f config/secrets.env ] && itens+=(config/secrets.env)
    # O commit vai DENTRO do pacote: e ele que o --voltar usa.
    echo "$commit" > "$PASTA_BACKUPS/.orion-commit-backup.txt"
    tar -czf "$pacote" -C "$PASTA_BACKUPS" .orion-commit-backup.txt \
        -C "$RAIZ" ${itens[@]+"${itens[@]}"} \
        || morrer "backup falhou, nada foi atualizado"
    dizer "backup feito: $pacote (commit ${commit:0:7})"
    # Mantem os ultimos $MANTER pacotes.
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
        commit="$(tar -xzOf "$ultimo" .orion-commit-backup.txt)"
        dizer "voltando codigo para ${commit:0:7} e restaurando dados de $ultimo"
        git checkout --quiet "$commit" || morrer "nao consegui voltar o codigo"
        tar -xzf "$ultimo" --exclude=.orion-commit-backup.txt -C "$RAIZ"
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
