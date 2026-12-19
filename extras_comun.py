#!/usr/bin/env python3
"""M1 shared, bounded I/O and explicit destination authorization."""
import argparse
import contextlib
import json
import hashlib
import os
import shutil
import stat
import subprocess
import sys
from extras_seguridad import Bloqueo, resolver_destino, confirmar_frase
from i18n import t

PATH = '/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin'
CHUNK = 1024 * 1024


def fallo(reason):
    raise Bloqueo(reason)


def sin_enlaces(path):
    path = os.path.abspath(path)
    actual = os.path.sep
    for parte in path.split(os.path.sep)[1:]:
        actual = os.path.join(actual, parte)
        if os.path.islink(actual):
            fallo('symlink')
    return path


def identidad(st):
    # Block-node mtime is mutable kernel bookkeeping, not medium identity.
    modified = 0 if stat.S_ISBLK(st.st_mode) else st.st_mtime_ns
    return (st.st_dev, st.st_ino, st.st_rdev, st.st_size, modified)


def huella_bloque(path, size, sector):
    st = os.stat(path)
    base = os.path.realpath('/sys/dev/block/%d:%d' % (os.major(st.st_rdev), os.minor(st.st_rdev)))
    values = [size, sector]
    for suffix in ('diskseq', 'device/serial', 'device/cid', 'device/model'):
        try:
            with open(base + '/' + suffix) as f:
                values.append([suffix, f.read().strip()])
        except FileNotFoundError:
            pass
    backing = base + '/loop/backing_file'
    if os.path.isfile(backing):
        with open(backing) as f:
            source = f.read().strip()
        bs = os.stat(source)
        values.append(['backing', bs.st_dev, bs.st_ino, bs.st_size, bs.st_mtime_ns])
    if not any(item[0] in ('diskseq', 'device/serial', 'device/cid', 'backing') and len(item) > 1 and item[1] for item in values[2:]):
        fallo('insufficient_block_identity')
    return values


