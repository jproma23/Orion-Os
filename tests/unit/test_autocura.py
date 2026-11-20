"""Autocura (2026-11-17): se conhecer, reconhecer modulos, e se consertar com volta.

A oficina e o guarda rodam com um REPOSITORIO GIT DE VERDADE numa pasta
temporaria: um modulo com defeito, um teste que o pega, e o conserto passando
por copia separada, testes, aprovacao, aplicacao e volta.
"""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from orion.autocura import dispositivos as disp
from orion.autocura import inventario as inv
from orion.autocura import medico
from orion.autocura.oficina import Oficina, Proposta
from orion.kernel.event_bus import Evento
from orion.mission.sistema import ControleSistema, _resumo_falado

# ---------------------------------------------------------------- degrau 1


def test_inventario_conta_o_que_o_linux_diz():
    arquivos = {
        "/sys/bus/usb/devices/1-1/idVendor": "10c4",
        "/sys/bus/usb/devices/1-1/idProduct": "ea60",
        "/sys/bus/usb/devices/1-1/product": "CP2102 USB to UART",
        "/sys/bus/usb/devices/usb1/idVendor": "1d6b",
        "/sys/bus/usb/devices/usb1/idProduct": "0002",
        "/sys/class/thermal/thermal_zone0/temp": "61500",
        "/proc/meminfo": "MemTotal:  3900000 kB\nMemAvailable: 2048000 kB",
    }
    pastas = {
        "/sys/bus/usb/devices/*": [
            "/sys/bus/usb/devices/1-1",
            "/sys/bus/usb/devices/usb1",
            "/sys/bus/usb/devices/1-1:1.0",
        ],
        "/sys/class/thermal/thermal_zone*/temp": ["/sys/class/thermal/thermal_zone0/temp"],
        "/dev/i2c-*": ["/dev/i2c-1"],
        "/dev/ttyUSB*": ["/dev/ttyUSB0", "/dev/ttyUSB1"],
        "/dev/ttyACM*": [],
        "/dev/video*": [],
    }

    def executar(comando, prazo):
        if "rev-parse" in comando and "--short" in comando:
            return 0, "553f6c9\n"
        if "--abbrev-ref" in comando:
            return 0, "plano-inteligencia\n"
        if "status" in comando:
            return 0, " M ai_manager.py\n"
        if comando[:2] == ["systemctl", "--user"]:
            return 0, "active\n"
        return 1, ""

    foto = inv.coletar(".", ("orion-motion",), executar, arquivos.get, lambda p: pastas.get(p, []))
    assert foto["git"] == {
        "commit": "553f6c9",
        "branch": "plano-inteligencia",
        "sem_commit": ["ai_manager.py"],
    }
    assert foto["servicos"] == {"orion-motion": "active"}
    assert [u["vid"] for u in foto["usb"]] == ["10c4", "1d6b"]
    assert foto["temperatura_c"] == 61.5
    assert foto["memoria"] == {"total_mb": 3808, "livre_mb": 2000}

    texto = inv.texto(foto, nomes_usb=disp.nome_usb)
    assert "codigo: plano-inteligencia em 553f6c9, com 1 arquivo(s) mudados sem commit" in texto
    assert "CP2102" in texto and "portas seriais: /dev/ttyUSB0, /dev/ttyUSB1" in texto
    assert "temperatura: 62 C" in texto or "temperatura: 61 C" in texto


def test_inventario_que_falha_numa_parte_nao_derruba_o_resto():
    def quebra(caminho):
        raise RuntimeError("boom")

    foto = inv.coletar(".", (), lambda c, p: (1, ""), quebra, lambda p: [])
    assert foto["usb"] == [] and foto["memoria"] is None
    assert "MEUS SISTEMAS" in inv.texto(foto)


# ---------------------------------------------------------------- degrau 2


def _barramento(registros: dict[int, dict[int, int]]):
    def ler_byte(endereco):
        if endereco not in registros:
            raise OSError(121, "Remote I/O error")
        return 0

    def ler_registro(endereco, registro):
        return registros[endereco].get(registro, 0x00)

    return ler_byte, ler_registro


def test_mpu6050_e_ds3231_no_mesmo_endereco_separados_pela_identidade():
    ler_byte, ler_reg = _barramento({0x68: {0x75: 0x68}, 0x76: {0xD0: 0x60}})
    enderecos = disp.varrer_i2c(ler_byte)
    assert enderecos == [0x68, 0x76]
    mpu = disp.identificar_i2c("i2c-1", 0x68, ler_reg)
    assert (mpu.nome, mpu.certeza, mpu.driver) == ("MPU6050", True, "mpu6050")
    assert disp.identificar_i2c("i2c-1", 0x76, ler_reg).nome == "BME280"

    _, ler_relogio = _barramento({0x68: {0x75: 0x00}})
    relogio = disp.identificar_i2c("i2c-1", 0x68, ler_relogio)
    assert relogio.nome == "DS3231" and relogio.certeza is False
    assert relogio.frase().startswith("provavelmente um DS3231")


def test_endereco_fora_do_catalogo_e_dito_como_desconhecido():
    _, ler_reg = _barramento({0x50: {}})
    assert disp.identificar_i2c("i2c-1", 0x50, ler_reg).nome == "modulo desconhecido"


