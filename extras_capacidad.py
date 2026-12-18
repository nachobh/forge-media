#!/usr/bin/env python3
"""M2: explicit F3 measurements and bounded, non-writing truncation plans."""
import argparse
import contextlib
from decimal import Decimal
import fcntl
import json
import os
import re
import stat
import subprocess
import sys
import tempfile

import extras_comun as common
from extras_seguridad import confirmar_frase
from extras_patron import medir as verificar_patron
from i18n import t

MIB = 1024 * 1024


def resultado(size, scope='device'):
    return dict(schema=1, mode='medir', scope=scope, advertised_bytes=size,
                verified_prefix_bytes=0, measured_bytes=None, mechanism=None,
                verdict='inconclusive', rc=3)


def cantidad(line, unit_bytes):
    """Use exact block/sector counts, never rounded human-readable capacity."""
    m = re.fullmatch(r'\s*([0-9]+(?:\.[0-9]+)?)\s+(Byte[s]?|[KMGT]i?B)\s+\(([0-9]+) (?:blocks?|sectors?)\)\s*', line)
    if not m:
        raise ValueError('f3_unknown_units')
    # F3 8/9 label powers of 1024 as KB/MB/GB, unlike SI tools.
    units = {'Byte': 1, 'Bytes': 1, 'KiB': 1024, 'MiB': MIB,
             'GiB': 1024 ** 3, 'TiB': 1024 ** 4,
             'KB': 1024, 'MB': MIB, 'GB': 1024 ** 3, 'TB': 1024 ** 4}
    exact = int(m.group(3)) * unit_bytes
    display = Decimal(m.group(1)) * units[m.group(2)]
    if abs(display - exact) > Decimal('0.0051') * units[m.group(2)]:
        raise ValueError('f3_inconsistent_units')
    return exact


def parse_probe(text, returncode, size):
    data = resultado(size)
    try:
        if re.search(r'I/O error|Input/output error|Assertion|WARNING:.*cache', text, re.I):
            return data
        def one(label):
            rows = re.findall(r'^\s*' + re.escape(label) + r':\s*(.*?)\s*$', text, re.M)
            if len(rows) != 1:
                raise ValueError('f3_unknown_output')
            return rows[0]
        block = re.search(r'\(2\^(9|12) Bytes\)', one('Physical block size'))
        if not block:
            return data
        unit = 1 << int(block.group(1))
        usable = cantidad(one('*Usable* size'), unit)
        announced = cantidad(one('Announced size'), unit)
        if announced != size or not 0 < usable <= size:
            return data
        good = 'is the real thing' in text
        fake = re.search(r'is a counterfeit of type (limbo|wraparound|chain)\b', text)
        if good and not fake and usable == size and returncode == 0:
            data.update(verdict='healthy', measured_bytes=usable, rc=0)
        elif fake and not good and usable < size and returncode in (0, 102, 103, 104):
            data.update(verdict='counterfeit', measured_bytes=usable, rc=1,
                        mechanism='discard' if fake.group(1) == 'limbo' else 'alias')
    except ValueError:
        pass
    return data


def parse_read(text, returncode, size):
    data = resultado(size, 'free_space')
    try:
        values = {}
        for label in ('Data OK', 'Data LOST', 'Corrupted', 'Slightly changed', 'Overwritten'):
            rows = re.findall(r'^\s*' + re.escape(label) + r':\s*(.*?)\s*$', text, re.M)
            if len(rows) != 1:
                return data
            values[label] = cantidad(rows[0], 512)
        total = values['Data OK'] + values['Data LOST']
        if (total <= 0 or total > size or values['Data LOST'] != sum(values[k] for k in ('Corrupted', 'Slightly changed', 'Overwritten')) or
                re.search(r'WARNING|I/O error|Input/output error|Missing file|NOT fully', text, re.I)):
            return data
        data['tested_bytes'] = total
        if returncode == 0 and not values['Data LOST']:
            data.update(verdict='healthy', rc=0)
        elif returncode in (0, 1) and values['Data LOST']:
            data.update(verdict='counterfeit', rc=1)
    except ValueError:
        pass
    # Filesystem free space cannot establish a contiguous device prefix.
    return data


