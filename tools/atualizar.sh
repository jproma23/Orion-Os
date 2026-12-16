#!/usr/bin/env bash
# Atualizacao do Atom com backup e caminho de volta.
# Plano completo: docs/plano-atualizacao-backup.md
#
# Rode DENTRO da pasta do projeto, em cada maquina (Pi primeiro):
#   bash tools/atualizar.sh               backup + atualiza + reinicia + confere
#   bash tools/atualizar.sh --backup      so o pacote de backup manual
#   bash tools/atualizar.sh --voltar      volta para antes da ultima atualizacao
#   bash tools/atualizar.sh --voltar X    volta para o pacote X (.tar.gz)
#   bash tools/atualizar.sh --reiniciar   so reinicia os servicos e confere
#
# O arquivo pode estar em tools/ ou fora do projeto (ex.: ~/orion-backups).
# Cada execucao deixa uma copia dele em ~/orion-backups/atualizar.sh, para o
# caminho de volta existir mesmo se o codigo antigo nao tiver este script.
#
# Pacotes em ~/orion-backups:
#   backup-*            feito antes de atualizar; e o que o --voltar usa
#   manual-*            feito com --backup
#   antes-de-voltar-*   estado de agora, guardado antes de um --voltar
set -euo pipefail

PASTA_BACKUPS="${ORION_BACKUPS:-$HOME/orion-backups}"
PASTA_SSD="${ORION_SSD:-/mnt/ssd/orion}"
ESPERA_SAUDE_S="${ORION_ESPERA_SAUDE:-15}"
MANTER=5
SERVICOS=(orion-motion orion-mission orion-avatar)
PACOTE=""

dizer() { echo "[atualizar] $*"; }
morrer() { echo "[atualizar] PAROU: $*" >&2; exit 1; }

e_projeto() { [ -e "$1/.git" ] && [ -d "$1/motion_core" ] && [ -d "$1/tools" ]; }

# Primeiro a pasta em que o script mora; se ele estiver solto, a pasta atual.
EU="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/$(basename "${BASH_SOURCE[0]}")"
RAIZ="$(cd "$(dirname "$EU")/.." && pwd)"
if ! e_projeto "$RAIZ"; then
    RAIZ="$(git rev-parse --show-toplevel 2>/dev/null || true)"
    if [ -z "$RAIZ" ] || ! e_projeto "$RAIZ"; then
        morrer "entre na pasta do projeto antes (ex.: cd ~/orion-os)"
    fi
fi
cd "$RAIZ"
COMO_VOLTAR="cd $RAIZ && bash $PASTA_BACKUPS/atualizar.sh --voltar"

preparar_pasta() {
    mkdir -p "$PASTA_BACKUPS"
    chmod 700 "$PASTA_BACKUPS"  # o pacote leva segredos e fotos da casa
    if ! [ "$EU" -ef "$PASTA_BACKUPS/atualizar.sh" ]; then
        # Arquivo novo + mv: nao mexe numa copia que esteja em execucao.
        cp "$EU" "$PASTA_BACKUPS/.atualizar.novo"
        mv -f "$PASTA_BACKUPS/.atualizar.novo" "$PASTA_BACKUPS/atualizar.sh"
    fi
}