def test_usb_conhecido_desconhecido_e_hub():
    assert disp.identificar_usb({"vid": "10c4", "pid": "ea60"}).nome == "CP2102"
    assert disp.identificar_usb({"vid": "2341", "pid": "0043"}).certeza is False
    estranho = disp.identificar_usb({"vid": "abcd", "pid": "1234", "nome": "Gadget X"})
    assert "Gadget X" in estranho.nome
    assert disp.identificar_usb({"vid": "1d6b", "pid": "0002"}) is None


def test_vigia_nao_anuncia_o_que_ja_estava_e_lembra_depois_de_reiniciar(tmp_path):
    arquivo = tmp_path / "dispositivos.json"
    lidar = disp.Identidade("usb", "1a86:7523", "CH340", "LiDAR", True)
    mpu = disp.Identidade("i2c-1", "0x68", "MPU6050", "imu", True, "mpu6050")

    vigia = disp.VigiaDispositivos(arquivo)
    assert vigia.comparar([lidar]) == []  # nasceu com o LiDAR: nao e novidade
    novidades = vigia.comparar([lidar, mpu])
    assert [(n.tipo, n.identidade.nome) for n in novidades] == [("chegou", "MPU6050")]
    assert novidades[0].frase() == "Achei um MPU6050 (imu) no i2c-1 0x68."

    reiniciado = disp.VigiaDispositivos(arquivo)
    assert reiniciado.comparar([lidar, mpu]) == []
    assert [n.tipo for n in reiniciado.comparar([lidar])] == ["saiu"]


def test_leitor_mpu6050_acorda_e_converte():
    escritas = []
    bloco = [
        0x00,
        0x00,
        0x00,
        0x00,
        0x40,
        0x00,  # aceleracao: z = 16384 = 1 g
        0x00,
        0x00,  # temperatura bruta 0
        0x00,
        0x83,
        0xFF,
        0x7D,
        0x00,
        0x00,
    ]  # giro: x = 131 (1 grau/s), y = -131
    leitor = disp.LeitorMPU6050(lambda *a: escritas.append(a), lambda e, r, n: bloco, 0x68)
    leitor.ligar()
    assert escritas == [(0x68, 0x6B, 0x00)]
    leitura = leitor.ler()
    assert leitura["aceleracao_g"] == [0.0, 0.0, 1.0]
    assert leitura["giro_graus_s"] == [1.0, -1.0, 0.0]
    assert leitura["temperatura_c"] == 36.5


# ---------------------------------------------------------------- degrau 3
# (refeito apos a revisao independente de 17/11)


def _git(raiz, *args):
    return subprocess.run(
        ["git", "-C", str(raiz), *args], capture_output=True, text=True, check=True
    )


RAIZ_REPO = Path(__file__).resolve().parents[2]


@pytest.fixture
def guarda():
    """O guarda de verdade, carregado pelo CAMINHO como o servico faz (A2)."""
    from orion.autocura.servico import carregar_guarda

    return carregar_guarda(RAIZ_REPO)


@pytest.fixture
def projeto(tmp_path):
    """Um repositorio com um defeito (dobro soma em vez de multiplicar), o
    teste que o pega, e as pecas protegidas que um diff tentaria derrubar."""
    if shutil.which("git") is None:
        pytest.skip("sem git")
    raiz = tmp_path / "robo"
    (raiz / "src" / "orion" / "autocura").mkdir(parents=True)
    (raiz / "tests" / "unit").mkdir(parents=True)
    (raiz / "tools").mkdir()
    (raiz / "src" / "contas.py").write_text("def dobro(x):\n    return x + 2\n", encoding="utf-8")
    (raiz / "src" / "orion" / "__init__.py").write_text("", encoding="utf-8")
    (raiz / "src" / "orion" / "autocura" / "oficina.py").write_text("x = 1\n", encoding="utf-8")
    (raiz / "tools" / "guarda_autocura.py").write_text("# guarda\n", encoding="utf-8")
    (raiz / "tests" / "unit" / "test_contas.py").write_text(
        "\n".join(
            [
                "import sys",
                "from pathlib import Path",
                "sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))",
                "import contas",
                "",
                "def test_dobro():",
                "    assert contas.dobro(5) == 10",
                "",
                "def test_dobro_de_zero():",
                "    assert contas.dobro(0) == 0",
                "",
            ]
        ),
        encoding="utf-8",
    )
    _git(raiz.parent, "init", "-q", str(raiz))
    _git(raiz, "config", "user.name", "dono")
    _git(raiz, "config", "user.email", "dono@casa")
    _git(raiz, "add", "-A")
    _git(raiz, "commit", "-q", "-m", "inicio")
    return raiz


CONSERTO = "\n".join(
    [
        "--- a/src/contas.py",
        "+++ b/src/contas.py",
        "@@ -1,2 +1,2 @@",
        " def dobro(x):",
        "-    return x + 2",
        "+    return x * 2",
        "",
    ]
)
CONSERTO_ERRADO = CONSERTO.replace("x * 2", "x * 3")


def _oficina(projeto, tmp_path, guarda, reinicios=None):
    reinicios = [] if reinicios is None else reinicios

    def executar(comando, prazo, env=None):
        if comando[:2] == ["systemctl", "--user"]:
            reinicios.append(comando)
            return 0, ""
        return inv.executar_de_verdade(comando, prazo, env)

    return Oficina(
        projeto,
        projeto / "data" / "autocura",
        tmp_path / "copias",
        executar,
        python=sys.executable,
        guarda=guarda,
        unidades_systemd=_unidades_instaladas(tmp_path),
    )


