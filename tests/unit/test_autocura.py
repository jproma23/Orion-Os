"""Autocura (2026-11-17): se conhecer, reconhecer modulos, e se consertar com volta.

A oficina e o guarda rodam com um REPOSITORIO GIT DE VERDADE numa pasta
temporaria: um modulo com defeito, um teste que o pega, e o conserto passando
por copia separada, testes, aprovacao, aplicacao e volta.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from orion.autocura import dispositivos as disp
from orion.autocura import guarda, medico
from orion.autocura import inventario as inv
from orion.autocura.oficina import Oficina, Proposta, examinar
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


# ---------------------------------------------------------------- degrau 3: examinar


DIFF_OK = """--- a/src/mod.py
+++ b/src/mod.py
@@ -1 +1 @@
-x = 1
+x = 2
"""


@pytest.mark.parametrize(
    "diff, motivo",
    [
        (DIFF_OK.replace("src/mod.py", "src/orion/autocura/oficina.py"), "protegido"),
        (DIFF_OK.replace("src/mod.py", "tools/guarda_autocura.py"), "protegido"),
        (DIFF_OK.replace("src/mod.py", "config/secrets.env"), "protegido"),
        (DIFF_OK.replace("src/mod.py", "firmware/corpo_ws/src/main.cpp"), "protegido"),
        (DIFF_OK.replace("src/mod.py", "config/orion.yaml"), "so codigo Python"),
        (DIFF_OK.replace("src/mod.py", "../fora.py"), "fora do codigo"),
        (DIFF_OK.replace("src/mod.py", "tests/unit/test_x.py"), "apaga linha de teste"),
        ("isto nao e diff", "nao mexe em arquivo"),
    ],
)
def test_examinar_recusa(diff, motivo):
    _, problemas = examinar(diff)
    assert any(motivo in p for p in problemas), problemas


def test_examinar_aceita_conserto_pequeno_e_acrescentar_teste():
    arquivos, problemas = examinar(
        DIFF_OK + "--- a/tests/unit/test_x.py\n+++ b/tests/unit/test_x.py\n@@ -1 +1,2 @@\n x\n+y\n"
    )
    assert problemas == [] and arquivos == ["src/mod.py", "tests/unit/test_x.py"]


def test_examinar_recusa_conserto_grande_demais():
    grande = "--- a/src/m.py\n+++ b/src/m.py\n@@ -1 +1,130 @@\n" + "+x\n" * 130
    _, problemas = examinar(grande)
    assert any("linhas mudadas" in p for p in problemas)


# ---------------------------------------------------------------- degrau 3: oficina e guarda


def _git(raiz, *args):
    return subprocess.run(
        ["git", "-C", str(raiz), *args], capture_output=True, text=True, check=True
    )


@pytest.fixture
def projeto(tmp_path):
    """Um repositorio com um defeito (dobro soma em vez de multiplicar) e o
    teste que o pega."""
    if shutil.which("git") is None:
        pytest.skip("sem git")
    raiz = tmp_path / "robo"
    (raiz / "src").mkdir(parents=True)
    (raiz / "tests" / "unit").mkdir(parents=True)
    (raiz / "src" / "contas.py").write_text("def dobro(x):\n    return x + 2\n", encoding="utf-8")
    (raiz / "tests" / "unit" / "test_contas.py").write_text(
        textwrap.dedent(
            """\
            import sys
            from pathlib import Path
            sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
            import contas

            def test_dobro():
                assert contas.dobro(5) == 10
            """
        ),
        encoding="utf-8",
    )
    _git(raiz.parent, "init", "-q", str(raiz))
    _git(raiz, "config", "user.name", "dono")
    _git(raiz, "config", "user.email", "dono@casa")
    _git(raiz, "add", "-A")
    _git(raiz, "commit", "-q", "-m", "inicio")
    return raiz


CONSERTO = """--- a/src/contas.py
+++ b/src/contas.py
@@ -1,2 +1,2 @@
 def dobro(x):
