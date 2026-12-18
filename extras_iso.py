#!/usr/bin/env python3
"""M4 file-only ISO workflows; never mount or open a device."""
import argparse
import contextlib
import ctypes
import errno
import hashlib
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import zipfile

from extras_comun import PATH
from extras_iso_lectura import (CHUNK, MAX_ENTRIES, Manifest, Unsafe, Unrecognized,
                                component, reader, require)
from i18n import t


PROFILE = 'forja-grub-demo-v1'
PROFILE_CONFIG = (b'set timeout=-1\nset default=0\n'
                  b'menuentry "FORJA-INNER-COPPER-4D21" { echo copper; }\n'
                  b'menuentry "FORJA-INNER-INDIGO-8C70" { echo indigo; }\n')
CONFIG = ('boot', 'grub', 'grub.cfg')
TOOLS = {'inspeccionar': ('xorriso',), 'arbol': ('grub-mkrescue', 'xorriso')}
TARGETS = ('i386-pc', 'x86_64-efi')
DIR_FLAGS = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY


class IsoError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def changed():
    raise IsoError(3, t('iso.changed', 'La entrada o la ubicación de salida cambió durante la operación.'))


def signature(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_nlink, info.st_size,
            info.st_ctime_ns, info.st_mtime_ns)


def identity(info):
    return info.st_dev, info.st_ino


def local_path(raw):
    require(raw and '..' not in raw.split('/'))
    path = os.path.abspath(raw)
    require(path != '/' and path.split('/')[1] not in ('dev', 'proc', 'sys'))
    return path


def fdpath(fd):
    return '/proc/self/fd/%d' % fd


@contextlib.contextmanager
def directory(path, metadata=False):
    # Walk from / one component at a time; no ancestor symlink can be followed.
    flags = (os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW) if metadata else DIR_FLAGS
    fd = os.open('/', flags)
    try:
        for part in filter(None, path.split('/')):
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def info_at(parent, name):
    return os.stat(name, dir_fd=parent, follow_symlinks=False)


def same_regular(st):
    return stat.S_ISREG(st.st_mode) and st.st_nlink == 1


@contextlib.contextmanager
def regular(parent, name, expected):
    require(same_regular(expected))
    # Pin a metadata-only descriptor first: even an in-race replacement by a
    # device or FIFO is never opened for I/O.
    pinned = os.open(name, os.O_PATH | os.O_NOFOLLOW, dir_fd=parent)
    try:
        if signature(os.fstat(pinned)) != signature(expected):
            changed()
        with open(fdpath(pinned), 'rb') as stream:
            yield stream
            if (signature(os.fstat(stream.fileno())) != signature(expected) or
                    signature(info_at(parent, name)) != signature(expected)):
                changed()
    finally:
        os.close(pinned)


@contextlib.contextmanager
def archive(stream, size):
    obj = reader(stream, size)
    try:
        yield obj
    finally:
        if obj.kind == 'zip':
            obj.close()


def absent(parent, name):
    try:
        info_at(parent, name)
    except FileNotFoundError:
        return
    raise IsoError(2, t('iso.exists', 'La salida ya existe; indica una ruta nueva.'))


def publish(stage_fd, name, output_fd, out_name):
    # POSIX rename can overwrite an in-race empty directory. Linux's atomic
    # no-replace operation is required even if lstat showed a vacant name.
    libc = ctypes.CDLL(None, use_errno=True)
    rename = getattr(libc, 'renameat2', None)
    if rename is None:
        code = errno.ENOSYS
    else:
        rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int,
                           ctypes.c_char_p, ctypes.c_uint)
        rename.restype = ctypes.c_int
        if rename(stage_fd, os.fsencode(name), output_fd, os.fsencode(out_name), 1) == 0:
            os.fsync(output_fd)
            return
        code = ctypes.get_errno()
    if code in (errno.EEXIST, errno.ENOTEMPTY):
        absent(output_fd, out_name)
    if code in (errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP):
        raise IsoError(2, t('iso.publish', 'El sistema de archivos no permite publicar sin reemplazar.'))
    raise OSError(code, os.strerror(code))


