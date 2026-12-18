#!/usr/bin/env python3
"""Flujos multiboot: expandir imágenes comprimidas y agregar ISOs al menú."""
import argparse
import gzip
import hashlib
import json
import lzma
import os
import re
import shutil
import stat
import subprocess
import sys
import zipfile

import extras_boot as boot
import extras_comun as common
import extras_particiones as images
from extras_comun import PATH
from extras_iso_lectura import Unrecognized, reader
from extras_seguridad import Bloqueo
from i18n import t

CHUNK = 1024 * 1024
MAGIC_COMPRES = ((b'\x1f\x8b', 'gzip'), (b'\xfd7zXZ\x00', 'xz'),
                 (b'\x04"M\x18', 'lz4'),
                 (b'PK\x03\x04', 'zip'), (b'PK\x05\x06', 'zip'))
EXT_IMG = ('.img', '.iso', '.raw', '.ima', '.bin')
KERNEL_PREFIJOS = ('vmlinuz', 'bzimage', 'linux')
INITRD_PREFIJOS = ('initrd', 'initramfs', 'rootfs')
ID_RE = re.compile(r'^[a-z0-9][a-z0-9_-]{0,30}$')


def blocked(reason):
    raise Bloqueo(t('multiboot.blocked', 'Agregado rechazado: {reason}', reason=reason))


def magicos(fd):
    """Formatos reconocidos por contenido, nunca por extensión."""
    size = os.fstat(fd).st_size
    tipos = []
    os.lseek(fd, 0, os.SEEK_SET)
    head = os.read(fd, 8)
    for magic, nombre in MAGIC_COMPRES:
        if head.startswith(magic):
            tipos.append(nombre)
            break
    if head[:4] == b'\x27\x05\x19\x56':
        tipos.append('uimage')
    if size >= 34816:
        os.lseek(fd, 32768, os.SEEK_SET)
        if os.read(fd, 7)[1:6] == b'CD001':
            tipos.append('iso9660')
    if size >= 1024:
        os.lseek(fd, 512, os.SEEK_SET)
        if os.read(fd, 8) == b'EFI PART':
            tipos.append('gpt')
    if size >= 512:
        os.lseek(fd, 510, os.SEEK_SET)
        if os.read(fd, 2) == b'\x55\xaa':
            tipos.append('mbr')
    return tipos


def sha256_de(fd):
    os.lseek(fd, 0, os.SEEK_SET)
    h = hashlib.sha256()
    while True:
        bloque = os.read(fd, CHUNK)
        if not bloque:
            break
        h.update(bloque)
    return h.hexdigest()


def abrir_origen(ruta):
    common.sin_enlaces(ruta)
    try:
        st = os.lstat(ruta)
    except OSError:
        common.fallo('origen_inexistente')
    if not stat.S_ISREG(st.st_mode):
        common.fallo('origen_no_regular')
    return os.open(ruta, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)


def miembro_de_zip(zf, pedido):
    nombres = [i.filename for i in zf.infolist() if not i.is_dir()]
    if pedido:
        if pedido not in nombres:
            common.fallo('zip_miembro_inexistente:' + pedido)
        return pedido
    candidatos = [n for n in nombres if n.lower().endswith(EXT_IMG)]
    if len(candidatos) == 1:
        return candidatos[0]
    if not candidatos and len(nombres) == 1:
        return nombres[0]
    common.fallo('zip_miembros_ambiguos:' + ','.join(sorted(candidatos or nombres)[:8]))


