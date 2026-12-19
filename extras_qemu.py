#!/usr/bin/env python3
"""Lanzar QEMU sobre una imagen (como CD o como disco) y dar veredicto."""
import argparse
import os
import re
import signal
import stat
import subprocess
import sys
import tempfile
import time

import extras_comun as common
from extras_comun import PATH
from extras_iso_lectura import reader
from extras_multiboot import detectar_kernel, magicos
from extras_seguridad import Bloqueo
from i18n import t

MARCADOR = (r'login:|GNU GRUB|GRUB [0-9]|Booting|Linux version|isolinux'
            r'|Press (Tab|Enter|a key)')
FALLO = r'Kernel panic|no bootable|not bootable|boot failed|no boot device'
ARQUITECTURAS = ('x86_64', 'i386', 'aarch64', 'arm')


def blocked(reason):
    raise Bloqueo(t('qemu.blocked', 'Prueba QEMU bloqueada: {reason}', reason=reason))


ISOLINUX_CANDIDATOS = (('isolinux', 'isolinux.cfg'), ('isolinux.cfg',),
                       ('syslinux.cfg',), ('boot', 'isolinux', 'isolinux.cfg'),
                       ('boot', 'syslinux.cfg'))


def initrd_de_config(obj):
    """El initrd real lo dice el aislador de la ISO, no una adivinanza."""
    for cand in ISOLINUX_CANDIDATOS:
        member = obj.manifest.members.get(cand)
        if member is None:
            continue
        texto = b''.join(obj.chunks(member)).decode('utf-8', 'replace')
        hit = (re.search(r'(?im)^\s*initrd\s+(\S+)', texto)
               or re.search(r'(?im)initrd=(\S+)', texto))
        if hit:
            return '/' + hit.group(1).lstrip('/')
    return None


def extraer_pareja(fd, size, carpeta, linux, initrd):
    """Extrae kernel (y initrd) de la ISO a la carpeta privada; devuelve argv."""
    with os.fdopen(os.dup(fd), 'rb') as fuente:
        obj = reader(fuente, size)
        def volcar(absoluta, nombre):
            partes = tuple(x for x in absoluta.lstrip('/').split('/'))
            member = obj.manifest.members.get(partes)
            if member is None:
                blocked('miembro_ausente_en_iso:' + absoluta)
            ruta = os.path.join(carpeta, nombre)
            with open(ruta, 'wb') as f:
                for trozo in obj.chunks(member):
                    f.write(trozo)
            return ruta
        extra = ['-kernel', volcar(linux, 'kernel')]
        if initrd:
            extra += ['-initrd', volcar(initrd, 'initrd')]
    return extra


OVMF_CANDIDATOS = {
    'x86_64': ('/usr/share/OVMF/OVMF_CODE_4M.fd', '/usr/share/OVMF/OVMF_CODE.fd',
               '/usr/share/edk2/x64/OVMF_CODE.4m.fd'),
    'aarch64': ('/usr/share/AAVMF/AAVMF_CODE.fd',),
    'arm': ('/usr/share/AAVMF/AAVMF32_CODE.fd', '/usr/share/AAVMF/AAVMF_CODE.fd'),
}


def ovmf_de(arch):
    """CODE de solo lectura y su VARS hermano; nunca rutas de /usr/share abiertas a escritura."""
    for code in OVMF_CANDIDATOS.get(arch, ()):
        if not os.path.isfile(code):
            continue
        base = os.path.dirname(code)
        candidatos = [os.path.join(base, os.path.basename(code).replace('_CODE', '_VARS')),
                      os.path.join(base, 'OVMF_VARS_4M.fd'),
                      os.path.join(base, 'OVMF_VARS.fd'),
                      os.path.join(base, 'AAVMF_VARS.fd')]
        for v in candidatos:
            if os.path.isfile(v):
                return code, v
    return None, None


