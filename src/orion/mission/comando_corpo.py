"""Entrega de comandos ao corpo (Hardware Core), lado Notebook.

Extraido de `enviar_comando_hardware` (conversar_jarvis.py) para ser testavel.
Comportamento preservado: comando vai ao hardware_core; movimento passa pela
conferencia do desfecho (CorpoAgora).

Decisao do dono (13/12/2026): andar pedido pela IA deve passar pela navegacao do Pi,
onde a trava de 25 cm vale. O parametro `comandar_navegacao` existe para isso e
ainda nao e usado (passo 3 da correcao).
"""


async def enviar_ao_corpo(comm, comando, parametros, conferir, comandar_navegacao=None):
    # DECISAO DO DONO (13/12/2026): andar pedido pela IA vai pela navegacao do Pi, onde
    # a trava de 25 cm vale. Sem isso o MOVE_DISTANCE ia direto ao corpo.
    if comando == "MOVE_DISTANCE" and comandar_navegacao is not None:
        p = parametros or {}
        await comandar_navegacao({
            "acao": "SEGMENTO",
            "graus": 0.0,
            "distancia_cm": float(p["distancia_cm"]),
            "velocidade_percent": p.get("velocidade_percent"),
        })
        return

    async def enviar() -> None:
        await comm.send("hardware_core", {"comando": comando, **(parametros or {})})

    if conferir.e_movimento(comando):
        await conferir.conferir(comando, parametros or {}, enviar)
    else:
        await enviar()
