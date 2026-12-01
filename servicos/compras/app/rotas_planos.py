"""Planos de alocação (J-03) e retirada de propostas (J-09).

POST  /propostas/{id}/retiradas    retira uma proposta ainda ENVIADA
POST  /planos-alocacao             gera sugestão determinística pelos critérios do edital
GET   /planos-alocacao             lista paginada com filtros editalId e status
GET   /planos-alocacao/{id}        detalha plano e itens (com compraId/compraStatus quando homologado)
PATCH /planos-alocacao/{id}        ajusta quantidades ou exclui itens de plano SUGERIDO
"""

import uuid
from datetime import datetime, timezone
from decimal import Decimal
from math import ceil
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request
from psycopg.types.json import Jsonb

from . import alocacao, db, dependencias, idempotencia
from .erros import ErroApi
from .idempotencia import Resultado
from .modelos import PlanoAjuste, PlanoCriacao, RetiradaProposta
from .rotas import _proposta

router = APIRouter()


def _ator_uuid(request: Request) -> UUID:
    bruto = (request.headers.get("x-authenticated-subject") or "").strip()
    if bruto:
        try:
            return UUID(bruto)
        except ValueError:
            return uuid.uuid5(uuid.NAMESPACE_OID, bruto)
    return UUID("00000000-0000-0000-0000-000000000001")


def _validar_instituicao_prefeitura(request: Request, prefeitura_id: str) -> None:
    papel = request.headers.get("x-authenticated-role")
    inst = request.headers.get("x-authenticated-institution")
    if papel == "gestor" and inst and inst != str(prefeitura_id):
        raise ErroApi(403, "ACESSO_NEGADO", "Recurso pertence a outra prefeitura.")


def _plano_item_json(linha: dict) -> dict:
    corpo = {
        "id": str(linha["id"]),
        "propostaId": str(linha["proposta_id"]),
        "quantidade": {"valor": format(linha["quantidade"], ".2f"), "unidade": linha["unidade"]},
        "status": linha["status"],
    }
    if linha.get("compra_id") is not None:
        corpo["compraId"] = str(linha["compra_id"])
    if linha.get("compra_status") is not None:
        corpo["compraStatus"] = linha["compra_status"]
    return corpo


def _plano_json(plano: dict, itens: list[dict]) -> dict:
    return {
        "id": str(plano["id"]),
        "editalId": str(plano["edital_id"]),
        "gestorId": str(plano["gestor_id"]),
        "criteriosSnapshot": plano["criterios_snapshot"],
        "snapshotAt": plano["snapshot_at"].isoformat(),
        "status": plano["status"],
        "versao": plano["versao"],
        "itens": [_plano_item_json(i) for i in itens],
    }


def _buscar_itens_plano(conn, plano_ids: list[UUID]) -> dict[UUID, list[dict]]:
    por_plano: dict[UUID, list[dict]] = {pid: [] for pid in plano_ids}
    if not plano_ids:
        return por_plano
    linhas = conn.execute(
        "SELECT pi.*, c.status AS compra_status"
        " FROM plano_item pi"
        " LEFT JOIN compra c ON c.id = pi.compra_id"
        " WHERE pi.plano_id = ANY(%s)"
        " ORDER BY pi.ordem, pi.id",
        (plano_ids,),
    ).fetchall()
    for l in linhas:
        por_plano[l["plano_id"]].append(l)
    return por_plano


def _homologado_por_proposta(conn, proposta_ids: list[UUID]) -> dict[UUID, Decimal]:
    if not proposta_ids:
        return {}
    linhas = conn.execute(
        "SELECT proposta_id, COALESCE(sum(quantidade), 0) AS total"
        " FROM plano_item"
        " WHERE proposta_id = ANY(%s) AND status = 'HOMOLOGADO'"
        " GROUP BY proposta_id",
        (proposta_ids,),
    ).fetchall()
    return {l["proposta_id"]: l["total"] for l in linhas}


# ---------- Retirada de proposta (J-09) ----------