def _unidades_instaladas(tmp_path):
    """O guarda instalado no systemd, como no Pi depois da Etapa 2 (B3)."""
    unidades = tmp_path / "systemd-user"
    (unidades / "orion-motion.service.d").mkdir(parents=True, exist_ok=True)
    (unidades / "orion-motion.service.d" / "autocura.conf").write_text("x", encoding="utf-8")
    (unidades / "timers.target.wants").mkdir(parents=True, exist_ok=True)
    (unidades / "timers.target.wants" / "orion-autocura-guarda.timer").write_text(
        "x", encoding="utf-8"
    )
    return unidades


def _preparar(projeto, tmp_path, guarda, diff, id_="p1"):
    return _oficina(projeto, tmp_path, guarda).preparar(Proposta(id_, "motivo", diff))


# --- A1: as brechas que a revisao achou, agora pelo git -------------------


@pytest.mark.parametrize(
    "diff, motivo",
    [
        # prefixo que nao e b/: o git tira QUALQUER primeiro componente
        (
            "--- x/src/orion/autocura/oficina.py\n+++ c/src/orion/autocura/oficina.py\n"
            "@@ -1 +1 @@\n-x = 1\n+x = 2\n",
            "protegido",
        ),
        # renomear o guarda para fora
        (
            "diff --git a/tools/guarda_autocura.py b/src/fora.py\n"
            "similarity index 100%\nrename from tools/guarda_autocura.py\nrename to src/fora.py\n",
            "renomeia",
        ),
        # apagar o guarda
        (
            "diff --git a/tools/guarda_autocura.py b/tools/guarda_autocura.py\n"
            "deleted file mode 100644\n--- a/tools/guarda_autocura.py\n+++ /dev/null\n"
            "@@ -1 +0,0 @@\n-# guarda\n",
            "apaga arquivo",
        ),
        # apagar um teste
        (
            "diff --git a/tests/unit/test_contas.py b/tests/unit/test_contas.py\n"
            "deleted file mode 100644\n--- a/tests/unit/test_contas.py\n+++ /dev/null\n"
            "@@ -1,11 +0,0 @@\n" + "".join(f"-{linha}\n" for linha in range(11)),
            "apaga arquivo",
        ),
        # o pacote raiz (o guarda antigo morria junto - A2)
        (
            "--- a/src/orion/__init__.py\n+++ b/src/orion/__init__.py\n@@ -0,0 +1 @@\n+import os\n",
            "protegido",
        ),
    ],
)
def test_brechas_da_revisao_sao_recusadas_pelo_git(projeto, tmp_path, guarda, diff, motivo):
    proposta = _preparar(projeto, tmp_path, guarda, diff)
    assert proposta.estado in ("recusada", "falhou"), proposta.resultado
    assert motivo in proposta.resultado, proposta.resultado
    assert (projeto / "tools" / "guarda_autocura.py").exists()
    assert (projeto / "tests" / "unit" / "test_contas.py").exists()


def test_diff_que_desliga_os_testes_nao_passa(projeto, tmp_path, guarda):
    """A1: acrescentar `pytestmark = pytest.mark.skip` fazia tudo "passar"."""
    diff = (
        "--- a/tests/unit/test_contas.py\n+++ b/tests/unit/test_contas.py\n"
        "@@ -1,3 +1,5 @@\n+import pytest\n+pytestmark = pytest.mark.skip\n"
        " import sys\n from pathlib import Path\n"
        " sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))\n"
    )
    proposta = _preparar(projeto, tmp_path, guarda, diff)
    assert proposta.estado == "recusada" and "skip" in proposta.resultado


def test_skip_disfarcado_e_pego_pela_contagem_dos_testes(projeto, tmp_path, guarda):
    """A1, a segunda trava: um skip que escapa das palavras ('sk' + 'ip') e
    pego pela contagem. Aqui os 2 testes FALHAM antes (o defeito esta no
    codigo) e o diff os "conserta" pulando: pulados vai de 0 para 2."""
    diff = (
        "--- a/tests/unit/test_contas.py\n+++ b/tests/unit/test_contas.py\n"
        "@@ -1,3 +1,5 @@\n+import pytest\n+pytestmark = getattr(pytest.mark, 'sk' + 'ip')\n"
        " import sys\n from pathlib import Path\n"
        " sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))\n"
    )
    proposta = _preparar(projeto, tmp_path, guarda, diff)
    assert proposta.estado == "falhou", proposta.resultado
    assert "pulados: 0 -> 2" in proposta.resultado


def test_conserto_que_quebra_o_teste_nao_fica_pronto(projeto, tmp_path, guarda):
    proposta = _preparar(projeto, tmp_path, guarda, CONSERTO_ERRADO, "p2")
    assert proposta.estado == "falhou" and "testes falharam" in proposta.resultado
    assert "autocura/p2" not in _git(projeto, "branch", "--list", "autocura/*").stdout


def test_conserto_sem_teste_que_o_cubra_nao_fica_pronto(projeto, tmp_path, guarda):
    (projeto / "src" / "solto.py").write_text("y = 1\n", encoding="utf-8")
    _git(projeto, "add", "-A")
    _git(projeto, "commit", "-q", "-m", "solto")
    diff = "--- a/src/solto.py\n+++ b/src/solto.py\n@@ -1 +1 @@\n-y = 1\n+y = 2\n"
    proposta = _preparar(projeto, tmp_path, guarda, diff)
    assert proposta.estado == "falhou" and "nenhum teste" in proposta.resultado


