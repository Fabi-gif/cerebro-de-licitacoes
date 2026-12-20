"""Conversão de números recebidos do edital, da pesquisa e do formulário."""
import math
import re
from decimal import Decimal, ROUND_HALF_UP

from core.erros import Aviso


def numero(valor):
    if isinstance(valor, bool) or valor is None:
        raise Aviso("Informe um número.")
    s = str(valor).strip()
    moeda_brl = s.startswith("R$")
    s = s.removeprefix("R$").strip().replace("\xa0", "").replace(" ", "")
    if "," in s and "." in s:
        decimal, milhar = (",", ".") if s.rfind(",") > s.rfind(".") else (".", ",")
        if not re.fullmatch(r"[+-]?\d{1,3}(?:" + re.escape(milhar) + r"\d{3})+" + re.escape(decimal) + r"\d+", s):
            raise Aviso("Número com separadores inválidos.")
        s = s.replace(milhar, "").replace(decimal, ".")
    elif "," in s:
        s = s.replace(",", ".")
    elif (moeda_brl or s.count(".") > 1) and re.fullmatch(r"[+-]?\d{1,3}(?:\.\d{3})+", s):
        s = s.replace(".", "")
    try:
        n = float(s)
    except (ValueError, OverflowError):
        raise Aviso("Informe um número válido.") from None
    if not math.isfinite(n):
        raise Aviso("Informe um número finito.")
    return n


def centavos(valor):
    return float(Decimal(str(valor)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