def argv_qemu(binario, ruta, como, memoria, uefi, ovmf, extra=(), anexos='',
              arch='x86_64', qmp=None):
    orden = [binario, '-m', str(memoria), '-display', 'none', '-no-reboot',
             '-net', 'none', '-monitor', 'none', '-serial', 'stdio']
    if qmp:
        orden += ['-qmp', 'unix:%s,server,nowait' % qmp]
    arm = arch in ('aarch64', 'arm')
    if arm:
        orden += ['-machine', 'virt']
    if uefi:
        orden += ['-drive', 'if=pflash,format=raw,readonly=on,file=' + ovmf[0],
                  '-drive', 'if=pflash,format=raw,file=' + ovmf[1]]
    if como == 'cd':
        if arm:
            # virt no tiene IDE: virtio-scsi es la vía que los initrd conocen.
            orden += ['-drive', 'if=none,id=cd0,media=cdrom,readonly=on,file=' + ruta,
                      '-device', 'virtio-scsi-pci',
                      '-device', 'scsi-cd,drive=cd0,bootindex=0']
        else:
            orden += ['-cdrom', ruta, '-boot', 'd']
    elif como == 'kernel':
        orden += list(extra) + ['-append', 'console=ttyS0' + ((' ' + anexos) if anexos else '')]
    else:
        # snapshot=on: la fuente jamás se escribe, ni siquiera con --dispositivo.
        if arm:
            orden += ['-drive', 'if=none,id=d0,snapshot=on,file=' + ruta,
                      '-device', 'virtio-scsi-pci',
                      '-device', 'scsi-hd,drive=d0,bootindex=0']
        else:
            orden += ['-drive', 'file=' + ruta + ',if=virtio,snapshot=on', '-boot', 'n']
    return orden


def leer_registro(registro):
    with open(registro, 'rb') as f:
        return f.read().decode('utf-8', 'replace')


def matarme(proc):
    if proc.poll() is None:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            proc.wait(timeout=5)


def lanzar(orden, registro, marca, segundos, hasta_fin=False):
    """Lanza `orden` capturando el serial en `registro`. Con `hasta_fin` agota
    el plazo (matriz re-evalúa el texto completo); si no, dicta en cuanto
    aparece `marca` o un fallo explícito. Devuelve (veredicto, rc, texto)."""
    veredicto, rc = None, 3
    fin = time.monotonic() + segundos
    with open(registro, 'wb') as serial:
        proc = subprocess.Popen(orden, stdin=subprocess.DEVNULL,
                                stdout=serial, stderr=subprocess.STDOUT,
                                start_new_session=True,
                                env={'LC_ALL': 'C', 'PATH': PATH, 'HOME': '/'})
        try:
            while time.monotonic() < fin:
                texto = leer_registro(registro)
                if hasta_fin:
                    if proc.poll() is not None:
                        break
                    time.sleep(0.5)
                    continue
                if re.search(marca, texto, re.IGNORECASE):
                    veredicto, rc = 'arranque_verificado', 0
                    break
                if re.search(FALLO, texto, re.IGNORECASE):
                    veredicto, rc = 'fallo_de_arranque', 1
                    break
                if proc.poll() is not None:
                    texto = leer_registro(registro)
                    if re.search(marca, texto, re.IGNORECASE):
                        veredicto, rc = 'arranque_verificado', 0
                    else:
                        veredicto, rc = 'qemu_termino_sin_evidencia', 1
                    break
                time.sleep(0.5)
        finally:
            matarme(proc)
    texto = leer_registro(registro)
    if veredicto is None:
        veredicto = 'sin_evidencia_en_plazo'
    return veredicto, rc, texto


