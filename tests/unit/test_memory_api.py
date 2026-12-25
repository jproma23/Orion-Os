"""Testes da API de memoria (Cap 11 s.6)."""
import asyncio

import pytest
import pytest_asyncio

from motion_core.memory.api import ErroCategoriaInvalida, ErroColunaInvalida, MemoryAPI
from motion_core.memory.database import DatabaseManager
from orion.kernel.event_bus import EventBus


def _criar_gerenciador(tmp_path) -> DatabaseManager:
    db = DatabaseManager(tmp_path / "orion.db", tmp_path / "backups")
    db.iniciar()
    return db


@pytest_asyncio.fixture
async def contexto(tmp_path):
    bus = EventBus()
    tarefa_bus = asyncio.create_task(bus.iniciar())
    db = _criar_gerenciador(tmp_path)
    api = MemoryAPI(db, bus)
    yield api, bus
    db.fechar()
    bus.parar()
    await tarefa_bus


@pytest.mark.asyncio
async def test_remember_preenche_timestamps_automaticos(contexto):
    api, bus = contexto
    id_pessoa = await api.remember("pessoas", {"nome": "Joao", "autorizacao": "membro_familia"})

    resultado = await api.recall("pessoas", {"id": id_pessoa})
    assert len(resultado) == 1
    assert resultado[0]["nome"] == "Joao"
    assert resultado[0]["criado_em"]
    assert resultado[0]["atualizado_em"]


@pytest.mark.asyncio
async def test_remember_publica_memory_updated(contexto):
    api, bus = contexto
    eventos = []
    bus.subscribe("memory.updated", lambda e: eventos.append(e.dados))

    await api.remember("conhecimento", {"chave": "cor_favorita", "valor": "azul"})
    await bus.aguardar_fila_vazia()

    assert len(eventos) == 1
    assert eventos[0]["operacao"] == "remember"
    assert eventos[0]["categoria"] == "conhecimento"


@pytest.mark.asyncio
async def test_recall_filtra_e_publica_recall_executed(contexto):
    api, bus = contexto
    eventos = []
    bus.subscribe("memory.recall_executed", lambda e: eventos.append(e.dados))

    await api.remember("objetos", {"classe": "caneca", "descricao": "azul"})
    await api.remember("objetos", {"classe": "livro", "descricao": "vermelho"})

    resultado = await api.recall("objetos", {"classe": "caneca"})
    await bus.aguardar_fila_vazia()

    assert len(resultado) == 1
    assert resultado[0]["classe"] == "caneca"
    assert len(eventos) == 1
    assert eventos[0]["quantidade"] == 1


@pytest.mark.asyncio
async def test_recall_respeita_limite(contexto):
    api, bus = contexto
    for i in range(5):
        await api.remember("conhecimento", {"chave": f"fato{i}", "valor": "x"})

    resultado = await api.recall("conhecimento", limite=2)
    assert len(resultado) == 2


@pytest.mark.asyncio
async def test_update_altera_registro_e_toca_atualizado_em(contexto):
    api, bus = contexto
    id_pessoa = await api.remember("pessoas", {"nome": "Joao", "autorizacao": "nenhuma"})
    original = (await api.recall("pessoas", {"id": id_pessoa}))[0]

    ok = await api.update("pessoas", id_pessoa, {"autorizacao": "membro_familia"})
    atualizado = (await api.recall("pessoas", {"id": id_pessoa}))[0]

    assert ok is True
    assert atualizado["autorizacao"] == "membro_familia"
    assert atualizado["atualizado_em"] >= original["atualizado_em"]


@pytest.mark.asyncio
async def test_update_id_inexistente_retorna_falso(contexto):
    api, bus = contexto
    assert await api.update("pessoas", 9999, {"nome": "ninguem"}) is False


@pytest.mark.asyncio
async def test_forget_remove_e_registra_log(contexto):
    api, bus = contexto
    id_objeto = await api.remember("objetos", {"classe": "chave", "descricao": "de casa"})

    removido = await api.forget("objetos", id_objeto)
    resultado = await api.recall("objetos", {"id": id_objeto})

    assert removido is True
    assert resultado == []

    logs = api._db.conexao.execute(
        "SELECT * FROM logs WHERE origem = 'memory_api'"
    ).fetchall()
    assert len(logs) == 1
    assert "objetos" in logs[0]["mensagem"]