@router.post("/propostas/{id}/retiradas", status_code=200, tags=["propostas"])
def retirar_proposta(
    id: UUID,
    dados: RetiradaProposta,
    request: Request,
    idempotency_key: UUID = Header(alias="Idempotency-Key"),
):
    def acao(conn):
        linha = conn.execute("SELECT * FROM proposta WHERE id = %s FOR UPDATE", (id,)).fetchone()
        if linha is None:
            raise ErroApi(404, "PROPOSTA_NAO_ENCONTRADA", "Proposta não encontrada.")

        produtor_auth = request.headers.get("x-authenticated-producer")
        if produtor_auth and produtor_auth != str(linha["produtor_id"]):
            raise ErroApi(403, "ACESSO_NEGADO", "Proposta pertence a outro produtor.")

        if linha["status"] != "ENVIADA":
            raise ErroApi(
                409,
                "TRANSICAO_INVALIDA",
                f"Não é possível retirar proposta com status {linha['status']}.",
                [{"campo": "status", "motivo": "esperado ENVIADA"}],
            )

        atualizada = conn.execute(
            "UPDATE proposta"
            " SET status = 'RETIRADA', motivo_retirada = %s, retirada_em = now()"
            " WHERE id = %s RETURNING *",
            (dados.motivo, id),
        ).fetchone()
        return Resultado(200, _proposta(atualizada))

    return idempotencia.executar(request, idempotency_key, dados.model_dump(mode="json"), acao)


# ---------- Planos de alocação (J-03) ----------

@router.post("/planos-alocacao", status_code=201, tags=["planos-alocacao"])
def criar_plano(
    dados: PlanoCriacao,
    request: Request,
    idempotency_key: UUID = Header(alias="Idempotency-Key"),
):
    corpo_req = dados.model_dump(mode="json")
    replay = idempotencia.buscar_replay(request, idempotency_key, corpo_req)
    if replay is not None:
        return replay

    # Consultas HTTP fora de transação do banco para não segurar conexões do pool.
    edital = dependencias.consultar("editais", f"editais/{dados.editalId}", request)
    _validar_instituicao_prefeitura(request, edital["prefeituraId"])
    if edital["status"] != "PUBLICADO":
        raise ErroApi(409, "EDITAL_NAO_PUBLICADO", "O edital precisa estar publicado para gerar plano.")

    with db.conexao() as conn:
        propostas = conn.execute(
            "SELECT * FROM proposta WHERE edital_id = %s AND status IN ('ENVIADA', 'ALOCADA')",
            (dados.editalId,),
        ).fetchall()
        proposta_ids = [p["id"] for p in propostas]
        homologado = _homologado_por_proposta(conn, proposta_ids)

    ofertas_por_id: dict[UUID, dict] = {}
    for oferta_id in sorted({p["oferta_id"] for p in propostas}, key=str):
        ofertas_por_id[oferta_id] = dependencias.consultar("ofertas", f"ofertas/{oferta_id}", request)

    sugeridos = alocacao.sugerir_alocacoes(edital, propostas, homologado, ofertas_por_id)
    agora = datetime.now(timezone.utc)
    gestor_id = _ator_uuid(request)
    prazo_entrega = datetime.fromisoformat(edital["prazoEntrega"])

    def acao(conn):
        plano_id = uuid.uuid4()
        plano = conn.execute(
            "INSERT INTO plano_alocacao ("
            " id, edital_id, prefeitura_id, gestor_id, prazo_entrega, criterios_snapshot, snapshot_at"
            ") VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING *",
            (
                plano_id,
                dados.editalId,
                UUID(edital["prefeituraId"]),
                gestor_id,
                prazo_entrega,
                Jsonb(edital["criterios"]),
                agora,
            ),
        ).fetchone()

        itens_criados = []
        for idx, item in enumerate(sugeridos, start=1):
            itens_criados.append(
                conn.execute(
                    "INSERT INTO plano_item ("
                    " id, plano_id, proposta_id, item_edital_id, quantidade, unidade, ordem"
                    ") VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING *",
                    (
                        uuid.uuid4(),
                        plano_id,
                        item["proposta_id"],
                        item["item_edital_id"],
                        item["quantidade"],
                        item["unidade"],
                        idx,
                    ),
                ).fetchone()
            )
        return Resultado(
            201,
            _plano_json(plano, itens_criados),
            f"/api/v1/planos-alocacao/{plano_id}",
        )

    return idempotencia.executar(request, idempotency_key, corpo_req, acao)


