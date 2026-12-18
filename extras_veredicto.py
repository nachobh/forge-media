#!/usr/bin/env python3
"""Veredicto de arranque desde el serial: título + etiquetas esperadas.

Reglas del plan: éxito exige el título del menú y TODAS las etiquetas
renderizadas en el serial (sin escapes ANSI); error explícito, rescue o
caída a red → 1; negro, timeout o evidencia insuficiente → 3.
"""
import re

ANSI = re.compile(r'\x1b\[[0-9;?]*[A-Za-z]|\x1b[()][0-9A-B]|\x1b[=>]|\x08|\x00')

FALLO = (r'Kernel panic|no bootable|not bootable|boot failed|no boot device'
         r'|grub rescue|PXE-E[0-9]|Network [Bb]oot|Boot failed: iPXE'
         r'|no such partition|isolinux: Parse error')


def sin_ansi(texto):
    return ANSI.sub('', texto)


def veredicto(texto, titulo=None, etiquetas=(), marca=None):
    """Devuelve (veredicto, rc). Con título: 0 solo si título y todas las
    etiquetas aparecen; sin título, `marca` regex conserva la semántica de
    `qemu` (0 al encontrarla)."""
    limpio = sin_ansi(texto)
    if re.search(FALLO, limpio, re.IGNORECASE):
        return 'fallo_de_arranque', 1
    minus = limpio.lower()
    if titulo:
        if titulo.lower() not in minus:
            return 'sin_evidencia_en_plazo', 3
        faltan = [e for e in etiquetas if e.lower() not in minus]
        if faltan:
            return 'etiquetas_faltantes:' + ','.join(faltan), 3
        return 'menu_verificado', 0
    if marca and re.search(marca, limpio, re.IGNORECASE):
        return 'arranque_verificado', 0
    return 'sin_evidencia_en_plazo', 3