def flujo_de(fd, formato, miembro):
    # magicos() deja el offset donde leyó; todo flujo empieza en 0.
    os.lseek(fd, 0, os.SEEK_SET)
    if formato == 'gzip':
        return gzip.GzipFile(fileobj=os.fdopen(os.dup(fd), 'rb'))
    if formato == 'xz':
        return lzma.LZMAFile(os.fdopen(os.dup(fd), 'rb'))
    if formato == 'lz4':
        if not common.disponible('lz4'):
            raise Bloqueo(t('multiboot.blocked', 'Agregado rechazado: {reason}',
                            reason='falta_lz4'))
        proc = subprocess.Popen(['lz4', '-dc'],
                                stdin=os.fdopen(os.dup(fd), 'rb'),
                                stdout=subprocess.PIPE,
                                env={'LC_ALL': 'C', 'PATH': PATH, 'HOME': '/'})
        class _Lz4:
            def __enter__(self):
                return self
            def __exit__(self, *exc):
                self.close()
                return False
            def read(self, n):
                return proc.stdout.read(n)
            def close(self):
                proc.stdout.close()
                proc.wait(timeout=30)
        return _Lz4()
    os.lseek(fd, 0, os.SEEK_SET)
    zf = zipfile.ZipFile(os.fdopen(os.dup(fd), 'rb'))
    return zf.open(miembro)


def detectar_kernel(fd, size):
    """vmlinuz/initrd dentro de la ISO buscando poco profundo y en orden
    determinista; None si no hay candidato (el usuario puede forzar --linux)."""
    try:
        with os.fdopen(os.dup(fd), 'rb') as fuente:
            obj = reader(fuente, size)
    except Exception:
        return None, None, []
    kernels, initrds = [], []
    for path, member in sorted(obj.manifest.members.items()):
        if member.directory or len(path) > 3:
            continue
        nombre = path[-1].lower()
        (kernels if nombre.startswith(KERNEL_PREFIJOS) else
         initrds if nombre.startswith(INITRD_PREFIJOS) else []).append('/' + '/'.join(path))
    return (kernels[0] if kernels else None,
            initrds[0] if initrds else None, kernels[:8])


def id_de(ruta_iso, forzado):
    if forzado:
        if not ID_RE.match(forzado):
            common.fallo('id_invalida')
        return forzado
    stem = os.path.splitext(os.path.basename(ruta_iso))[0]
    limpio = re.sub(r'[^a-z0-9_-]+', '-', stem.lower()).strip('-')
    limpio = re.sub(r'-+', '-', limpio)[:31].strip('-')
    if not ID_RE.match(limpio or ''):
        common.fallo('id_no_derivable_usa_id')
    return limpio


def entrada(idn, titulo, linux, initrd, cmdline):
    titulo = titulo.replace('\\', '').replace('"', '')
    lineas = ['# forge-media:id=' + idn,
              'menuentry "%s" {' % titulo,
              '\tset isofile="/ISO/%s.iso"' % idn,
              '\tloopback loop $isofile',
              '\tlinux (loop)%s iso-scan/filename=$isofile%s' % (linux, (' ' + cmdline) if cmdline else '')]
    if initrd:
        lineas.append('\tinitrd (loop)%s' % initrd)
    lineas += ['}', '# end forge-media:id=' + idn, '']
    return '\n'.join(lineas)


def colocar_entrada(cfg, bloque, idn):
    """Idempotente: reemplaza el bloque del mismo id o lo añade al final."""
    ini, fin = '# forge-media:id=' + idn, '# end forge-media:id=' + idn
    if ini in cfg:
        a = cfg.index(ini)
        if fin not in cfg[a:]:
            common.fallo('marca_corrupta:' + idn)
        return cfg[:a] + bloque + cfg[cfg.index(fin, a) + len(fin) + 1:]
    return cfg + bloque


def verificar_cfg(herramienta, cfg):
    if not herramienta:
        print(t('multiboot.cfg_unverified',
                'aviso: grub-script-check no está disponible; la candidata no se verificó'),
              file=sys.stderr)
        return
    p = subprocess.run([herramienta, '/dev/stdin'], input=cfg.encode(),
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                       env={'LC_ALL': 'C', 'PATH': PATH, 'HOME': '/'}, timeout=60)
    if p.returncode:
        blocked('grub_script_check:' + p.stderr.decode('utf-8', 'replace').strip()[:200])


