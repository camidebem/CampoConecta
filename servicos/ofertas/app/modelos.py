"""Modelos de entrada (validação), espelhando docs/parte2/openapi/ofertas.openapi.json.

Campos desconhecidos são recusados (additionalProperties: false no contrato).
"""

from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints, model_validator

Texto200 = Annotated[str, StringConstraints(min_length=1, max_length=200)]


class Entrada(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Quantidade(Entrada):
    # Decimal exato, estritamente positivo, duas casas, transmitido como string (nunca float).
    valor: str = Field(pattern=r"^(0\.(0[1-9]|[1-9][0-9])|[1-9][0-9]{0,11}\.[0-9]{2})$")
    unidade: str = Field(min_length=1, max_length=20)


class ProdutorCriacao(Entrada):
    nome: Texto200
    documento: str = Field(pattern=r"^([0-9]{11}|[0-9]{14})$")
    email: EmailStr  # email-validator já limita a 254 caracteres


class OfertaCriacao(Entrada):
    produtorId: UUID
    produto: Texto200
    quantidadeDisponivel: Quantidade


Versao = Annotated[int, Field(ge=1)]


class Saldo(Entrada):
    # Como Quantidade, mas aceita zero: o produtor pode zerar o que tem disponível.
    valor: str = Field(pattern=r"^(0|[1-9][0-9]{0,11})\.[0-9]{2}$")
    unidade: str = Field(min_length=1, max_length=20)


class AjusteParcial(Entrada):
    """Ajuste parcial: exige a versão lida e ao menos um campo além dela.
    Omitir um campo preserva o valor atual; enviar null é inválido."""

    versao: Versao

    @model_validator(mode="after")
    def _algum_campo(self):
        if len(self.model_fields_set - {"versao"}) == 0:
            raise ValueError("informe ao menos um campo além de versao")
        return self


class ProdutorAjuste(AjusteParcial):
    # documento é imutável: não faz parte do modelo, então enviá-lo gera 400.
    nome: Texto200 = None
    email: EmailStr = None
    ativo: bool = None


class OfertaAjuste(AjusteParcial):
    # produto, unidade e produtor são imutáveis.
    quantidadeDisponivel: Saldo = None
    ativa: bool = None
