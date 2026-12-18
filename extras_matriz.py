#!/usr/bin/env python3
"""Matriz de evidencia QEMU: casos declarados, serial + capturas QMP + informe.

Cada caso declara imagen, papel, firmware y lo que debe verse en el serial
(título del menú y etiquetas, o `marca`). La fuente se abre siempre de solo
lectura (cdrom/snapshot) y su SHA-256 se compara antes y después: si cambió,
el caso es inconcluyente pase lo que pase. Un caso ausente o bloqueado nunca
cuenta como verde.
"""
import argparse
import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import time

import extras_comun as common
import extras_qemu as q
import extras_qmp as qmp
import extras_veredicto as v
from extras_seguridad import Bloqueo
from i18n import t

DOWN = 108  # Q_KEY_CODE_DOWN


def blocked(reason):
    raise Bloqueo(t('matriz.blocked', 'Matriz bloqueada: {reason}', reason=reason))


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


def preparar(caso, carpeta):
    """Valida el caso y construye (orden, qmp_sock). Todo bloqueo es rc 2."""
    ident = str(caso.get('id') or '')
    if not ident or not re_ok(ident):
        blocked('id_invalido')
    imagen = caso.get('imagen')
    if not imagen or not os.path.exists(imagen):
        blocked('caso_%s:imagen_no_existe' % ident)
    common.sin_enlaces(imagen)
    st = os.lstat(imagen)
    if not stat.S_ISREG(st.st_mode):
        blocked('caso_%s:imagen_no_regular' % ident)
    arch = caso.get('arch', 'x86_64')
    if arch not in q.ARQUITECTURAS:
        blocked('caso_%s:arch_invalido' % ident)
    segundos = int(caso.get('segundos', 120))
    if not 10 <= segundos <= 600:
        blocked('caso_%s:segundos_fuera_de_rango' % ident)
    fd = os.open(imagen, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        tipos = q.magicos(fd)
    finally:
        os.close(fd)
    como = caso.get('como', 'auto')
    if como == 'auto':
        como = 'cd' if 'iso9660' in tipos else 'disco' if ('mbr' in tipos or 'gpt' in tipos) else None
        if como is None:
            blocked('caso_%s:imagen_no_reconocida' % ident)
    binario = common.disponible('qemu-system-' + arch)
    if binario is None:
        blocked('caso_%s:falta_qemu_system_%s' % (ident, arch))
    uefi = bool(caso.get('uefi')) or arch in ('aarch64', 'arm')
    ovmf = None
    if uefi:
        code, variables = q.ovmf_de(arch)
        if code is None:
            blocked('caso_%s:ovmf_no_disponible_%s' % (ident, arch))
        copia = os.path.join(carpeta, ident + '-vars.fd')
        with open(variables, 'rb') as f_orig, open(copia, 'wb') as f_dst:
            f_dst.write(f_orig.read())
        ovmf = (code, copia)
    quiere_qmp = bool(caso.get('navegar')) or int(caso.get('capturas', 0) or 0) > 0
    qmp_sock = os.path.join(carpeta, ident + '.qmp') if quiere_qmp else None
    orden = q.argv_qemu(binario, imagen, como, int(caso.get('memoria', 512)),
                        uefi, ovmf, arch=arch, qmp=qmp_sock)
    return orden, como, qmp_sock


def re_ok(ident):
    import re
    return re.match(r'^[A-Za-z0-9._-]{1,48}$', ident)


def ejecutar_caso(caso, carpeta):
    orden, como, qmp_sock = preparar(caso, carpeta)
    ident = str(caso['id'])
    segundos = int(caso.get('segundos', 120))
    registro = os.path.join(carpeta, ident + '.serial.log')
    evidencia = {'capturas': [], 'navegacion': 'no_solicitada'}
    hash_antes = sha256_de(caso['imagen'])
    n = int(caso.get('capturas', 0) or 0)
    if caso.get('navegar'):
        n = max(n, 2)
    serial = open(registro, 'wb')
    try:
        proc = subprocess.Popen(orden, stdin=subprocess.DEVNULL,
                                stdout=serial, stderr=subprocess.STDOUT,
                                start_new_session=True)
    finally:
        serial.close()
    cliente = None
    try:
        if qmp_sock:
            cliente = qmp.esperar_socket(qmp_sock, 15, proc)
            if cliente is None:
                evidencia['navegacion'] = 'qmp_no_disponible'
        hitos = [segundos * (i + 1) / (n + 1) for i in range(n)]
        inicio = time.monotonic()
        siguiente = 0
        while time.monotonic() - inicio < segundos and proc.poll() is None:
            if cliente and siguiente < len(hitos) and time.monotonic() - inicio >= hitos[siguiente]:
                ruta = os.path.join(carpeta, '%s-pantalla%d.ppm' % (ident, siguiente + 1))
                try:
                    cliente.captura(ruta)
                    evidencia['capturas'].append(ruta)
                except (qmp.QMPError, OSError):
                    evidencia['navegacion'] = 'qmp_error'
                    cliente.cerrar()
                    cliente = None
                siguiente += 1
                if cliente is not None and caso.get('navegar') and siguiente == 1:
                    try:
                        cliente.tecla(DOWN)
                    except (qmp.QMPError, OSError):
                        evidencia['navegacion'] = 'qmp_error'
                        cliente.cerrar()
                        cliente = None
            time.sleep(0.25)
        if caso.get('navegar') and len(evidencia['capturas']) >= 2:
            a, b = evidencia['capturas'][0], evidencia['capturas'][1]
            if os.path.exists(a) and os.path.exists(b):
                evidencia['navegacion'] = ('cambio_seleccion'
                                           if sha256_de(a) != sha256_de(b) else 'sin_cambio')
            else:
                evidencia['navegacion'] = 'captura_fallida'
        elif cliente is not None and caso.get('navegar'):
            evidencia['navegacion'] = 'captura_insuficiente'
    finally:
        if cliente is not None:
            cliente.cerrar()
        q.matarme(proc)
    texto = q.leer_registro(registro)
    veredicto, rc = v.veredicto(texto, titulo=caso.get('titulo'),
                                etiquetas=tuple(caso.get('etiquetas') or ()),
                                marca=caso.get('marca'))
    hash_despues = sha256_de(caso['imagen'])
    if hash_despues != hash_antes:
        veredicto, rc = 'fuente_alterada', 3
    return {'id': ident, 'imagen': caso['imagen'], 'como': como,
            'arch': caso.get('arch', 'x86_64'), 'sha256': hash_antes,
            'veredicto': veredicto, 'rc': rc, 'registro': registro,
            'capturas': evidencia['capturas'], 'navegacion': evidencia['navegacion']}


def cargar_casos(ruta):
    common.sin_enlaces(ruta)
    st = os.lstat(ruta)
    if not stat.S_ISREG(st.st_mode) or st.st_size > (1 << 20):
        blocked('casos_no_regular_o_grande')
    with open(ruta, 'rb') as f:
        datos = json.loads(f.read().decode('utf-8'))
    if not isinstance(datos, list) or not datos:
        blocked('casos_lista_vacia')
    vistos = set()
    base = os.path.dirname(os.path.abspath(ruta))
    for caso in datos:
        if not isinstance(caso, dict) or not caso.get('id'):
            blocked('caso_sin_id')
        if caso['id'] in vistos:
            blocked('id_duplicado:' + caso['id'])
        vistos.add(caso['id'])
        if caso.get('imagen') and not os.path.isabs(caso['imagen']):
            caso['imagen'] = os.path.normpath(os.path.join(base, caso['imagen']))
    return datos


def cmd_matriz(args):
    def work():
        casos = cargar_casos(args.casos)
        if args.dry_run:
            requisitos = sorted({'qemu-system-' + str(c.get('arch', 'x86_64')) for c in casos})
            acciones = t('matriz.plan',
                         'Evaluar {n} casos; serial y SHA-256 por caso; capturas QMP donde '
                         'pedidas; informe en informe.json; requisitos: {requisitos}',
                         n=len(casos), requisitos=', '.join(requisitos))
            return common.plan(args, args.casos, os.path.getsize(args.casos), acciones)
        if args.salida:
            common.sin_enlaces(args.salida)
            if not os.path.isdir(args.salida):
                blocked('salida_no_directorio')
            carpeta = args.salida
        else:
            carpeta = tempfile.mkdtemp(prefix='forge-matriz-')
        informe = os.path.join(carpeta, 'informe.json')
        print('ARTEFACTO=' + informe)
        resultados = []
        for caso in casos:
            try:
                resultados.append(ejecutar_caso(caso, carpeta))
            except Bloqueo as e:
                resultados.append({'id': str(caso.get('id')), 'veredicto': 'bloqueado: ' + str(e),
                                   'rc': 2, 'capturas': [], 'navegacion': 'no_solicitada'})
        resumen = {'total': len(resultados),
                   'verdes': sum(1 for r in resultados if r['rc'] == 0),
                   'negativos': sum(1 for r in resultados if r['rc'] == 1),
                   'bloqueados': sum(1 for r in resultados if r['rc'] == 2),
                   'inconcluyentes': sum(1 for r in resultados if r['rc'] == 3)}
        if resumen['negativos']:
            rc_global = 1
        elif resumen['verdes'] == resumen['total']:
            rc_global = 0
        else:
            rc_global = 3
        cuerpo = {'version': 1, 'casos': resultados, 'resumen': resumen, 'rc': rc_global}
        with open(informe, 'w', encoding='utf-8') as f:
            json.dump(cuerpo, f, ensure_ascii=False, indent=1, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        common.salida(args, resumen)
        return rc_global
    return common.main_seguro(work)


class Parser(argparse.ArgumentParser):
    def format_help(self):
        return t('matriz.help',
                 'Uso: matriz --casos ARCHIVO.json [--salida DIR] [--dry-run] [--json]') + '\n'

    def error(self, message):
        self.exit(2, self.format_help())


def main(argv=None):
    p = Parser(allow_abbrev=False)
    p.add_argument('modo', choices=('matriz',))
    p.add_argument('--casos', required=True)
    p.add_argument('--salida')
    p.add_argument('--dry-run', action='store_true')
    p.add_argument('--json', action='store_true')
    args = p.parse_args(argv)
    return cmd_matriz(args)


if __name__ == '__main__':
    sys.exit(main())
