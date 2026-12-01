"""Ciclo de vida do edital (contrato da Parte 2):

PATCH /editais/{id}                 ajusta um edital ainda em RASCUNHO
POST  /editais/{id}/publicacoes     RASCUNHO  -> PUBLICADO
POST  /editais/{id}/encerramentos   PUBLICADO -> ENCERRADO

Os três exigem a `versao` lida pelo cliente (controle otimista): se o edital
mudou desde a leitura, a operação é recusada com 409 e o cliente recarrega.
Todos usam Idempotency-Key, como os demais POST/PATCH do serviço.
"""

from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Header, Request
from psycopg.types.json import Jsonb

from . import idempotencia
from .erros import ErroApi
from .idempotencia import Resultado
from .modelos import EditalAjuste, TransicaoEdital
from .rotas import _edital, _nao_encontrado

router = APIRouter(tags=["editais"])


# ---------- apoio ----------

def _carregar_para_alterar(conn, edital_id: UUID) -> dict:
    # FOR UPDATE: duas alterações simultâneas no mesmo edital ficam em fila.
    edital = conn.execute("SELECT * FROM edital WHERE id = %s FOR UPDATE", (edital_id,)).fetchone()
    if edital is None:
        raise _nao_encontrado("edital")
    return edital


def _exigir_versao(edital: dict, versao: int) -> None:
    if edital["versao"] != versao:
        raise ErroApi(409, "VERSAO_DESATUALIZADA",
                      "O edital foi alterado desde a última leitura. Recarregue e tente novamente.",
                      [{"campo": "versao", "motivo": f"versão atual é {edital['versao']}"}])


def _exigir_status(edital: dict, esperado: str, operacao: str) -> None:
    if edital["status"] != esperado:
        raise ErroApi(409, "TRANSICAO_INVALIDA",
                      f"Não é possível {operacao} um edital com status {edital['status']}.",
                      [{"campo": "status", "motivo": f"esperado {esperado}"}])


def _itens(conn, edital_id: UUID) -> list[dict]:
    return conn.execute(
        "SELECT * FROM item_edital WHERE edital_id = %s ORDER BY produto, id", (edital_id,)
    ).fetchall()


def _escolas_da_prefeitura(conn, prefeitura_id: UUID, ids: set, so_ativas: bool = False) -> set:
    filtro_ativo = "AND ativo" if so_ativas else ""
    return {
        l["id"] for l in conn.execute(
            f"SELECT id FROM escola WHERE prefeitura_id = %s AND id = ANY(%s) {filtro_ativo}",
            (prefeitura_id, list(ids)),
        )
    }


# ---------- PATCH /editais/{id} ----------