def test_contagem_do_pytest():
    from orion.autocura.oficina import contagem_pytest

    assert contagem_pytest("....\n3 passed, 1 skipped in 0.1s") == {
        "passed": 3,
        "skipped": 1,
        "failed": 0,
        "error": 0,
    }
    assert contagem_pytest("1 failed, 2 passed, 1 error in 1s")["error"] == 1
    # o resumo NAO e a ultima linha quando ha aviso no stderr depois dele
    saida = "..\n2 passed in 0.05s\nPytestDeprecationWarning: o loop scope nao foi definido"
    assert contagem_pytest(saida)["passed"] == 2


# --- bug pequeno x o resto -------------------------------------------------


def test_bug_pequeno_e_o_que_ele_aplica_sozinho():
    from orion.autocura.oficina import pequeno

    def p(**campos):
        return Proposta("x", "m", "", **campos)

    assert pequeno(p(arquivos=["src/orion/mission/internet.py"], linhas=4))
    assert not pequeno(p(arquivos=["src/orion/mission/internet.py"], linhas=40))
    assert not pequeno(p(arquivos=["a.py", "b.py"], linhas=4))
    assert not pequeno(p(arquivos=["motion_core/navigation/navigation_core.py"], linhas=2))
    assert not pequeno(p(arquivos=["motion_core/behavior/impulsos.py"], linhas=2))
    assert not pequeno(p(arquivos=["src/orion/mission/x.py"], linhas=2, tipo="melhoria"))


@pytest.mark.parametrize(
    "arquivo",
    [
        # os que a lista de proibidos esqueceu (revisao 18/11, B1)
        "motion_core/lidar/stl50b2.py",
        "motion_core/webui/server.py",
        "motion_core/desligamento.py",
        "motion_core/memory/database.py",
        "motion_core/vision/qualquer.py",
        "motion_core/__init__.py",
        # pasta que ainda nem existe: fica de fora ate gente decidir
        "motion_core/pasta_nova/x.py",
        # dentro das pastas liberadas, os que mexem no corpo ou na crianca
        "src/orion/mission/mission_planner.py",
        "src/orion/mission/comando_local.py",
        "src/orion/mission/acoes_faladas.py",
        "src/orion/mission/midia.py",
        "src/orion/display/tocador.py",
        "src/orion/kernel/event_bus.py",
        "tools/guarda_autocura.py",
    ],
)
def test_bug_pequeno_so_onde_nada_move_o_robo(arquivo):
    from orion.autocura.oficina import pequeno

    assert not pequeno(Proposta("x", "m", "", arquivos=[arquivo], linhas=2))


def test_bug_pequeno_vale_nas_pastas_liberadas():
    from orion.autocura.oficina import pequeno

    for arquivo in ("src/orion/ensino/aulas.py", "src/orion/display/rosto_desenho.py"):
        assert pequeno(Proposta("x", "m", "", arquivos=[arquivo], linhas=2)), arquivo


def test_sem_o_guarda_no_systemd_nao_aplica(projeto, tmp_path, guarda):
    """B3: o arquivo do guarda carregar nao prova que o systemd o roda."""
    oficina = _oficina(projeto, tmp_path, guarda)
    oficina.preparar(Proposta("p9", "dobro", CONSERTO))
    oficina.aprovar("p9", "dono")
    (tmp_path / "systemd-user" / "timers.target.wants" / "orion-autocura-guarda.timer").unlink()
    fala = oficina.aplicar(oficina.ler("p9"), "orion-motion")
    assert "falta instalar o timer do guarda" in fala
    assert "x + 2" in (projeto / "src" / "contas.py").read_text(encoding="utf-8")


def test_guarda_que_nao_consegue_voltar_tenta_de_novo(projeto, tmp_path, guarda):
    """B4: o reset falhou e ele marcava "revertido" - nunca mais tentava."""
    antes = _aplicado(projeto, tmp_path, guarda)
    dados = projeto / "data" / "autocura"
    falhar = {"sim": True}

    def git(raiz, *args):
        if args[0] == "reset" and falhar["sim"]:
            return 1, "fatal: index.lock existe"
        return guarda._git(raiz, *args)

    assert "NAO consegui voltar" in guarda.reverter(projeto, dados, "teste", git=git)
    assert guarda.em_observacao(dados) is not None, "desistiu depois de uma falha"
    guarda.reverter(projeto, dados, "teste", git=git)
    avisos = dados / "avisos.jsonl"
    texto_avisos = avisos.read_text(encoding="utf-8") if avisos.exists() else ""
    assert texto_avisos.count("NAO consegui voltar") == 1, "avisa so na primeira falha"

    falhar["sim"] = False
    assert "Voltei" in guarda.reverter(projeto, dados, "teste", git=git)
    assert _git(projeto, "rev-parse", "HEAD").stdout.strip() == antes
    assert guarda.em_observacao(dados) is None


# --- aprovar, aplicar e voltar ---------------------------------------------


