"""Confirmação de recebimento pela escola (J-10).

POST /entregas/{id}/recebimentos
Exige entrega no estado AGENDADA e, quando autenticada via borda, papel `escola`
com `instituicaoId` igual ao `escolaId` da entrega. Publica `EntregaRecebida` no outbox
na mesma transação local.
"""

import uuid
from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Header, Request

from . import idempotencia, outbox
from .erros import ErroApi, correlation_id
from .idempotencia import Resultado
from .modelos import RecebimentoCriacao

router = APIRouter(tags=["entregas"])


def _ator_uuid(request: Request) -> UUID:
    bruto = (request.headers.get("x-authenticated-subject") or "").strip()
    if bruto:
        try:
            return UUID(bruto)
        except ValueError:
            return uuid.uuid5(uuid.NAMESPACE_OID, bruto)
    return UUID("00000000-0000-0000-0000-000000000002")


@router.post("/entregas/{id}/recebimentos", status_code=201)
def confirmar_recebimento(
    id: UUID,
    dados: RecebimentoCriacao,
    request: Request,
    idempotency_key: UUID = Header(alias="Idempotency-Key"),
):
    papel = request.headers.get("x-authenticated-role")
    if papel and papel != "escola":
        raise ErroApi(403, "ACESSO_NEGADO", "Apenas a escola recebedora pode confirmar o recebimento.")
    instituicao = request.headers.get("x-authenticated-institution")
    ator = _ator_uuid(request)
    cid = correlation_id(request)

    def acao(conn):
        entrega = conn.execute("SELECT * FROM entrega WHERE id = %s FOR UPDATE", (id,)).fetchone()
        if entrega is None:
            raise ErroApi(404, "ENTREGA_NAO_ENCONTRADA", "Entrega não encontrada.")

        if instituicao and instituicao != str(entrega["escola_id"]):
            raise ErroApi(403, "ACESSO_NEGADO", "Entrega pertence a outra escola.")

        if entrega["status"] != "AGENDADA":
            raise ErroApi(
                409,
                "TRANSICAO_INVALIDA",
                f"Não é possível confirmar recebimento para entrega no status {entrega['status']}.",
                [{"campo": "status", "motivo": "esperado AGENDADA"}],
            )

        agendamento = conn.execute(
            "SELECT quantidade_kg FROM agendamento WHERE id = %s",
            (entrega["agendamento_id"],),
        ).fetchone()
        if agendamento is None:
            raise ErroApi(409, "AGENDAMENTO_AUSENTE", "Agendamento da entrega não encontrado.")

        agora = datetime.now(timezone.utc)
        conn.execute(
            "UPDATE entrega SET status = 'RECEBIDA', recebido_em = %s, recebido_por = %s"
            " WHERE id = %s",
            (agora, ator, id),
        )
        conf_id = uuid.uuid4()
        conf = conn.execute(
            "INSERT INTO confirmacao_recebimento (id, entrega_id, confirmado_por, confirmado_em)"
            " VALUES (%s, %s, %s, %s) RETURNING *",
            (conf_id, id, ator, agora),
        ).fetchone()

        outbox.registrar_evento(
            conn,
            servico_emissor="entregas",
            tipo="EntregaRecebida",
            aggregate_id=id,
            aggregate_version=2,
            correlation_id=cid,
            causation_id=cid,
            payload={
                "entregaId": str(id),
                "compraId": str(entrega["compra_id"]),
                "escolaId": str(entrega["escola_id"]),
                "quantidadeRecebida": {"valor": format(agendamento["quantidade_kg"], ".2f"), "unidade": "kg"},
                "recebidoEm": agora.isoformat(),
            },
        )

        return Resultado(
            201,
            {
                "id": str(conf["id"]),
                "entregaId": str(id),
                "confirmadoPor": str(conf["confirmado_por"]),
                "confirmadoEm": conf["confirmado_em"].isoformat(),
            },
            f"/api/v1/entregas/{id}/recebimentos",
        )

    return idempotencia.executar(request, idempotency_key, dados.model_dump(mode="json"), acao)
