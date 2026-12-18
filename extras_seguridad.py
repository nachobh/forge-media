#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""forja-sd · barrera de seguridad (válido incluso como root): destino
explícito, identidad, ocupación y confirmación por frase."""
import os
import stat


class Bloqueo(Exception):
    """Uso incorrecto o bloqueo de seguridad → rc 2."""


def resolver_destino(imagen=None, dispositivo=None):
    """--imagen XOR --dispositivo, sin destino implícito. Devuelve
    (tipo, ruta_canonica). Rechaza enlaces y no-regulares en --imagen; exige
    bloque real en --dispositivo."""
    if imagen and dispositivo:
        raise Bloqueo("da imagen O dispositivo, no ambos")
    if not imagen and not dispositivo:
        raise Bloqueo("falta el destino: usa --imagen o --dispositivo")
    if imagen:
        if os.path.islink(imagen):
            raise Bloqueo("la imagen es un enlace simbólico: "
                          "apunta al fichero real")
        if not os.path.isfile(imagen):
            raise Bloqueo("la imagen no es un fichero regular")
        return ("imagen", os.path.realpath(imagen))
    if not dispositivo.startswith("/dev/"):
        raise Bloqueo("el dispositivo debe ser una ruta /dev/...")
    if os.path.islink(dispositivo):
        raise Bloqueo("el dispositivo es un enlace simbólico")
    try:
        st = os.stat(dispositivo)
    except OSError:
        raise Bloqueo("el dispositivo no existe")
    if not stat.S_ISBLK(st.st_mode):
        raise Bloqueo("el dispositivo no es de bloque")
    return ("dispositivo", dispositivo)


def confirmar_frase(accion, nombre, tam_bytes, respuesta):
    """La frase canónica es «<accion> <nombre> <bytes>»; ni --yes ni root la
    sustituyen. Devuelve True/False (el llamador decide el rc)."""
    esperada = "%s %s %d" % (accion, nombre, int(tam_bytes))
    return (respuesta or "").strip() == esperada


def dispositivo_ocupado(dispositivo, mountinfo_texto):
    """True si el bloque (o cualquier ruta-s fuente que empiece por su nombre)
    aparece en /proc/self/mountinfo. Se compara por major:minor cuando el
    stat es posible y siempre por nombre de dispositivo."""
    mm = None
    try:
        st = os.stat(dispositivo)
        mm = "%d:%d" % (stat.S_MAJOR(st.st_rdev), stat.S_MINOR(st.st_rdev))
    except OSError:
        pass
    base = os.path.basename(dispositivo)
    for linea in (mountinfo_texto or "").splitlines():
        campos = linea.split(" - ")
        if len(campos) < 2:
            continue
        # campos[0]: «id mayor:menor raiz montaje opciones…»
        partes = campos[0].split()
        if mm and len(partes) >= 2 and partes[1] == mm:
            return True
        # campos[1]: «tipo fuente superopciones» — la fuente es el 2.º token
        tras = campos[1].split()
        if len(tras) >= 2 and os.path.basename(tras[1]) == base:
            return True
    return False