def test_aplicar_so_o_aprovado_e_pelo_id(projeto, tmp_path, guarda):
    """A7: aplicar pegava "a pronta mais recente", e nao a anunciada."""
    reinicios = []
    oficina = _oficina(projeto, tmp_path, guarda, reinicios)
    proposta = oficina.preparar(Proposta("p1", "dobro", CONSERTO))
    assert proposta.estado == "pronta", proposta.resultado
    assert "nao foi aprovado" in oficina.aplicar(proposta, "orion-motion")
    assert "x + 2" in (projeto / "src" / "contas.py").read_text(encoding="utf-8")

    assert "aprovada" in oficina.aprovar("p1", "dono (SSH)")
    proposta = oficina.ler("p1")
    assert "Apliquei" in oficina.aplicar(proposta, "orion-motion")
    assert "x * 2" in (projeto / "src" / "contas.py").read_text(encoding="utf-8")
    assert reinicios and reinicios[0][-1] == "orion-motion"
    dados = projeto / "data" / "autocura"
    assert guarda.em_observacao(dados)["arquivos"] == ["src/contas.py"]
    assert guarda.confirmar(dados) is True


def test_codigo_mudou_depois_do_teste_nao_aplica(projeto, tmp_path, guarda):
    oficina = _oficina(projeto, tmp_path, guarda)
    oficina.preparar(Proposta("p4", "dobro", CONSERTO))
    oficina.aprovar("p4", "dono")
    (projeto / "LEIAME").write_text("o dono mexeu\n", encoding="utf-8")
    _git(projeto, "add", "-A")
    _git(projeto, "commit", "-q", "-m", "dono")
    assert "mudou depois" in oficina.aplicar(oficina.ler("p4"), "orion-motion")


def _aplicado(projeto, tmp_path, guarda):
    (projeto / "anotacao.txt").write_text("versao commitada\n", encoding="utf-8")
    _git(projeto, "add", "-A")
    _git(projeto, "commit", "-q", "-m", "anotacao")
    oficina = _oficina(projeto, tmp_path, guarda)
    antes = _git(projeto, "rev-parse", "HEAD").stdout.strip()
    oficina.preparar(Proposta("p5", "dobro", CONSERTO))
    oficina.aprovar("p5", "dono")
    oficina.aplicar(oficina.ler("p5"), "orion-motion")
    return antes


def test_guarda_volta_se_nao_subir_tres_vezes(projeto, tmp_path, guarda):
    antes = _aplicado(projeto, tmp_path, guarda)
    dados = projeto / "data" / "autocura"
    (projeto / "anotacao.txt").write_text("nao apague\n", encoding="utf-8")  # sem commit
    for _ in range(guarda.MAX_TENTATIVAS):
        assert guarda.antes_de_subir(projeto, dados) is None
    feito = guarda.antes_de_subir(projeto, dados)
    assert feito and feito.startswith("Voltei para a versao anterior")
    assert _git(projeto, "rev-parse", "HEAD").stdout.strip() == antes
    assert (projeto / "anotacao.txt").read_text(encoding="utf-8") == "nao apague\n", (
        "--keep, nunca --hard: o trabalho do dono sem commit fica"
    )
    assert guarda.antes_de_subir(projeto, dados) is None  # uma volta so


def test_guarda_funciona_com_o_codigo_do_robo_quebrado(projeto, tmp_path, guarda):
    """A2: o guarda importava o robo; com src/orion quebrado ele morria junto.
    Agora e um arquivo so, que roda com o python do SISTEMA, sem o src."""
    _aplicado(projeto, tmp_path, guarda)
    (projeto / "src" / "orion" / "__init__.py").write_text("raise SystemExit('quebrado')\n")
    script = RAIZ_REPO / "tools" / "guarda_autocura.py"
    dados = projeto / "data" / "autocura"
    for _ in range(guarda.MAX_TENTATIVAS + 1):
        feito = subprocess.run(
            [
                sys.executable,
                "-I",
                str(script),
                "antes",
                "--raiz",
                str(projeto),
                "--dados",
                str(dados),
            ],
            capture_output=True,
            text=True,
        )
        assert feito.returncode == 0
    assert "Voltei" in feito.stdout


def test_prazo_de_fora_volta_o_processo_que_travou(projeto, tmp_path, guarda):
    """A3: o processo que sobe e TRAVA nunca se observa - o timer volta."""
    antes = _aplicado(projeto, tmp_path, guarda)
    dados = projeto / "data" / "autocura"
    reinicios = []
    agora = time.time()
    assert guarda.vigiar(projeto, dados, reiniciar=reinicios.append, agora=lambda: agora) is None
    feito = guarda.vigiar(
        projeto,
        dados,
        reiniciar=reinicios.append,
        agora=lambda: agora + guarda.PRAZO_OBSERVACAO_S + 1,
    )
    assert feito and "Voltei" in feito and reinicios == ["orion-motion"]
    assert _git(projeto, "rev-parse", "HEAD").stdout.strip() == antes


def test_guarda_nao_volta_se_o_dono_ja_mexeu_depois(projeto, tmp_path, guarda):
    _aplicado(projeto, tmp_path, guarda)
    (projeto / "novo.txt").write_text("dono\n", encoding="utf-8")
    _git(projeto, "add", "-A")
    _git(projeto, "commit", "-q", "-m", "dono depois")
    depois = _git(projeto, "rev-parse", "HEAD").stdout.strip()
    assert "nao voltei nada" in guarda.reverter(projeto, projeto / "data" / "autocura", "teste")
    assert _git(projeto, "rev-parse", "HEAD").stdout.strip() == depois