# ---------------------------------------------------------------- expandir

def cmd_expandir(args):
    def work():
        fd = abrir_origen(args.origen)
        try:
            tipos = magicos(fd)
            compresor = next((x for x in tipos if x in ('gzip', 'xz', 'zip', 'lz4')), None)
            if not compresor:
                common.fallo('origen_no_comprimido:' + ','.join(tipos or ['desconocido']))
            miembro = None
            esperado = None
            if compresor == 'zip':
                os.lseek(fd, 0, os.SEEK_SET)
                with zipfile.ZipFile(os.fdopen(os.dup(fd), 'rb')) as zf:
                    miembro = miembro_de_zip(zf, args.miembro)
                    esperado = zf.getinfo(miembro).file_size
            elif args.miembro:
                common.fallo('miembro_solo_para_zip')
            if args.dry_run:
                acciones = t('multiboot.expandir.plan',
                             'Descomprimir {origen} ({formato}{miembro}) a {salida}; '
                             'temporal + fsync + rename; verificar mágicos del resultado; '
                             'rechazar salida existente',
                             origen=args.origen, formato=compresor,
                             miembro=('' if miembro is None else ', miembro ' + miembro),
                             salida=args.salida)
                return common.plan(args, args.origen, os.fstat(fd).st_size, acciones)
            if args.salida == args.origen:
                common.fallo('salida_igual_origen')
            common.proteger_salida(args.salida, args.origen)
            temporal = args.salida + '.part%d' % os.getpid()
            try:
                flujo = flujo_de(fd, compresor, miembro)
                h = hashlib.sha256()
                total = 0
                try:
                    with open(temporal, 'wb') as destino:
                        with flujo:
                            while True:
                                bloque = flujo.read(CHUNK)
                                if not bloque:
                                    break
                                destino.write(bloque)
                                h.update(bloque)
                                total += len(bloque)
                except (lzma.LZMAError, gzip.BadGzipFile, zipfile.BadZipFile,
                        EOFError) as e:
                    common.fallo('flujo_corrupto:' + type(e).__name__)
                    destino.flush()
                    os.fsync(destino.fileno())
                if esperado is not None and total != esperado:
                    common.fallo('zip_tamano_incoherente')
                tfd = os.open(temporal, os.O_RDONLY | os.O_NOFOLLOW)
                try:
                    tipos_resultado = magicos(tfd)
                finally:
                    os.close(tfd)
                os.rename(temporal, args.salida)
            finally:
                if os.path.lexists(temporal):
                    os.unlink(temporal)
            print('ARTEFACTO=' + args.salida)
            comunes = {'origen': args.origen, 'formato': compresor, 'bytes': total,
                       'sha256_resultado': h.hexdigest(), 'tipos': tipos_resultado}
            if miembro:
                comunes['miembro'] = miembro
            common.salida(args, comunes)
            return 0 if tipos_resultado else 1
        finally:
            os.close(fd)
    return common.main_seguro(work)


# ---------------------------------------------------------------- agregar

