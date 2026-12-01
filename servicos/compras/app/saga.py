"""Orquestrador da SAGA de confirmação de compra (J-04, J-05, J-07, J-08).

Máquina de estados persistida em `saga_compra` e `saga_operacao`, avançando
passo a passo (Editais -> Ofertas -> Entregas) e compensando em ordem inversa
quando ocorre rejeição de negócio ou esgotamento de timeout.
"""

import logging
import os
import threading
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from psycopg.types.json import Jsonb

from . import db, outbox
from .erros import ErroApi
from .mensageria import Consumidor, ErroPermanente

log = logging.getLogger(__name__)

FILA_SAGA = "compras.saga"
TIMEOUT_PADRAO_S = float(os.environ.get("SAGA_TIMEOUT_S", "30"))
MAX_TENTATIVAS_SAGA = int(os.environ.get("SAGA_MAX_TENTATIVAS", "5"))
INTERVALO_TIMEOUT_S = float(os.environ.get("SAGA_TIMEOUT_POLL_S", "2.0"))

_PASSO_POR_COMANDO = {
    "AlocarDemanda": "DEMANDA",
    "ReservarOferta": "OFERTA",
    "AgendarEntrega": "AGENDAMENTO",
}

_COMPENSACAO_POR_PASSO = {
    "AGENDAMENTO": ("CANCELAR_AGENDAMENTO", "CancelarAgendamento", "entregas", "AgendarEntrega"),
    "OFERTA": ("LIBERAR_OFERTA", "LiberarOferta", "ofertas", "ReservarOferta"),
    "DEMANDA": ("LIBERAR_DEMANDA", "LiberarDemanda", "editais", "AlocarDemanda"),
}

_ORDEM_REVERSA = ("AGENDAMENTO", "OFERTA", "DEMANDA")


def _prazo(tentativa: int = 0) -> datetime:
    segundos = TIMEOUT_PADRAO_S * (2 ** max(tentativa, 0))
    return datetime.now(timezone.utc) + timedelta(seconds=segundos)


def _snapshot_contrato(snap: dict[str, Any]) -> dict[str, Any]:
    return {
        "editalTitulo": snap["editalTitulo"],
        "escolaId": snap["escolaId"],
        "escolaNome": snap["escolaNome"],
        "produtorNome": snap["produtorNome"],
        "produto": snap["produto"],
        "snapshotAt": snap["snapshotAt"],
    }


def _registrar_operacao(
    conn,
    *,
    saga_id: uuid.UUID,
    operation_id: uuid.UUID,
    comando: str,
    servico: str,
    tipo: str,
) -> int:
    ultima = conn.execute(
        "SELECT COALESCE(max(ordem), 0) AS m FROM saga_operacao WHERE saga_id = %s",
        (saga_id,),
    ).fetchone()["m"]
    ordem = int(ultima) + 1
    conn.execute(
        "INSERT INTO saga_operacao ("
        " id, saga_id, ordem, operation_id, comando, servico, tipo, estado"
        ") VALUES (%s, %s, %s, %s, %s, %s, %s, 'PENDENTE')",
        (uuid.uuid4(), saga_id, ordem, operation_id, comando, servico, tipo),
    )
    return ordem