@router.get("/planos-alocacao", tags=["planos-alocacao"])
def listar_planos(
    pagina: int = Query(1, ge=1),
    tamanho: int = Query(20, ge=1, le=50),
    editalId: UUID | None = None,
    status: Literal["SUGERIDO", "HOMOLOGADO"] | None = None,
    prefeituraId: UUID | None = None,
):
    filtros, params = [], []
    if editalId is not None:
        filtros.append("edital_id = %s")
        params.append(editalId)
    if status is not None:
        filtros.append("status = %s")
        params.append(status)
    if prefeituraId is not None:
        filtros.append("prefeitura_id = %s")
        params.append(prefeituraId)
    where = ("WHERE " + " AND ".join(filtros)) if filtros else ""

    with db.conexao() as conn:
        total = conn.execute(f"SELECT count(*) AS n FROM plano_alocacao {where}", params).fetchone()["n"]
        planos = conn.execute(
            f"SELECT * FROM plano_alocacao {where} ORDER BY id ASC LIMIT %s OFFSET %s",
            [*params, tamanho, (pagina - 1) * tamanho],
        ).fetchall()
        itens_por_plano = _buscar_itens_plano(conn, [p["id"] for p in planos])

    return {
        "items": [_plano_json(p, itens_por_plano[p["id"]]) for p in planos],
        "paginacao": {
            "pagina": pagina,
            "tamanho": tamanho,
            "total": total,
            "totalPaginas": ceil(total / tamanho),
        },
    }


@router.get("/planos-alocacao/{id}", tags=["planos-alocacao"])
def obter_plano(id: UUID):
    with db.conexao() as conn:
        plano = conn.execute("SELECT * FROM plano_alocacao WHERE id = %s", (id,)).fetchone()
        if plano is None:
            raise ErroApi(404, "PLANO_NAO_ENCONTRADO", "Plano de alocação não encontrado.")
        itens = _buscar_itens_plano(conn, [id])[id]
    return _plano_json(plano, itens)