@pytest.mark.asyncio
async def test_forget_id_inexistente_retorna_falso_sem_log(contexto):
    api, bus = contexto
    assert await api.forget("objetos", 9999) is False
    logs = api._db.conexao.execute("SELECT COUNT(*) FROM logs").fetchone()[0]
    assert logs == 0


@pytest.mark.asyncio
async def test_context_monta_pessoa_e_conversas(contexto):
    api, bus = contexto
    id_pessoa = await api.remember("pessoas", {"nome": "Joao", "autorizacao": "membro_familia"})
    await api.remember("conversas", {"pessoa_id": id_pessoa, "papel": "usuario", "texto": "oi"})
    await api.remember(
        "conversas", {"pessoa_id": id_pessoa, "papel": "robo", "texto": "ola Joao"}
    )

    contexto_ia = await api.context(id_pessoa)

    assert contexto_ia["pessoa"]["nome"] == "Joao"
    assert len(contexto_ia["conversas_recentes"]) == 2
    # ordem cronologica (mais antiga primeiro) para virar prompt da IA
    assert contexto_ia["conversas_recentes"][0]["texto"] == "oi"


@pytest.mark.asyncio
async def test_context_sem_pessoa_id_nao_falha(contexto):
    api, bus = contexto
    contexto_ia = await api.context(None)
    assert contexto_ia["pessoa"] is None
    assert contexto_ia["conversas_recentes"] == []


@pytest.mark.asyncio
async def test_stats_conta_registros(contexto):
    api, bus = contexto
    await api.remember("pessoas", {"nome": "Joao", "autorizacao": "nenhuma"})
    await api.remember("pessoas", {"nome": "Maria", "autorizacao": "nenhuma"})
    await api.remember("objetos", {"classe": "caneca"})

    estatisticas = await api.stats()

    assert estatisticas["pessoas"] == 2
    assert estatisticas["objetos"] == 1
    assert estatisticas["conversas"] == 0


@pytest.mark.asyncio
async def test_categoria_invalida_falha(contexto):
    api, bus = contexto
    with pytest.raises(ErroCategoriaInvalida):
        await api.remember("categoria_fantasma", {"x": 1})


@pytest.mark.asyncio
async def test_coluna_invalida_falha(contexto):
    """Protege contra SQL injection via nome de coluna vindo de fora
    (comm.request) - so aceita colunas que existem de verdade no schema."""
    api, bus = contexto
    with pytest.raises(ErroColunaInvalida):
        await api.remember("pessoas", {"nome; DROP TABLE pessoas;--": "malicioso"})


@pytest.mark.asyncio
async def test_coluna_invalida_no_filtro_de_recall_falha(contexto):
    api, bus = contexto
    with pytest.raises(ErroColunaInvalida):
        await api.recall("pessoas", {"coluna_que_nao_existe": 1})


# ---------------------------------------------------------------------------
# A memoria de longo prazo passa a ser LIDA (2026-08-02)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_conversas_voltam_mesmo_sem_pessoa_identificada(contexto):
    """O bug que deixava a memoria de longo prazo inutil.

    A busca inteira vivia dentro de `if pessoa_id is not None`, e o robo
    conversa por voz sem necessariamente reconhecer o rosto de quem fala - as
    146 linhas gravadas no banco de producao tinham TODAS `pessoa_id = None`.
    Resultado: ele guardava cada conversa e nunca lia nenhuma.
    """
    api, bus = contexto
    await api.remember("conversas", {"pessoa_id": None, "papel": "usuario", "texto": "vou viajar"})
    await api.remember("conversas", {"pessoa_id": None, "papel": "robo", "texto": "boa viagem"})

    contexto_ia = await api.context(None)

    assert len(contexto_ia["conversas_recentes"]) == 2
    assert contexto_ia["conversas_recentes"][0]["texto"] == "vou viajar"