def _payload_comando(
    comando: str,
    compra: dict[str, Any],
    saga: dict[str, Any],
    operacao_original_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    qtd = {"valor": format(compra["quantidade"], ".2f"), "unidade": compra["unidade"]}
    if comando == "AlocarDemanda":
        return {
            "compraId": str(compra["id"]),
            "editalId": str(compra["edital_id"]),
            "itemEditalId": str(compra["item_edital_id"]),
            "quantidade": qtd,
        }
    if comando == "ReservarOferta":
        return {
            "compraId": str(compra["id"]),
            "ofertaId": str(compra["oferta_id"]),
            "produtorId": str(compra["produtor_id"]),
            "quantidade": qtd,
        }
    if comando == "AgendarEntrega":
        fim_dt = saga["prazo_entrega"]
        inicio_dt = min(compra["criado_em"], fim_dt)
        return {
            "compraId": str(compra["id"]),
            "escolaId": str(compra["escola_id"]),
            "itemEditalId": str(compra["item_edital_id"]),
            "produtorId": str(compra["produtor_id"]),
            "quantidade": qtd,
            "janelaEntrega": {"inicio": inicio_dt.isoformat(), "fim": fim_dt.isoformat()},
        }
    if comando == "LiberarDemanda":
        return {
            "compraId": str(compra["id"]),
            "itemEditalId": str(compra["item_edital_id"]),
            "operacaoOriginalId": str(operacao_original_id),
        }
    if comando == "LiberarOferta":
        return {
            "compraId": str(compra["id"]),
            "ofertaId": str(compra["oferta_id"]),
            "operacaoOriginalId": str(operacao_original_id),
        }
    if comando == "CancelarAgendamento":
        return {
            "compraId": str(compra["id"]),
            "operacaoOriginalId": str(operacao_original_id),
        }
    raise ValueError(f"Comando desconhecido: {comando}")


def _emitir_saga_progrediu(
    conn,
    *,
    compra_id: uuid.UUID,
    versao_compra: int,
    saga_id: uuid.UUID,
    estado_saga: str,
    etapa: str,
    motivo_falha: str | None,
    correlation_id: Any,
    causation_id: Any,
) -> None:
    payload: dict[str, Any] = {
        "compraId": str(compra_id),
        "sagaId": str(saga_id),
        "estadoSaga": estado_saga,
        "etapa": etapa,
    }
    if motivo_falha:
        payload["motivoFalha"] = motivo_falha
    outbox.registrar_evento(
        conn,
        servico_emissor="compras",
        tipo="SagaProgrediu",
        aggregate_id=compra_id,
        aggregate_version=versao_compra,
        correlation_id=correlation_id,
        causation_id=causation_id,
        saga_id=saga_id,
        payload=payload,
    )


def _incrementar_versao_compra(conn, compra_id: uuid.UUID, novo_status: str | None = None) -> int:
    if novo_status is not None:
        linha = conn.execute(
            "UPDATE compra SET status = %s, versao = versao + 1, atualizado_em = now()"
            " WHERE id = %s RETURNING versao",
            (novo_status, compra_id),
        ).fetchone()
    else:
        linha = conn.execute(
            "UPDATE compra SET versao = versao + 1, atualizado_em = now()"
            " WHERE id = %s RETURNING versao",
            (compra_id,),
        ).fetchone()
    return int(linha["versao"])


def homologar_plano(
    conn,
    *,
    plano_id: uuid.UUID,
    versao_esperada: int,
    correlation_id: str,
    instituicao_auth: str | None = None,
    papel_auth: str | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Homologa o plano, cria N compras/SAGAs e grava os comandos iniciais no outbox (J-04)."""
    plano = conn.execute("SELECT * FROM plano_alocacao WHERE id = %s FOR UPDATE", (plano_id,)).fetchone()
    if plano is None:
        raise ErroApi(404, "PLANO_NAO_ENCONTRADO", "Plano de alocação não encontrado.")
    if papel_auth == "gestor" and instituicao_auth and instituicao_auth != str(plano["prefeitura_id"]):
        raise ErroApi(403, "ACESSO_NEGADO", "Plano pertence a outra prefeitura.")
    if plano["status"] != "SUGERIDO":
        raise ErroApi(409, "PLANO_JA_HOMOLOGADO", "O plano já foi homologado.")
    if plano["versao"] != versao_esperada:
        raise ErroApi(
            409,
            "VERSAO_DESATUALIZADA",
            "O plano foi alterado desde a última leitura. Recarregue e tente novamente.",
            [{"campo": "versao", "motivo": f"versão atual é {plano['versao']}"}],
        )

    itens_ativos = conn.execute(
        "SELECT * FROM plano_item WHERE plano_id = %s AND status = 'PENDENTE'"
        " ORDER BY ordem, id FOR UPDATE",
        (plano_id,),
    ).fetchall()
    if not itens_ativos:
        raise ErroApi(409, "PLANO_SEM_ITENS", "O plano não possui itens ativos para homologação.")

    proposta_ids = sorted({i["proposta_id"] for i in itens_ativos}, key=str)
    propostas = {
        p["id"]: p
        for p in conn.execute(
            "SELECT * FROM proposta WHERE id = ANY(%s) ORDER BY id FOR UPDATE",
            (proposta_ids,),
        ).fetchall()
    }
    homologados = {
        l["proposta_id"]: l["total"]
        for l in conn.execute(
            "SELECT proposta_id, COALESCE(sum(quantidade), 0) AS total"
            " FROM plano_item WHERE proposta_id = ANY(%s) AND status = 'HOMOLOGADO'"
            " GROUP BY proposta_id",
            (proposta_ids,),
        ).fetchall()
    }

    acumulado_plano: dict[uuid.UUID, Decimal] = {}
    for item in itens_ativos:
        prop = propostas.get(item["proposta_id"])
        if prop is None or prop["status"] not in ("ENVIADA", "ALOCADA"):
            raise ErroApi(
                409,
                "PROPOSTA_INDISPONIVEL",
                "Uma proposta do plano foi retirada ou rejeitada antes da homologação.",
            )
        pid = prop["id"]
        acumulado_plano[pid] = acumulado_plano.get(pid, Decimal("0.00")) + item["quantidade"]
        if homologados.get(pid, Decimal("0.00")) + acumulado_plano[pid] > prop["quantidade"]:
            raise ErroApi(
                409,
                "QUANTIDADE_EXCEDE_PROPOSTA",
                "Soma homologada excederia a quantidade proposta.",
            )

    plano_atualizado = conn.execute(
        "UPDATE plano_alocacao SET status = 'HOMOLOGADO', versao = versao + 1, atualizado_em = now()"
        " WHERE id = %s RETURNING *",
        (plano_id,),
    ).fetchone()

    conn.execute(
        "UPDATE proposta SET status = 'ALOCADA' WHERE id = ANY(%s) AND status = 'ENVIADA'",
        (proposta_ids,),
    )

    cid = uuid.UUID(str(correlation_id))
    for item in itens_ativos:
        prop = propostas[item["proposta_id"]]
        snap = _snapshot_contrato(prop["snapshot"])
        compra_id = uuid.uuid4()
        saga_id = uuid.uuid4()
        op_id = uuid.uuid4()

        compra = conn.execute(
            "INSERT INTO compra ("
            " id, plano_item_id, proposta_id, edital_id, item_edital_id,"
            " produtor_id, oferta_id, escola_id, quantidade, unidade,"
            " preco_unitario, moeda, snapshot, status, versao"
            ") VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'PENDENTE', 1)"
            " RETURNING *",
            (
                compra_id,
                item["id"],
                prop["id"],
                prop["edital_id"],
                prop["item_edital_id"],
                prop["produtor_id"],
                prop["oferta_id"],
                uuid.UUID(snap["escolaId"]),
                item["quantidade"],
                item["unidade"],
                prop["preco_unitario"],
                prop["moeda"],
                Jsonb(snap),
            ),
        ).fetchone()

        conn.execute(
            "UPDATE plano_item SET status = 'HOMOLOGADO', compra_id = %s WHERE id = %s",
            (compra_id, item["id"]),
        )

        saga = conn.execute(
            "INSERT INTO saga_compra ("
            " id, compra_id, estado, passo_atual, proximo_comando,"
            " passos_concluidos, prazo_resposta, prazo_entrega, versao"
            ") VALUES (%s, %s, 'EM_ANDAMENTO', 'ALOCAR_DEMANDA', 'AlocarDemanda',"
            " '[]'::jsonb, %s, %s, 1) RETURNING *",
            (saga_id, compra_id, _prazo(0), plano_atualizado["prazo_entrega"]),
        ).fetchone()

        _registrar_operacao(
            conn,
            saga_id=saga_id,
            operation_id=op_id,
            comando="AlocarDemanda",
            servico="editais",
            tipo="EXECUCAO",
        )

        outbox.registrar_evento(
            conn,
            servico_emissor="compras",
            tipo="CompraCriada",
            aggregate_id=compra_id,
            aggregate_version=1,
            correlation_id=cid,
            causation_id=cid,
            saga_id=saga_id,
            payload={
                "compraId": str(compra_id),
                "planoAlocacaoId": str(plano_id),
                "propostaId": str(prop["id"]),
                "editalId": str(prop["edital_id"]),
                "editalTitulo": snap["editalTitulo"],
                "itemEditalId": str(prop["item_edital_id"]),
                "produto": snap["produto"],
                "produtorId": str(prop["produtor_id"]),
                "produtorNome": snap["produtorNome"],
                "escolaId": snap["escolaId"],
                "escolaNome": snap["escolaNome"],
                "quantidade": {"valor": format(item["quantidade"], ".2f"), "unidade": item["unidade"]},
            },
        )

        outbox.registrar_comando(
            conn,
            servico_destino="editais",
            tipo="AlocarDemanda",
            aggregate_id=compra_id,
            aggregate_version=1,
            correlation_id=cid,
            causation_id=cid,
            saga_id=saga_id,
            operation_id=op_id,
            payload=_payload_comando("AlocarDemanda", compra, saga),
        )

    itens_finais = conn.execute(
        "SELECT pi.*, c.status AS compra_status"
        " FROM plano_item pi"
        " LEFT JOIN compra c ON c.id = pi.compra_id"
        " WHERE pi.plano_id = %s"
        " ORDER BY pi.ordem, pi.id",
        (plano_id,),
    ).fetchall()
    return plano_atualizado, itens_finais


def _avancar_para_passo(
    conn,
    *,
    saga: dict[str, Any],
    compra: dict[str, Any],
    passos_concluidos: list[str],
    etapa: str,
    comando: str,
    servico_destino: str,
    correlation_id: Any,
    causation_id: Any,
) -> None:
    op_id = uuid.uuid4()
    _registrar_operacao(
        conn,
        saga_id=saga["id"],
        operation_id=op_id,
        comando=comando,
        servico=servico_destino,
        tipo="EXECUCAO",
    )
    nova_versao_compra = _incrementar_versao_compra(conn, compra["id"])
    conn.execute(
        "UPDATE saga_compra"
        " SET estado = 'EM_ANDAMENTO', passo_atual = %s, proximo_comando = %s,"
        "     passos_concluidos = %s, tentativas = 0, prazo_resposta = %s,"
        "     versao = versao + 1, atualizado_em = now()"
        " WHERE id = %s",
        (etapa, comando, Jsonb(passos_concluidos), _prazo(0), saga["id"]),
    )
    _emitir_saga_progrediu(
        conn,
        compra_id=compra["id"],
        versao_compra=nova_versao_compra,
        saga_id=saga["id"],
        estado_saga="EM_ANDAMENTO",
        etapa=etapa,
        motivo_falha=None,
        correlation_id=correlation_id,
        causation_id=causation_id,
    )
    outbox.registrar_comando(
        conn,
        servico_destino=servico_destino,
        tipo=comando,
        aggregate_id=compra["id"],
        aggregate_version=nova_versao_compra,
        correlation_id=correlation_id,
        causation_id=causation_id,
        saga_id=saga["id"],
        operation_id=op_id,
        payload=_payload_comando(comando, compra, saga),
    )


def _avancar_compensacao(
    conn,
    *,
    saga: dict[str, Any],
    compra: dict[str, Any],
    passos_a_compensar: list[str],
    motivo_falha: str,
    correlation_id: Any,
    causation_id: Any,
) -> None:
    ops = conn.execute(
        "SELECT * FROM saga_operacao WHERE saga_id = %s ORDER BY ordem",
        (saga["id"],),
    ).fetchall()
    compensados = {
        op["comando"] for op in ops if op["tipo"] == "COMPENSACAO" and op["estado"] == "CONCLUIDO"
    }
    em_curso = {
        op["comando"] for op in ops if op["tipo"] == "COMPENSACAO" and op["estado"] == "PENDENTE"
    }

    for passo in _ORDEM_REVERSA:
        if passo not in passos_a_compensar:
            continue
        etapa, comando, servico_destino, cmd_original = _COMPENSACAO_POR_PASSO[passo]
        if comando in compensados:
            continue
        if comando in em_curso:
            # Já há compensação em andamento para este passo (ex.: resposta tardia chegou antes).
            conn.execute(
                "UPDATE saga_compra SET passos_concluidos = %s, motivo_falha = %s, atualizado_em = now()"
                " WHERE id = %s",
                (Jsonb(passos_a_compensar), motivo_falha, saga["id"]),
            )
            return

        op_original = next((op for op in ops if op["comando"] == cmd_original), None)
        if op_original is None:
            continue

        op_comp_id = uuid.uuid4()
        _registrar_operacao(
            conn,
            saga_id=saga["id"],
            operation_id=op_comp_id,
            comando=comando,
            servico=servico_destino,
            tipo="COMPENSACAO",
        )
        nova_versao_compra = _incrementar_versao_compra(conn, compra["id"])
        conn.execute(
            "UPDATE saga_compra"
            " SET estado = 'COMPENSANDO', passo_atual = %s, proximo_comando = %s,"
            "     passos_concluidos = %s, motivo_falha = %s, tentativas = 0,"
            "     prazo_resposta = %s, versao = versao + 1, atualizado_em = now()"
            " WHERE id = %s",
            (etapa, comando, Jsonb(passos_a_compensar), motivo_falha, _prazo(0), saga["id"]),
        )
        _emitir_saga_progrediu(
            conn,
            compra_id=compra["id"],
            versao_compra=nova_versao_compra,
            saga_id=saga["id"],
            estado_saga="COMPENSANDO",
            etapa=etapa,
            motivo_falha=motivo_falha,
            correlation_id=correlation_id,
            causation_id=causation_id,
        )
        outbox.registrar_comando(
            conn,
            servico_destino=servico_destino,
            tipo=comando,
            aggregate_id=compra["id"],
            aggregate_version=nova_versao_compra,
            correlation_id=correlation_id,
            causation_id=causation_id,
            saga_id=saga["id"],
            operation_id=op_comp_id,
            payload=_payload_comando(comando, compra, saga, op_original["operation_id"]),
        )
        return

    # Todas as compensações foram concluídas (ou não havia efeito a desfazer).
    nova_versao_compra = _incrementar_versao_compra(conn, compra["id"], novo_status="CANCELADA")
    conn.execute(
        "UPDATE saga_compra"
        " SET estado = 'CANCELADA', passo_atual = 'CANCELADA', proximo_comando = NULL,"
        "     passos_concluidos = %s, motivo_falha = %s, prazo_resposta = NULL,"
        "     versao = versao + 1, atualizado_em = now()"
        " WHERE id = %s",
        (Jsonb(passos_a_compensar), motivo_falha, saga["id"]),
    )
    outbox.registrar_evento(
        conn,
        servico_emissor="compras",
        tipo="CompraCancelada",
        aggregate_id=compra["id"],
        aggregate_version=nova_versao_compra,
        correlation_id=correlation_id,
        causation_id=causation_id,
        saga_id=saga["id"],
        payload={
            "compraId": str(compra["id"]),
            "motivo": motivo_falha,
        },
    )


def _motivo_texto(tipo_resposta: str, payload: dict[str, Any]) -> str:
    motivo = payload.get("motivo") or {}
    codigo = motivo.get("code", "REJEITADO")
    msg = motivo.get("message", "")
    return f"{tipo_resposta}: {codigo} - {msg}".strip(" -")


def tratar_resposta(conn, envelope: dict[str, Any]) -> None:
    """Processa respostas dos participantes na fila `compras.saga`."""
    tipo = envelope["type"]
    payload = envelope["payload"]
    saga_id_raw = envelope.get("sagaId")
    op_id_raw = envelope.get("operationId")
    if not saga_id_raw or not op_id_raw:
        raise ErroPermanente(f"Resposta {tipo} sem sagaId ou operationId.")

    try:
        saga_id = uuid.UUID(str(saga_id_raw))
        op_id = uuid.UUID(str(op_id_raw))
    except ValueError as exc:
        raise ErroPermanente(f"UUID inválido em {tipo}: {exc}") from exc

    saga = conn.execute("SELECT * FROM saga_compra WHERE id = %s FOR UPDATE", (saga_id,)).fetchone()
    if saga is None:
        log.warning("Resposta %s para SAGA inexistente (%s) ignorada.", tipo, saga_id)
        return

    compra = conn.execute("SELECT * FROM compra WHERE id = %s FOR UPDATE", (saga["compra_id"],)).fetchone()
    op = conn.execute(
        "SELECT * FROM saga_operacao WHERE saga_id = %s AND operation_id = %s FOR UPDATE",
        (saga_id, op_id),
    ).fetchone()
    if op is None:
        log.warning("Resposta %s com operationId desconhecido (%s) ignorada.", tipo, op_id)
        return
    if saga["estado"] in ("CONCLUIDA", "CANCELADA") or op["estado"] in ("CONCLUIDO", "REJEITADO"):
        log.info("Resposta tardia/duplicada %s (op=%s) descartada.", tipo, op_id)
        return

    eh_rejeicao = tipo.endswith("Rejeitada") or tipo == "AgendamentoRejeitado"
    novo_estado_op = "REJEITADO" if eh_rejeicao else "CONCLUIDO"
    conn.execute(
        "UPDATE saga_operacao SET estado = %s, resposta = %s, atualizado_em = now()"
        " WHERE id = %s",
        (novo_estado_op, Jsonb(payload), op["id"]),
    )

    passos = list(saga["passos_concluidos"] or [])
    cid = envelope["correlationId"]
    mid = envelope["messageId"]

    if tipo == "DemandaAlocada":
        if "DEMANDA" not in passos:
            passos.append("DEMANDA")
        if saga["estado"] == "EM_ANDAMENTO":
            _avancar_para_passo(
                conn,
                saga=saga,
                compra=compra,
                passos_concluidos=passos,
                etapa="RESERVAR_OFERTA",
                comando="ReservarOferta",
                servico_destino="ofertas",
                correlation_id=cid,
                causation_id=mid,
            )
        else:
            _avancar_compensacao(
                conn,
                saga=saga,
                compra=compra,
                passos_a_compensar=passos,
                motivo_falha=saga["motivo_falha"] or "COMPENSACAO_POR_TIMEOUT",
                correlation_id=cid,
                causation_id=mid,
            )
        return

    if tipo == "AlocacaoDemandaRejeitada":
        motivo = saga["motivo_falha"] or _motivo_texto(tipo, payload)
        _avancar_compensacao(
            conn,
            saga=saga,
            compra=compra,
            passos_a_compensar=passos,
            motivo_falha=motivo,
            correlation_id=cid,
            causation_id=mid,
        )
        return

    if tipo == "OfertaReservada":
        if "OFERTA" not in passos:
            passos.append("OFERTA")
        if saga["estado"] == "EM_ANDAMENTO":
            _avancar_para_passo(
                conn,
                saga=saga,
                compra=compra,
                passos_concluidos=passos,
                etapa="AGENDAR_ENTREGA",
                comando="AgendarEntrega",
                servico_destino="entregas",
                correlation_id=cid,
                causation_id=mid,
            )
        else:
            _avancar_compensacao(
                conn,
                saga=saga,
                compra=compra,
                passos_a_compensar=passos,
                motivo_falha=saga["motivo_falha"] or "COMPENSACAO_POR_TIMEOUT",
                correlation_id=cid,
                causation_id=mid,
            )
        return

    if tipo == "ReservaOfertaRejeitada":
        motivo = saga["motivo_falha"] or _motivo_texto(tipo, payload)
        _avancar_compensacao(
            conn,
            saga=saga,
            compra=compra,
            passos_a_compensar=passos,
            motivo_falha=motivo,
            correlation_id=cid,
            causation_id=mid,
        )
        return

    if tipo == "EntregaAgendada":
        if "AGENDAMENTO" not in passos:
            passos.append("AGENDAMENTO")
        if saga["estado"] == "EM_ANDAMENTO":
            nova_versao_compra = _incrementar_versao_compra(conn, compra["id"], novo_status="CONFIRMADA")
            conn.execute(
                "UPDATE saga_compra"
                " SET estado = 'CONCLUIDA', passo_atual = 'CONCLUIDA', proximo_comando = NULL,"
                "     passos_concluidos = %s, prazo_resposta = NULL, versao = versao + 1, atualizado_em = now()"
                " WHERE id = %s",
                (Jsonb(passos), saga["id"]),
            )
            outbox.registrar_evento(
                conn,
                servico_emissor="compras",
                tipo="CompraConfirmada",
                aggregate_id=compra["id"],
                aggregate_version=nova_versao_compra,
                correlation_id=cid,
                causation_id=mid,
                saga_id=saga["id"],
                payload={
                    "compraId": str(compra["id"]),
                    "entregaId": str(payload["entregaId"]),
                    "dataEntrega": str(payload["dataEntrega"]),
                },
            )
        else:
            _avancar_compensacao(
                conn,
                saga=saga,
                compra=compra,
                passos_a_compensar=passos,
                motivo_falha=saga["motivo_falha"] or "COMPENSACAO_POR_TIMEOUT",
                correlation_id=cid,
                causation_id=mid,
            )
        return

    if tipo == "AgendamentoRejeitado":
        motivo = saga["motivo_falha"] or _motivo_texto(tipo, payload)
        _avancar_compensacao(
            conn,
            saga=saga,
            compra=compra,
            passos_a_compensar=passos,
            motivo_falha=motivo,
            correlation_id=cid,
            causation_id=mid,
        )
        return

    if tipo in ("AgendamentoCancelado", "OfertaLiberada", "DemandaLiberada"):
        motivo = saga["motivo_falha"] or "COMPENSACAO"
        _avancar_compensacao(
            conn,
            saga=saga,
            compra=compra,
            passos_a_compensar=passos,
            motivo_falha=motivo,
            correlation_id=cid,
            causation_id=mid,
        )


def processar_timeouts() -> int:
    """Reenvia comandos expirados com o mesmo operationId ou inicia compensação (05-saga.md §9.2)."""
    tratadas = 0
    with db.conexao() as conn:
        vencidas = conn.execute(
            "SELECT id FROM saga_compra"
            " WHERE estado IN ('EM_ANDAMENTO', 'COMPENSANDO')"
            "   AND prazo_resposta IS NOT NULL AND prazo_resposta <= now()"
            " ORDER BY prazo_resposta ASC"
            " LIMIT 50"
            " FOR UPDATE SKIP LOCKED"
        ).fetchall()

        for v in vencidas:
            saga = conn.execute("SELECT * FROM saga_compra WHERE id = %s FOR UPDATE", (v["id"],)).fetchone()
            if saga is None or saga["estado"] not in ("EM_ANDAMENTO", "COMPENSANDO"):
                continue
            compra = conn.execute("SELECT * FROM compra WHERE id = %s FOR UPDATE", (saga["compra_id"],)).fetchone()
            op = conn.execute(
                "SELECT * FROM saga_operacao"
                " WHERE saga_id = %s AND comando = %s AND estado = 'PENDENTE'"
                " ORDER BY ordem DESC LIMIT 1 FOR UPDATE",
                (saga["id"], saga["proximo_comando"]),
            ).fetchone()
            if op is None:
                continue

            tentativas = int(saga["tentativas"]) + 1
            cid = uuid.uuid4()

            if tentativas < MAX_TENTATIVAS_SAGA:
                conn.execute(
                    "UPDATE saga_compra SET tentativas = %s, prazo_resposta = %s, atualizado_em = now()"
                    " WHERE id = %s",
                    (tentativas, _prazo(tentativas), saga["id"]),
                )
                operacao_original_id = None
                if op["tipo"] == "COMPENSACAO":
                    passo = next(
                        p for p, (_, cmd, _, _) in _COMPENSACAO_POR_PASSO.items() if cmd == op["comando"]
                    )
                    cmd_orig = _COMPENSACAO_POR_PASSO[passo][3]
                    orig = conn.execute(
                        "SELECT operation_id FROM saga_operacao"
                        " WHERE saga_id = %s AND comando = %s ORDER BY ordem DESC LIMIT 1",
                        (saga["id"], cmd_orig),
                    ).fetchone()
                    operacao_original_id = orig["operation_id"] if orig else None

                outbox.registrar_comando(
                    conn,
                    servico_destino=op["servico"],
                    tipo=op["comando"],
                    aggregate_id=compra["id"],
                    aggregate_version=compra["versao"],
                    correlation_id=cid,
                    causation_id=cid,
                    saga_id=saga["id"],
                    operation_id=op["operation_id"],
                    payload=_payload_comando(op["comando"], compra, saga, operacao_original_id),
                )
                tratadas += 1
            elif saga["estado"] == "EM_ANDAMENTO":
                conn.execute(
                    "UPDATE saga_operacao SET estado = 'DESCONHECIDO', atualizado_em = now()"
                    " WHERE id = %s",
                    (op["id"],),
                )
                passos = list(saga["passos_concluidos"] or [])
                passo_atual = _PASSO_POR_COMANDO.get(op["comando"])
                if passo_atual and passo_atual not in passos:
                    passos.append(passo_atual)
                _avancar_compensacao(
                    conn,
                    saga=saga,
                    compra=compra,
                    passos_a_compensar=passos,
                    motivo_falha=f"TIMEOUT: {op['comando']}",
                    correlation_id=cid,
                    causation_id=cid,
                )
                tratadas += 1
            else:
                # Compensação indisponível: mantém COMPENSANDO e agenda nova tentativa em janela longa (05-saga.md §9.5).
                conn.execute(
                    "UPDATE saga_compra SET tentativas = %s, prazo_resposta = %s, atualizado_em = now()"
                    " WHERE id = %s",
                    (tentativas, datetime.now(timezone.utc) + timedelta(minutes=5), saga["id"]),
                )
                tratadas += 1
    return tratadas


class MonitorTimeoutsSaga:
    def __init__(self, intervalo_s: float = INTERVALO_TIMEOUT_S):
        self.intervalo_s = intervalo_s
        self._parar = threading.Event()
        self._thread: threading.Thread | None = None

    def iniciar(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._parar.clear()
        self._thread = threading.Thread(target=self._executar, name="saga-timeouts", daemon=True)
        self._thread.start()

    def parar(self, timeout: float = 5.0) -> None:
        self._parar.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)

    def _executar(self) -> None:
        while not self._parar.is_set():
            try:
                processar_timeouts()
            except Exception as exc:
                log.warning("Erro no monitor de timeouts da SAGA: %s", exc)
            self._parar.wait(self.intervalo_s)


def criar_consumidor(rabbitmq_url: str) -> Consumidor:
    consumidor = Consumidor(
        rabbitmq_url=rabbitmq_url,
        fila=FILA_SAGA,
        bindings=[
            (outbox.EXCHANGE_EVENTOS, "editais.DemandaAlocada"),
            (outbox.EXCHANGE_EVENTOS, "editais.AlocacaoDemandaRejeitada"),
            (outbox.EXCHANGE_EVENTOS, "editais.DemandaLiberada"),
            (outbox.EXCHANGE_EVENTOS, "ofertas.OfertaReservada"),
            (outbox.EXCHANGE_EVENTOS, "ofertas.ReservaOfertaRejeitada"),
            (outbox.EXCHANGE_EVENTOS, "ofertas.OfertaLiberada"),
            (outbox.EXCHANGE_EVENTOS, "entregas.EntregaAgendada"),
            (outbox.EXCHANGE_EVENTOS, "entregas.AgendamentoRejeitado"),
            (outbox.EXCHANGE_EVENTOS, "entregas.AgendamentoCancelado"),
        ],
    )
    for tipo in (
        "DemandaAlocada",
        "AlocacaoDemandaRejeitada",
        "DemandaLiberada",
        "OfertaReservada",
        "ReservaOfertaRejeitada",
        "OfertaLiberada",
        "EntregaAgendada",
        "AgendamentoRejeitado",
        "AgendamentoCancelado",
    ):
        consumidor.registrar(tipo, tratar_resposta)
    return consumidor
