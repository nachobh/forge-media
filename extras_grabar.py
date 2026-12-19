#!/usr/bin/env python3
"""forge-media · M6 `grabar`: publicación controlada con relectura.

Ciclo: informe aprobado de la MISMA imagen (SHA-256 idéntico) → escritura
exacta → fsync → relectura y comparación. Rechaza informes obsoletos,
discos cambiados (huella antes/después), destinos cortos, montajes tardíos
y fuentes alteradas. La señal (INT/TERM/HUP) interrumpe con rc 3 sin
dejar residuos: se escribe directo en el destino, sin temporales.
"""
import argparse
import hashlib
import json
import os
import signal
import stat
import sys
import time

import extras_comun as common
from extras_seguridad import Bloqueo, confirmar_frase
from i18n import t

VEREDICTOS_APROBADOS = ('arranque_verificado', 'menu_verificado')


def _abortar(signum, frame):
    raise KeyboardInterrupt


def cargar_informe(ruta):
    common.sin_enlaces(ruta)
    st = os.lstat(ruta)
    if not stat.S_ISREG(st.st_mode) or st.st_size > (1 << 20):
        raise Bloqueo('informe_no_regular_o_grande')
    with open(ruta, 'rb') as f:
        try:
            return json.loads(f.read().decode('utf-8'))
        except ValueError:
            raise Bloqueo('informe_no_es_json')


def aprobar_informe(informe, hash_img):
    """El informe debe cubrir esta imagen exacta con veredicto aprobado."""
    if isinstance(informe, dict) and 'casos' in informe:
        for caso in informe['casos']:
            if (caso.get('rc') == 0 and caso.get('sha256') == hash_img
                    and caso.get('veredicto') in VEREDICTOS_APROBADOS):
                return 'matriz:' + str(caso.get('id'))
        raise Bloqueo('informe_obsoleto_o_no_aprobado')
    if isinstance(informe, dict) and 'veredicto' in informe:
        if (informe['veredicto'] in VEREDICTOS_APROBADOS
                and informe.get('sha256') == hash_img):
            return 'qemu'
        raise Bloqueo('informe_obsoleto_o_no_aprobado')
    raise Bloqueo('informe_no_reconocido')


def ocupado_por_mountinfo(ruta, mountinfo='/proc/self/mountinfo'):
    base = os.path.basename(ruta)
    try:
        st = os.stat(ruta)
        mm = '%d:%d' % (os.major(st.st_rdev), os.minor(st.st_rdev))
    except OSError:
        mm = None
    try:
        with open(mountinfo, 'rb') as f:
            lineas = f.read().decode('utf-8', 'replace').splitlines()
    except OSError:
        return False
    for linea in lineas:
        campos = linea.split(' - ')
        if len(campos) != 2:
            continue
        izquierdo, derechos = campos[0].split(), campos[1].split()
        if mm and len(izquierdo) > 2 and izquierdo[2] == mm:
            return True
        if len(derechos) > 1:
            origen = derechos[1]
            if origen == ruta or origen.endswith('/' + base):
                return True
    return False


def huella_estable(huella):
    # Tras escribir, el mtime del respaldo (loop) cambia por definición; la
    # identidad del disco son el resto de campos.
    out = []
    for item in huella:
        if isinstance(item, list) and item and item[0] == 'backing':
            out.append(item[:4])
        else:
            out.append(item)
    return out


def volcar(origen, destino_fd, size):
    retardo = int(os.environ.get('FORJA_GRABAR_DELAY_MS', '0') or 0)
    h = hashlib.sha256()
    with open(origen, 'rb') as f, os.fdopen(destino_fd, 'wb', closefd=False) as g:
        restantes = size
        while restantes > 0:
            trozo = f.read(min(1 << 20, restantes))
            if not trozo:
                raise ValueError('fuente_corta')
            h.update(trozo)
            g.write(trozo)
            restantes -= len(trozo)
            if retardo:
                time.sleep(retardo / 1000.0)
        g.flush()
        os.fsync(destino_fd)
    return h.hexdigest()


def releer(destino, size):
    h = hashlib.sha256()
    fd = os.open(destino, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, 'rb') as f:
        restantes = size
        while restantes > 0:
            trozo = f.read(min(1 << 20, restantes))
            if not trozo:
                raise ValueError('relectura_corta')
            h.update(trozo)
            restantes -= len(trozo)
    return h.hexdigest()


