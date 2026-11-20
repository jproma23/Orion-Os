"""Degrau 2: reconhecer o que plugam nele, e ligar sozinho o que e so leitura.

Dono (2026-11-17): *"quero colocar um modulo nele tipo um MPU6050 e pedir para
ele reconhecer e configurar e ele sozinho fazer"*, *"ou um dispositivo USB"*.

## Como ele reconhece

- **I2C**: varre o barramento (cada endereco que responde) e, quando o chip
  tem um REGISTRO DE IDENTIDADE, le esse registro. So o endereco engana: no
  0x68 moram o MPU6050 e o relogio DS3231; o registro 0x75 separa os dois
  (0x68 = MPU6050). Sem identidade conferida, ele diz "provavelmente".
- **USB**: fabricante e produto (VID:PID) do /sys - os mesmos que o `lsusb`
  mostra - num catalogo do que este robo ja usa ou costuma receber.

## O que ele faz sozinho

So liga o que e SO LEITURA e tem driver aqui (`DRIVERS`): ler um sensor nao
mexe em nada no mundo. Qualquer outra coisa (motor, rele, algo que ele nao
conhece) ele so AVISA o que achou - quem decide e o dono.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger("orion.autocura.dispositivos")


@dataclass(frozen=True)
class Candidato:
    nome: str
    descricao: str
    #: registro de identidade e os valores que confirmam (None = chip sem id)
    registro: int | None = None
    valores: tuple[int, ...] = ()
    #: nome em DRIVERS, se ele sabe ler sozinho
    driver: str = ""


#: Endereco I2C -> quem pode ser. A ordem importa: o primeiro cuja identidade
#: confere vence; sem identidade nenhuma, o primeiro sem registro e o palpite.
CATALOGO_I2C: dict[int, tuple[Candidato, ...]] = {
    **{
        endereco: (
            Candidato("MPU6050", "acelerometro e giroscopio de 6 eixos", 0x75, (0x68,), "mpu6050"),
            Candidato("MPU6500", "acelerometro e giroscopio de 6 eixos", 0x75, (0x70,)),
            Candidato(
                "MPU9250", "acelerometro, giroscopio e bussola (9 eixos)", 0x75, (0x71, 0x73)
            ),
            Candidato("DS3231", "relogio de tempo real"),
        )
        for endereco in (0x68, 0x69)
    },
    **{
        endereco: (
            Candidato("BME280", "temperatura, umidade e pressao", 0xD0, (0x60,)),
            Candidato("BMP280", "temperatura e pressao", 0xD0, (0x56, 0x57, 0x58)),
            Candidato("BME680", "temperatura, umidade, pressao e gas", 0xD0, (0x61,)),
        )
        for endereco in (0x76, 0x77)
    },
    0x1C: (Candidato("QMC6310", "bussola (magnetometro)", 0x00, (0x80,)),),
    0x0D: (Candidato("QMC5883L", "bussola (magnetometro)", 0x0D, (0xFF,)),),
    0x1E: (Candidato("HMC5883L", "bussola (magnetometro)", 0x0A, (0x48,)),),
    0x29: (Candidato("VL53L0X", "sensor de distancia a laser (ToF)", 0xC0, (0xEE,)),),
    0x23: (Candidato("BH1750", "sensor de luz"),),
    0x3C: (Candidato("SSD1306", "telinha OLED"),),
    0x3D: (Candidato("SSD1306", "telinha OLED"),),
    0x40: (Candidato("INA219 ou PCA9685", "medidor de corrente ou driver de servos"),),
    0x48: (Candidato("ADS1115", "conversor analogico-digital"),),
    0x5A: (Candidato("MLX90614", "termometro infravermelho"),),
    0x27: (Candidato("PCF8574", "adaptador I2C de display LCD"),),
    0x3F: (Candidato("PCF8574", "adaptador I2C de display LCD"),),
}

#: (vid, pid) -> (nome, o que e). pid "*" = qualquer produto do fabricante.
CATALOGO_USB: dict[tuple[str, str], tuple[str, str]] = {
    ("10c4", "ea60"): ("CP2102", "ponte USB-serial (o corpo ESP32 deste robo)"),
    ("1a86", "7523"): ("CH340", "ponte USB-serial (o LiDAR deste robo)"),
    ("1a86", "55d4"): ("CH9102", "ponte USB-serial"),
    ("0403", "6001"): ("FTDI FT232", "ponte USB-serial"),
    ("4c4a", "4a55"): ("DV20", "camera (a DV20 do robo)"),
    ("303a", "*"): ("ESP32", "placa Espressif com USB nativo"),
    ("2341", "*"): ("Arduino", "placa Arduino"),
    ("2e8a", "*"): ("Raspberry Pi Pico", "placa RP2040"),
    ("046d", "*"): ("Logitech", "aparelho Logitech (camera, teclado ou mouse)"),
    ("0781", "*"): ("SanDisk", "pendrive ou cartao"),
    ("152d", "*"): ("JMicron", "adaptador de disco (SSD)"),
}
#: Hubs e controladores: existem sempre, nao sao "algo plugado".
_FABRICANTES_IGNORADOS = {"1d6b"}


@dataclass(frozen=True)
class Identidade:
    barramento: str  # "i2c-1" ou "usb"
    endereco: str  # "0x68" ou "10c4:ea60"
    nome: str
    descricao: str
    #: True = registro de identidade conferido (ou VID:PID exato)
    certeza: bool
    driver: str = ""

    @property
    def chave(self) -> str:
        return f"{self.barramento}:{self.endereco}"

    def frase(self) -> str:
        jeito = "" if self.certeza else "provavelmente "
        return f"{jeito}um {self.nome} ({self.descricao}) no {self.barramento} {self.endereco}"


# ---------------------------------------------------------------- I2C


def varrer_i2c(ler_byte: Callable[[int], int]) -> list[int]:
    """Os enderecos que respondem. `ler_byte(endereco)` levanta se ninguem esta."""
    presentes = []
    for endereco in range(0x08, 0x78):  # 0x00-0x07 e 0x78-0x7F sao reservados
        try:
            ler_byte(endereco)
        except Exception:  # noqa: BLE001 - OSError do barramento = ninguem ali
            continue
        presentes.append(endereco)
    return presentes


def identificar_i2c(
    barramento: str, endereco: int, ler_registro: Callable[[int, int], int]
) -> Identidade:
    """Quem esta neste endereco - pelo registro de identidade, quando houver."""
    candidatos = CATALOGO_I2C.get(endereco, ())
    for candidato in candidatos:
        if candidato.registro is None:
            continue
        try:
            valor = ler_registro(endereco, candidato.registro)
        except Exception:  # noqa: BLE001
            continue
        if valor in candidato.valores:
            return Identidade(
                barramento,
                f"0x{endereco:02x}",
                candidato.nome,
                candidato.descricao,
                True,
                candidato.driver,
            )
    sem_id = [c for c in candidatos if c.registro is None]
    if sem_id:
        palpite = sem_id[0]
        return Identidade(barramento, f"0x{endereco:02x}", palpite.nome, palpite.descricao, False)
    if candidatos:
        # tem catalogo, mas a identidade nao conferiu com nenhum
        nomes = " ou ".join(c.nome for c in candidatos)
        return Identidade(barramento, f"0x{endereco:02x}", nomes, "identidade não conferiu", False)
    return Identidade(
        barramento, f"0x{endereco:02x}", "modulo desconhecido", "fora do meu catalogo", False
    )


# ---------------------------------------------------------------- USB


def identificar_usb(aparelho: dict) -> Identidade | None:
    """Do inventario (`inventario._usb`) para uma Identidade; None = hub."""
    vid, pid = str(aparelho.get("vid") or ""), str(aparelho.get("pid") or "")
    if not vid or vid in _FABRICANTES_IGNORADOS:
        return None
    endereco = f"{vid}:{pid}"
    if (achado := CATALOGO_USB.get((vid, pid))) is not None:
        return Identidade("usb", endereco, achado[0], achado[1], True)
    if (achado := CATALOGO_USB.get((vid, "*"))) is not None:
        return Identidade("usb", endereco, achado[0], achado[1], False)
    nome = " ".join(p for p in (aparelho.get("fabricante"), aparelho.get("nome")) if p) or endereco
    return Identidade("usb", endereco, nome, "aparelho USB fora do meu catalogo", False)


def nome_usb(aparelho: dict) -> str:
    """Para o inventario em texto: 'CP2102 (ponte USB-serial ...)'."""
    identidade = identificar_usb(aparelho)
    if identidade is None:
        return "hub"
    return f"{identidade.nome}"


# ---------------------------------------------------------------- drivers


class LeitorMPU6050:
    """Le o MPU6050: aceleracao (g), giro (graus/s) e temperatura (C).

    So leitura: a unica escrita e tirar o chip do sono (PWR_MGMT_1 = 0), que
    e o estado em que ele liga em qualquer exemplo de fabricante. Escalas de
    fabrica (+-2 g, +-250 graus/s): 16384 e 131 por unidade.
    """

    PWR_MGMT_1 = 0x6B
    ACCEL_XOUT_H = 0x3B

    def __init__(self, escrever_registro, ler_bloco, endereco: int = 0x68) -> None:
        self._escrever = escrever_registro
        self._ler_bloco = ler_bloco
        self._endereco = endereco

    def ligar(self) -> None:
        self._escrever(self._endereco, self.PWR_MGMT_1, 0x00)

    @staticmethod
    def _com_sinal(alto: int, baixo: int) -> int:
        valor = (alto << 8) | baixo
        return valor - 65536 if valor & 0x8000 else valor

    def ler(self) -> dict:
        b = self._ler_bloco(self._endereco, self.ACCEL_XOUT_H, 14)
        v = [self._com_sinal(b[i], b[i + 1]) for i in range(0, 14, 2)]
        return {
            "aceleracao_g": [round(x / 16384.0, 3) for x in v[0:3]],
            "temperatura_c": round(v[3] / 340.0 + 36.53, 1),
            "giro_graus_s": [round(x / 131.0, 2) for x in v[4:7]],
        }


#: driver -> se e SO LEITURA (pode ligar sozinho). Ver o cabecalho.
DRIVERS: dict[str, bool] = {"mpu6050": True}


# ---------------------------------------------------------------- o vigia


@dataclass(frozen=True)
class Novidade:
    tipo: str  # "chegou" ou "saiu"
    identidade: Identidade

    def frase(self) -> str:
        if self.tipo == "chegou":
            return f"Achei {self.identidade.frase()}."
        return f"Tiraram {self.identidade.frase()}."


class VigiaDispositivos:
    """Compara o que esta plugado agora com o que ja estava.

    O que ja estava fica em `arquivo` (JSON): reiniciar o robo nao pode fazer
    ele anunciar de novo o LiDAR que esta ali desde setembro.
    """

    def __init__(self, arquivo: Path | None = None) -> None:
        self._arquivo = arquivo
        self._conhecidos: dict[str, Identidade] = {}
        self._primeira_vez = True
        self._carregar()

    def _carregar(self) -> None:
        if self._arquivo is None or not Path(self._arquivo).exists():
            return
        try:
            dados = json.loads(Path(self._arquivo).read_text(encoding="utf-8"))
            self._conhecidos = {d["chave"]: Identidade(**d["identidade"]) for d in dados}
            self._primeira_vez = False
        except Exception:  # noqa: BLE001
            logger.warning(
                "vigia: arquivo de dispositivos ilegivel - comecando vazio", exc_info=True
            )

    def _salvar(self) -> None:
        if self._arquivo is None:
            return
        try:
            Path(self._arquivo).parent.mkdir(parents=True, exist_ok=True)
            dados = [
                {"chave": chave, "identidade": identidade.__dict__}
                for chave, identidade in sorted(self._conhecidos.items())
            ]
            Path(self._arquivo).write_text(json.dumps(dados, ensure_ascii=False), encoding="utf-8")
        except OSError:
            logger.warning("vigia: nao consegui guardar os dispositivos", exc_info=True)

    def comparar(self, agora: list[Identidade]) -> list[Novidade]:
        """As mudancas desde a ultima vez. Na PRIMEIRA vez de todas, nenhuma:
        o que ja esta plugado quando ele nasce nao e novidade."""
        atuais = {i.chave: i for i in agora}
        if self._primeira_vez:
            self._primeira_vez = False
            self._conhecidos = atuais
            self._salvar()
            return []
        novidades = [Novidade("chegou", i) for c, i in atuais.items() if c not in self._conhecidos]
        novidades += [Novidade("saiu", i) for c, i in self._conhecidos.items() if c not in atuais]
        if novidades:
            self._conhecidos = atuais
            self._salvar()
        return novidades