def cmd_qemu(args):
    def work():
        if not os.path.exists(args.imagen):
            blocked('imagen_no_existe')
        common.sin_enlaces(args.imagen)
        st = os.lstat(args.imagen)
        if not stat.S_ISREG(st.st_mode):
            common.fallo('imagen_no_regular')
        if not 10 <= args.segundos <= 600 or not 64 <= args.memoria <= 8192:
            blocked('rango_invalido')
        try:
            re.compile(args.marca)
            re.compile(FALLO)
        except re.error:
            blocked('regex_invalida')
        fd = os.open(args.imagen, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            tipos = magicos(fd)
        finally:
            os.close(fd)
        como = args.como
        if como == 'auto':
            como = 'cd' if 'iso9660' in tipos else 'disco' if ('mbr' in tipos or 'gpt' in tipos) else None
            if como is None:
                blocked('imagen_no_reconocida:' + (','.join(tipos) or 'desconocido'))
        if como in ('cd', 'kernel') and 'iso9660' not in tipos:
            blocked('cd_requiere_iso9660')
        if como == 'disco' and not ('mbr' in tipos or 'gpt' in tipos):
            blocked('disco_requiere_mbr_o_gpt')
        if como == 'kernel' and args.arch in ('aarch64', 'arm'):
            # El modo kernel es -kernel/-append con consola serie x86; las ISO
            # ARM traen kernel EFI stub. Compruébese antes que el firmware:
            # es un error de argumento, no del equipo.
            blocked('kernel_requiere_x86')
        binario = common.disponible('qemu-system-' + args.arch)
        uefi = args.uefi or args.arch in ('aarch64', 'arm')  # ARM no tiene BIOS
        carpeta = tempfile.mkdtemp(prefix='forge-qemu-')
        ovmf = None
        if uefi:
            code, variables = ovmf_de(args.arch)
            if code is None:
                blocked('ovmf_no_disponible_' + args.arch)
            # VARS debe ser escribible: copia privada, /usr/share intacto.
            copia = os.path.join(carpeta, 'vars.fd')
            with open(variables, 'rb') as f_orig, open(copia, 'wb') as f_dst:
                f_dst.write(f_orig.read())
            ovmf = (code, copia)
        extra, anexos = [], args.cmdline
        if como == 'kernel':
            fd = os.open(args.imagen, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            try:
                linux, initrd, opciones = detectar_kernel(fd, st.st_size)
                if args.linux:
                    linux = args.linux
                if args.initrd:
                    initrd = args.initrd
                if linux is None:
                    blocked('kernel_no_encontrado:opciones=' +
                            (','.join(opciones) or 'ninguna') + '; usa --linux')
                if initrd is None:
                    with os.fdopen(os.dup(fd), 'rb') as fuente:
                        initrd = initrd_de_config(reader(fuente, st.st_size))
                extra = extraer_pareja(fd, st.st_size, carpeta, linux, initrd)
            finally:
                os.close(fd)
        orden = argv_qemu(binario or 'qemu-system-' + args.arch, args.imagen,
                          como, args.memoria, uefi, ovmf, extra, anexos,
                          args.arch)
        if args.dry_run:
            acciones = t('qemu.plan',
                         'Lanzar {orden}; capturar serial; marca {marca}; '
                         'veredicto antes de {segundos} s; la fuente nunca se escribe',
                         orden=' '.join(orden), marca=args.marca, segundos=args.segundos)
            return common.plan(args, args.imagen, st.st_size, acciones)
        if binario is None:
            blocked('falta_qemu_system_' + args.arch)
        registro = os.path.join(carpeta, 'serial.log')
        print('ARTEFACTO=' + registro)
        veredicto, rc, _ = lanzar(orden, registro, args.marca, args.segundos)
        common.salida(args, {'imagen': args.imagen, 'como': como, 'arch': args.arch,
                             'veredicto': veredicto, 'registro': registro,
                             'sha256': common.sha256_de(args.imagen)})
        return rc
    return common.main_seguro(work)


class Parser(argparse.ArgumentParser):
    def format_help(self):
        return t('qemu.help',
                 'Uso: qemu --imagen ARCHIVO [--como auto|cd|disco|kernel] '
                 '[--arch x86_64|i386|aarch64|arm] [--memoria MiB] '
                 '[--segundos N] [--marca REGEX] [--linux R] [--initrd R] '
                 '[--cmdline EXTRA] [--uefi] [--dry-run] [--json]') + '\n'

    def error(self, message):
        self.exit(2, self.format_help())


def main(argv=None):
    p = Parser(allow_abbrev=False)
    p.add_argument('modo', choices=('qemu',))
    p.add_argument('--imagen', required=True)
    p.add_argument('--como', choices=('auto', 'cd', 'disco', 'kernel'), default='auto')
    p.add_argument('--linux')
    p.add_argument('--initrd')
    p.add_argument('--cmdline', default='')
    p.add_argument('--arch', choices=ARQUITECTURAS, default='x86_64')
    p.add_argument('--memoria', type=int, default=512)
    p.add_argument('--segundos', type=int, default=120)
    p.add_argument('--marca', default=MARCADOR)
    p.add_argument('--uefi', action='store_true')
    p.add_argument('--dry-run', action='store_true')
    p.add_argument('--json', action='store_true')
    args = p.parse_args(argv)
    return cmd_qemu(args)


if __name__ == '__main__':
    sys.exit(main())
