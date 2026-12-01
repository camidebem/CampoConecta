"""Entradas de Compras conforme docs/parte2/openapi/compras.openapi.json."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Entrada(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Quantidade(Entrada):
    valor: str = Field(pattern=r"^(0\.(0[1-9]|[1-9][0-9])|[1-9][0-9]{0,11}\.[0-9]{2})$")
    unidade: str = Field(min_length=1, max_length=20)


class Dinheiro(Entrada):
    valor: str = Field(pattern=r"^(0|[1-9][0-9]{0,11})\.[0-9]{2}$")
    moeda: str = Field(pattern=r"^[A-Z]{3}$")


class PropostaCriacao(Entrada):
    editalId: UUID
    itemEditalId: UUID
    ofertaId: UUID
    quantidade: Quantidade
    precoUnitario: Dinheiro


class RetiradaProposta(Entrada):
    motivo: str | None = Field(default=None, min_length=1, max_length=500)

    @model_validator(mode="after")
    def rejeitar_motivo_nulo(self):
        if "motivo" in self.model_fields_set and self.motivo is None:
            raise ValueError("Campo 'motivo' não pode ser nulo.")
        return self


class PlanoCriacao(Entrada):
    editalId: UUID


class PlanoItemAjuste(Entrada):
    id: UUID
    quantidade: Quantidade | None = None
    excluir: Literal[True] | None = None

    @model_validator(mode="after")
    def validar_escolha(self):
        enviados = self.model_fields_set
        if "quantidade" in enviados and self.quantidade is None:
            raise ValueError("Campo 'quantidade' não pode ser nulo.")
        if "excluir" in enviados and self.excluir is None:
            raise ValueError("Campo 'excluir' não pode ser nulo.")
        tem_qtd = self.quantidade is not None
        tem_excluir = self.excluir is True
        if tem_qtd == tem_excluir:
            raise ValueError("Informe exatamente 'quantidade' ou 'excluir: true'.")
        return self


class PlanoAjuste(Entrada):
    versao: int = Field(ge=1)
    itens: list[PlanoItemAjuste] = Field(min_length=1)

    @model_validator(mode="after")
    def validar_ids_distintos(self):
        ids = [i.id for i in self.itens]
        if len(ids) != len(set(ids)):
            raise ValueError("IDs de itens do plano devem ser distintos.")
        return self


class Homologacao(Entrada):
    versao: int = Field(ge=1)