def calcular_recorte(data, margen_mib=1, tabla='mbr', sector=512):
    prefix, size = data.get('verified_prefix_bytes'), data.get('advertised_bytes')
    if (data.get('schema') != 1 or data.get('mode') != 'medir' or
            data.get('scope', 'device') != 'device' or
            data.get('verdict') not in ('healthy', 'counterfeit') or
            data.get('rc') != (0 if data['verdict'] == 'healthy' else 1) or
            type(prefix) is not int or type(size) is not int or not 0 < prefix <= size or
            sector not in (512, 4096) or prefix % sector or size % sector or
            type(margen_mib) is not int or margen_mib < 0 or tabla not in ('mbr', 'gpt')):
        common.fallo('measurement_not_verified')
    end = (prefix - margen_mib * MIB) // MIB * MIB
    if end <= MIB or end <= 0:
        common.fallo('margin_exhausts_prefix')
    if tabla == 'gpt':
        # Both headers and arrays (128 entries x 128 bytes). Never relocate a
        # secondary GPT to the advertised false tail, nor silently erase it.
        reserve = ((128 * 128 + sector - 1) // sector + 1) * sector
        if data['verdict'] != 'healthy' or prefix != size or size > end or end - reserve <= MIB:
            common.fallo('gpt_primary_or_secondary_collision')
        partition_end = end - reserve
    else:
        if (end // sector - 1) > 0xffffffff:
            common.fallo('mbr_sector_limit')
        partition_end = end
    return dict(schema=1, mode='recortar', plan_only=True, table=tabla,
                advertised_bytes=size, verified_prefix_bytes=prefix,
                margin_bytes=margen_mib * MIB, safe_end_bytes=end,
                partition_start_bytes=MIB, partition_end_bytes=partition_end,
                sector_bytes=sector, writes=[])


def consent(path, size, destructive=False, identity=None, volume=False):
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        common.fallo('tty_required')
    phrase = 'MEDIR %s %d' % (os.path.basename(path), size)
    print(t('capacity.consent', 'Medir {path} ({size} bytes), identidad: {identity}. Escribe: {phrase}',
            path=path, size=size, identity=json.dumps(identity), phrase=phrase), file=sys.stderr)
    if not confirmar_frase('MEDIR', os.path.basename(path), size, sys.stdin.readline().rstrip('\n')):
        common.fallo('confirmation')
    if destructive:
        if volume:
            print(t('capacity.volume_loss', 'F3 llena el espacio libre sin formatear ni modificar archivos existentes. En medios falsos, el alias puede destruirlos. Usa un volumen desechable. Escribe VACIO o RESPALDO externo verificado.'), file=sys.stderr)
        else:
            print(t('capacity.loss', 'PELIGRO: se destruirán los datos. Rescata antes. Declara medio vacío escribiendo VACIO, o respaldo externo verificado escribiendo RESPALDO.'), file=sys.stderr)
        if sys.stdin.readline().rstrip('\n') not in ('VACIO', 'RESPALDO'):
            common.fallo('backup_or_empty_required')


def revalidar(args, size, escrito=False):
    common.sin_enlaces(args.ruta)
    current, sector = common.bloque_meta(args.ruta)
    fingerprint = common.huella_bloque(args.ruta, current, sector)
    def stable(value):
        # Our writes change a loop backing's mtime, not its medium identity.
        # Retain backing device/inode/size, diskseq and all other fields.
        return [v[:-1] if escrito and isinstance(v, list) and v[0] == 'backing' else v for v in value]
    if (current != size or sector != args.sector or
            common.identidad(os.stat(args.ruta)) != args.identidad or
            stable(fingerprint) != stable(args.huella)):
        common.fallo('block_changed')
    return fingerprint


class BlockAdapter:
    """Only constructed after consent, with a checked exclusive descriptor."""
    def __init__(self, fd, args, size):
        self.fd, self.args, self.size = fd, args, size
        self.read_fd = None

    def close(self):
        if self.read_fd is not None:
            os.close(self.read_fd)
            self.read_fd = None

    def write(self, offset, data):
        return os.pwrite(self.fd, data, offset)

    def read(self, offset, length):
        if self.read_fd is None:
            raise OSError('cold_read_unverified')
        return os.pread(self.read_fd, length, offset)

    def fsync(self):
        os.fsync(self.fd)

    def cold_reopen(self):
        revalidar(self.args, self.size, escrito=True)
        fcntl.ioctl(self.fd, 0x1261)  # BLKFLSBUF, only our exclusive target.
        # A second descriptor opened while the exclusive claim remains held.
        self.close()
        self.read_fd = os.open(self.args.ruta, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        if common.identidad(os.fstat(self.read_fd)) != self.args.identidad:
            common.fallo('target_changed')
        return True


def probe(args, size):
    binary = common.disponible('f3probe')
    if args.dry_run:
        data = dict(schema=1, mode='medir', plan_only=True, path=args.ruta,
                    advertised_bytes=size, destructive=True,
                    argv=['f3probe', '--destructive', args.ruta],
                    phases=['f3probe', 'full_pattern_write', 'cold_read', 'prefix_revalidation'],
                    requirements=['f3', 'tty', 'backup_or_empty', 'exclusive_block'])
        return emitir_plan(args, data)
    if not binary:
        return falta(args, size)
    if not args.dispositivo:
        common.fallo('f3probe_requires_whole_block')
    consent(args.ruta, size, True, args.huella)
    revalidar(args, size)
    fd = os.open(args.ruta, os.O_RDWR | os.O_EXCL | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        if common.identidad(os.fstat(fd)) != args.identidad:
            common.fallo('target_changed')
        revalidar(args, size)
        # F3 opens this inherited, pinned inode rather than an unchecked path.
        r = subprocess.run([binary, '--destructive', '/proc/self/fd/%d' % fd],
                           pass_fds=(fd,), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, env=dict(os.environ, LC_ALL='C', PATH=common.PATH),
                           timeout=900 + size // (256 * 1024))
        data = parse_probe(r.stdout + '\n' + r.stderr, r.returncode, size)
        data['f3'] = dict(returncode=r.returncode, stdout=r.stdout, stderr=r.stderr)
        revalidar(args, size, escrito=True)
        if data['rc'] in (0, 1):
            with contextlib.closing(BlockAdapter(fd, args, size)) as adapter:
                checked = verificar_patron(adapter, size, sector=args.sector)
            if (checked['rc'] != data['rc'] or checked['verified_prefix_bytes'] != data['measured_bytes'] or
                    checked['mechanism'] != data['mechanism']):
                data.update(verdict='inconclusive', rc=3, verified_prefix_bytes=0)
            else:
                data['verified_prefix_bytes'] = checked['verified_prefix_bytes']
        args.huella = revalidar(args, size, escrito=True)
    finally:
        os.close(fd)
    data.update(path=args.ruta, identity=list(args.identidad), block_identity=args.huella,
                sector_bytes=args.sector, method='f3probe+pattern')
    common.salida(args, data)
    return data['rc']


def mount_record(path):
    """Exact user-mounted block volume; reject system support and nested mounts."""
    common.sin_enlaces(path)
    if not os.path.isdir(path):
        common.fallo('volume_not_directory')
    path = os.path.abspath(path)
    def decode(s):
        return re.sub(r'\\([0-7]{3})', lambda m: chr(int(m.group(1), 8)), s)
    with open('/proc/self/mountinfo') as f:
        rows = [line.split() for line in f]
    selected = [r for r in rows if decode(r[4]) == path]
    if len(selected) != 1 or path in ('/', '/boot', '/boot/efi'):
        common.fallo('explicit_user_mount_required')
    record = selected[0]
    sep = record.index('-')
    if ('rw' not in record[5].split(',') or not decode(record[sep + 2]).startswith('/dev/') or
            any(r[2] == record[2] and decode(r[4]) in ('/', '/boot', '/boot/efi') for r in rows) or
            any(decode(r[4]).startswith(path.rstrip('/') + '/') for r in rows)):
        common.fallo('system_or_busy_volume')
    st = os.stat(path)
    if '%d:%d' % (os.major(st.st_dev), os.minor(st.st_dev)) != record[2]:
        common.fallo('mount_changed')
    return record, (st.st_dev, st.st_ino)


def volumen(args):
    path = common.sin_enlaces(args.volumen)
    record, identity = mount_record(path)
    fs = os.statvfs(path)
    size = fs.f_blocks * fs.f_frsize
    if args.dry_run:
        return emitir_plan(args, dict(schema=1, mode='medir', plan_only=True,
                           scope='free_space', path=path, advertised_bytes=size,
                           argv=[['f3write', 'PRIVATE_DIR'], ['f3read', 'PRIVATE_DIR']],
                           requirements=['f3', 'user_mounted_volume', 'tty']))
    if not all(common.disponible(x) for x in ('f3write', 'f3read')):
        return falta(args, size)
    if os.geteuid() == 0:
        common.fallo('volume_requires_unprivileged_user')
    consent(path, size, destructive=True, identity=identity, volume=True)
    if mount_record(path) != (record, identity):
        common.fallo('mount_changed')
    work = tempfile.mkdtemp(prefix='forja-f3-', dir=path)
    for binary in ('f3write', 'f3read'):
        if mount_record(path) != (record, identity):
            common.fallo('mount_changed')
        r = common.ejecutar([common.disponible(binary), work], size)
        if binary == 'f3write' and r.returncode != 0:
            data = resultado(size, 'free_space')
            break
        if binary == 'f3read':
            data = parse_read(r.stdout + '\n' + r.stderr, r.returncode, size)
    if mount_record(path) != (record, identity):
        common.fallo('mount_changed')
    data.update(path=path, work_dir=work, method='f3write+f3read')
    print(t('capacity.free', 'Solo se verifica espacio libre; no certifica el dispositivo completo ni autoriza recorte. Archivos conservados en {path}.', path=work), file=sys.stderr)
    common.salida(args, data)
    return data['rc']


def falta(args, size):
    print(t('capacity.missing', 'Falta F3; instala el paquete f3. Alternativa: superficie solo lee y NO demuestra capacidad real.'), file=sys.stderr)
    data = resultado(size, 'free_space' if args.volumen else 'device')
    data.update(rc=2, reason='missing_f3', package='f3', fallback='superficie')
    common.salida(args, data)
    return 2


def emitir_plan(args, data):
    if args.json:
        common.salida(args, data)
    else:
        print('Plan: ' + t('capacity.plan', 'Validar {mode}; solo plan, sin escrituras. Detalles: {data}',
                           mode=args.modo, data=json.dumps(data, sort_keys=True)))
    return 0


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument('modo', choices=('medir', 'recortar'))
    g = p.add_mutually_exclusive_group(required=True)
    for name in ('imagen', 'dispositivo', 'volumen'):
        g.add_argument('--' + name)
    p.add_argument('--sector', type=int, choices=(512, 4096), default=512)
    p.add_argument('--json', action='store_true')
    p.add_argument('--dry-run', action='store_true')
    p.add_argument('--informe')
    p.add_argument('--margen-mib', type=int, default=1)
    p.add_argument('--tabla', choices=('mbr', 'gpt'), default='mbr')
    args = p.parse_args(argv)
    def run():
        if args.modo == 'medir' and (args.informe or args.margen_mib != 1 or args.tabla != 'mbr'):
            common.fallo('measurement_options')
        if args.volumen:
            if args.modo != 'medir':
                common.fallo('volume_cannot_truncate')
            return volumen(args)
        # Metadata only: destructive consent is separate and correctly labelled;
        # recortar never requests read permission or opens the medium.
        requested_dry = args.dry_run
        args.dry_run = True
        path, size = common.destino(args)
        args.dry_run = requested_dry
        if args.modo == 'medir':
            return probe(args, size)
        if not args.dry_run or not args.informe:
            print(t('capacity.onlyplan', 'M2 solo admite recortar --dry-run --informe MEDIDA.json; no escribe tablas.'), file=sys.stderr)
            return 2
        report = common.sin_enlaces(args.informe)
        st = os.lstat(report)
        if not stat.S_ISREG(st.st_mode) or os.path.samefile(report, path):
            common.fallo('report_not_regular_or_source_alias')
        fd = os.open(report, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, 'rb') as f:
            checked = os.fstat(f.fileno())
            if not stat.S_ISREG(checked.st_mode) or (checked.st_dev, checked.st_ino) != (st.st_dev, st.st_ino):
                common.fallo('report_changed')
            raw = f.read(MIB + 1)
        if len(raw) > MIB:
            common.fallo('report_too_large')
        data = json.loads(raw.decode('utf-8'))
        if (not isinstance(data, dict) or data.get('path') != path or data.get('advertised_bytes') != size or
                data.get('identity') != list(args.identidad) or data.get('block_identity') != args.huella or
                data.get('sector_bytes') != args.sector):
            common.fallo('measurement_identity')
        design = calcular_recorte(data, args.margen_mib, args.tabla, args.sector)
        design['path'] = path
        return emitir_plan(args, design)
    return common.main_seguro(run)


if __name__ == '__main__':
    sys.exit(main())
