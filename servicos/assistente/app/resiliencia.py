"""O LLM como dependência remota falível (C-09).

Toda chamada ao Ollama (embeddings, decisão de rota e geração) passa por `chamar`, que aplica:

1. Timeout: cada chamada tem um limite de tempo próprio (definido em quem chama).
2. Retry com backoff exponencial e jitter: só para falhas transitórias (conexão recusada,
   timeout, erro 5xx). Erros do próprio pedido não são repetidos.
3. Circuit breaker: depois de N falhas seguidas o circuito ABRE e as chamadas seguintes
   falham na hora, sem esperar timeout, até passar o tempo de espera. Então uma chamada
   de teste (MEIO_ABERTO) decide se o circuito fecha de novo ou volta a abrir.

Quem chama trata `LLMIndisponivel` com um fallback (resposta sem o modelo).
"""

import logging
import random
import threading
import time
from typing import Callable, TypeVar

import httpx

log = logging.getLogger(__name__)
T = TypeVar("T")


class LLMIndisponivel(Exception):
    """O modelo não respondeu (circuito aberto, ou falha depois das novas tentativas)."""

    def __init__(self, motivo: str):
        super().__init__(motivo)
        self.motivo = motivo


def transitoria(exc: Exception) -> bool:
    """Falhas que valem nova tentativa: rede, timeout e erro do servidor (5xx)."""
    if isinstance(exc, (httpx.TransportError, ConnectionError, TimeoutError)):
        return True
    status = getattr(exc, "status_code", None)  # httpx.HTTPStatusError e ollama.ResponseError
    if status is None and isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
    return isinstance(status, int) and status >= 500


class CircuitBreaker:
    FECHADO, ABERTO, MEIO_ABERTO = "FECHADO", "ABERTO", "MEIO_ABERTO"

    def __init__(self, falhas_para_abrir: int = 3, espera_s: float = 30.0):
        self.falhas_para_abrir = falhas_para_abrir
        self.espera_s = espera_s
        self._estado = self.FECHADO
        self._falhas = 0
        self._aberto_em = 0.0
        self._trava = threading.Lock()

    @property
    def estado(self) -> str:
        with self._trava:
            if self._estado == self.ABERTO and time.monotonic() - self._aberto_em >= self.espera_s:
                return self.MEIO_ABERTO
            return self._estado

    def permitir(self) -> bool:
        with self._trava:
            if self._estado == self.FECHADO:
                return True
            if self._estado == self.ABERTO and time.monotonic() - self._aberto_em >= self.espera_s:
                self._estado = self.MEIO_ABERTO  # deixa passar uma chamada de teste
                return True
            return False  # ABERTO dentro da espera, ou já há uma chamada de teste em curso

    def sucesso(self) -> None:
        with self._trava:
            if self._estado != self.FECHADO:
                log.info("Circuito do LLM FECHADO: o modelo voltou a responder.")
            self._estado, self._falhas = self.FECHADO, 0

    def falha(self) -> None:
        with self._trava:
            self._falhas += 1
            if self._estado == self.MEIO_ABERTO or self._falhas >= self.falhas_para_abrir:
                if self._estado != self.ABERTO:
                    log.warning("Circuito do LLM ABERTO por %.0f s depois de %d falha(s).", self.espera_s, self._falhas)
                self._estado, self._aberto_em = self.ABERTO, time.monotonic()

    def abrir_pelo_monitor(self) -> None:
        """O monitor viu o Ollama fora do ar: abre já, sem esperar perguntas falharem."""
        with self._trava:
            if self._estado != self.ABERTO:
                log.warning("Circuito do LLM ABERTO pelo monitor: o Ollama não responde.")
            self._estado, self._aberto_em = self.ABERTO, time.monotonic()

    def fechar_pelo_monitor(self) -> None:
        """O monitor viu o Ollama de volta (e já aqueceu os modelos)."""
        self.sucesso()

    def situacao(self) -> dict:
        return {"estado": self.estado, "falhasSeguidas": self._falhas,
                "falhasParaAbrir": self.falhas_para_abrir, "esperaSegundos": self.espera_s}


CIRCUITO = CircuitBreaker()


def monitorar(verificar: Callable[[], bool], aquecer: Callable[[], None], intervalo_s: float = 5.0) -> threading.Thread:
    """Verificação ativa do Ollama em segundo plano (complementa o circuit breaker).

    Sem ela, quando o contêiner do Ollama para, as primeiras perguntas esperavam ~8 s só para
    o DNS do Docker desistir do nome "ollama", multiplicados pelas novas tentativas. Com ela,
    o circuito abre em segundo plano e as perguntas vão direto para o fallback. Na volta,
    aquece os modelos antes de fechar o circuito: a primeira pergunta não paga a carga do modelo.
    """

    def ciclo():
        no_ar = True
        while True:
            vivo = verificar()
            if not vivo and no_ar:
                CIRCUITO.abrir_pelo_monitor()
            elif vivo and not no_ar:
                try:
                    aquecer()
                    CIRCUITO.fechar_pelo_monitor()
                    log.info("Ollama de volta: modelos aquecidos e circuito fechado.")
                except Exception:
                    vivo = False  # respondeu, mas ainda não consegue carregar o modelo
            no_ar = vivo
            time.sleep(intervalo_s)

    t = threading.Thread(target=ciclo, name="monitor-llm", daemon=True)
    t.start()
    return t


def chamar(operacao: str, funcao: Callable[[], T], tentativas: int = 2, backoff_s: float = 0.5) -> T:
    """Executa `funcao` com circuit breaker e retry com backoff exponencial + jitter."""
    if not CIRCUITO.permitir():
        raise LLMIndisponivel(f"circuito aberto ({operacao})")

    for tentativa in range(1, tentativas + 1):
        try:
            resultado = funcao()
            CIRCUITO.sucesso()
            return resultado
        except Exception as exc:
            if not transitoria(exc) or tentativa == tentativas:
                CIRCUITO.falha()
                raise LLMIndisponivel(f"{operacao}: {type(exc).__name__}") from exc
            espera = backoff_s * 2 ** (tentativa - 1) * (1 + random.uniform(-0.2, 0.2))
            log.info("%s falhou (%s); nova tentativa em %.2f s.", operacao, type(exc).__name__, espera)
            time.sleep(espera)
    raise AssertionError("inalcançável")