def sha256_de(ruta):
    h = hashlib.sha256()
    fd = os.open(ruta, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        while True:
            trozo = os.read(fd, 1 << 20)
            if not trozo:
                break
            h.update(trozo)
    finally:
        os.close(fd)
    return h.hexdigest()


def disponible(nombre):
    return shutil.which(nombre, path=PATH)


def ejecutar(argv, size=0):
    env = dict(os.environ, LC_ALL='C', PATH=PATH)
    return subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          universal_newlines=True, env=env,
                          timeout=60 + size // (256 * 1024))


def parser_destino(p):
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument('--imagen')
    g.add_argument('--dispositivo')
    p.add_argument('--sector', type=int, choices=(512, 4096), default=512)
    p.add_argument('--json', action='store_true')
    p.add_argument('--dry-run', action='store_true')


def bloque_meta(path):
    st = os.stat(path)
    base = '/sys/dev/block/%d:%d' % (os.major(st.st_rdev), os.minor(st.st_rdev))
    real = os.path.realpath(base)
    if not os.path.isdir(real) or os.path.exists(real + '/partition'):
        fallo('not_whole_block')
    with open(real + '/size') as f:
        size = int(f.read()) * 512
    with open(real + '/queue/logical_block_size') as f:
        sector = int(f.read())
    if size <= 0 or sector not in (512, 4096):
        fallo('block_geometry')
    nodes = [real]
    for name in os.listdir(real):
        child = os.path.join(real, name)
        if os.path.isfile(child + '/partition'):
            nodes.append(child)
    ids = set()
    for node in nodes:
        for kind in ('holders', 'slaves'):
            directory = node + '/' + kind
            # Linux partitions inherit their parent's slaves; they expose
            # holders but normally have no slaves directory of their own.
            if kind == 'slaves' and node != real and not os.path.exists(directory):
                continue
            if not os.path.isdir(directory) or os.listdir(directory):
                fallo('busy_or_incomplete_graph')
        with open(node + '/dev') as f:
            ids.add(f.read().strip())
    with open('/proc/self/mountinfo') as f:
        for line in f:
            fields = line.split()
            if len(fields) > 2 and fields[2] in ids:
                fallo('mounted_block')
    with open('/proc/swaps') as f:
        for line in list(f)[1:]:
            source = line.split()[0]
            s = os.stat(source)
            if stat.S_ISBLK(s.st_mode):
                mm = '%d:%d' % (os.major(s.st_rdev), os.minor(s.st_rdev))
                if mm in ids:
                    fallo('swap_block')
    return size, sector


def destino(args):
    raw = args.imagen or args.dispositivo
    tipo, path = resolver_destino(args.imagen, args.dispositivo)
    sin_enlaces(raw)
    size, sector = (os.stat(path).st_size, args.sector) if tipo == 'imagen' else bloque_meta(path)
    args.sector = sector
    args.identidad = identidad(os.stat(path))
    args.ruta = path
    args.huella = huella_bloque(path, size, sector) if tipo == 'dispositivo' else None
    if tipo == 'dispositivo' and not args.dry_run:
        if not sys.stdin.isatty() or not sys.stderr.isatty():
            fallo('tty_required')
        print(t('m1.target', 'Lectura de {path} ({size} bytes), identidad: {identity}',
                path=path, size=size, identity=json.dumps(args.huella)), file=sys.stderr)
        phrase = '%s %s %d' % (args.modo.upper(), os.path.basename(path), size)
        print(t('m1.confirm', 'Para autorizar la lectura escribe: {phrase}', phrase=phrase), file=sys.stderr)
        answer = sys.stdin.readline().rstrip('\n')
        if not confirmar_frase(args.modo.upper(), os.path.basename(path), size, answer):
            fallo('confirmation')
    return path, size


@contextlib.contextmanager
def abrir(args):
    path = args.ruta
    sin_enlaces(path)
    if args.dispositivo:
        size, sector = bloque_meta(path)
        if huella_bloque(path, size, sector) != args.huella:
            fallo('block_changed')
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        if identidad(os.fstat(fd)) != args.identidad or identidad(os.stat(path)) != args.identidad:
            fallo('target_changed')
        with os.fdopen(fd, 'rb', closefd=False) as f:
            yield f
        if identidad(os.fstat(fd)) != args.identidad or identidad(os.stat(path)) != args.identidad:
            fallo('target_changed')
        if args.dispositivo:
            size, sector = bloque_meta(path)
            if huella_bloque(path, size, sector) != args.huella:
                fallo('block_changed')
    finally:
        os.close(fd)


def salida(args, datos):
    if args.json:
        print(json.dumps(datos, ensure_ascii=False, sort_keys=True))
    else:
        print(t('m1.result', 'Resultado de {mode}: {data}', mode=args.modo,
                data=json.dumps(datos, ensure_ascii=False, sort_keys=True)))


def plan(args, path, size, actions):
    print('Plan: ' + t('m1.plan', 'Validar {mode} sobre {path} ({size} bytes), sin ejecutar; acciones y requisitos: {actions}',
                       mode=args.modo, path=path, size=size, actions=actions))
    return 0


def proteger_salida(path, origen, permitir=False):
    path = sin_enlaces(path)
    if not os.path.isdir(os.path.dirname(path)):
        fallo('output_parent')
    if os.path.lexists(path):
        st = os.stat(path)
        if (not permitir or not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or
                os.path.samefile(path, origen)):
            fallo('output_exists_or_alias')
        source_st = os.stat(origen)
        if stat.S_ISBLK(source_st.st_mode):
            sysfs = '/sys/dev/block/%d:%d/loop/backing_file' % (os.major(source_st.st_rdev), os.minor(source_st.st_rdev))
            if os.path.isfile(sysfs):
                with open(sysfs) as f:
                    backing = f.read().strip()
                if os.path.samefile(path, backing):
                    fallo('output_is_source_backing')
    return path


def main_seguro(func):
    try:
        return func()
    except Bloqueo as e:
        print(t('m1.blocked', 'Operación bloqueada: {reason}', reason=str(e)), file=sys.stderr)
        return 2
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        print(t('m1.incomplete', 'Evidencia incompleta: {reason}', reason=str(e)), file=sys.stderr)
        return 3
    except KeyboardInterrupt:
        print(t('m1.interrupted', 'Operación interrumpida; no verificada'), file=sys.stderr)
        return 3