def check_space(path, size, count):
    fs = os.statvfs(path)
    unit = max(4096, fs.f_frsize)
    if fs.f_bavail * fs.f_frsize < size + unit * (count + 1):
        raise IsoError(2, t('iso.space', 'No hay espacio libre suficiente para preparar la salida.'))


def copy(path, chunks, size):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'wb') as stream:
        left = size
        for block in chunks:
            left -= len(block)
            require(left >= 0)
            stream.write(block)
        require(left == 0)
        stream.flush()
        os.fsync(stream.fileno())


def sync_dirs(root):
    for here, _, _ in os.walk(root, topdown=False):
        with directory_at(here) as fd:
            os.fsync(fd)


@contextlib.contextmanager
def directory_at(path):
    fd = os.open(path, DIR_FLAGS)
    try:
        yield fd
    finally:
        os.close(fd)


def extract(parent, name, info, target):
    with regular(parent, name, info) as stream, archive(stream, info.st_size) as obj:
        manifest = obj.manifest
        check_space(os.path.dirname(target), manifest.total, len(manifest.members))
        os.mkdir(target, 0o700)
        # All paths, types, declared sizes and collisions were validated first.
        for path, member in manifest.members.items():
            dest = os.path.join(target, *path)
            if member.directory:
                os.mkdir(dest, 0o700)
            else:
                copy(dest, obj.chunks(member), member.size)
        sync_dirs(target)
        return {'format': obj.kind, 'entries': len(manifest.members), 'bytes': manifest.total}


def tools_env(stage=None):
    env = {'LC_ALL': 'C', 'PATH': PATH, 'HOME': '/nonexistent'}
    if stage is not None:
        env['TMPDIR'] = fdpath(stage)
    return env


def tool(name):
    return shutil.which(name, path=PATH)


