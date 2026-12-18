#!/usr/bin/env python3
"""M4 boot menus: a static subset, not a GRUB interpreter.

--imagen is an optional raw disk for advisory partition checks, not a mount
or evidence that referenced files exist or boot. --append replaces arguments
(an empty string clears them); omitted --append/--initrd preserve existing data.
Syslinux/Extlinux use LABEL as the stable ID and MENU LABEL as display text.
Only the main configuration is writable, never its INCLUDE dependencies.
"""
import argparse
import contextlib
import difflib
import fcntl
import json
import os
import re
import stat
import subprocess
import sys
import uuid
from typing import NoReturn

import extras_comun as common
from extras_seguridad import confirmar_frase, resolver_destino
from extras_tablas import EXTENDED, disenar_tabla
from i18n import t

MAX_BYTES = 1024 * 1024
MAX_LINE = 8192
SYS_LINE = 4095  # Syslinux fgets() buffer is 4096 bytes including the NUL.
MAX_DEPTH = 6
MAX_FILES = 32
ID = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}')
GRUB_REF = re.compile(r'\(hd([0-9]+),(?:(msdos|gpt))?([0-9]+)\)')
ROOT_REF = re.compile(r'(?<!\S)root=(PARTUUID=[^\s]+|/dev/[a-zA-Z0-9_/.-]+)')
PATH_WORD = re.compile(r'(?:\(hd[0-9]+,(?:msdos|gpt)?[0-9]+\))?/[A-Za-z0-9_./+@=-]+')
SYS_PATH_WORD = re.compile(r'/?[A-Za-z0-9_.+@-][A-Za-z0-9_./+@=-]*')
TOKEN = re.compile(r"'[^']*'|\"[^\"$`\\]*\"|[^\s'\"`$\\{};|&<>#]+|[{}]")
D_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
F_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK


def invalid(path, line, code) -> NoReturn:
    raise ValueError('%s:%d: %s' % (path, line + 1, code))


def signature(st):
    return common.identidad(st) + (st.st_ctime_ns, st.st_mode, st.st_uid,
                                    st.st_gid, st.st_nlink)