@router.patch("/editais/{id}")
def ajustar_edital(id: UUID, dados: EditalAjuste, request: Request,
                   idempotency_key: UUID = Header(alias="Idempotency-Key")):
    enviados = dados.model_fields_set

    detalhes = []
    if "prazoEntrega" in enviados and dados.prazoEntrega <= datetime.now(timezone.utc):
        detalhes.append({"campo": "prazoEntrega", "motivo": "deve ser uma data futura"})
    if "criterios" in enviados:
        codigos = [c.codigo for c in dados.criterios]
        if len(codigos) != len(set(codigos)):
            detalhes.append({"campo": "criterios", "motivo": "códigos de critério repetidos"})
    if "itens" in enviados:
        ids_itens = [i.id for i in dados.itens]
        if len(ids_itens) != len(set(ids_itens)):
            detalhes.append({"campo": "itens.id", "motivo": "itens repetidos"})
    if detalhes:
        raise ErroApi(400, "REQUISICAO_INVALIDA", "Dados da requisição inválidos.", detalhes)

    def acao(conn):
        edital = _carregar_para_alterar(conn, id)
        # Depois de publicado, o conteúdo do edital é imutável.
        _exigir_status(edital, "RASCUNHO", "ajustar")
        _exigir_versao(edital, dados.versao)

        if "itens" in enviados:
            existentes = {i["id"] for i in _itens(conn, id)}
            fora = [str(i.id) for i in dados.itens if i.id not in existentes]
            if fora:
                raise ErroApi(400, "REQUISICAO_INVALIDA", "Item não pertence a este edital.",
                              [{"campo": "itens.id", "motivo": item} for item in fora])

            novas_escolas = {i.escolaId for i in dados.itens if "escolaId" in i.model_fields_set}
            if novas_escolas:
                validas = _escolas_da_prefeitura(conn, edital["prefeitura_id"], novas_escolas)
                faltando = novas_escolas - validas
                if faltando:
                    raise ErroApi(404, "ESCOLA_NAO_ENCONTRADA", "Escola não encontrada nesta prefeitura.",
                                  [{"campo": "itens.escolaId", "motivo": str(e)} for e in sorted(faltando, key=str)])

            for item in dados.itens:
                campos, valores = [], []
                if "escolaId" in item.model_fields_set:
                    campos.append("escola_id = %s")
                    valores.append(item.escolaId)
                if "produto" in item.model_fields_set:
                    campos.append("produto = %s")
                    valores.append(item.produto)
                if "quantidade" in item.model_fields_set:
                    # Em RASCUNHO ainda não há reservas: o saldo acompanha a quantidade.
                    qtd = Decimal(item.quantidade.valor)
                    campos += ["quantidade = %s", "saldo = %s", "unidade = %s"]
                    valores += [qtd, qtd, item.quantidade.unidade]
                conn.execute(
                    f"UPDATE item_edital SET {', '.join(campos)}, versao = versao + 1"
                    " WHERE id = %s AND edital_id = %s",
                    (*valores, item.id, id),
                )

        campos, valores = [], []
        if "titulo" in enviados:
            campos.append("titulo = %s")
            valores.append(dados.titulo)
        if "prazoEntrega" in enviados:
            campos.append("prazo_entrega = %s")
            valores.append(dados.prazoEntrega)
        if "criterios" in enviados:
            campos.append("criterios = %s")
            valores.append(Jsonb([c.model_dump() for c in dados.criterios]))
        campos.append("versao = versao + 1")
        atualizado = conn.execute(
            f"UPDATE edital SET {', '.join(campos)} WHERE id = %s RETURNING *", (*valores, id)
        ).fetchone()
        return Resultado(200, _edital(atualizado, _itens(conn, id)))

    return idempotencia.executar(request, idempotency_key, dados.model_dump(mode="json", exclude_unset=True), acao)


# ---------- POST /editais/{id}/publicacoes ----------

@router.post("/editais/{id}/publicacoes")
def publicar_edital(id: UUID, dados: TransicaoEdital, request: Request,
                    idempotency_key: UUID = Header(alias="Idempotency-Key")):
    def acao(conn):
        edital = _carregar_para_alterar(conn, id)
        _exigir_status(edital, "RASCUNHO", "publicar")
        _exigir_versao(edital, dados.versao)

        # O edital pode ter sido criado há tempo: revalidar tudo na publicação.
        problemas = []
        if edital["prazo_entrega"] <= datetime.now(timezone.utc):
            problemas.append({"campo": "prazoEntrega", "motivo": "prazo já passou; ajuste antes de publicar"})
        itens = _itens(conn, id)
        if not itens:
            problemas.append({"campo": "itens", "motivo": "edital sem itens"})
        escolas = {i["escola_id"] for i in itens}
        inativas = escolas - _escolas_da_prefeitura(conn, edital["prefeitura_id"], escolas, so_ativas=True)
        problemas += [{"campo": "itens.escolaId", "motivo": f"escola inativa ou de outra prefeitura: {e}"}
                      for e in sorted(inativas, key=str)]
        if problemas:
            raise ErroApi(409, "EDITAL_INVALIDO_PARA_PUBLICACAO",
                          "O edital não atende às condições de publicação.", problemas)

        atualizado = conn.execute(
            "UPDATE edital SET status = 'PUBLICADO', versao = versao + 1 WHERE id = %s RETURNING *", (id,)
        ).fetchone()
        return Resultado(200, _edital(atualizado, itens))

    return idempotencia.executar(request, idempotency_key, dados.model_dump(mode="json"), acao)


# ---------- POST /editais/{id}/encerramentos ----------

@router.post("/editais/{id}/encerramentos")
def encerrar_edital(id: UUID, dados: TransicaoEdital, request: Request,
                    idempotency_key: UUID = Header(alias="Idempotency-Key")):
    def acao(conn):
        edital = _carregar_para_alterar(conn, id)
        _exigir_status(edital, "PUBLICADO", "encerrar")
        _exigir_versao(edital, dados.versao)
        # Encerrar impede novas propostas e reservas; compras já confirmadas não são desfeitas.
        atualizado = conn.execute(
            "UPDATE edital SET status = 'ENCERRADO', versao = versao + 1 WHERE id = %s RETURNING *", (id,)
        ).fetchone()
        return Resultado(200, _edital(atualizado, _itens(conn, id)))

    return idempotencia.executar(request, idempotency_key, dados.model_dump(mode="json"), acao)