-    return x + 2
+    return x * 2
"""
CONSERTO_ERRADO = CONSERTO.replace("x * 2", "x * 3")


def _oficina(projeto, tmp_path, reinicios):
    def executar(comando, prazo):
        if comando[:2] == ["systemctl", "--user"]:
            reinicios.append(comando)
            return 0, ""
        return inv.executar_de_verdade(comando, prazo)

    return Oficina(
        projeto, projeto / "data" / "autocura", tmp_path / "copias", executar, python=sys.executable
    )


def test_conserto_testado_aprovado_aplicado_e_confirmado(projeto, tmp_path):
    reinicios = []
    oficina = _oficina(projeto, tmp_path, reinicios)
    antes = _git(projeto, "rev-parse", "HEAD").stdout.strip()

    proposta = oficina.preparar(Proposta("p1", "dobro soma em vez de multiplicar", CONSERTO))
    assert proposta.estado == "pronta", proposta.resultado
    # testado numa COPIA: o codigo que roda ainda e o de antes
    assert "x + 2" in (projeto / "src" / "contas.py").read_text(encoding="utf-8")
    assert _git(projeto, "rev-parse", "HEAD").stdout.strip() == antes

    fala = oficina.aplicar(proposta, "orion-motion")
    assert "Apliquei" in fala
    assert "x * 2" in (projeto / "src" / "contas.py").read_text(encoding="utf-8")
    assert reinicios and reinicios[0][-1] == "orion-motion"

    dados = projeto / "data" / "autocura"
    assert guarda.em_observacao(dados)["anterior"] == antes
    assert guarda.confirmar(dados) is True
    assert guarda.em_observacao(dados) is None


def test_conserto_que_quebra_o_teste_nao_fica_pronto(projeto, tmp_path):
    oficina = _oficina(projeto, tmp_path, [])
    proposta = oficina.preparar(Proposta("p2", "errado", CONSERTO_ERRADO))
    assert proposta.estado == "falhou" and "testes falharam" in proposta.resultado
    assert oficina.aplicar(proposta, "orion-motion").startswith("Esse conserto nao esta pronto")
    ramos = _git(projeto, "branch", "--list", "autocura/*").stdout
    assert "autocura/p2" not in ramos, "o branch do conserto que falhou fica para tras"


def test_conserto_sem_teste_que_o_cubra_nao_fica_pronto(projeto, tmp_path):
    (projeto / "src" / "solto.py").write_text("y = 1\n", encoding="utf-8")
    _git(projeto, "add", "-A")
    _git(projeto, "commit", "-q", "-m", "solto")
    diff = "--- a/src/solto.py\n+++ b/src/solto.py\n@@ -1 +1 @@\n-y = 1\n+y = 2\n"
    proposta = _oficina(projeto, tmp_path, []).preparar(Proposta("p3", "solto", diff))
    assert proposta.estado == "falhou" and "nenhum teste" in proposta.resultado


def test_codigo_mudou_depois_do_teste_nao_aplica(projeto, tmp_path):
    oficina = _oficina(projeto, tmp_path, [])
    proposta = oficina.preparar(Proposta("p4", "dobro", CONSERTO))
    (projeto / "LEIAME").write_text("o dono mexeu\n", encoding="utf-8")
    _git(projeto, "add", "-A")
    _git(projeto, "commit", "-q", "-m", "dono")
    assert "mudou depois" in oficina.aplicar(proposta, "orion-motion")


def test_guarda_volta_se_nao_subir_tres_vezes(projeto, tmp_path):
    # um arquivo RASTREADO que o dono vai mudar sem commit: o --hard o apagaria
    # (um arquivo nao rastreado sobrevive aos dois, e nao provaria nada)
    (projeto / "anotacao.txt").write_text("versao commitada\n", encoding="utf-8")
    _git(projeto, "add", "-A")
    _git(projeto, "commit", "-q", "-m", "anotacao")
    oficina = _oficina(projeto, tmp_path, [])
    antes = _git(projeto, "rev-parse", "HEAD").stdout.strip()
    oficina.aplicar(oficina.preparar(Proposta("p5", "dobro", CONSERTO)), "orion-motion")
    dados = projeto / "data" / "autocura"
    # trabalho do dono sem commit, num arquivo que o conserto nao mexe
    (projeto / "anotacao.txt").write_text("nao apague\n", encoding="utf-8")

    for _ in range(guarda.MAX_TENTATIVAS):
        assert guarda.antes_de_subir(projeto, dados) is None
    feito = guarda.antes_de_subir(projeto, dados)
    assert feito and feito.startswith("Voltei para a versao anterior")
    assert _git(projeto, "rev-parse", "HEAD").stdout.strip() == antes
    assert "x + 2" in (projeto / "src" / "contas.py").read_text(encoding="utf-8")
    assert (projeto / "anotacao.txt").read_text(encoding="utf-8") == "nao apague\n", (
        "--keep, nunca --hard: o trabalho do dono sem commit fica"
    )
    avisos = (dados / "avisos.jsonl").read_text(encoding="utf-8")
    assert "Voltei" in avisos
    assert guarda.antes_de_subir(projeto, dados) is None  # uma volta so


def test_guarda_nao_volta_se_o_dono_ja_mexeu_depois(projeto, tmp_path):
    oficina = _oficina(projeto, tmp_path, [])
    oficina.aplicar(oficina.preparar(Proposta("p6", "dobro", CONSERTO)), "orion-motion")
    (projeto / "novo.txt").write_text("dono\n", encoding="utf-8")
    _git(projeto, "add", "-A")
    _git(projeto, "commit", "-q", "-m", "dono depois")
    depois = _git(projeto, "rev-parse", "HEAD").stdout.strip()
    texto = guarda.reverter(projeto, projeto / "data" / "autocura", "teste")
    assert "nao voltei nada" in texto
    assert _git(projeto, "rev-parse", "HEAD").stdout.strip() == depois


def test_ferramenta_do_guarda_roda_sozinha(tmp_path):
    """Sem pendente, o guarda nao faz nada - e nunca impede o servico de subir."""
    script = Path(__file__).resolve().parents[2] / "tools" / "guarda_autocura.py"
    feito = subprocess.run([sys.executable, str(script)], capture_output=True, text=True)
    assert feito.returncode == 0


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
    texto = medico.pedido(erro, projeto)
    assert "TypeError" in texto and "    2>     return x + 2" in texto


def test_extrair_diff():
    assert medico.extrair_diff("```diff\n" + CONSERTO + "```") == CONSERTO
    assert medico.extrair_diff("SEM CONSERTO") is None
    assert medico.extrair_diff("acho que e so trocar o + por *") is None


def test_cada_erro_ganha_uma_tentativa_so(tmp_path):
    tentados = medico.Tentados(tmp_path / "t.json")
    tentados.marcar("a.py:1:TypeError")
    assert medico.Tentados(tmp_path / "t.json").ja("a.py:1:TypeError")


# ---------------------------------------------------------------- servico


@pytest.mark.asyncio
async def test_servico_conserta_ponta_a_ponta_com_ia_falsa(projeto, tmp_path):
    from orion.autocura.servico import ServicoAutocura
    from orion.kernel.event_bus import EventBus

    log = projeto / "data" / "logs" / "motion_core.log"
    log.parent.mkdir(parents=True)
    log.write_text(LOG.format(raiz=projeto.as_posix()), encoding="utf-8")
    pedidos = []

    async def ia(prompt_sistema, texto):
        pedidos.append(texto)
        return "Aqui esta:\n```diff\n" + CONSERTO + "```"

    servico = ServicoAutocura(
        EventBus(),
        projeto,
        "orion-motion",
        log,
        pedir_ia=ia,
        oficina=_oficina(projeto, tmp_path, []),
    )
    fala = await servico.consertar()
    assert "os testes passaram" in fala and "Posso aplicar?" in fala
    assert await servico.consertar() == (
        "Olhei o meu log e nao achei erro novo no meu codigo para consertar."
    )
    assert len(pedidos) == 1
    assert "Apliquei" in servico.aplicar()


@pytest.mark.asyncio
async def test_servico_nao_aplica_sem_aprovacao():
    from orion.autocura.servico import ServicoAutocura

    avisos = []

    class Bus:
        def subscribe(self, *a):
            pass

        async def publish(self, topico, dados):
            avisos.append(dados.get("texto"))

    servico = ServicoAutocura(Bus(), Path("."), "orion-motion", Path("nao-existe.log"))
    await servico._ao_pedirem(Evento("sistema.aplicar_conserto", {}))
    assert avisos == ["So aplico um conserto com a aprovacao do meu criador."]


def test_saude_e_nenhum_traceback_novo_desde_a_partida(tmp_path):
    from orion.autocura.servico import ServicoAutocura

    log = tmp_path / "m.log"
    log.write_text("Traceback (most recent call last):\n  velho\nX: y\n", encoding="utf-8")

    class Bus:
        def subscribe(self, *a):
            pass

    servico = ServicoAutocura(Bus(), tmp_path, "orion-motion", log)
    assert servico.saudavel(), "erro de ANTES da partida nao conta"
    with log.open("a", encoding="utf-8") as arquivo:
        arquivo.write("Traceback (most recent call last):\n  novo\nX: y\n")
    assert not servico.saudavel()


# ---------------------------------------------------------------- Notebook


class _Relogio:
    def __init__(self):
        self.t = 1000.0


async def _controle(hora=15):
    relogio = _Relogio()
    pedidos, falas = [], []

    async def pedir(topico, dados):
        pedidos.append((topico, dados))

    async def falar(texto):
        falas.append(texto)

    from orion.kernel.event_bus import EventBus

    controle = ControleSistema(
        EventBus(),
        pedir,
        falar,
        familia=[
            {"nome": "João Paulo", "relacao": "criador"},
            {"nome": "Kamal", "relacao": "irmao"},
        ],
        agora=lambda: relogio.t,
        relogio=lambda: time.struct_time((2026, 11, 17, hora, 0, 0, 0, 321, 0)),
    )
    return controle, relogio, pedidos, falas


@pytest.mark.asyncio
async def test_aplicar_so_com_o_criador_visto_pela_camera():
    controle, relogio, pedidos, _ = await _controle()
    assert "meu criador aqui na minha frente" in await controle.executar("aplicar")
    await controle._ao_ver(Evento("vision.person_recognized", {"nome": "Kamal"}))
    assert "meu criador" in await controle.executar("aplicar")
    assert pedidos == []

    await controle._ao_ver(Evento("vision.person_recognized", {"nome": "João Paulo"}))
    assert await controle.executar("aplicar") == "Combinado, João Paulo. Vou aplicar o conserto."
    assert pedidos == [("sistema.aplicar_conserto", {"aprovado_por": "João Paulo"})]

    relogio.t += 61  # saiu da frente da camera ha mais de 1 min
    assert "meu criador" in await controle.executar("aplicar")


@pytest.mark.asyncio
async def test_avisos_sao_falados_menos_de_madrugada():
    controle, _, _, falas = await _controle()
    await controle._ao_aviso(Evento("sistema.aviso", {"texto": "Achei um MPU6050."}))
    assert falas == ["Achei um MPU6050."]
    noite, _, _, falas_noite = await _controle(hora=3)
    await noite._ao_aviso(Evento("sistema.aviso", {"texto": "Achei um MPU6050."}))
    assert falas_noite == []


@pytest.mark.asyncio
async def test_inventario_pedido_e_falado_resumido():
    controle, _, pedidos, falas = await _controle()
    assert await controle.executar("inventario") == "Vou olhar meus sistemas por dentro."
    assert pedidos == [("sistema.inventario_pedido", {})]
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
    assert falas == [_resumo_falado(texto)]
    assert "disco livre" not in falas[0]  # o resumo falado e curto


def test_pedidos_da_autocura_sem_ia():
    from orion.mission.comando_local import casar

    for fala, acao in (
        ("Atom, como voce esta por dentro?", "ver_meus_sistemas"),
        ("tenta se consertar", "tentar_se_consertar"),
        ("pode aplicar o conserto", "aplicar_conserto"),
        ("joga fora o conserto", "descartar_conserto"),
    ):
        casamento = casar(fala)
        assert casamento is not None and casamento.acao.nome == acao, fala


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
    assert await planner._cumprir_acao_pedida(
        "#acao:tentar_se_consertar", "tenta se consertar"
    ) == ("Vou ler os meus erros.")
    assert pedidos == ["consertar"]


def test_proposta_guardada_e_lida(tmp_path):
    oficina = Oficina(tmp_path, tmp_path / "dados")
    proposta = Proposta("x1", "motivo", CONSERTO, estado="pronta")
    oficina.guardar(proposta)
    assert oficina.ler("x1") == proposta
    assert oficina.pronta_mais_recente().id == "x1"
    assert (
        json.loads((tmp_path / "dados" / "propostas" / "x1.json").read_text())["estado"] == "pronta"
    )


def test_vigiar_nao_derruba_com_volta_que_falha():
    from orion.autocura.servico import ServicoAutocura

    class Bus:
        def subscribe(self, *a):
            pass

        async def publish(self, *a):
            raise RuntimeError("bus fora")

    servico = ServicoAutocura(Bus(), Path("."), "orion-motion", Path("x.log"))

    async def rodar():
        tarefa = asyncio.create_task(servico.vigiar())
        await asyncio.sleep(0.05)
        assert not tarefa.done()
        tarefa.cancel()

    asyncio.run(rodar())
