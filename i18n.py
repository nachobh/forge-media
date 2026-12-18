#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""i18n del forge-media: catálogos JSON por idioma + t() para Python.

Catálogos: i18n/es.json e i18n/en.json — objetos planos UTF-8
{clave: texto}, claves semánticas `dominio.contexto.funcion` (minúsculas,
dígitos y guion bajo, separadas por puntos). Los campos reordenables van
entre llaves: «comprobar {value}» / «check {value}»; `{{` y `}}` son llaves
literales. Ambos idiomas deben tener las MISMAS claves y los MISMOS campos.

Idioma: FORGE_LANG=es|en (lo exporta el bash; por defecto es). El español
es el respaldo duro: sin Python, sin catálogos o con catálogo roto, la interfaz
sigue en español (el bash lleva su propio literal de respaldo en cada t()).

Uso desde los módulos Python:
    from i18n import t
    print(t("wifi.scan.empty",
            "No se vio ninguna red; prueba otra banda o más segundos"))

Uso desde bash (el guion carga todo de golpe una sola vez):
    python3 i18n.py --dump      # registros lang\\x1fclave\\x1ftexto\\0 + marca
    python3 i18n.py --comprobar # validación estricta (tests/colaboradores)
"""
import json
import os
import re
import sys

IDIOMAS = ("es", "en")
DEFECTO = "es"
SEP = "\x1f"
MARCA = "OK" + SEP + "dump" + SEP + "hecho"
CLAVE_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")
CAMPO_RE = re.compile(r"(?<!\{)\{([a-z][a-z0-9_]*)\}(?!\})")
_NOMBRE_RE = re.compile(r"^[a-z][a-z0-9_]*$")


def _dir_catalogos():
    """Directorio de catálogos (auditable en tests vía FORGE_I18N_DIR)."""
    return os.environ.get("FORGE_I18N_DIR") or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "i18n")


def _sin_duplicados(pares):
    d = {}
    for k, v in pares:
        if k in d:
            raise ValueError("clave duplicada: %s" % k)
        d[k] = v
    return d


def validar(cat, base=None, origen="?"):
    """Devuelve el catálogo saneado; ValueError si incumple el contrato."""
    out = {}
    for k, v in cat.items():
        if not CLAVE_RE.match(k):
            raise ValueError("%s: clave inválida: %r" % (origen, k))
        if not isinstance(v, str) or not v.strip():
            raise ValueError("%s: %s: valor vacío o no texto" % (origen, k))
        if "\x1f" in v or "\x00" in v or any(ord(c) < 32 for c in v):
            raise ValueError("%s: %s: contiene controles" % (origen, k))
        out[k] = v
    if base is not None:
        faltan = sorted(set(base) - set(out))
        sobran = sorted(set(out) - set(base))
        if faltan or sobran:
            raise ValueError("%s: claves distintas que la base "
                             "es (faltan %s, sobran %s)"
                             % (origen, faltan or "-", sobran or "-"))
        for k in sorted(base):
            if sorted(CAMPO_RE.findall(base[k])) != \
                    sorted(CAMPO_RE.findall(out[k])):
                raise ValueError("%s: %s: campos distintos que en es"
                                 % (origen, k))
    return out


def leer(idioma):
    """Lee y valida un catálogo; None si no existe o está roto."""
    ruta = os.path.join(_dir_catalogos(), "%s.json" % idioma)
    try:
        with open(ruta, encoding="utf-8") as f:
            cat = json.load(f, object_pairs_hook=_sin_duplicados)
        if not isinstance(cat, dict):
            raise ValueError("el catálogo no es un objeto JSON")
        base = None
        if idioma != DEFECTO:
            base = leer(DEFECTO)
            if base is None:
                return None
        return validar(cat, base=base, origen=idioma)
    except (OSError, ValueError):
        return None


def _rellena(plantilla, valores):
    """Sustitución literal de {campo} en una sola pasada; {{ y }} literales."""
    out = []
    i = 0
    n = len(plantilla)
    while i < n:
        c = plantilla[i]
        if c == "{" and plantilla[i:i + 2] == "{{":
            out.append("{")
            i += 2
        elif c == "}" and plantilla[i:i + 2] == "}}":
            out.append("}")
            i += 2
        elif c == "{":
            j = plantilla.find("}", i)
            nombre = plantilla[i + 1:j] if j >= 0 else ""
            if j >= 0 and _NOMBRE_RE.match(nombre) and nombre in valores:
                out.append(str(valores[nombre]))
                i = j + 1
            else:
                out.append(c)
                i += 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


_CACHE = {}
_AVISO = set()


def idioma_actual():
    idiom = os.environ.get("FORGE_LANG", DEFECTO)
    return idiom if idiom in IDIOMAS else DEFECTO


def _cat(idioma):
    if idioma not in _CACHE:
        _CACHE[idioma] = leer(idioma)
    return _CACHE[idioma]


def t(clave, es, **valores):
    """Texto en el idioma activo; cadena de reserva: EN → ES → literal `es`.

    `es` debe ser EXACTAMENTE el valor de la clave en i18n/es.json (un test lo
    vigila): así el módulo funciona incluso sin catálogos ni Python externo.
    """
    idioma = idioma_actual()
    if idioma != DEFECTO:
        cat = _cat(idioma)
        if cat and clave in cat:
            return _rellena(cat[clave], valores)
        if clave not in _AVISO:
            _AVISO.add(clave)
            print("aviso i18n: falta %r en %s; uso español" % (clave, idioma),
                  file=sys.stderr)
    cat = _cat(DEFECTO)
    if cat and clave in cat:
        return _rellena(cat[clave], valores)
    return _rellena(es, valores)


def main(argv):
    dirc = _dir_catalogos()
    if "--comprobar" in argv:
        base = None
        for idioma in IDIOMAS:
            ruta = os.path.join(dirc, "%s.json" % idioma)
            try:
                with open(ruta, encoding="utf-8") as f:
                    cat = json.load(f, object_pairs_hook=_sin_duplicados)
                base = validar(cat, base=base if idioma != DEFECTO else None,
                               origen=idioma)
            except (OSError, ValueError) as e:
                print("ERROR: %s" % e, file=sys.stderr)
                return 1
        print("catálogos OK (%d claves)" % (len(base) if base else 0))
        return 0
    if "--dump" in argv:
        base = leer(DEFECTO)
        if base is None:
            return 0  # sin catálogo base: el bash usa sus literales
        volcados = [(DEFECTO, base)]
        en = leer("en")
        if en is not None:
            volcados.append(("en", en))
        w = sys.stdout
        for idioma, cat in volcados:
            for k in sorted(cat):
                w.write(idioma + SEP + k + SEP + cat[k] + "\0")
        w.write(MARCA + "\0")
        w.flush()
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