def cmd_grabar(args):
    def work():
        for senal in (signal.SIGTERM, signal.SIGHUP):
            signal.signal(senal, _abortar)
        common.sin_enlaces(args.imagen)
        if not stat.S_ISREG(os.lstat(args.imagen).st_mode):
            raise Bloqueo('imagen_no_regular')
        size = os.stat(args.imagen).st_size
        if size <= 0:
            raise Bloqueo('imagen_vacia')
        informe = cargar_informe(args.informe)
        destino = os.path.abspath(args.destino)
        if destino == os.path.abspath(args.imagen):
            raise Bloqueo('origen_es_destino')
        es_bloque = destino.startswith('/dev/')
        if args.dry_run:
            acciones = t('grabar.plan',
                         'Comprobar informe (SHA-256 de la imagen), escribir {size} bytes '
                         'en {destino}, fsync, releer y comparar SHA-256; origen y destino '
                         'se aprueban por separado', size=size, destino=destino)
            return common.plan(args, args.imagen, size, acciones)
        hash_img = common.sha256_de(args.imagen)
        origen_informe = aprobar_informe(informe, hash_img)
        common.sin_enlaces(destino)
        st = os.lstat(destino)
        if es_bloque:
            if not stat.S_ISBLK(st.st_mode):
                raise Bloqueo('destino_no_bloque')
            tam_dest, sector = common.bloque_meta(destino)
            if tam_dest < size:
                raise Bloqueo('destino_corto')
            huella = common.huella_bloque(destino, tam_dest, sector)
            if not sys.stdin.isatty() or not sys.stderr.isatty():
                raise Bloqueo('tty_requerido')
            frase = 'GRABAR %s %d' % (os.path.basename(destino), tam_dest)
            print(t('grabar.confirm',
                    'Destino {path} ({size} bytes). Para autorizar la escritura escribe: {phrase}',
                    path=destino, size=tam_dest, phrase=frase), file=sys.stderr)
            if not confirmar_frase('GRABAR', os.path.basename(destino), tam_dest,
                                  sys.stdin.readline().rstrip('\n')):
                raise Bloqueo('confirmacion')
        else:
            if not stat.S_ISREG(st.st_mode):
                raise Bloqueo('destino_no_regular')
            if st.st_size < size:
                raise Bloqueo('destino_corto')
        # Montaje tardío: se comprueba justo antes de abrir, no solo al plan.
        if ocupado_por_mountinfo(destino):
            raise Bloqueo('destino_montado')
        if es_bloque and common.huella_bloque(destino, tam_dest, sector) != huella:
            raise Bloqueo('disco_cambiado')
        fd = os.open(destino, os.O_WRONLY | os.O_NOFOLLOW)
        escrito = volcar(args.imagen, fd, size)
        os.close(fd)
        relectura = releer(destino, size)
        hash_final = common.sha256_de(args.imagen)
        if hash_final != hash_img:
            raise ValueError('fuente_alterada_durante_la_escritura')
        if es_bloque and huella_estable(common.huella_bloque(destino, tam_dest, sector)) != huella_estable(huella):
            raise ValueError('disco_cambiado_durante_la_escritura')
        coincide = relectura == escrito
        common.salida(args, {'modo': 'grabar', 'imagen': args.imagen,
                             'sha256': hash_img, 'destino': destino,
                             'bytes': size, 'informe': origen_informe,
                             'relectura': 'coincide' if coincide else 'difiere'})
        return 0 if coincide else 1
    return common.main_seguro(work)


class Parser(argparse.ArgumentParser):
    def format_help(self):
        return t('grabar.help',
                 'Uso: grabar --imagen ARCH --informe ARCH --destino DEV [--dry-run] [--json]') + '\n'

    def error(self, message):
        self.exit(2, self.format_help())


def main(argv=None):
    p = Parser(allow_abbrev=False)
    p.add_argument('modo', choices=('grabar',))
    p.add_argument('--imagen', required=True)
    p.add_argument('--informe', required=True)
    p.add_argument('--destino', required=True)
    p.add_argument('--dry-run', action='store_true')
    p.add_argument('--json', action='store_true')
    args = p.parse_args(argv)
    return cmd_grabar(args)


if __name__ == '__main__':
    sys.exit(main())