def test_ferramenta_do_guarda_nao_mexe_em_dados_reais(tmp_path):
    """A10: o teste antigo rodava o guarda contra o data/ do repositorio REAL."""
    script = RAIZ_REPO / "tools" / "guarda_autocura.py"
    for acao in ("antes", "vigiar"):
        feito = subprocess.run(
            [
                sys.executable,
                str(script),
                acao,
                "--raiz",
                str(tmp_path),
                "--dados",
                str(tmp_path / "d"),
            ],
            capture_output=True,
            text=True,
        )
        assert feito.returncode == 0 and not (tmp_path / "d").exists()


# --- aprovar pelo Pi -------------------------------------------------------


def test_aprovar_pela_ferramenta_do_pi(projeto, tmp_path, guarda):
    import importlib.util

    especificacao = importlib.util.spec_from_file_location(
        "ferramenta_autocura", RAIZ_REPO / "tools" / "autocura.py"
    )
    ferramenta = importlib.util.module_from_spec(especificacao)
    especificacao.loader.exec_module(ferramenta)

    _oficina(projeto, tmp_path, guarda).preparar(Proposta("p7", "dobro", CONSERTO))
    falas = []
    assert ferramenta.main(["listar"], raiz=projeto, saida=falas.append) == 0
    assert "p7" in falas[0] and "pronta" in falas[0]
    falas.clear()
    ferramenta.main(["ver", "p7"], raiz=projeto, saida=falas.append)
    assert "x * 2" in "\n".join(falas)
    falas.clear()
    ferramenta.main(["aprovar", "p7"], raiz=projeto, saida=falas.append)
    assert "aprovada" in falas[0]
    assert _oficina(projeto, tmp_path, guarda).ler("p7").estado == "aprovada"
    assert ferramenta.main(["aprovar", "../../etc"], raiz=projeto, saida=falas.append) == 1


# ---------------------------------------------------------------- medico


LOG = """2026-11-17 10:00:01 [INFO] tudo bem
2026-11-17 10:00:02 [ERROR] falhou
Traceback (most recent call last):
  File "/usr/lib/python3.13/asyncio/tasks.py", line 50, in run
    x()
  File "{raiz}/src/contas.py", line 2, in dobro
    return x + 2
TypeError: can only concatenate str (not "int") to str
2026-11-17 10:00:03 [INFO] segue
Traceback (most recent call last):
  File "/usr/lib/python3.13/json/__init__.py", line 9, in loads
    y()
ValueError: so biblioteca, nao e codigo dele
"""


def test_medico_acha_so_erro_no_codigo_dele(projeto):
    erros = medico.erros_no_log(LOG.format(raiz=projeto.as_posix()), projeto)
    assert len(erros) == 1
    erro = erros[0]
    assert erro.quadros == [("src/contas.py", 2)]
    assert erro.assinatura == "src/contas.py:2:TypeError"
    texto = medico.pedido(erro, projeto, "MEU CODIGO (1 modulos)")
    assert "TypeError" in texto and "    2>     return x + 2" in texto
    assert "MEU CODIGO" in texto


def test_extrair_diff():
    assert medico.extrair_diff("```diff\n" + CONSERTO + "```") == CONSERTO
    assert medico.extrair_diff("SEM CONSERTO") is None
    assert medico.extrair_diff("acho que e so trocar o + por *") is None


def test_cada_erro_ganha_uma_tentativa_so(tmp_path):
    tentados = medico.Tentados(tmp_path / "t.json")
    tentados.marcar("a.py:1:TypeError")
    assert medico.Tentados(tmp_path / "t.json").ja("a.py:1:TypeError")


def test_pedido_de_melhoria_traz_a_experiencia_e_o_codigo(projeto):
    texto = medico.pedido_melhoria(
        {"situacao": "dobro", "falhas": 7, "total": 9, "ultimo_falhou": "deu 7 e nao 10"},
        ["src/contas.py"],
        projeto,
    )
    assert "'dobro' falhou 7 de 9 vezes" in texto and "deu 7 e nao 10" in texto
    assert "def dobro" in texto


# ---------------------------------------------------------------- conhecer tudo de si


def test_mapa_do_codigo_e_das_capacidades_do_proprio_repo():
    from orion.autocura import mapa

    mods = mapa.modulos(RAIZ_REPO)
    caminhos = {m.caminho for m in mods}
    assert "src/orion/autocura/mapa.py" in caminhos
    assert "motion_core/navigation/navigation_core.py" in caminhos
    resumo = {m.caminho: m.resumo for m in mods}["src/orion/autocura/mapa.py"]
    assert resumo.startswith("Conhecer todo o proprio codigo")

    caps = mapa.capacidades(RAIZ_REPO)
    nomes = {n for n, _ in caps["faladas"]}
    assert {"me_siga", "ver_meus_sistemas", "tentar_se_melhorar"} <= nomes
    assert "aplicar_conserto" not in nomes, "aprovar pela conversa saiu (A6)"
    assert any(n == "explorar" for n, _ in caps["da_ia"])
    assert any(n == "vigilancia_obstaculo" for n, _ in caps["comportamentos"])
    curto = mapa.texto_capacidades(caps)
    assert curto.startswith(f"Sei fazer {len(caps['faladas'])} coisas")
    assert "MEU CODIGO" in mapa.texto_modulos(mods, limite=5)


def test_onde_aparece(projeto):
    from orion.autocura import mapa

    (projeto / "tools" / "x.py").write_text("dobro dobro\n", encoding="utf-8")
    assert mapa.onde_aparece(projeto, "dobro") == ["tools/x.py"]


