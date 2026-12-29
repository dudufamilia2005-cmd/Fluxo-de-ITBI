"""Números como se escrevem aqui. O `app.js` formata igual enquanto a pessoa digita;
quem garante é este módulo, que vale também para quem cola ou está sem JavaScript."""
import re

from django.core.exceptions import ValidationError


def cnpj(texto):
    """00.000.000/0000-00. Desde julho de 2026 os doze primeiros podem ter letras."""
    c = re.sub(r"[^0-9A-Z]", "", texto.upper())
    if not re.fullmatch(r"[0-9A-Z]{12}[0-9]{2}", c):
        raise ValidationError("O CNPJ tem 14 dígitos: 00.000.000/0000-00.")
    return f"{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}"


def cns(texto):
    """00.000-0. São seis dígitos (Provimentos CN/CNJ 218 e 242/2026)."""
    c = re.sub(r"[^0-9]", "", texto)
    if len(c) != 6:
        raise ValidationError("O CNS tem 6 dígitos: 00.000-0.")
    return f"{c[:2]}.{c[2:5]}-{c[5]}"


def milhar(texto):
    """1234 e 12.34 viram 1.234. O que não é só número ("T-6", "012") fica como veio."""
    if not re.fullmatch(r"[1-9][0-9.]*", texto):
        return texto
    return f"{int(texto.replace('.', '')):,}".replace(",", ".")


def numero(texto):
    """Protocolo e matrícula: só número. Com letra, recusa, em vez de adivinhar."""
    c = re.sub(r"[.\s]", "", texto)
    if not re.fullmatch(r"[0-9]+", c) or not int(c):
        raise ValidationError("Use apenas números.")
    return milhar(str(int(c)))
