"""Projetor do CQRS (C-05): eventos de Compras -> acompanhamento_compra (docs/parte2/03-cqrs.md §4).

Usa o consumidor reutilizável e a inbox de Compras (app/mensageria.py, J-02): o INSERT na inbox
e a atualização da projeção acontecem na mesma transação, e mensagens repetidas são ignoradas.

Ordem por agregado: cada linha guarda a maior `aggregateVersion` já aplicada. Um evento só altera
a linha se a sua versão for MAIOR OU IGUAL à guardada: mensagens antigas (versão menor) não fazem
o estado regredir, e eventos distintos emitidos com a mesma versão (por exemplo, SagaProgrediu e
CompraCancelada na mesma transação) são todos aplicados. Repetição da MESMA mensagem não chega
aqui: a inbox já a descartou pelo messageId.

Eventos (06-mensagens.md §5):
    CompraCriada                  cria a linha com os snapshots (PENDENTE, EM_ANDAMENTO)
    SagaProgrediu                 etapa_saga
    CompraConfirmada              CONFIRMADA, saga CONCLUIDA, entrega AGENDADA com a data
    CompraCancelada               CANCELADA, saga CANCELADA
    CompraRecebida                RECEBIDA, entrega RECEBIDA
    LiberacaoPagamentoRegistrada  pagamento LIBERADO
"""

import logging
from typing import Any

from .mensageria import Consumidor, ErroPermanente, ErroTransitorio
from .outbox import EXCHANGE_EVENTOS

log = logging.getLogger(__name__)

FILA_PROJECAO = "compras.projecao"
EVENTOS = ("CompraCriada", "SagaProgrediu", "CompraConfirmada", "CompraCancelada",
           "CompraRecebida", "LiberacaoPagamentoRegistrada")


def _dados(envelope: dict[str, Any]) -> tuple[str, int, dict[str, Any]]:
    payload = envelope.get("payload") or {}
    compra_id = payload.get("compraId") or envelope.get("aggregateId")
    versao = envelope.get("aggregateVersion")
    if not compra_id or not isinstance(versao, int):
        raise ErroPermanente(f"{envelope.get('type')} sem compraId ou aggregateVersion")
    return compra_id, versao, payload


def _atualizar(conn, envelope: dict[str, Any], campos: dict[str, Any]) -> None:
    """Aplica os campos se a versão do evento for >= à da linha; sem linha ainda, pede nova tentativa."""
    compra_id, versao, _ = _dados(envelope)
    atribuicoes = ", ".join(f"{coluna} = %s" for coluna in campos)
    alterou = conn.execute(
        f"UPDATE acompanhamento_compra SET {atribuicoes}, versao = GREATEST(versao, %s), updated_at = now()"
        " WHERE compra_id = %s AND versao <= %s",
        (*campos.values(), versao, compra_id, versao),
    ).rowcount
    if alterou:
        return
    existe = conn.execute("SELECT versao FROM acompanhamento_compra WHERE compra_id = %s", (compra_id,)).fetchone()
    if existe is None:
        # O evento chegou antes do CompraCriada (filas e retries não garantem ordem global):
        # a fila de retry entrega de novo daqui a pouco, quando a linha já existir.
        raise ErroTransitorio(f"{envelope['type']} antes de CompraCriada para a compra {compra_id}")
    log.info("%s ignorado: versão %s menor que a da projeção (%s).", envelope["type"], versao, existe["versao"])


def compra_criada(conn, envelope: dict[str, Any]) -> None:
    compra_id, versao, p = _dados(envelope)
    conn.execute(
        "INSERT INTO acompanhamento_compra (compra_id, edital_id, edital_titulo, produtor_id, produtor_nome,"
        " escola_id, escola_nome, produto, quantidade, unidade, status, etapa_saga, versao)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'PENDENTE', 'EM_ANDAMENTO', %s)"
        " ON CONFLICT (compra_id) DO NOTHING",
        (compra_id, p["editalId"], p["editalTitulo"], p["produtorId"], p["produtorNome"],
         p["escolaId"], p["escolaNome"], p["produto"], p["quantidade"]["valor"], p["quantidade"]["unidade"], versao),
    )


def saga_progrediu(conn, envelope: dict[str, Any]) -> None:
    _atualizar(conn, envelope, {"etapa_saga": envelope["payload"]["estadoSaga"]})


def compra_confirmada(conn, envelope: dict[str, Any]) -> None:
    p = envelope["payload"]
    _atualizar(conn, envelope, {
        "status": "CONFIRMADA", "etapa_saga": "CONCLUIDA", "entrega_id": p.get("entregaId"),
        "entrega_status": "AGENDADA", "entrega_data": (p.get("dataEntrega") or "")[:10] or None,
    })


def compra_cancelada(conn, envelope: dict[str, Any]) -> None:
    _atualizar(conn, envelope, {"status": "CANCELADA", "etapa_saga": "CANCELADA"})


def compra_recebida(conn, envelope: dict[str, Any]) -> None:
    _atualizar(conn, envelope, {"status": "RECEBIDA", "entrega_status": "RECEBIDA"})


def liberacao_registrada(conn, envelope: dict[str, Any]) -> None:
    _atualizar(conn, envelope, {"pagamento_status": "LIBERADO"})


HANDLERS = {
    "CompraCriada": compra_criada,
    "SagaProgrediu": saga_progrediu,
    "CompraConfirmada": compra_confirmada,
    "CompraCancelada": compra_cancelada,
    "CompraRecebida": compra_recebida,
    "LiberacaoPagamentoRegistrada": liberacao_registrada,
}


def criar_consumidor(rabbitmq_url: str) -> Consumidor:
    consumidor = Consumidor(
        rabbitmq_url=rabbitmq_url,
        fila=FILA_PROJECAO,
        bindings=[(EXCHANGE_EVENTOS, f"compras.{tipo}") for tipo in EVENTOS],
    )
    for tipo, handler in HANDLERS.items():
        consumidor.registrar(tipo, handler)
    return consumidor
