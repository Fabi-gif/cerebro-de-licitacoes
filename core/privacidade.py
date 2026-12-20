"""Controle do envio de dados do painel para a IA, por operação."""
import re
import secrets
import threading
import time

from core.database import get_setting
from core.erros import Aviso

ACOES = {"agent1", "agent2", "agent3", "kit-full", "agent4", "agent4-item", "agent6"}
_pendentes = {}
_lock = threading.Lock()


class SomenteLocal(Aviso):
    """Interrompe também a fila de novas tentativas de uma análise em andamento."""


def verificar_rede():
    if get_setting("somente_local", "0") == "1":
        raise SomenteLocal("O modo somente local está ativo. Desative-o em Configurações para usar o Gemini.")


def confirmar(destino):
    verificar_rede()
    partes = re.fullmatch(r"/api/pregoes/[0-9]+/([a-z0-9-]+)", destino)
    if destino != "/api/learn-legacy" and (not partes or partes[1] not in ACOES):
        raise Aviso("Operação de IA inválida.")
    with _lock:
        agora = time.monotonic()
        for chave in list(_pendentes):
            if _pendentes[chave][1] <= agora:
                del _pendentes[chave]
        if len(_pendentes) >= 128:
            raise Aviso("Há confirmações pendentes. Aguarde um momento.")
        chave = secrets.token_urlsafe(24)
        _pendentes[chave] = (destino, agora + 300)
        return chave


def consumir(destino, chave):
    verificar_rede()
    with _lock:
        item = _pendentes.pop(chave, None) if isinstance(chave, str) else None
    if not item or item[0] != destino or item[1] <= time.monotonic():
        raise Aviso("Confirme o envio ao Google para iniciar esta análise.")


def cancelar_pendentes():
    with _lock:
        _pendentes.clear()