fazer_backup() {
    # BACKUP DO QUE ESTA RODANDO NESTA MAQUINA, nao do repositorio
    # (dono, 2026-12-15). O GitHub guarda o codigo publicado; o estado
    # real do robo inclui mudanca local nao commitada, banco no SSD,
    # vault, unidades systemd instaladas, versoes do venv e quais
    # servicos estavam de pe. E isso que entra no pacote.
    local tipo="$1" commit palco itens=() precisa livre rc=0
    preparar_pasta
    [ -d data ] && itens+=(data)
    [ -f config/orion.local.yaml ] && itens+=(config/orion.local.yaml)
    [ -f config/secrets.env ] && itens+=(config/secrets.env)

    # Disco cheio no meio do backup para o robo inteiro: confere antes.
    precisa=0
    [ ${#itens[@]} -gt 0 ] && precisa="$(du -skc "${itens[@]}" 2>/dev/null | tail -n 1 | cut -f1 || true)"
    livre="$(df -Pk "$PASTA_BACKUPS" | awk 'NR==2 {print $4}')"
    if [ "$livre" -lt $(( ${precisa:-0} + 204800 )) ]; then
        morrer "pouco espaco para o backup (livre $((livre / 1024)) MB, dados $((${precisa:-0} / 1024)) MB); nada foi alterado"
    fi

    PACOTE="$PASTA_BACKUPS/$tipo-$(hostname)-$(date +%Y-%m-%d-%H%M%S).tar.gz"
    while [ -e "$PACOTE" ]; do  # dois no mesmo segundo: nunca por cima
        sleep 1
        PACOTE="$PASTA_BACKUPS/$tipo-$(hostname)-$(date +%Y-%m-%d-%H%M%S).tar.gz"
    done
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
    if [ -x .venv/bin/pip ]; then
        .venv/bin/pip freeze > "$palco/estado/venv-pacotes.txt" 2>/dev/null || true
    fi
    if [ -d "$HOME/.config/systemd/user" ]; then
        mkdir -p "$palco/estado/systemd"
        cp "$HOME"/.config/systemd/user/orion-*.service "$palco/estado/systemd/" 2>/dev/null || true
    fi
    # Banco e vault moram fora da arvore, no SSD do Pi (config/orion.yaml).
    if [ -f "$PASTA_SSD/orion.db" ]; then
        mkdir -p "$palco/ssd"
        if ! copiar_banco "$PASTA_SSD/orion.db" "$palco/ssd/orion.db"; then
            # Banco ruim nao pode impedir a volta, que e quando mais se
            # precisa dela: guarda os arquivos crus e segue. Mas com banco
            # ruim nao se atualiza.
            [ "$tipo" = antes-de-voltar ] \
                || { rm -rf "$palco"; morrer "o banco nao passou na conferencia; nada foi alterado"; }
            dizer "aviso: banco atual com problema; guardado como esta"
            cp "$PASTA_SSD"/orion.db* "$palco/ssd/" || dizer "aviso: banco atual nao copiado"
        fi
    fi
    if [ -d "$PASTA_SSD/obsidian_vault" ]; then
        mkdir -p "$palco/ssd"
        cp -R "$PASTA_SSD/obsidian_vault" "$palco/ssd/" 2>/dev/null || dizer "aviso: vault copiado em parte"
    fi

    # tar sai com 1 quando um arquivo muda durante a leitura. Os logs em
    # data/logs mudam o tempo todo com o robo ligado: isso e aviso, nao
    # falha. De 2 para cima e falha de verdade.
    local argumentos=(-C "$palco" .)
    [ ${#itens[@]} -gt 0 ] && argumentos+=(-C "$RAIZ" "${itens[@]}")
    tar --warning=no-file-changed -czf "$PACOTE.parcial" "${argumentos[@]}" || rc=$?
    rm -rf "$palco"
    if [ "$rc" -gt 1 ] || ! tar -tzf "$PACOTE.parcial" ./.orion-commit-backup.txt >/dev/null 2>&1; then
        rm -f "$PACOTE.parcial"
        morrer "backup falhou; nada foi alterado"
    fi
    chmod 600 "$PACOTE.parcial"
    mv "$PACOTE.parcial" "$PACOTE"
    dizer "backup feito: $PACOTE (commit ${commit:0:7})"
    { ls -t "$PASTA_BACKUPS/$tipo"-*.tar.gz 2>/dev/null || true; } | tail -n +$((MANTER + 1)) \
        | while read -r velho; do rm -f "$velho"; done
}

copiar_banco() {
    # Copia coerente com o servico ligado (WAL). O Python ja existe nas duas
    # maquinas; sqlite3 de linha de comando nem sempre.
    python3 - "$1" "$2" <<'PY'
import sqlite3
import sys

origem = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True, timeout=30)
destino = sqlite3.connect(sys.argv[2])
with destino:
    origem.backup(destino)
resultado = destino.execute("PRAGMA quick_check").fetchone()[0]
destino.close()
origem.close()
sys.exit(0 if resultado == "ok" else 1)
PY
}

habilitado() { systemctl --user is-enabled "$1.service" >/dev/null 2>&1; }
quedas() { systemctl --user show -p NRestarts --value "$1.service" 2>/dev/null || true; }

parar_servicos() {
    local servico
    for servico in "${SERVICOS[@]}"; do
        if habilitado "$servico"; then
            systemctl --user stop "$servico.service" || return 1
        fi
    done
}

reiniciar_e_conferir() {
    local servico algum=nao depois
    declare -A antes
    for servico in "${SERVICOS[@]}"; do
        habilitado "$servico" || continue
        algum=sim
        dizer "reiniciando $servico"
        systemctl --user restart "$servico.service" || morrer "$servico nao subiu. $1"
        antes[$servico]="$(quedas "$servico")"
    done
    if [ "$algum" = nao ]; then
        dizer "aviso: nenhum servico orion habilitado aqui; reinicie o robo a mao"
        return 0
    fi
    dizer "conferindo por ${ESPERA_SAUDE_S}s se os servicos ficam de pe"
    sleep "$ESPERA_SAUDE_S"
    for servico in "${!antes[@]}"; do
        # Restart=always esconde queda em laco: conta os reinicios tambem.
        depois="$(quedas "$servico")"
        if ! systemctl --user is-active --quiet "$servico.service" \
            || [ "$depois" != "${antes[$servico]}" ]; then
            morrer "$servico caiu depois de subir; veja data/logs. $1"
        fi
        dizer "$servico ativo"
    done
}

arvore_limpa() {
    [ -z "$(git status --porcelain --untracked-files=no)" ] \
        || morrer "ha mudancas locais nao commitadas; commite ou guarde antes"
}

atualizar() {
    local antes depois ramo alvo
    arvore_limpa
    antes="$(git rev-parse HEAD)"
    ramo="$(git branch --show-current)"
    if [ -z "$ramo" ]; then
        # Depois de um --voltar o codigo fica fora do ramo: retoma o que era.
        ramo="$(cat "$PASTA_BACKUPS/.ramo" 2>/dev/null || true)"
        [ -n "$ramo" ] || morrer "fora de um ramo; rode antes: git checkout master"
    fi
    git fetch --quiet "$(git config "branch.$ramo.remote" || echo origin)" \
        || morrer "nao consegui buscar a versao nova (rede?); nada foi alterado"
    alvo="$(git rev-parse --verify --quiet "$ramo@{upstream}" || true)"
    [ -n "$alvo" ] || morrer "o ramo $ramo nao tem origem configurada; nada foi alterado"

    # Confere ANTES do backup: rodar duas vezes nao pode gravar a versao
    # nova por cima do ponto de volta.
    if git merge-base --is-ancestor "$alvo" "$antes"; then
        dizer "ja esta na versao mais nova (${antes:0:7}); nada a fazer"
        dizer "se fez git pull a mao, rode com --reiniciar para ela entrar no ar"
        return 0
    fi
    git merge-base --is-ancestor "$ramo" "$alvo" \
        || morrer "o ramo $ramo divergiu; resolva a mao. Nada foi alterado"

    fazer_backup backup
    git checkout --quiet "$ramo" || morrer "nao consegui entrar no ramo $ramo"
    git merge --quiet --ff-only "$alvo" || morrer "nao consegui avancar o codigo. Para voltar: $COMO_VOLTAR"
    depois="$(git rev-parse HEAD)"
    dizer "atualizado ${antes:0:7} -> ${depois:0:7}"
    if ! git diff --quiet "$antes" "$depois" -- pyproject.toml && [ -x .venv/bin/pip ]; then
        dizer "dependencias mudaram, instalando"
        .venv/bin/pip install -q -e . || morrer "dependencias falharam. Para voltar: $COMO_VOLTAR"
    fi
    reiniciar_e_conferir "Para voltar: $COMO_VOLTAR"
    dizer "pronto. Se algo estranho acontecer: $COMO_VOLTAR"
}

voltar() {
    local pacote="${1:-}" commit ramo temporaria banco=nao_tem
    if [ -z "$pacote" ]; then
        pacote="$({ ls -t "$PASTA_BACKUPS"/backup-*.tar.gz 2>/dev/null || true; } | sed -n 1p)"
        [ -n "$pacote" ] || morrer "nenhum backup de atualizacao em $PASTA_BACKUPS"
    fi
    [ -f "$pacote" ] || morrer "nao achei o pacote $pacote"
    pacote="$(cd "$(dirname "$pacote")" && pwd)/$(basename "$pacote")"
    commit="$(tar -xzOf "$pacote" ./.orion-commit-backup.txt 2>/dev/null)" \
        || morrer "pacote ilegivel: $pacote"
    git cat-file -e "$commit^{commit}" 2>/dev/null || morrer "o commit $commit nao existe aqui"
    arvore_limpa

    dizer "guardando o estado atual antes de voltar"
    fazer_backup antes-de-voltar
    ramo="$(git branch --show-current)"
    [ -n "$ramo" ] && echo "$ramo" > "$PASTA_BACKUPS/.ramo"

    temporaria="$(mktemp -d)"
    if tar -tzf "$pacote" ./ssd/orion.db >/dev/null 2>&1; then
        tar -xzf "$pacote" -C "$temporaria" ./ssd/orion.db \
            || morrer "nao consegui ler o banco do pacote; nada foi alterado"
        banco=falhou
    fi

    # Tudo parado antes de trocar dados: banco com WAL corrompe se trocado
    # com o servico ligado (revisao 2026-12-15).
    if ! parar_servicos; then
        (reiniciar_e_conferir "") || true
        morrer "nao consegui parar os servicos; nada foi alterado"
    fi
    dizer "voltando codigo para ${commit:0:7} com os dados de $pacote"
    if ! git checkout --quiet "$commit"; then
        (reiniciar_e_conferir "") || true
        morrer "nao consegui voltar o codigo; dados intactos"
    fi
    # Os logs ficam: sao a prova do que deu errado na versao nova.
    local dados=ok item membros=()
    for item in data config/orion.local.yaml config/secrets.env; do
        if tar -tzf "$pacote" "$item" >/dev/null 2>&1; then membros+=("$item"); fi
    done
    if [ ${#membros[@]} -gt 0 ]; then
        tar -xzf "$pacote" -C "$RAIZ" --exclude='data/logs' "${membros[@]}" || dados=falhou
    fi
    if [ "$banco" = falhou ]; then
        if cp "$temporaria/ssd/orion.db" "$PASTA_SSD/orion.db.novo" \
            && rm -f "$PASTA_SSD/orion.db-wal" "$PASTA_SSD/orion.db-shm" \
            && mv -f "$PASTA_SSD/orion.db.novo" "$PASTA_SSD/orion.db"; then
            banco=ok
            rm -rf "$temporaria"
        fi
    fi
    [ "$dados" = ok ] || dizer "ATENCAO: data/ e config nao voltaram inteiros"
    [ "$banco" != falhou ] || dizer "ATENCAO: o banco nao voltou; copia em $temporaria/ssd/orion.db"
    reiniciar_e_conferir "O codigo ja esta em ${commit:0:7}; estado anterior em $PACOTE"
    [ "$dados" = ok ] || morrer "codigo voltou, mas data/ e config NAO voltaram inteiros; pacote: $pacote"
    [ "$banco" != falhou ] || morrer "codigo e dados voltaram, mas o BANCO NAO; copia em $temporaria/ssd/orion.db"
    [ "$banco" = ok ] && dizer "banco restaurado"
    dizer "voltou para ${commit:0:7}. Para desfazer: bash $PASTA_BACKUPS/atualizar.sh --voltar $PACOTE"
    dizer "para atualizar de novo: cd $RAIZ && bash $PASTA_BACKUPS/atualizar.sh"
}

case "${1:-}" in
    --backup) fazer_backup manual ;;
    --voltar) voltar "${2:-}" ;;
    --reiniciar) reiniciar_e_conferir "" ;;
    "") atualizar ;;
    *) morrer "uso: atualizar.sh [--backup | --voltar [pacote] | --reiniciar]" ;;
esac
exit 0