@contextlib.contextmanager
def directory(path, start=None):
    fd = os.open('/', D_FLAGS) if start is None else os.dup(start)
    try:
        for part in filter(None, path.split('/')):
            child = os.open(part, D_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


@contextlib.contextmanager
def opened(fd, name):
    parent, leaf = os.path.split(name)
    with directory(parent, fd) as base:
        f = os.open(leaf, F_FLAGS, dir_fd=base)
        try:
            st = os.fstat(f)
            if not stat.S_ISREG(st.st_mode):
                common.fallo('not_regular')
            yield f, st
            if (signature(os.fstat(f)) != signature(st) or
                    signature(os.stat(leaf, dir_fd=base, follow_symlinks=False)) != signature(st)):
                raise ValueError('file_changed: ' + name)
        finally:
            os.close(f)


def snapshot(fd, name):
    with opened(fd, name) as (f, st):
        if st.st_size > MAX_BYTES:
            raise ValueError('config_size_limit: ' + name)
        with os.fdopen(f, 'rb', closefd=False) as stream:
            data = stream.read(MAX_BYTES + 1)
        if len(data) != st.st_size or len(data) > MAX_BYTES:
            raise ValueError('config_size_changed: ' + name)
        return data, st


def config_lines(raw, name):
    text = raw.decode('utf-8')
    if any(c not in '\t\r\n' and not c.isprintable() for c in text) or '\r' in text.replace('\r\n', ''):
        raise ValueError('config_control_character: ' + name)
    lines = text.splitlines(True)
    if any(len(line) > MAX_LINE for line in lines):
        raise ValueError('config_line_limit: ' + name)
    return lines


def words(text, name, i):
    result = []
    pos = 0
    while pos < len(text):
        if text[pos] in ' \t':
            pos += 1
            continue
        if text[pos] == '#':
            break
        m = TOKEN.match(text, pos)
        if m is None or (m.end() < len(text) and text[m.end()] not in ' \t'):
            invalid(name, i, 'unsupported_grub_token')
        raw = m.group()
        result.append((raw[1:-1] if raw[0] in "'\"" else raw, pos, m.end(), raw))
        pos = m.end()
    return result


def entry(key, label, name, i):
    return {'id': key, 'label': label, 'kernel': None, 'file': name, 'line': i}


def parse_grub(lines, name):
    entries, refs = [], []
    current = None
    for i, original in enumerate(lines):
        line = original.rstrip('\r\n')
        st = line.lstrip(' \t')
        if not st or st.startswith('#'):
            continue
        setting = re.fullmatch(r'[ \t]*set[ \t]+(root|default|timeout|timeout_style)=(.*)', line)
        if setting:
            var, value = setting.groups()
            ws = words(value, name, i)
            if len(ws) != 1 or (var != 'root' and current is not None):
                invalid(name, i, 'unsupported_grub_assignment')
            value = ws[0][0]
            if var == 'root':
                ref = '(' + value + ')' if value.startswith('hd') else value
                if not GRUB_REF.fullmatch(ref):
                    invalid(name, i, 'unsupported_grub_root')
                refs.append((ref, name, i))
            continue
        ws = words(line, name, i)
        vals = [w[0] for w in ws]
        cmd = ws[0][3]
        if current is None:
            if cmd != 'menuentry' or len(ws) < 3 or ws[-1][3] != '{' or not vals[1] or ws[1][3] in ('{', '}'):
                invalid(name, i, 'unsupported_grub_statement')
            key = None
            j = 2
            while j < len(ws) - 1:
                opt = ws[j][3]
                if opt.startswith('--id='):
                    value = vals[j][5:]
                    opt = '--id'
                    j += 1
                elif opt in ('--id', '--class') and j + 1 < len(ws) - 1:
                    value = vals[j + 1]
                    j += 2
                else:
                    invalid(name, i, 'unsupported_grub_option')
                if not ID.fullmatch(value) or (opt == '--id' and key is not None):
                    invalid(name, i, 'invalid_grub_option')
                if opt == '--id':
                    key = value
            current = entry(key, vals[1], name, i)
            current['title_span'] = ws[1][1:3]
            current['boot'] = None
            continue
        if cmd == '}' and len(ws) == 1:
            if not current['boot'] or ('initrd' in current and current['boot'] != 'linux'):
                invalid(name, i, 'missing_or_incompatible_grub_loader')
            current['end'] = i
            entries.append(current)
            current = None
            continue
        if cmd in ('linux', 'linuxefi', 'linux16', 'chainloader'):
            if current['boot'] or len(vals) < 2 or (cmd == 'chainloader' and len(vals) != 2):
                invalid(name, i, 'invalid_grub_loader')
            current['boot'] = 'chainloader' if cmd == 'chainloader' else 'linux'
            if current['boot'] == 'linux':
                current.update(kernel=vals[1], kernel_words=ws, kernel_line=i, kernel_cmd=cmd)
        elif cmd in ('initrd', 'initrdefi', 'initrd16'):
            if ('initrd' in current or current['boot'] != 'linux' or len(vals) < 2 or
                    cmd[6:] != current['kernel_cmd'][5:]):
                invalid(name, i, 'invalid_grub_initrd')
            current.update(initrd=(name, i, ws), initrd_cmd=cmd)
        elif cmd != 'echo' or len(vals) < 2:
            invalid(name, i, 'unsupported_grub_command')
        if any(w[3] in ('{', '}') for w in ws):
            invalid(name, i, 'unsupported_grub_brace')
        for val in vals[1:] if cmd != 'echo' else ():
            refs.extend((m.group(), name, i) for m in GRUB_REF.finditer(val))
        if cmd in ('linux', 'linuxefi', 'linux16'):
            refs.extend((m.group(1), name, i) for val in vals[2:] for m in ROOT_REF.finditer(val))
    if current is not None:
        invalid(name, current['line'], 'unclosed_menuentry')
    return entries, refs, []


def parse_syslinux(root, read):
    entries, defaults, refs = [], [], []
    current = None
    global_append = False
    include_count = 0

    def visit(name, chain):
        nonlocal current, global_append, include_count
        if name in chain or len(chain) > MAX_DEPTH:
            raise ValueError('include_cycle_or_depth: ' + name)
        for i, original in enumerate(read(name)):
            if len(original.encode('utf-8')) > SYS_LINE:
                invalid(name, i, 'syslinux_line_limit')
            line = original.rstrip('\r\n')
            if not line.strip() or line.lstrip().startswith('#'):
                continue
            m = re.fullmatch(r'([ \t]*)([A-Za-z]+)[ \t]+(.*?)[ \t]*', line)
            if not m or not m.group(3) or line.rstrip().endswith('\\'):
                invalid(name, i, 'unsupported_syslinux_statement')
            op, value = m.group(2).upper(), m.group(3)
            field = (name, i, m.span(3))
            if op == 'INCLUDE':
                # Syslinux resolves relative paths against the config working directory.
                if (not re.fullmatch(r'[A-Za-z0-9_./-]+', value) or
                        any(p in ('', '.', '..') for p in value.split('/'))):
                    invalid(name, i, 'unsafe_include')
                include_count += 1
                if include_count >= MAX_FILES:
                    invalid(name, i, 'include_count_limit')
                visit(value, chain + (name,))
            elif op == 'DEFAULT':
                if defaults or not ID.fullmatch(value):
                    invalid(name, i, 'invalid_syslinux_default')
                defaults.append((value, name, i))
            elif op == 'LABEL':
                if not ID.fullmatch(value):
                    invalid(name, i, 'invalid_syslinux_label')
                current = entry(value, value, name, i)
                entries.append(current)
            elif op == 'APPEND' and current is None and not global_append:
                global_append = True
            elif current is not None and op in ('MENU', 'KERNEL', 'APPEND', 'INITRD'):
                if op == 'MENU':
                    sub = re.fullmatch(r'(?i:LABEL)[ \t]+(.+)', value)
                    if not sub:
                        invalid(name, i, 'unsupported_syslinux_menu')
                    start = field[2][0] + sub.start(1)
                    field = (name, i, (start, field[2][1]))
                    current['label'] = sub.group(1)
                elif op in ('KERNEL', 'INITRD'):
                    paths = value.split(',') if op == 'INITRD' else (value,)
                    if not all(SYS_PATH_WORD.fullmatch(p) for p in paths):
                        invalid(name, i, 'invalid_syslinux_path')
                    if op == 'KERNEL':
                        current['kernel'] = value
                if op in current:
                    invalid(name, i, 'duplicate_syslinux_directive')
                current[op] = field
            else:
                invalid(name, i, 'unsupported_syslinux_command')
            if op == 'APPEND':
                refs.extend((m.group(1), name, i) for m in ROOT_REF.finditer(value))

    visit(root, ())
    for e in entries:
        if not e['kernel']:
            invalid(e['file'], e['line'], 'missing_syslinux_kernel')
    return entries, refs, defaults


def parse(fmt, fd, name, states, replacement=None):
    def read(rel):
        if rel not in states:
            states[rel] = snapshot(fd, rel)
            if sum(len(raw) for raw, st in states.values()) > MAX_BYTES:
                raise ValueError('aggregate_config_size_limit')
        return config_lines(replacement if rel == name and replacement is not None else states[rel][0], rel)

    parsed = parse_grub(read(name), name) if fmt == 'grub' else parse_syslinux(name, read)
    ids = set()
    for e in parsed[0]:
        if e['id'] is not None:
            key = e['id']
            if key in ids:
                invalid(e['file'], e['line'], 'duplicate_entry_id')
            ids.add(key)
    return parsed


def replace_span(line, span, text):
    a, b = span
    return line[:a] + text + line[b:]


def render(fmt, raw, name, entries, args):
    lines = config_lines(raw, name)
    e = next((e for e in entries if e['id'] == args.id), None)
    nl = '\r\n' if '\r\n' in ''.join(lines) else '\n'
    if e is not None and e['file'] != name:
        common.fallo('included_entry_read_only')

    if fmt == 'grub':
        title = '"' + args.etiqueta + '"'
        params = '' if not args.append else ' ' + args.append
        if e is None:
            block = ['menuentry %s --id %s {' % (title, args.id), '    linux ' + args.kernel + params]
            if args.initrd is not None:
                block.append('    initrd ' + args.initrd)
            block.append('}')
        else:
            if e['boot'] != 'linux':
                common.fallo('entry_is_not_linux')
            if e['label'] != args.etiqueta:
                i = e['line']
                lines[i] = replace_span(lines[i], e['title_span'], title)
            i, ws = e['kernel_line'], e['kernel_words']
            if args.append is not None:
                lines[i] = replace_span(lines[i], (ws[1][1], ws[-1][2]), args.kernel + params)
            elif e['kernel'] != args.kernel:
                lines[i] = replace_span(lines[i], ws[1][1:3], args.kernel)
            if args.initrd is not None:
                if 'initrd' in e:
                    _, i, ws = e['initrd']
                    lines[i] = replace_span(lines[i], (ws[1][1], ws[-1][2]), args.initrd)
                else:
                    lines.insert(e['kernel_line'] + 1, '    initrd' + e['kernel_cmd'][5:] + ' ' + args.initrd + nl)
            return ''.join(lines).encode('utf-8')
    else:
        fields = [('MENU', 'MENU LABEL', args.etiqueta), ('KERNEL', 'KERNEL', args.kernel)]
        if args.append is not None:
            fields.append(('APPEND', 'APPEND', args.append or '-'))
        if args.initrd is not None:
            fields.append(('INITRD', 'INITRD', args.initrd))
        if e is None:
            block = ['LABEL ' + args.id] + ['    %s %s' % (line, value) for _, line, value in fields]
        else:
            added = []
            for key, command, value in fields:
                if key in e:
                    source, i, span = e[key]
                    if source != name:
                        common.fallo('included_directive_read_only')
                    lines[i] = replace_span(lines[i], span, value)
                elif key != 'MENU' or e['label'] != value:
                    added.append('    %s %s%s' % (command, value, nl))
            if added:
                i = e['line']
                if not lines[i].endswith('\n'):
                    lines[i] += nl
                lines[i + 1:i + 1] = added
            return ''.join(lines).encode('utf-8')
    return raw + (nl.encode() if raw and not raw.endswith(b'\n') else b'') + (nl.join(block) + nl).encode('utf-8')


def grub_check(program, raw):
    result = subprocess.run([program], input=raw, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            timeout=60, env=dict(os.environ, PATH=common.PATH, LC_ALL='C'))
    if result.returncode:
        raise ValueError('grub-script-check: ' + ascii(result.stderr[:4096].decode('utf-8', 'replace')))


def image_partitions(path, sector):
    _, path = resolver_destino(imagen=common.sin_enlaces(path))
    parent, leaf = os.path.split(path)
    with directory(parent) as fd, opened(fd, leaf) as (img, st):
        with os.fdopen(img, 'rb', closefd=False) as stream:
            report = disenar_tabla(stream, st.st_size, sector)
            stream.seek(440)
            mbr_id = stream.read(4)[::-1].hex()
    if report['errors']:
        return None
    table = report['table']
    dos = report.get('mirrors', []) if table == 'hybrid' else report['partitions'] if table == 'dos' else []
    gpt = report['partitions'] if table in ('hybrid', 'gpt') else []
    dos = {p['index'] for p in dos if int(p['type'], 16) not in EXTENDED}
    return dos, {p['index'] for p in gpt}, {p['uuid'].lower() for p in gpt} | {
        '%s-%02x' % (mbr_id, i) for i in dos if mbr_id != '00000000'}


def warnings_for(parsed, fmt, image, sector):
    entries, refs, defaults = parsed
    ids = {e['id'] for e in entries}
    warnings = [('missing_default', ref, name, i) for ref, name, i in defaults if ref not in ids]
    parts = image_partitions(image, sector) if image and refs else None
    for ref, name, i in refs:
        m = GRUB_REF.fullmatch(ref) if fmt == 'grub' else None
        if not parts or (m and (m.group(1) != '0' or len(m.group(3)) > 8)) or '/' in ref:
            # Runtime Linux device names and other GRUB disks cannot be mapped
            # safely to this one image. Unsupported evidence is not a missing partition.
            if image:
                warnings.append(('unverified_partition', ref, name, i))
            continue
        dos, gpt, partuuids = parts
        found = (int(m.group(3)) in (dos if m.group(2) == 'msdos' else gpt if m.group(2) == 'gpt' else dos | gpt)
                 if m else ref[9:].lower() in partuuids)
        if not found:
            warnings.append(('missing_partition', ref, name, i))
    return [{'code': code, 'ref': ref, 'file': name, 'line': i + 1}
            for code, ref, name, i in dict.fromkeys(warnings)]


def write_neighbor(fd, data, st, role):
    path = '.forja-menus-%s.%s' % (uuid.uuid4().hex, role)
    f = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
    try:
        with os.fdopen(f, 'wb') as stream:
            stream.write(data)
            stream.flush()
            attrs = os.fstat(stream.fileno())
            if (attrs.st_uid, attrs.st_gid) != (st.st_uid, st.st_gid):
                os.fchown(stream.fileno(), st.st_uid, st.st_gid)
            os.fchmod(stream.fileno(), stat.S_IMODE(st.st_mode))
            if role == 'bak':
                os.utime(stream.fileno(), ns=(st.st_atime_ns, st.st_mtime_ns))
            os.fsync(stream.fileno())
        return path
    except BaseException:
        os.unlink(path, dir_fd=fd)
        raise


def assert_current(parent, fd, states):
    st = os.fstat(fd)
    with directory(parent) as check:
        current = os.fstat(check)
        if (st.st_dev, st.st_ino) != (current.st_dev, current.st_ino):
            raise ValueError('config_directory_changed')
    # The first snapshot is the destination. Check it last, nearest rename.
    for name, (raw, before) in reversed(list(states.items())):
        now_raw, now = snapshot(fd, name)
        if raw != now_raw or signature(before) != signature(now):
            raise ValueError('file_changed: ' + name)


def publish(parent, fd, name, states, new):
    # Directory flock coordinates Forja writers (including after inode swaps).
    # POSIX rename has no compare-and-swap against non-cooperating writers.
    raw, st = states[name]
    backup = stage = None
    installed = keep_backup = False
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        assert_current(parent, fd, states)
        stage = write_neighbor(fd, new, st, 'tmp')
        backup = write_neighbor(fd, raw, st, 'bak')
        if snapshot(fd, backup)[0] != raw:
            raise ValueError('backup_readback_failed')
        staged, stage_st = snapshot(fd, stage)
        if staged != new:
            raise ValueError('stage_readback_failed')
        os.fsync(fd)
        assert_current(parent, fd, states)
        os.replace(stage, name, src_dir_fd=fd, dst_dir_fd=fd)
        installed = keep_backup = True
        stage = None
        os.fsync(fd)
        reread, after = snapshot(fd, name)
        if reread != new or common.identidad(after) != common.identidad(stage_st):
            raise ValueError('config_readback_failed')
    except BaseException:
        if installed and backup is not None:
            try:
                current = os.stat(name, dir_fd=fd, follow_symlinks=False)
                if common.identidad(current) != common.identidad(stage_st):
                    raise ValueError('concurrent_edit_after_rename')
                os.replace(backup, name, src_dir_fd=fd, dst_dir_fd=fd)
                keep_backup = False
                os.fsync(fd)
                if snapshot(fd, name)[0] != raw:
                    raise ValueError('restore_readback_failed')
            except (OSError, ValueError) as err:
                recovery = os.path.join(parent, backup if keep_backup else name)
                raise ValueError('restore_failed: %s: %s' % (recovery, err)) from err
        raise
    finally:
        for unused in (stage, None if keep_backup else backup):
            if unused:
                try:
                    os.unlink(unused, dir_fd=fd)
                except FileNotFoundError:
                    pass
        fcntl.flock(fd, fcntl.LOCK_UN)
    return os.path.join(parent, backup)


def confirm(path, size):
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        common.fallo('tty_required')
    phrase = 'MENUS %s %d' % (os.path.basename(path), size)
    print(t('menus.confirm', 'Autoriza {path}: escribe {phrase}', path=path, phrase=phrase), file=sys.stderr)
    answer = sys.stdin.readline().rstrip('\n')
    if answer != phrase or not confirmar_frase('MENUS', os.path.basename(path), size, answer):
        common.fallo('confirmation')
    print(t('menus.backup_ack', 'Escribe VACIO o RESPALDO externo verificado.'), file=sys.stderr)
    if sys.stdin.readline().rstrip('\n') not in ('VACIO', 'RESPALDO'):
        common.fallo('backup_or_empty_required')


def show_warnings(warnings):
    for w in warnings:
        location = '%s:%d' % (w['file'], w['line'])
        if w['code'] == 'missing_default':
            msg = t('menus.default_missing', '{location}: DEFAULT apunta a una etiqueta inexistente: {ref}',
                    location=location, ref=w['ref'])
        elif w['code'] == 'missing_partition':
            msg = t('menus.partition_missing', '{location}: la imagen no contiene la partición referida: {ref}',
                    location=location, ref=w['ref'])
        else:
            msg = t('menus.partition_unverified', '{location}: no se pudo verificar la referencia de partición: {ref}',
                    location=location, ref=w['ref'])
        print(msg, file=sys.stderr)


def result(args, report):
    if args.json:
        print(json.dumps(report, ensure_ascii=False, sort_keys=True))
        return
    if args.dry_run:
        print('Plan: ' + t('menus.plan', 'Validar y mostrar el cambio en {path}, sin escribir.', path=args.archivo))
    if args.listar:
        for e in report['entries']:
            print('%s\t%s\t%s' % (e['id'] or '-', e['label'], e['kernel'] or '-'))
    elif report['backup']:
        print(t('menus.saved', 'Menú actualizado. Copia anterior: {path}', path=report['backup']))
    elif not report['changed'] and not args.dry_run:
        print(t('menus.unchanged', 'El menú no necesita cambios.'))


def config_diff(raw, new, path):
    lines = difflib.unified_diff(raw.decode().splitlines(True), new.decode().splitlines(True),
                                 fromfile=path, tofile=path + ' (new)')
    return ''.join(line if line.endswith('\n') else line + '\n\\ No newline at end of file\n'
                   for line in lines)


def run(args):
    path = common.sin_enlaces(args.archivo)
    if not path.isprintable():
        common.fallo('invalid_path')
    parent, name = os.path.split(path)
    fmt = args.formato
    if fmt is None:
        fmt = {'grub.cfg': 'grub', 'syslinux.cfg': 'syslinux', 'extlinux.conf': 'extlinux'}.get(name.lower())
        if not fmt:
            common.fallo('menu_format_required')
    with directory(parent) as fd:
        states = {name: snapshot(fd, name)}
        raw, st = states[name]
        if not args.listar and st.st_nlink != 1:
            common.fallo('menu_has_hardlinks')
        parsed = parse(fmt, fd, name, states)
        checker = (common.disponible('grub-script-check') or common.disponible('grub2-script-check')) if fmt == 'grub' else None
        if fmt == 'grub' and not args.listar and not checker:
            common.fallo(t('menus.grub_check_required', 'Falta grub-script-check; no se puede validar la edición.'))
        if checker:
            grub_check(checker, raw)
        new = raw
        if not args.listar:
            new = render(fmt, raw, name, parsed[0], args)
            if len(new) > MAX_BYTES:
                raise ValueError('config_size_limit')
            parsed = parse(fmt, fd, name, states, new)
            if checker and new != raw:
                grub_check(checker, new)
        warnings = warnings_for(parsed, fmt, args.imagen, args.sector)
        assert_current(parent, fd, states)
        show_warnings(warnings)
        report = {'format': fmt, 'changed': new != raw, 'dry_run': args.dry_run, 'backup': None,
                  'warnings': warnings, 'entries': [{k: e[k] for k in ('id', 'label', 'kernel')}
                                                    for e in parsed[0]]}
        if new != raw:
            diff = config_diff(raw, new, path)
            report['diff'] = diff
            print(diff, file=sys.stderr, end='')
            if not args.dry_run:
                confirm(path, st.st_size)
                report['backup'] = publish(parent, fd, name, states, new)
        result(args, report)
    return 0


class Parser(argparse.ArgumentParser):
    def format_help(self):
        return t('menus.usage', 'Uso: menus --archivo MENÚ (--listar | --id ID --etiqueta TEXTO --kernel RUTA [--append ARGUMENTOS] [--initrd RUTA]) [--formato grub|syslinux|extlinux] [--imagen IMAGEN] [--sector 512|4096] [--dry-run] [--json]') + '\n'

    def error(self, message):
        self.exit(2, self.format_help())


def main(argv=None):
    p = Parser(allow_abbrev=False)
    p.add_argument('modo', choices=('menus',))
    p.add_argument('--archivo', required=True)
    p.add_argument('--formato', choices=('grub', 'syslinux', 'extlinux'))
    p.add_argument('--listar', action='store_true')
    p.add_argument('--id')
    p.add_argument('--etiqueta')
    p.add_argument('--kernel')
    p.add_argument('--append')
    p.add_argument('--initrd')
    p.add_argument('--imagen')
    p.add_argument('--sector', type=int, choices=(512, 4096), default=512)
    p.add_argument('--dry-run', action='store_true')
    p.add_argument('--json', action='store_true')
    args = p.parse_args(argv)
    field_values = (args.id, args.etiqueta, args.kernel, args.append, args.initrd)
    if args.listar and any(v is not None for v in field_values):
        p.error('--listar / --id --etiqueta --kernel')
    if not args.listar:
        if not args.id or not ID.fullmatch(args.id) or not args.etiqueta or not args.kernel:
            p.error('--id --etiqueta --kernel')
        for val in field_values[1:]:
            if val is not None and (len(val) > MAX_LINE or any(not c.isprintable() for c in val) or val != val.strip()):
                p.error('--etiqueta / --kernel / --append / --initrd')
        fmt = args.formato or ('grub' if os.path.basename(args.archivo).lower() == 'grub.cfg' else None)
        path_pattern = PATH_WORD if fmt == 'grub' else SYS_PATH_WORD
        if not path_pattern.fullmatch(args.kernel) or (args.initrd is not None and not path_pattern.fullmatch(args.initrd)):
            p.error('--kernel / --initrd')
        if fmt == 'grub':
            if any(c in args.etiqueta for c in '"$`\\'):
                p.error('--etiqueta')
            if args.append:
                try:
                    ws = words(args.append, '--append', 0)
                except ValueError:
                    p.error('--append: GRUB')
                if not ws or ws[-1][2] != len(args.append) or any(w[3] in ('{', '}') for w in ws):
                    p.error('--append: GRUB')
        elif args.etiqueta.endswith('\\') or (args.append or '').endswith('\\'):
            p.error('--etiqueta / --kernel / --append / --initrd')
    return common.main_seguro(lambda: run(args))


if __name__ == '__main__':
    sys.exit(main())