# ---------------------------------------------------------------- servico


class _Bus:
    def __init__(self):
        self.publicados = []
        self.assinados = {}

    def subscribe(self, topico, f, *a):
        self.assinados[topico] = f

    async def publish(self, topico, dados):
        self.publicados.append((topico, dados))


def _servico(projeto, tmp_path, guarda, **kwargs):
    from orion.autocura.servico import ServicoAutocura

    log = projeto / "data" / "logs" / "motion_core.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    if not log.exists():
        log.write_text(LOG.format(raiz=projeto.as_posix()), encoding="utf-8")
    bus = _Bus()
    servico = ServicoAutocura(
        bus,
        projeto,
        "orion-motion",
        log,
        guarda=guarda,
        oficina=_oficina(projeto, tmp_path, guarda),
        **kwargs,
    )
    return servico, bus


@pytest.mark.asyncio
async def test_bug_pequeno_ele_aplica_sozinho_mas_so_parado(
    projeto, tmp_path, guarda, monkeypatch
):
    """Dono, 17/11: "auto atualizacao de pequenos bugs" - e A9: so parado."""

    async def ia(prompt_sistema, texto):
        return "Aqui esta:\n```diff\n" + CONSERTO + "```"

    # O projeto de teste conserta `src/contas.py`; o que se prova aqui e o "so
    # parado", e nao a lista de pastas (essa tem teste proprio, B1).
    from orion.autocura import oficina as modulo_oficina

    monkeypatch.setattr(modulo_oficina, "PEQUENO_SO_EM", ("src/contas.py",))
    relogio = [1000.0]
    servico, bus = _servico(projeto, tmp_path, guarda, pedir_ia=ia, agora=lambda: relogio[0])
    fala = await servico.consertar()
    assert "bug pequeno" in fala, fala

    await servico._ao_mudar_modo(Evento("navigation.mode_changed", {"modo": "FOLLOW"}))
    await servico.aplicar_aprovadas()
    assert "x + 2" in (projeto / "src" / "contas.py").read_text(encoding="utf-8"), (
        "andando, ele nao reinicia"
    )
    await servico._ao_mudar_modo(Evento("navigation.mode_changed", {"modo": "HOLD"}))
    # B2: em HOLD, mas o Notebook acabou de mandar as rodas girarem direto
    servico.corpo_comandado()
    await servico.aplicar_aprovadas()
    assert "x + 2" in (projeto / "src" / "contas.py").read_text(encoding="utf-8"), (
        "as rodas acabaram de receber comando: ele nao reinicia"
    )
    relogio[0] += 60.0
    await servico.aplicar_aprovadas()
    assert "x * 2" in (projeto / "src" / "contas.py").read_text(encoding="utf-8")
    assert any("Apliquei" in d.get("texto", "") for _, d in bus.publicados)
    assert await servico.consertar() == (
        "Olhei o meu log e nao achei erro novo no meu codigo para consertar."
    )


@pytest.mark.asyncio
async def test_conserto_grande_espera_o_dono(projeto, tmp_path, guarda):
    async def ia(prompt_sistema, texto):
        return "```diff\n" + CONSERTO + "```"

    servico, _ = _servico(projeto, tmp_path, guarda, pedir_ia=ia, aplicar_pequenos_sozinho=False)
    fala = await servico.consertar()
    assert "espera o meu criador aprovar no Pi" in fala
    await servico.aplicar_aprovadas()
    assert "x + 2" in (projeto / "src" / "contas.py").read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_melhoria_nunca_e_aplicada_sozinha(projeto, tmp_path, guarda):
    async def ia(prompt_sistema, texto):
        assert "MELHORAR" in prompt_sistema
        return "```diff\n" + CONSERTO + "```"

    async def lembrar():
        return [{"situacao": "dobro", "falhas": 7, "total": 9}]

    # onde a situacao e decidida (o mapa procura nas pastas do robo)
    (projeto / "tools" / "decide.py").write_text("# usa dobro\n", encoding="utf-8")
    servico, _ = _servico(projeto, tmp_path, guarda, pedir_ia=ia, lembrar=lembrar)
    fala = await servico.melhorar()
    assert "uma melhoria" in fala and "aprovar no Pi" in fala
    assert servico._oficina.todas()[-1].estado == "pronta"


@pytest.mark.asyncio
async def test_nada_aprova_pela_conversa(projeto, tmp_path, guarda):
    """A6: o pedido de aplicar pela conversa nem e mais escutado."""
    servico, bus = _servico(projeto, tmp_path, guarda)
    assert "sistema.aplicar_conserto" not in bus.assinados
    assert "sistema.descartar_conserto" not in bus.assinados


@pytest.mark.asyncio
async def test_consertar_roda_fora_do_despacho_do_barramento(
    projeto, tmp_path, guarda, monkeypatch
):
    """A4: o conserto inteiro rodava dentro do handler e travava o bus do Pi."""
    from orion.kernel import tarefas

    disparadas = []
    monkeypatch.setattr(
        tarefas, "disparar", lambda coro, nome: disparadas.append(nome) or coro.close()
    )
    servico, bus = _servico(projeto, tmp_path, guarda)
    await bus.assinados["sistema.consertar_pedido"](Evento("sistema.consertar_pedido", {}))
    await bus.assinados["sistema.melhorar_pedido"](Evento("sistema.melhorar_pedido", {}))
    assert disparadas == ["autocura_consertar", "autocura_melhorar"]