def cmd_agregar(args):
    def work():
        ruta, before = images.metadata(args.imagen)
        if not args.dry_run and os.geteuid() != 0:
            blocked('root_required')
        fd_iso = abrir_origen(args.iso)
        temporal_iso = None
        try:
            tipos = magicos(fd_iso)
            compresor = next((x for x in tipos if x in ('gzip', 'xz', 'zip', 'lz4')), None)
            origen_iso, origen_fd = args.iso, fd_iso
            if compresor:
                acciones_extra = t('multiboot.agregar.autodescomprime',
                                   'El origen está en {formato}; se descomprime a un '
                                   'temporal antes de copiarlo al medio.', formato=compresor)
                temporal_iso = os.path.join(os.path.dirname(ruta),
                                            '.forge-agregar-%d.iso' % os.getpid())
                flujo = flujo_de(fd_iso, compresor, args.miembro)
                with flujo, open(temporal_iso, 'wb') as destino:
                    shutil.copyfileobj(flujo, destino, CHUNK)
                    destino.flush()
                    os.fsync(destino.fileno())
                origen_iso, origen_fd = temporal_iso, os.open(
                    temporal_iso, os.O_RDONLY | os.O_NOFOLLOW)
                tipos = magicos(origen_fd)
            else:
                acciones_extra = ''
            if 'iso9660' not in tipos:
                common.fallo('origen_no_es_iso:' + ','.join(tipos or ['desconocido']))
            size_iso = os.fstat(origen_fd).st_size
            linux, initrd, opciones = detectar_kernel(origen_fd, size_iso)
            if args.linux:
                linux = args.linux
            if args.initrd:
                initrd = args.initrd
            if not linux:
                common.fallo('kernel_no_encontrado:opciones=' +
                             (','.join(opciones) or 'ninguna') + '; usa --linux')
            idn = id_de(args.iso, args.id)
            titulo = args.titulo or os.path.splitext(os.path.basename(args.iso))[0]
            bloque = entrada(idn, titulo, linux, initrd, args.cmdline)
            size_medio = before.st_size
            if args.dry_run:
                acciones = t('multiboot.agregar.plan',
                             'Copiar {iso} a /ISO/{id}.iso del medio {medio} y '
                             'registrar la entrada GRUB loopback con id {id}; '
                             'kernel detectado {linux}, initrd {initrd}.{extra}',
                             iso=args.iso, id=idn, medio=ruta, linux=linux,
                             initrd=initrd or 'ninguno',
                             extra=(' ' + acciones_extra) if acciones_extra else '')
                print(bloque, end='', file=sys.stderr)
                return common.plan(args, ruta, size_medio, acciones)
            images.consent('AGREGAR', ruta, size_medio, exact=True)
            herramientas = {}
            for nombre in ('losetup', 'mount', 'umount', 'blkid'):
                binario = common.disponible(nombre)
                if not binario:
                    blocked('falta_' + nombre)
                herramientas[nombre] = binario
            verificador = common.disponible('grub-script-check')
            with images.opened(ruta, before, write=True) as original:
                tabla = images.design(original, size_medio, 512)
                if tabla['errors']:
                    blocked('tabla_invalida:' + ','.join(tabla['errors']))
                with boot.own_loop(herramientas['losetup'], original, ruta) as (disk, base, _):
                    montado = False
                    for part in tabla['partitions']:
                        try:
                            child = boot.child_node(disk, base, part)
                            fs = boot.fs_type(herramientas, child, ('vfat', 'ext4', 'ext2'))
                        except (OSError, Bloqueo):
                            continue
                        with boot.mountpoint() as target:
                            try:
                                with boot.mounted(herramientas, child, target, fs, size_medio):
                                    cfg = None
                                    for candidato in ('boot/grub/grub.cfg', 'BOOT/GRUB/grub.cfg'):
                                        ruta_cfg = os.path.join(target, candidato)
                                        if os.path.isfile(ruta_cfg):
                                            cfg = (ruta_cfg, candidato)
                                            break
                                    if cfg is None:
                                        continue
                                    montado = True
                                    informe = copiar_y_registrar(
                                        target, cfg[0], origen_fd, idn, bloque,
                                        verificador)
                            except Bloqueo:
                                raise
                            except OSError as e:
                                blocked('montaje_' + str(e))
                        if montado:
                            break
                    if not montado:
                        blocked('sin_particion_montable_con_grub')
            args.result = dict(informe, medio=ruta, id=idn, kernel=linux,
                               initrd=initrd, schema=1, mode=args.modo, verified=True)
            common.salida(args, args.result)
            return 0
        finally:
            os.close(fd_iso)
            if temporal_iso and os.path.lexists(temporal_iso):
                os.unlink(temporal_iso)
    return common.main_seguro(work)