def run_tool(argv, size, fds):
    stage = fds[0] if argv[0].endswith('/grub-mkrescue') else None
    with subprocess.Popen(argv, env=tools_env(stage), stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, pass_fds=fds,
                          start_new_session=True) as proc:
        try:
            stdout, stderr = proc.communicate(timeout=60 + size // (256 * 1024))
        except BaseException:
            # grub-mkrescue invokes xorriso; stop its process group, not just
            # the launcher, before deleting the private staging tree.
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
            raise
        result = subprocess.CompletedProcess(argv, proc.returncode, stdout, stderr)
    if result.returncode:
        raise IsoError(3, t('iso.tool.failed', 'No se pudo verificar el resultado de {tool} (código {code}).',
                            tool=os.path.basename(argv[0]), code=result.returncode))
    return result


def parse_report(report, diagnostics=b''):
    images = []
    for line in report.decode('utf-8', 'replace').splitlines():
        if line.startswith('El Torito boot img :'):
            fields = line.split(':', 1)[1].split()
            if (len(fields) != 8 or not all(re.fullmatch(r'[0-9]{1,12}', fields[i]) for i in (0, 6, 7)) or
                    fields[2] not in ('y', 'n')):
                raise IsoError(3, t('iso.report', 'El informe El Torito no se pudo interpretar.'))
            index, platform, boot, emulation, _, _, sectors, lba = fields
            images.append(dict(index=int(index), platform=platform, bootable=boot == 'y', emulation=emulation,
                               load_sectors=int(sectors), lba=int(lba)))
    no_catalog = b'No El Torito information was loaded' in diagnostics
    if ((not images and (b'El Torito catalog' in report or not no_catalog)) or
            len({item['index'] for item in images}) != len(images)):
        raise IsoError(3, t('iso.report', 'El informe El Torito no se pudo interpretar.'))
    return images


def inspect_file(stream, size, xorriso):
    stream.seek(16 * 2048 + 1)
    if stream.read(5) != b'CD001':
        raise Unrecognized()
    fd = stream.fileno()
    output = run_tool([xorriso, '-no_rc', '-indev', fdpath(fd), '-report_el_torito', 'plain'], size, (fd,))
    images = parse_report(output.stdout, output.stderr)
    if any(img['bootable'] and not 0 < img['lba'] * 2048 < size for img in images):
        raise IsoError(3, t('iso.report', 'El informe El Torito no se pudo interpretar.'))
    return images


def chunks_of(stream, length):
    left = length
    while left:
        block = stream.read(min(CHUNK, left))
        require(block)
        left -= len(block)
        yield block
    require(not stream.read(1))


def copy_tree(fd, target, manifest, budget, path=()):
    before = signature(os.fstat(fd))
    with os.scandir(fdpath(fd)) as entries:
        for entry in entries:
            name = component(entry.name)
            metadata = info_at(fd, name)
            sub = path + (name,)
            dest = os.path.join(target, name)
            if stat.S_ISDIR(metadata.st_mode):
                manifest.add(sub, True)
                os.mkdir(dest, 0o700)
                child = os.open(name, DIR_FLAGS, dir_fd=fd)
                try:
                    if signature(os.fstat(child)) != signature(metadata):
                        changed()
                    copy_tree(child, dest, manifest, budget, sub)
                finally:
                    os.close(child)
            else:
                require(same_regular(metadata))
                manifest.add(sub, False, metadata.st_size)
                # Preserve space for both the snapshot and the built ISO.
                if 2 * manifest.total + 8192 * len(manifest.members) > budget:
                    raise IsoError(2, t('iso.space', 'No hay espacio libre suficiente para preparar la salida.'))
                with regular(fd, name, metadata) as stream:
                    copy(dest, chunks_of(stream, metadata.st_size), metadata.st_size)
    if signature(os.fstat(fd)) != before:
        changed()


def make_iso(parent, name, info, stage, programs):
    base = fdpath(stage)
    snapshot = base + '/tree'
    target = base + '/result'
    os.mkdir(snapshot, 0o700)
    fs = os.fstatvfs(stage)
    reserve = 64 << 20
    check_space(base, reserve, 0)
    manifest = Manifest()
    fd = os.open(name, DIR_FLAGS, dir_fd=parent)
    try:
        if signature(os.fstat(fd)) != signature(info):
            changed()
        copy_tree(fd, snapshot, manifest, fs.f_bavail * fs.f_frsize - reserve)
        if signature(info_at(parent, name)) != signature(info):
            changed()
    finally:
        os.close(fd)
    config = manifest.members.get(CONFIG)
    if config is None or config.directory or not config.size:
        raise IsoError(2, t('iso.config', 'El árbol necesita un archivo boot/grub/grub.cfg no vacío.'))
    run_tool([programs['grub-mkrescue'], '--xorriso=' + programs['xorriso'], '-o', target, snapshot],
             manifest.total, (stage,))
    result = info_at(stage, 'result')
    require(same_regular(result))
    os.chmod(target, 0o600)
    with regular(stage, 'result', info_at(stage, 'result')) as stream:
        images = inspect_file(stream, result.st_size, programs['xorriso'])
        platforms = {item['platform'] for item in images if item['bootable']}
        if not {'BIOS', 'UEFI'} <= platforms:
            raise IsoError(3, t('iso.dual', 'No se verificaron las dos entradas de arranque BIOS y UEFI.'))
        with archive(stream, result.st_size) as obj:
            embedded = obj.manifest.members.get(CONFIG)
            if not embedded or embedded.directory or embedded.size != config.size:
                raise IsoError(3, t('iso.embedded', 'No coincide la configuración GRUB de la ISO creada.'))
            with open(os.path.join(snapshot, *CONFIG), 'rb') as original:
                for block in obj.chunks(embedded):
                    if block != original.read(len(block)):
                        raise IsoError(3, t('iso.embedded', 'No coincide la configuración GRUB de la ISO creada.'))
        os.fsync(stream.fileno())
    return {'format': 'iso9660', 'bytes': result.st_size, 'el_torito': images}


def candidate(parent, name, metadata, path):
    data = {'path': path, 'format': 'unknown', 'profile': None, 'bytes': metadata.st_size}
    if not same_regular(metadata):
        return data
    try:
        with regular(parent, name, metadata) as stream, archive(stream, metadata.st_size) as obj:
            data.update(format=obj.kind, entries=len(obj.manifest.members))
            config = obj.manifest.members.get(CONFIG)
            if (obj.kind == 'iso9660' and not obj.alternate_tree and config and not config.directory and
                    config.size == len(PROFILE_CONFIG)):
                content = b''.join(obj.chunks(config))
                if (content == PROFILE_CONFIG and not name.endswith('.') and
                        re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,254}', name)):
                    data.update(profile=PROFILE, architecture='x86', firmware=['bios', 'uefi-x86_64'],
                                sha256_config=hashlib.sha256(content).hexdigest(),
                                boot_method='grub-configfile', grub=grub_entry(name))
    except Unrecognized:
        pass
    except (Unsafe, zipfile.BadZipFile, UnicodeError, EOFError):
        data['format'] = 'unsupported'
    return data


def grub_entry(name):
    key = hashlib.sha256(name.encode('ascii')).hexdigest()[:16]
    return ('menuentry "forja-grub-demo-v1" --id forja-iso-%s {\n'
            '    insmod iso9660\n'
            '    insmod loopback\n'
            '    if loopback forja_iso "/iso/%s"; then\n'
            '        configfile (forja_iso)/boot/grub/grub.cfg\n'
            '        loopback -d forja_iso\n'
            '    fi\n'
            '}\n') % (key, name)


def autoentry(parent, name, info, source):
    if not stat.S_ISDIR(info.st_mode):
        return [candidate(parent, name, info, source)]
    fd = os.open(name, DIR_FLAGS, dir_fd=parent)
    try:
        if signature(os.fstat(fd)) != signature(info):
            changed()
        result = []
        with os.scandir(fdpath(fd)) as entries:
            for entry in entries:
                require(len(result) < MAX_ENTRIES)
                st = info_at(fd, entry.name)
                result.append(candidate(fd, entry.name, st, os.path.join(source, entry.name)))
        if signature(os.fstat(fd)) != signature(info) or signature(info_at(parent, name)) != signature(info):
            changed()
        return sorted(result, key=lambda item: item['path'])
    finally:
        os.close(fd)


def emit(args, data):
    formatted = json.dumps(data, sort_keys=True)
    if args.json:
        print(formatted)
    elif args.dry_run:
        print('Plan: ' + t('iso.plan', 'Validación de metadatos; no se ejecuta la operación: {data}', data=formatted))
    elif data['mode'] == 'inspeccionar':
        print(t('iso.table', 'Entrada | Plataforma | Arrancable (1/0) | Tipo de emulación | Carga (sectores) | LBA'))
        for row in data['el_torito']:
            print(' | '.join(str(row[k]) if k != 'bootable' else str(int(row[k]))
                             for k in ('index', 'platform', 'bootable', 'emulation', 'load_sectors', 'lba')))
        if not data['el_torito']:
            print(t('iso.no_catalog', 'No hay catálogo El Torito.'))
    else:
        print(t('iso.result', 'Resultado ISO: {data}', data=formatted))


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise IsoError(2, t('iso.usage', 'Uso: iso (--extraer ARCHIVO --salida NUEVA | --arbol DIRECTORIO --salida NUEVA | --inspeccionar ISO | --autoentrada ARCHIVO_O_DIRECTORIO) [--dry-run] [--json]'))


def dispatch(args):
    mode, raw = next((name, getattr(args, name)) for name in ('extraer', 'arbol', 'inspeccionar', 'autoentrada')
                     if getattr(args, name) is not None)
    if (args.salida is not None) != (mode in ('extraer', 'arbol')):
        raise IsoError(2, t('iso.output', 'Usa --salida solo con --extraer o --arbol; es obligatoria en ambos casos.'))
    source = local_path(raw)
    output = local_path(args.salida) if args.salida is not None else None
    if output:
        require(source != output and (mode != 'arbol' or not output.startswith(source + '/')))
    src_parent, src_name = os.path.split(source)
    data = dict(mode=mode, source=source)
    with contextlib.ExitStack() as stack:
        parent = stack.enter_context(directory(src_parent, metadata=args.dry_run))
        info = info_at(parent, src_name)
        require((same_regular(info) and mode != 'arbol') or
                (stat.S_ISDIR(info.st_mode) and mode in ('arbol', 'autoentrada')))
        data['source_bytes'] = None if stat.S_ISDIR(info.st_mode) else info.st_size
        if output:
            out_parent, out_name = os.path.split(output)
            out_fd = stack.enter_context(directory(out_parent, metadata=args.dry_run))
            absent(out_fd, out_name)
            data['output'] = output
        if args.dry_run:
            data.update(dry_run=True, requires=list(TOOLS.get(mode, ())))
            if mode == 'arbol':
                data['grub_targets'] = list(TARGETS)
            emit(args, data)
            return 0
        programs = {}
        for name in TOOLS.get(mode, ()):
            programs[name] = tool(name)
            if not programs[name]:
                raise IsoError(2, t('iso.tool.missing', 'Falta {tool}; instálalo para ejecutar esta operación.', tool=name))
        if mode == 'arbol':
            for target in TARGETS:
                if not any(os.path.isfile(os.path.join(base, target, 'modinfo.sh'))
                           for base in ('/usr/lib/grub', '/usr/local/lib/grub')):
                    raise IsoError(2, t('iso.target.missing', 'Faltan los módulos GRUB para {target}.', target=target))
        if mode == 'inspeccionar':
            with regular(parent, src_name, info) as stream:
                images = inspect_file(stream, info.st_size, programs['xorriso'])
            data['el_torito'] = images
            emit(args, data)
            return 0 if any(item['bootable'] for item in images) else 1
        if mode == 'autoentrada':
            data['inventory'] = autoentry(parent, src_name, info, source)
            emit(args, data)
            return 0 if data['inventory'] and all(row['profile'] for row in data['inventory']) else 3
        with tempfile.TemporaryDirectory(prefix='.forja-iso-', dir=fdpath(out_fd)) as temporary:
            with directory_at(temporary) as stage:
                if mode == 'extraer':
                    data.update(extract(parent, src_name, info, fdpath(stage) + '/result'))
                else:
                    try:
                        data.update(make_iso(parent, src_name, info, stage, programs))
                    except Unrecognized:
                        raise IsoError(3, t('iso.embedded', 'No coincide la configuración GRUB de la ISO creada.'))
                with directory(out_parent) as current:
                    if identity(os.fstat(current)) != identity(os.fstat(out_fd)):
                        changed()
                    prepared = identity(info_at(stage, 'result'))
                    publish(stage, 'result', out_fd, out_name)
                    if identity(info_at(current, out_name)) != prepared:
                        changed()
    emit(args, data)
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ['iso']:
        argv.pop(0)
    p = Parser(add_help=False, allow_abbrev=False)
    group = p.add_mutually_exclusive_group(required=True)
    for name in ('extraer', 'arbol', 'inspeccionar', 'autoentrada'):
        group.add_argument('--' + name)
    p.add_argument('--salida')
    p.add_argument('--dry-run', action='store_true')
    p.add_argument('--json', action='store_true')
    if argv in (['--help'], ['-h']):
        print(t('iso.usage', 'Uso: iso (--extraer ARCHIVO --salida NUEVA | --arbol DIRECTORIO --salida NUEVA | --inspeccionar ISO | --autoentrada ARCHIVO_O_DIRECTORIO) [--dry-run] [--json]'))
        return 0
    try:
        return dispatch(p.parse_args(argv))
    except IsoError as exc:
        print(exc, file=sys.stderr)
        return exc.code
    except Unrecognized:
        print(t('iso.unrecognized', 'El archivo no se reconoce como ISO9660 o ZIP compatible.'), file=sys.stderr)
        return 2
    except (Unsafe, zipfile.BadZipFile, UnicodeError, EOFError, FileNotFoundError, NotADirectoryError,
            PermissionError, IsADirectoryError):
        print(t('iso.unsafe', 'Ruta, formato o contenido no admitido por las validaciones de seguridad ISO/ZIP.'),
              file=sys.stderr)
        return 2
    except (OSError, subprocess.TimeoutExpired, KeyboardInterrupt):
        print(t('iso.incomplete', 'Operación ISO inconcluyente por error de E/S, espera agotada o interrupción.'),
              file=sys.stderr)
        return 3


if __name__ == '__main__':
    sys.exit(main())
