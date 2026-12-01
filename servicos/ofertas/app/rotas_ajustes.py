"""Ajustes parciais (contrato da Parte 2):

PATCH /produtores/{id}   nome, e-mail e situação (documento é imutável)
PATCH /ofertas/{id}      quantidade disponível e situação

Os dois exigem a `versao` lida pelo cliente (controle otimista). Em Ofertas isso
importa ainda mais: a SAGA também altera a versão ao reservar ou liberar produção,
então um ajuste baseado numa leitura antiga é recusado com 409 em vez de
sobrescrever uma reserva feita no meio do caminho.
"""

from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Header, Request

from . import idempotencia
from .erros import ErroApi
from .idempotencia import Resultado
from .modelos import OfertaAjuste, ProdutorAjuste
from .rotas import _nao_encontrado, _oferta, _produtor

router = APIRouter()


def _exigir_versao(recurso: dict, versao: int, nome: str) -> None:
    if recurso["versao"] != versao:
        raise ErroApi(409, "VERSAO_DESATUALIZADA",
                      f"{nome} foi alterado(a) desde a última leitura. Recarregue e tente novamente.",
                      [{"campo": "versao", "motivo": f"versão atual é {recurso['versao']}"}])


# ---------- PATCH /produtores/{id} ----------

@router.patch("/produtores/{id}", tags=["produtores"])
def ajustar_produtor(id: UUID, dados: ProdutorAjuste, request: Request,
                     idempotency_key: UUID = Header(alias="Idempotency-Key")):
    enviados = dados.model_fields_set

    def acao(conn):
        produtor = conn.execute("SELECT * FROM produtor WHERE id = %s FOR UPDATE", (id,)).fetchone()
        if produtor is None:
            raise _nao_encontrado("produtor")
        _exigir_versao(produtor, dados.versao, "O produtor")

        campos, valores = [], []
        for campo in ("nome", "email", "ativo"):
            if campo in enviados:
                campos.append(f"{campo} = %s")
                valores.append(getattr(dados, campo))
        # Inativar só impede novas ofertas e propostas; reservas já feitas continuam valendo.
        atualizado = conn.execute(
            f"UPDATE produtor SET {', '.join(campos)}, versao = versao + 1 WHERE id = %s RETURNING *",
            (*valores, id),
        ).fetchone()
        return Resultado(200, _produtor(atualizado))

    return idempotencia.executar(request, idempotency_key, dados.model_dump(mode="json", exclude_unset=True), acao)


# ---------- PATCH /ofertas/{id} ----------

@router.patch("/ofertas/{id}", tags=["ofertas"])
def ajustar_oferta(id: UUID, dados: OfertaAjuste, request: Request,
                   idempotency_key: UUID = Header(alias="Idempotency-Key")):
    enviados = dados.model_fields_set

    def acao(conn):
        oferta = conn.execute("SELECT * FROM oferta WHERE id = %s FOR UPDATE", (id,)).fetchone()
        if oferta is None:
            raise _nao_encontrado("oferta")
        _exigir_versao(oferta, dados.versao, "A oferta")

        campos, valores = [], []
        if "quantidadeDisponivel" in enviados:
            if dados.quantidadeDisponivel.unidade != oferta["unidade"]:
                raise ErroApi(400, "UNIDADE_INCOMPATIVEL",
                              "A unidade da oferta não pode ser alterada.",
                              [{"campo": "quantidadeDisponivel.unidade",
                                "motivo": f"a oferta usa {oferta['unidade']}"}])
            # Valor absoluto (não incremento): substitui só o saldo livre,
            # sem devolver nem consumir reservas existentes.
            campos.append("quantidade_disponivel = %s")
            valores.append(Decimal(dados.quantidadeDisponivel.valor))
        if "ativa" in enviados:
            if dados.ativa:
                produtor = conn.execute("SELECT ativo FROM produtor WHERE id = %s",
                                        (oferta["produtor_id"],)).fetchone()
                if not produtor["ativo"]:
                    raise ErroApi(409, "PRODUTOR_INATIVO", "Produtor inativo não pode reativar ofertas.")
            campos.append("ativa = %s")
            valores.append(dados.ativa)

        atualizado = conn.execute(
            f"UPDATE oferta SET {', '.join(campos)}, versao = versao + 1 WHERE id = %s RETURNING *",
            (*valores, id),
        ).fetchone()
        return Resultado(200, _oferta(atualizado))

    return idempotencia.executar(request, idempotency_key, dados.model_dump(mode="json", exclude_unset=True), acao)