def copiar_y_registrar(target, ruta_cfg, fd_iso, idn, bloque, verificador):
    # La entrada GRUB apunta a /ISO/<id>.iso desde la raíz del FS de arranque.
    destino_iso = os.path.join(target, 'ISO', idn + '.iso')
    os.makedirs(os.path.dirname(destino_iso), exist_ok=True)
    os.lseek(fd_iso, 0, os.SEEK_SET)
    h = hashlib.sha256()
    temporal = destino_iso + '.part%d' % os.getpid()
    sha_existente = None
    if os.path.isfile(destino_iso):
        with open(destino_iso, 'rb') as existente:
            sha_existente = hashlib.sha256()
            while True:
                bloque_bytes = existente.read(CHUNK)
                if not bloque_bytes:
                    break
                sha_existente.update(bloque_bytes)
            sha_existente = sha_existente.hexdigest()
    if sha_existente is not None:
        os.lseek(fd_iso, 0, os.SEEK_SET)
        actual = hashlib.sha256()
        while True:
            bloque_bytes = os.read(fd_iso, CHUNK)
            if not bloque_bytes:
                break
            actual.update(bloque_bytes)
        actual = actual.hexdigest()
        if actual == sha_existente:
            copiado = 'ya_presente'
        else:
            blocked('iso_distinta_con_el_mismo_id')
    else:
        with open(temporal, 'wb') as salida_copia:
            while True:
                bloque_bytes = os.read(fd_iso, CHUNK)
                if not bloque_bytes:
                    break
                salida_copia.write(bloque_bytes)
                h.update(bloque_bytes)
            salida_copia.flush()
            os.fsync(salida_copia.fileno())
        os.rename(temporal, destino_iso)
        copiado = 'copiado'
    with open(ruta_cfg, 'rb') as f:
        original = f.read().decode('utf-8')
    candidata = colocar_entrada(original, bloque, idn)
    verificar_cfg(verificador, candidata)
    temporal_cfg = ruta_cfg + '.part%d' % os.getpid()
    with open(temporal_cfg, 'w', encoding='utf-8') as f:
        f.write(candidata)
        f.flush()
        os.fsync(f.fileno())
    os.rename(temporal_cfg, ruta_cfg)
    return {'iso': copiado, 'sha256_iso': h.hexdigest() if copiado == 'copiado' else sha_existente,
            'cfg': ruta_cfg, 'entrada': 'actualizada' if original != candidata else 'sin_cambios'}


class Parser(argparse.ArgumentParser):
    def format_help(self):
        return t('multiboot.help',
                 'Uso: expandir --origen ARCHIVO --salida ARCHIVO [--miembro NOMBRE] '
                 '[--dry-run] [--json]; agregar --imagen MEDIO --iso ORIGEN [--id ID] '
                 '[--titulo T] [--linux R] [--initrd R] [--cmdline EXTRA] '
                 '[--miembro NOMBRE] [--dry-run] [--json]') + '\n'

    def error(self, message):
        self.exit(2, self.format_help())


def main(argv=None):
    p = Parser(allow_abbrev=False)
    p.add_argument('modo', choices=('expandir', 'agregar'))
    p.add_argument('--origen')
    p.add_argument('--salida')
    p.add_argument('--imagen')
    p.add_argument('--iso')
    p.add_argument('--id')
    p.add_argument('--titulo')
    p.add_argument('--linux')
    p.add_argument('--initrd')
    p.add_argument('--cmdline', default='')
    p.add_argument('--miembro')
    p.add_argument('--dry-run', action='store_true')
    p.add_argument('--json', action='store_true')
    args = p.parse_args(argv)
    if args.modo == 'expandir':
        if not args.origen or not args.salida:
            p.exit(2, p.format_help())
        return cmd_expandir(args)
    if not args.imagen or not args.iso:
        p.exit(2, p.format_help())
    return cmd_agregar(args)


if __name__ == '__main__':
    sys.exit(main())