@pytest.mark.asyncio
async def test_conhecimento_e_filtrado_pela_fala_atual(contexto):
    """`conhecimento_relevante` prometia relevancia e entregava os 20 mais
    RECENTES, sem relacao com a pergunta."""
    api, bus = contexto
    await api.remember(
        "conhecimento", {"chave": "cafe", "valor": "gosta de cafe forte", "confianca": 0.9}
    )
    await api.remember(
        "conhecimento", {"chave": "alergia", "valor": "alergico a amendoim", "confianca": 0.9}
    )

    contexto_ia = await api.context(None, sobre="posso te oferecer um cafe?")

    chaves = [c["chave"] for c in contexto_ia["conhecimento_relevante"]]
    assert chaves[0] == "cafe"  # o que casa vem PRIMEIRO


@pytest.mark.asyncio
async def test_sem_casar_palavra_o_robo_nao_fica_sem_fato_nenhum(contexto):
    """Busca que nao casa nao pode devolver vazio: o robo perderia o que sabe
    sobre a pessoa so porque a frase usou outras palavras."""
    api, bus = contexto
    await api.remember(
        "conhecimento", {"chave": "cafe", "valor": "gosta de cafe forte", "confianca": 0.9}
    )

    contexto_ia = await api.context(None, sobre="que horas sao?")

    assert len(contexto_ia["conhecimento_relevante"]) == 1


@pytest.mark.asyncio
async def test_palavras_curtas_nao_entram_na_busca(contexto):
    """"de", "o" e "e" casariam com quase tudo - buscar por elas e o mesmo que
    nao buscar, so que mais devagar."""
    api, bus = contexto
    await api.remember(
        "conhecimento", {"chave": "rotina", "valor": "acorda cedo", "confianca": 0.9}
    )
    # "de" aparece dentro de "cedo"; se palavras curtas entrassem, casaria.
    contexto_ia = await api.context(None, sobre="de o e a")
    # Volta pelo caminho do "completa por data", nao por ter casado.
    assert len(contexto_ia["conhecimento_relevante"]) == 1


# ---------------------------------------------------------------------------
# FILTRAR POR PESSOA NAO PODE ZERAR O HISTORICO (regressao de 2026-08-03)
#
# Quando o reconhecimento facial passou a preencher `pessoa_id`, o filtro
# `WHERE pessoa_id = ?` encontrou ZERO linhas: as 202 conversas ja gravadas
# tinham todas `pessoa_id = NULL`, porque foram gravadas antes de existir quem
# as atribuisse. O robo perdeu o historico inteiro no instante em que aprendeu
# de quem ele era, e passou a responder mais seco - o dono percebeu na hora.
#
# E o espelho do bug de 02/08: la o filtro nunca acertava, aqui ele acerta e
# nao ha o que achar. Precisao que devolve nada e pior que aproximacao que
# devolve algo.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_pessoa_identificada_nao_perde_o_historico_sem_dono(contexto):
    api, _ = contexto
    pid = await api.remember("pessoas", {"nome": "Joao", "autorizacao": "membro_familia"})
    # Conversas antigas, gravadas antes de existir atribuicao.
    for i in range(4):
        await api.remember(
            "conversas", {"pessoa_id": None, "papel": "usuario", "texto": f"antiga {i}"}
        )

    ctx = await api.context(pessoa_id=pid, limite_conversas=10)

    assert len(ctx["conversas_recentes"]) == 4, (
        "identificar a pessoa nao pode apagar o historico da casa"
    )


@pytest.mark.asyncio
async def test_as_conversas_da_pessoa_vem_primeiro(contexto):
    api, _ = contexto
    pid = await api.remember("pessoas", {"nome": "Marah", "autorizacao": "membro_familia"})
    await api.remember("conversas", {"pessoa_id": None, "papel": "usuario", "texto": "da casa"})
    await api.remember("conversas", {"pessoa_id": pid, "papel": "usuario", "texto": "dela"})

    ctx = await api.context(pessoa_id=pid, limite_conversas=10)
    textos = [c["texto"] for c in ctx["conversas_recentes"]]

    assert "dela" in textos and "da casa" in textos
    assert len(textos) == len(set(textos)), "nao pode repetir a mesma conversa"


