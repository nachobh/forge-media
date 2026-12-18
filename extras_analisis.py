#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# checksum (M1 engines live in extras_inspeccion).
"""forge-media · inventario de herramientas y despacho del análisis RO."""
import argparse
import json
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from i18n import t  # noqa: E402

# Registro cerrado: binario, paquete orientativo Debian/Armbian, uso, clave
HERRAMIENTAS = (
    ("lsblk", "util-linux", "inventario de bloques", "tools.use.lsblk"),
    ("blkid", "util-linux", "firmas y UUID de sistemas de ficheros", "tools.use.blkid"),
    ("losetup", "util-linux", "lazos sobre imágenes (ensayos sin metal)", "tools.use.losetup"),
    ("sfdisk", "util-linux", "tablas de particiones declarativas", "tools.use.sfdisk"),
    ("fdisk", "util-linux", "lectura humana de tablas", "tools.use.fdisk"),
    ("sgdisk", "gdisk", "GPT e híbridos", "tools.use.sgdisk"),
    ("mkfs.fat", "dosfstools", "FAT32 (BOOT/ESP)", "tools.use.mkfsfat"),
    ("fsck.fat", "dosfstools", "verificación FAT no destructiva", "tools.use.fsckfat"),
    ("mkfs.ext4", "e2fsprogs", "EXT2/EXT4", "tools.use.mkfsext"),
    ("e2fsck", "e2fsprogs", "reparación ext", "tools.use.e2fsck"),
    ("resize2fs", "e2fsprogs", "reducir/crecer ext con redondeo real", "tools.use.resize2fs"),
    ("e2image", "e2fsprogs", "imagen de metadatos ext", "tools.use.e2image"),
    ("ddrescue", "gddrescue", "clonado con mapa persistente", "tools.use.ddrescue"),
    ("ddrescuelog", "gddrescue", "estado del mapa de rescate", "tools.use.ddrescuelog"),
    ("f3probe", "f3", "medida destructiva de capacidad real", "tools.use.f3probe"),
    ("f3write", "f3", "escritura de patrón en volumen", "tools.use.f3write"),
    ("f3read", "f3", "verificación de patrón", "tools.use.f3read"),
    ("mcopy", "mtools", "leer FAT sin montar (ni root)", "tools.use.mcopy"),
    ("grub-install", "grub2-common", "cargador BIOS/EFI", "tools.use.grubinstall"),
    ("grub-script-check", "grub2-common", "sintaxis de grub.cfg", "tools.use.grubcheck"),
    ("grub-mkrescue", "grub-common+xorriso", "ISO El Torito mínima", "tools.use.grubmk"),
    ("syslinux", "syslinux-common", "cargador FAT/MBR", "tools.use.syslinux"),
    ("extlinux", "syslinux-common", "cargador en ext", "tools.use.extlinux"),
    ("xorriso", "xorriso", "ISO9660 y catálogo El Torito", "tools.use.xorriso"),
    ("7z", "p7zip-full", "descomponer HBCD/7z", "tools.use.sevenzip"),
    ("qemu-system-x86_64", "qemu-system-x86", "ensayo de arranque en VM", "tools.use.qemu"),
    ("sha256sum", "coreutils", "integridad de imágenes", "tools.use.sha256"),
)

# las placas Armbian no-login no traen /usr/sbin en PATH: buscar también ahí
EXTRA_PATH = ("/usr/sbin", "/sbin")


def _ruta(binario):
    r = shutil.which(binario)
    if r:
        return r
    for d in EXTRA_PATH:
        c = os.path.join(d, binario)
        if os.access(c, os.X_OK):
            return c
    return None


def herramientas(args):
    filas = []
    faltan = 0
    for binario, paquete, uso_es, _clave in HERRAMIENTAS:
        ruta = _ruta(binario)
        filas.append({"bin": binario, "paquete": paquete,
                      "uso": uso_es, "ruta": ruta})
        if ruta is None:
            faltan += 1
    if args.json:
        print(json.dumps({"herramientas": filas,
                          "disponibles": len(filas) - faltan,
                          "ausentes": faltan}, ensure_ascii=False))
        return 0
    print(t("tools.title", "Herramientas del sistema"))
    for f in filas:
        if f["ruta"]:
            print("  [ok] %-20s %s" % (f["bin"], f["ruta"]))
        else:
            print(t("tools.missing",
                    "  [ ] {bin}: no encontrada (paquete: {paquete})",
                    bin=f["bin"], paquete=f["paquete"]))
    print(t("tools.summary", "{n} disponibles, {m} ausentes",
            n=len(filas) - faltan, m=faltan))
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in ('analizar', 'superficie', 'checksum'):
        from extras_inspeccion import main as inspeccionar
        return inspeccionar(argv)
    p = argparse.ArgumentParser(prog="extras_analisis.py")
    sub = p.add_subparsers(dest="modo")
    h = sub.add_parser("herramientas")
    h.add_argument("--json", action="store_true")
    h.add_argument("--dry-run", action="store_true")
    args = p.parse_args(argv)
    if args.modo == "herramientas" and getattr(args, "dry_run", False):
        print("Plan: " + t("tools.plan",
                           "listar binarios, paquetes y degradaciones "
                           "(sin ejecutar nada)"))
        return 0
    return herramientas(args)


if __name__ == "__main__":
    sys.exit(main())