def test_saude_so_conta_erro_no_codigo_mexido(projeto, tmp_path, guarda):
    """A8: qualquer traceback (uma queda do LiDAR) desfazia um conserto bom."""
    servico, _ = _servico(projeto, tmp_path, guarda)
    log = projeto / "data" / "logs" / "motion_core.log"
    outro = (
        "Traceback (most recent call last):\n"
        f'  File "{projeto.as_posix()}/src/outro.py", line 3, in f\n'
        "    g()\nOSError: lidar caiu\n"
    )
    with log.open("a", encoding="utf-8") as arquivo:
        arquivo.write(outro)
    assert servico.saudavel(["src/contas.py"]), "erro em outro arquivo nao desfaz"
    with log.open("a", encoding="utf-8") as arquivo:
        arquivo.write(LOG.format(raiz=projeto.as_posix()))
    assert not servico.saudavel(["src/contas.py"])


@pytest.mark.asyncio
async def test_leitura_do_sensor_vai_ao_inventario(projeto, tmp_path, guarda):
    """A10: o MPU6050 publicava `sensor.imu` a 1 Hz e ninguem assinava."""
    servico, bus = _servico(projeto, tmp_path, guarda)
    servico.leituras["MPU6050"] = {"aceleracao_g": [0, 0, 1.0]}
    assert "MPU6050: aceleracao_g [0, 0, 1.0]" in servico.inventario()
    assert not any(t == "sensor.imu" for t, _ in bus.publicados)


def test_vigiar_nao_derruba_com_volta_que_falha(projeto, tmp_path, guarda):
    servico, bus = _servico(projeto, tmp_path, guarda)

    async def quebra(*a):
        raise RuntimeError("bus fora")

    bus.publish = quebra

    async def rodar():
        tarefa = asyncio.create_task(servico.vigiar())
        await asyncio.sleep(0.05)
        assert not tarefa.done()
        tarefa.cancel()

    asyncio.run(rodar())


# ---------------------------------------------------------------- Notebook


async def _controle(hora=15):
    pedidos, falas = [], []

    async def pedir(topico, dados):
        pedidos.append(topico)

    async def falar(texto):
        falas.append(texto)

    from orion.kernel.event_bus import EventBus

    controle = ControleSistema(
        EventBus(),
        pedir,
        falar,
        relogio=lambda: time.struct_time((2026, 11, 17, hora, 0, 0, 0, 321, 0)),
    )
    return controle, pedidos, falas


@pytest.mark.asyncio
async def test_a_conversa_so_pede_e_nunca_aprova():
    controle, pedidos, _ = await _controle()
    for acao in ("inventario", "capacidades", "consertar", "melhorar"):
        await controle.executar(acao)
    assert pedidos == [
        "sistema.inventario_pedido",
        "sistema.capacidades_pedido",
        "sistema.consertar_pedido",
        "sistema.melhorar_pedido",
    ]
    for acao in ("aplicar", "descartar"):
        with pytest.raises(ValueError):
            await controle.executar(acao)


@pytest.mark.asyncio
async def test_avisos_sao_falados_menos_de_madrugada():
    controle, _, falas = await _controle()
    await controle._ao_aviso(Evento("sistema.aviso", {"texto": "Achei um MPU6050."}))
    assert falas == ["Achei um MPU6050."]
    noite, _, falas_noite = await _controle(hora=3)
    await noite._ao_aviso(Evento("sistema.aviso", {"texto": "Achei um MPU6050."}))
    assert falas_noite == []


@pytest.mark.asyncio
async def test_inventario_pedido_e_falado_resumido():
    controle, _, falas = await _controle()
    texto = "\n".join(
        [
            "MEUS SISTEMAS POR DENTRO (pi-os, x):",
            "- codigo: a em b",
            "- servicos: orion-motion active",
            "- USB (1): CP2102",
            "- temperatura: 48 C",
            "- disco livre: 300 GB",
        ]
    )
    await controle._ao_inventario(Evento("sistema.inventario", {"texto": texto, "pedido": True}))
    assert falas == [_resumo_falado(texto)] and "disco livre" not in falas[0]


def test_pedidos_da_autocura_sem_ia():
    from orion.mission.comando_local import casar

    for fala, acao in (
        ("Atom, como voce esta por dentro?", "ver_meus_sistemas"),
        ("o que voce sabe fazer?", "contar_o_que_sei_fazer"),
        ("tenta se consertar", "tentar_se_consertar"),
        ("tenta se melhorar", "tentar_se_melhorar"),
    ):
        casamento = casar(fala)
        assert casamento is not None and casamento.acao.nome == acao, fala
    for fala in ("pode aplicar o conserto", "aplica o conserto"):
        casamento = casar(fala)
        assert casamento is None or "conserto" not in casamento.acao.nome


@pytest.mark.asyncio
async def test_planner_entrega_ao_sistema():
    from orion.mission import mission_planner as mp

    class Ia:
        async def responder(self, *a, **k):
            raise AssertionError

    pedidos = []

    async def sistema(acao):
        pedidos.append(acao)
        return "Vou ler os meus erros."

    planner = mp.MissionPlanner(Ia(), pedir_ao_sistema=sistema)
    fala = await planner._cumprir_acao_pedida("#acao:tentar_se_consertar", "tenta se consertar")
    assert fala == "Vou ler os meus erros." and pedidos == ["consertar"]