@router.patch("/planos-alocacao/{id}", tags=["planos-alocacao"])
def ajustar_plano(
    id: UUID,
    dados: PlanoAjuste,
    request: Request,
    idempotency_key: UUID = Header(alias="Idempotency-Key"),
):
    corpo_req = dados.model_dump(mode="json")
    replay = idempotencia.buscar_replay(request, idempotency_key, corpo_req)
    if replay is not None:
        return replay

    with db.conexao() as conn:
        plano_prev = conn.execute("SELECT * FROM plano_alocacao WHERE id = %s", (id,)).fetchone()
    if plano_prev is None:
        raise ErroApi(404, "PLANO_NAO_ENCONTRADO", "Plano de alocação não encontrado.")
    _validar_instituicao_prefeitura(request, plano_prev["prefeitura_id"])
    if plano_prev["status"] != "SUGERIDO":
        raise ErroApi(409, "PLANO_JA_HOMOLOGADO", "Apenas planos em SUGERIDO podem ser ajustados.")
    if plano_prev["versao"] != dados.versao:
        raise ErroApi(
            409,
            "VERSAO_DESATUALIZADA",
            "O plano foi alterado desde a última leitura. Recarregue e tente novamente.",
            [{"campo": "versao", "motivo": f"versão atual é {plano_prev['versao']}"}],
        )

    edital = dependencias.consultar("editais", f"editais/{plano_prev['edital_id']}", request)
    itens_edital_por_id = {UUID(i["id"]): i for i in edital.get("itens", [])}

    def acao(conn):
        plano = conn.execute("SELECT * FROM plano_alocacao WHERE id = %s FOR UPDATE", (id,)).fetchone()
        if plano is None:
            raise ErroApi(404, "PLANO_NAO_ENCONTRADO", "Plano de alocação não encontrado.")
        if plano["status"] != "SUGERIDO":
            raise ErroApi(409, "PLANO_JA_HOMOLOGADO", "Apenas planos em SUGERIDO podem ser ajustados.")
        if plano["versao"] != dados.versao:
            raise ErroApi(
                409,
                "VERSAO_DESATUALIZADA",
                "O plano foi alterado desde a última leitura. Recarregue e tente novamente.",
                [{"campo": "versao", "motivo": f"versão atual é {plano['versao']}"}],
            )

        itens_atuais = _buscar_itens_plano(conn, [id])[id]
        itens_por_id = {i["id"]: i for i in itens_atuais}
        faltando = [str(aj.id) for aj in dados.itens if aj.id not in itens_por_id]
        if faltando:
            raise ErroApi(
                404,
                "ITEM_PLANO_NAO_ENCONTRADO",
                "Item não encontrado neste plano de alocação.",
                [{"campo": "itens.id", "motivo": fid} for fid in faltando],
            )

        proposta_ids = list({i["proposta_id"] for i in itens_atuais})
        propostas = {
            p["id"]: p
            for p in conn.execute(
                "SELECT * FROM proposta WHERE id = ANY(%s)", (proposta_ids,)
            ).fetchall()
        }
        homologado = _homologado_por_proposta(conn, proposta_ids)

        novas_qtds: dict[UUID, Decimal] = {}
        novos_status: dict[UUID, str] = {}
        for item_atual in itens_atuais:
            novas_qtds[item_atual["id"]] = item_atual["quantidade"]
            novos_status[item_atual["id"]] = item_atual["status"]

        for aj in dados.itens:
            atual = itens_por_id[aj.id]
            if atual["status"] == "EXCLUIDO":
                raise ErroApi(409, "ITEM_JA_EXCLUIDO", "Item excluído não pode ser reativado ou ajustado.")
            if aj.excluir:
                novos_status[aj.id] = "EXCLUIDO"
            elif aj.quantidade is not None:
                if aj.quantidade.unidade != atual["unidade"]:
                    raise ErroApi(409, "UNIDADE_INCOMPATIVEL", "Unidade divergente da proposta.")
                nova_qtd = Decimal(aj.quantidade.valor)
                prop = propostas[atual["proposta_id"]]
                disponivel_prop = prop["quantidade"] - homologado.get(prop["id"], Decimal("0.00"))
                if nova_qtd > disponivel_prop:
                    raise ErroApi(
                        409,
                        "QUANTIDADE_EXCEDE_PROPOSTA",
                        "Quantidade ajustada excede o saldo disponível da proposta.",
                    )
                novas_qtds[aj.id] = nova_qtd

        # Valida que a soma por item do edital nos itens ativos não excede o saldo atual no edital.
        soma_por_item_edital: dict[UUID, Decimal] = {}
        for item_atual in itens_atuais:
            iid = item_atual["id"]
            if novos_status[iid] == "EXCLUIDO":
                continue
            eid = item_atual["item_edital_id"]
            soma_por_item_edital[eid] = soma_por_item_edital.get(eid, Decimal("0.00")) + novas_qtds[iid]

        for eid, total_item in soma_por_item_edital.items():
            item_edital = itens_edital_por_id.get(eid)
            if item_edital is None:
                raise ErroApi(409, "ITEM_EDITAL_INDISPONIVEL", "Item não consta mais no edital.")
            saldo_edital = Decimal(item_edital["saldo"]["valor"])
            if total_item > saldo_edital:
                raise ErroApi(
                    409,
                    "QUANTIDADE_EXCEDE_DEMANDA",
                    "Soma das quantidades excede o saldo atual do item no edital.",
                )

        for aj in dados.itens:
            if aj.excluir:
                conn.execute(
                    "UPDATE plano_item SET status = 'EXCLUIDO' WHERE id = %s",
                    (aj.id,),
                )
            elif aj.quantidade is not None:
                conn.execute(
                    "UPDATE plano_item SET quantidade = %s WHERE id = %s",
                    (novas_qtds[aj.id], aj.id),
                )

        plano_atualizado = conn.execute(
            "UPDATE plano_alocacao SET versao = versao + 1, atualizado_em = now() WHERE id = %s RETURNING *",
            (id,),
        ).fetchone()
        itens_finais = _buscar_itens_plano(conn, [id])[id]
        return Resultado(200, _plano_json(plano_atualizado, itens_finais))

    return idempotencia.executar(request, idempotency_key, corpo_req, acao)