@pytest.mark.asyncio
async def test_sem_pessoa_continua_trazendo_o_recente(contexto):
    """O comportamento de antes segue valendo quando ninguem foi reconhecido."""
    api, _ = contexto
    for i in range(3):
        await api.remember("conversas", {"pessoa_id": None, "papel": "robo", "texto": f"x{i}"})

    ctx = await api.context(pessoa_id=None, limite_conversas=10)
    assert len(ctx["conversas_recentes"]) == 3


# ---------------------------------------------------------------------------
# FILTRAR POR None = "COLUNA VAZIA" (2026-08-04)
#
# `coluna = NULL` nunca casa em SQL, nem com as linhas vazias. O estrago real
# foram os recados: `pendentes()` busca por `{"entregue_em": None}` e recebia
# lista vazia SEMPRE - o robo guardava o recado, encontrava a pessoa,
# cumprimentava e nao entregava nada.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_recall_com_none_acha_as_linhas_vazias(contexto):
    """O caso do recado nao entregue, reduzido ao minimo."""
    api, _ = contexto
    await api.remember(
        "recados",
        {"para_nome": "Marah", "texto": "o Joao Paulo precisa falar com voce",
         "criado_em": "2026-08-04T19:04:36"},
    )

    pendentes = await api.recall("recados", {"entregue_em": None})

    assert len(pendentes) == 1, "recado pendente virou invisivel - era o bug"
    assert pendentes[0]["para_nome"] == "Marah"


@pytest.mark.asyncio
async def test_recall_com_none_nao_traz_o_que_ja_foi_entregue(contexto):
    """A outra metade: entregue sai da fila. Sem isto, o conserto acima
    poderia ter virado 'traz tudo', e o robo repetiria o mesmo recado a cada
    encontro - que e pior que nao entregar."""
    api, _ = contexto
    await api.remember(
        "recados",
        {"para_nome": "Marah", "texto": "ja entreguei este",
         "criado_em": "2026-08-04T18:00:00", "entregue_em": "2026-08-04T19:00:00"},
    )
    await api.remember("recados", {"para_nome": "Marah", "texto": "este ainda nao", "criado_em": "2026-08-04T18:30:00"})

    pendentes = await api.recall("recados", {"entregue_em": None})

    assert [r["texto"] for r in pendentes] == ["este ainda nao"]


@pytest.mark.asyncio
async def test_recall_mistura_none_com_valor_normal(contexto):
    """Filtro com as duas formas ao mesmo tempo: o parametro do valor normal
    tem que continuar casando com o placeholder certo. Trocar a ordem dos
    parametros aqui daria resultado errado sem erro nenhum."""
    api, _ = contexto
    await api.remember("recados", {"para_nome": "Marah", "texto": "para a Marah", "criado_em": "2026-08-04T18:00:00"})
    await api.remember("recados", {"para_nome": "Kamal", "texto": "para o Kamal", "criado_em": "2026-08-04T18:01:00"})

    achados = await api.recall(
        "recados", {"para_nome": "Kamal", "entregue_em": None}
    )

    assert [r["texto"] for r in achados] == ["para o Kamal"]


@pytest.mark.asyncio
async def test_context_traz_a_ultima_conversa_antes_de_hoje(contexto):
    """D8 (2026-11-21): num dia de papo as N recentes sao todas de hoje, e o
    dia anterior sumia do contexto - a IA inventou que os registros se
    perderam."""
    from datetime import UTC, datetime, timedelta

    api, _bus = contexto
    meia_noite = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    antes = (meia_noite - timedelta(days=5, hours=2)).astimezone(UTC).isoformat()
    await api.remember("conversas", {"papel": "usuario", "texto": "boa noite", "timestamp": antes})
    for i in range(12):  # hoje, mais que o limite de recentes
        await api.remember("conversas", {"papel": "usuario", "texto": f"fala {i}"})

    contexto_ia = await api.context(None, limite_conversas=10)

    assert all(c["texto"] != "boa noite" for c in contexto_ia["conversas_recentes"])
    assert contexto_ia["ultima_conversa_antes_de_hoje"] == antes


@pytest.mark.asyncio
async def test_context_sem_conversa_antes_de_hoje_manda_none(contexto):
    api, _bus = contexto
    await api.remember("conversas", {"papel": "usuario", "texto": "oi"})
    contexto_ia = await api.context(None)
    assert contexto_ia["ultima_conversa_antes_de_hoje"] is None
