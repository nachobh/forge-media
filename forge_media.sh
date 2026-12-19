#!/usr/bin/env bash
# forge-media — forjador de medios multiboot (SD, USB y discos duros): diagnóstico, rescate,
# capacidad real, particiones, arranque, prueba QEMU y grabado.
set -uo pipefail
export LC_ALL=C

VERSION="0.9.0"
SCRIPT_DIR=$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")
LANGUI=es
LANGUI_CLI=
UI=texto
JSON=0

# ------------------------------------------------------------------ i18n
# Catálogos i18n/{es,en}.json leídos por i18n.py (una sola pasada por
# proceso). El español es el respaldo duro: cada t() lleva su literal ES.
# Precedencia: --lang > FORGE_LANG > preferencia > es.
declare -A I18N_TXT=()
I18N_CARGADO=0
IDIOMA_FILE="${XDG_CONFIG_HOME:-$HOME/.config}/forge-media/idioma"

info(){ printf '[i] %s\n' "$*"; }
ok(){ printf '[+] %s\n' "$*"; }
aviso(){ printf '[!] %s\n' "$*" >&2; }
err(){ printf '[-] %s\n' "$*" >&2; }

i18n_cargar(){
  [ "$I18N_CARGADO" -eq 1 ] && return 0
  I18N_CARGADO=1
  local sep=$'\037' marca rec resto lang clave txt
  marca="OK${sep}dump${sep}hecho"
  while IFS= read -r -d '' rec; do
    [ "$rec" = "$marca" ] && continue
    lang=${rec%%"$sep"*}
    resto=${rec#*"$sep"}
    clave=${resto%%"$sep"*}
    txt=${resto#*"$sep"}
    case "$lang" in
      es|en) I18N_TXT["$lang.$clave"]=$txt;;
    esac
  done < <(python3 "$SCRIPT_DIR/i18n.py" --dump 2>/dev/null)
}

# t VARIABLE clave 'respaldo ES' [campo valor ...] — sin subshell
t(){
  local _v=$1 _k=$2 _r=$3
  shift 3
  i18n_cargar
  local _tpl="${I18N_TXT[$LANGUI.$_k]-${I18N_TXT[es.$_k]-$_r}}"
  local _out= _resto _pre _nombre _val _i _encontrado _n
  while [ -n "$_tpl" ]; do
    if [ "${_tpl:0:2}" = '{{' ]; then _out+='{'; _tpl=${_tpl:2}
    elif [ "${_tpl:0:2}" = '}}' ]; then _out+='}'; _tpl=${_tpl:2}
    elif [[ "$_tpl" == \{* && "$_tpl" == *\}* ]]; then
      _resto=${_tpl#\{}
      _nombre=${_resto%%\}*}
      _encontrado=0
      if [[ "$_nombre" =~ ^[a-z][a-z0-9_]*$ ]] && [ "$#" -gt 0 ]; then
        _i=1
        while [ "$_i" -lt "$#" ]; do
          if [ "${!_i}" = "$_nombre" ]; then
            _n=$((_i+1)); _val=${!_n}; _encontrado=1; break
          fi
          _i=$((_i+2))
        done
      fi
      if [ "$_encontrado" -eq 1 ]; then
        _out+="$_val"; _tpl=${_resto#*\}}
      else
        _out+='{'; _tpl=${_tpl:1}
      fi
    elif [[ "$_tpl" == *\{* ]]; then
      _pre=${_tpl%%\{*}; _out+="$_pre"; _tpl=${_tpl:${#_pre}}
    else
      _out+="$_tpl"; _tpl=
    fi
  done
  printf -v "$_v" '%s' "$_out"
}

tr_(){ local _x; t _x "$@"; printf '%s' "$_x"; }

resolver_lang(){
  local v=$LANGUI_CLI
  [ -n "$v" ] || v=${FORGE_LANG:-}
  [ -n "$v" ] || { [ -f "$IDIOMA_FILE" ] && [ ! -L "$IDIOMA_FILE" ] && \
    v=$(head -n1 -- "$IDIOMA_FILE" 2>/dev/null); } || v=
  case "$v" in
    es|en) LANGUI=$v;;
    '') LANGUI=es;;
    *) err "$(tr_ cli.lang.bad 'idioma desconocido: {lang} (válido: es|en)' lang "$v")"; exit 2;;
  esac
  export FORGE_LANG=$LANGUI
}

uso(){
  local _t
  t _t cli.usage.title 'Uso: forge_media.sh [--lang es|en] [--ui texto|whiptail|dialog|zenity|kdialog] [--json] [--dry-run] [--tipo MODO ...]'
  printf '%s\n\n' "$_t"
  t _t cli.usage.modes 'Modos (--tipo):'
  printf '%s\n' "$_t"
  t _t cli.usage.herramientas '  herramientas  inventario de binarios, paquetes y degradaciones'
  printf '%s\n' "$_t"
  t _t cli.usage.pend '  (analizar, superficie, checksum, clonar, fat32, medir, recortar, disenar, formatear, imagen, importar, vbr, instalar, menus, iso, expandir, agregar, qemu, matriz, grabar: implementados; ext4, editar: hitos siguientes)'
  printf '%s\n' "$_t"
  t _t cli.usage.rc 'Códigos: 0 objetivo verificado · 1 negativo demostrado · 2 uso/bloqueo · 3 inconcluyente'
  printf '%s\n' "$_t"
  t _t cli.usage.lang 'Idioma: --lang > FORGE_LANG > preferencia (~/.config/forge-media/idioma) > es'
  printf '%s\n' "$_t"
}

es_modo(){
  case "$1" in
    herramientas|analizar|superficie|checksum|clonar|fat32|medir|recortar|disenar|formatear|imagen|importar|vbr|instalar|menus|iso|expandir|agregar|qemu|matriz|grabar) return 0;;
    ext4|editar|matriz|grabar)
      return 1;;
    *) return 2;;
  esac
}

despachar_extra(){
  local modo=$1; shift
  local _t
  if es_modo "$modo"; then
    local modulo=extras_analisis.py
    case "$modo" in
      clonar|fat32) modulo=extras_rescate.py;;
      medir|recortar) modulo=extras_capacidad.py;;
      disenar|formatear|imagen|importar|vbr) modulo=extras_particiones.py;;
      instalar) modulo=extras_boot.py;;
      menus) modulo=extras_menus.py;;
      iso) modulo=extras_iso.py;;
      expandir|agregar) modulo=extras_multiboot.py;;
      qemu) modulo=extras_qemu.py;;
      matriz) modulo=extras_matriz.py;;
      grabar) modulo=extras_grabar.py;;
    esac
    exec python3 "$SCRIPT_DIR/$modulo" "$modo" "$@"
  else
    t _t cli.mode.pending 'modo {modo}: pendiente de hito (implementado: herramientas)' modo "$modo"
    err "$_t"
    return 2
  fi
}

menu(){
  local _titulo _t1 _t2 _t3 _t4 _t5 _t6 _t7 _t0 _tg g
  t _titulo menu.title 'Forge Media — forjador de medios multiboot'
  t _t1 menu.diag 'Diagnóstico'
  t _t2 menu.rescue 'Rescate'
  t _t3 menu.capacity 'Capacidad'
  t _t4 menu.parts 'Particiones'
  t _t5 menu.boot 'Arranque'
  t _t6 menu.test 'Probar (QEMU)'
  t _t7 menu.write 'Grabar'
  t _t0 menu.exit 'Salir'
  t _tg menu.group 'Grupo'
  while true; do
    printf '=== %s ===\n  1) %s\n  2) %s\n  3) %s\n  4) %s\n  5) %s\n  6) %s\n  7) %s\n  0) %s\n' \
      "$_titulo" "$_t1" "$_t2" "$_t3" "$_t4" "$_t5" "$_t6" "$_t7" "$_t0"
    g=$(preguntar "$_tg" 0) || g=0
    case "$g" in
      0) exit 0;;
      1) menu_diag;;
      2) menu_rescate;;
      3) menu_capacidad;;
      4) menu_particiones;;
      5) menu_m4 boot;;
      6) menu_m4 test;;
      7)
        t _t1 menu.pending 'apartado disponible en un hito siguiente'
        aviso "$_t1";;
      *) t _t2 menu.group.bad 'grupo desconocido: {group}' group "$g"
         err "$_t2";;
    esac
  done
}

menu_diag(){
  local _t _g o
  t _t menu.diag.title 'Diagnóstico'
  while true; do
    printf '=== %s ===\n  1) %s\n  2) %s\n  3) %s\n  4) %s\n  0) %s\n' \
      "$_t" \
      "$(tr_ menu.diag.tools 'herramientas (binarios disponibles)')" \
      "$(tr_ menu.diag.analyze 'analizar medio')" \
      "$(tr_ menu.diag.surface 'test de superficie')" \
      "$(tr_ menu.diag.checksum 'checksum')" \
      "$(tr_ menu.back 'Volver')"
    o=$(preguntar "$(tr_ menu.option 'Opción')" 0) || o=0
    case "$o" in
      0) return 0;;
      1)
        local -a cmd=(python3 "$SCRIPT_DIR/extras_analisis.py" herramientas)
        [ "$JSON" -eq 1 ] && cmd+=(--json)
        if [ "$DRYRUN" -eq 1 ]; then
          t _t cli.plan.tools 'listar binarios, paquetes y degradaciones (sin ejecutar nada)'
          printf 'Plan: %s\n' "$_t"
          return 0
        fi
        "${cmd[@]}" || return $?
        ;;
      2) hoja analizar;;
      3) hoja superficie;;
      4) hoja checksum;;
      *) t _t menu.option.bad 'opción desconocida: {opt}' opt "$o"
         err "$_t";;
    esac
  done
}

menu_rescate(){
  local o= _t=
  while true; do
    printf '=== %s ===\n  1) clonar\n  2) FAT32\n  3) %s\n  0) %s\n' \
      "$(tr_ menu.rescue 'Rescate')" "$(tr_ multiboot.menu.expand 'expandir imagen comprimida')" "$(tr_ menu.back 'Volver')"
    o=$(preguntar "$(tr_ menu.option 'Opción')" 0) || return 0
    case "$o" in
      0) return 0;;
      1) hoja clonar;;
      2) hoja fat32;;
      3) hoja_expandir;;
      *) t _t menu.option.bad 'opción desconocida: {opt}' opt "$o"; err "$_t";;
    esac
  done
}

hoja_expandir(){
  local origen= salida=
  origen=$(preguntar "$(tr_ m1.menu.path 'Ruta explícita (vacío cancela)')" '') || return 0
  [ -n "$origen" ] || return 0
  salida=$(preguntar "$(tr_ multiboot.menu.output 'Salida de la imagen descomprimida (vacío cancela)')" '') || return 0
  [ -n "$salida" ] || return 0
  ejecutar_hoja extras_multiboot.py expandir --origen "$origen" --salida "$salida"
}

menu_capacidad(){
  local o= _t=
  while true; do
    printf '=== %s ===\n  1) %s\n  2) %s\n  0) %s\n' \
      "$(tr_ menu.capacity 'Capacidad')" \
      "$(tr_ capacity.measure 'medir capacidad (F3)')" \
      "$(tr_ capacity.trim 'recortar (solo plan)')" "$(tr_ menu.back 'Volver')"
    o=$(preguntar "$(tr_ menu.option 'Opción')" 0) || return 0
    case "$o" in
      0) return 0;;
      1) hoja medir;;
      2) hoja recortar;;
      *) t _t menu.option.bad 'opción desconocida: {opt}' opt "$o"; err "$_t";;
    esac
  done
}

menu_particiones(){
  local o= _t=
  while true; do
    printf '=== %s ===\n  1) %s\n  2) %s\n  3) %s\n  4) VBR\n  0) %s\n' \
      "$(tr_ menu.parts 'Particiones')" \
      "$(tr_ m3.menu.design 'diseñar (leer tabla)')" \
      "$(tr_ m3.menu.format 'formatear partición')" \
      "$(tr_ m3.menu.import 'importar partición')" "$(tr_ menu.back 'Volver')"
    o=$(preguntar "$(tr_ menu.option 'Opción')" 0) || return 0
    case "$o" in
      0) return 0;;
      1) hoja disenar;;
      2) hoja formatear;;
      3) hoja importar;;
      4) hoja vbr;;
      *) t _t menu.option.bad 'opción desconocida: {opt}' opt "$o"; err "$_t";;
    esac
  done
}

menu_m4(){
  local grupo=$1 o= msg=
  while true; do
    if [ "$grupo" = boot ]; then
      printf '=== %s ===\n  1) %s\n  2) %s\n  3) %s\n  4) %s\n' \
        "$(tr_ menu.boot 'Arranque')" \
        "$(tr_ boot.menu.install 'instalar cargador en imagen')" \
        "$(tr_ menus.menu.list 'listar entradas de menú')" \
        "$(tr_ menus.menu.edit 'editar una entrada de menú')" \
        "$(tr_ multiboot.menu.add 'agregar ISO al menú multiboot')"
    else
      printf '=== %s ===\n  1) %s\n  2) %s\n  3) %s\n  4) %s\n  5) %s\n  6) %s\n  7) %s\n' \
        "$(tr_ menu.test 'Probar (QEMU)')" \
        "$(tr_ iso.menu.inspect 'inspeccionar catálogo El Torito')" \
        "$(tr_ iso.menu.extract 'extraer ISO o ZIP')" \
        "$(tr_ iso.menu.build 'crear ISO desde árbol')" \
        "$(tr_ iso.menu.profile 'detectar perfil y proponer entrada GRUB')" \
        "$(tr_ qemu.menu.launch 'arrancar imagen en QEMU (CD o disco)')" \
        "$(tr_ matriz.menu.run 'ejecutar la matriz de evidencia QEMU')" \
        "$(tr_ grabar.menu.write 'grabar imagen verificada en un destino')"
    fi
    printf '  0) %s\n' "$(tr_ menu.back 'Volver')"
    o=$(preguntar "$(tr_ menu.option 'Opción')" 0) || return 0
    case "$grupo:$o" in
      *:0) return 0;;
      boot:1) hoja_m4 instalar;;
      boot:2) hoja_m4 menus --listar;;
      boot:3) hoja_m4 menus --id;;
      boot:4) hoja_m4 agregar;;
      test:1) hoja_m4 iso --inspeccionar;;
      test:2) hoja_m4 iso --extraer;;
      test:3) hoja_m4 iso --arbol;;
      test:4) hoja_m4 iso --autoentrada;;
      test:5) hoja_m4 qemu;;
      test:6) hoja_m4 matriz;;
      test:7) hoja_m4 grabar;;
      *) t msg menu.option.bad 'opción desconocida: {opt}' opt "$o"; err "$msg";;
    esac
  done
}

hoja_m4(){
  local modo=$1 accion=${2:-} ruta= particion= cargador= esp= valor= modulo=
  local -a args=("$modo")
  ruta=$(preguntar "$(tr_ m1.menu.path 'Ruta explícita (vacío cancela)')" '') || return 0
  [ -n "$ruta" ] || return 0
  case "$modo" in
    instalar)
      modulo=extras_boot.py
      particion=$(preguntar "$(tr_ m3.menu.partition 'Número de partición (vacío cancela)')" '') || return 0
      [ -n "$particion" ] || return 0
      cargador=$(preguntar "$(tr_ boot.menu.loader 'Cargador: grub-bios, grub-dual, syslinux o extlinux')" '') || return 0
      [ -n "$cargador" ] || return 0
      args+=(--imagen "$ruta" --particion "$particion" --cargador "$cargador")
      if [ "$cargador" = grub-dual ]; then
        esp=$(preguntar "$(tr_ boot.menu.esp 'Número de partición ESP (vacío cancela)')" '') || return 0
        [ -n "$esp" ] || return 0
        args+=(--esp "$esp")
      fi;;
    menus)
      modulo=extras_menus.py
      args+=(--archivo "$ruta" "$accion")
      if [ "$accion" = --id ]; then
        valor=$(preguntar "$(tr_ menus.menu.id 'ID estable (vacío cancela)')" '') || return 0
        [ -n "$valor" ] || return 0
        args+=("$valor")
        valor=$(preguntar "$(tr_ menus.menu.label 'Etiqueta (vacío cancela)')" '') || return 0
        [ -n "$valor" ] || return 0
        args+=(--etiqueta "$valor")
        valor=$(preguntar "$(tr_ menus.menu.kernel 'Ruta del kernel (vacío cancela)')" '') || return 0
        [ -n "$valor" ] || return 0
        args+=(--kernel "$valor")
      fi;;
    iso)
      modulo=extras_iso.py
      args+=("$accion" "$ruta")
      if [ "$accion" = --extraer ] || [ "$accion" = --arbol ]; then
        valor=$(preguntar "$(tr_ m1.menu.output 'Salida nueva (vacío cancela)')" '') || return 0
        [ -n "$valor" ] || return 0
        args+=(--salida "$valor")
      fi;;
    agregar)
      modulo=extras_multiboot.py
      args+=(--imagen "$ruta")
      valor=$(preguntar "$(tr_ multiboot.menu.iso 'ISO o imagen comprimida a agregar (vacío cancela)')" '') || return 0
      [ -n "$valor" ] || return 0
      args+=(--iso "$valor")
      valor=$(preguntar "$(tr_ multiboot.menu.id 'id estable de la entrada (vacío = derivado del nombre)')" '') || return 0
      [ -n "$valor" ] && args+=(--id "$valor")
      valor=$(preguntar "$(tr_ multiboot.menu.title 'Título en el menú (vacío = nombre del fichero)')" '') || return 0
      [ -n "$valor" ] && args+=(--titulo "$valor")
      ;;
    qemu)
      modulo=extras_qemu.py
      args+=(--imagen "$ruta")
      valor=$(preguntar "$(tr_ qemu.menu.como 'Papel de la imagen: auto, cd o disco')" auto) || return 0
      args+=(--como "$valor")
      valor=$(preguntar "$(tr_ qemu.menu.seconds 'Segundos de prueba (10-600)')" 120) || return 0
      args+=(--segundos "$valor")
      ;;
    matriz)
      modulo=extras_matriz.py
      args+=(--casos "$ruta")
      ;;
    grabar)
      modulo=extras_grabar.py
      args+=(--imagen "$ruta")
      valor=$(preguntar "$(tr_ grabar.menu.informe 'Ruta del informe aprobado de esta imagen')") || return 0
      args+=(--informe "$valor")
      valor=$(preguntar "$(tr_ grabar.menu.destino 'Destino (dispositivo /dev/... o fichero pre-dimensionado)')") || return 0
      args+=(--destino "$valor")
      ;;
  esac
  ejecutar_hoja "$modulo" "${args[@]}"
}

hoja(){
  local modo=$1 tipo= ruta= salida= mapa= modulo=extras_analisis.py informe= margen= particion= formato=
  if [ "$modo" = medir ]; then
    tipo=$(preguntar "$(tr_ capacity.method 'Medir: 1 bloque destructivo, 2 volumen montado, 0 cancelar')" 0) || return 0
    case "$tipo" in 1) tipo=--dispositivo;; 2) tipo=--volumen;; *) return 0;; esac
  else
    tipo=$(preguntar "$(tr_ m1.menu.target 'Destino: 1 imagen, 2 dispositivo, 0 cancelar')" 0) || return 0
    case "$tipo" in 1) tipo=--imagen;; 2) tipo=--dispositivo;; *) return 0;; esac
  fi
  ruta=$(preguntar "$(tr_ m1.menu.path 'Ruta explícita (vacío cancela)')" '') || return 0
  [ -n "$ruta" ] || return 0
  local -a args=("$modo" "$tipo" "$ruta")
  case "$modo" in
    disenar) modulo=extras_particiones.py;;
    formatear|importar|vbr)
      modulo=extras_particiones.py
      particion=$(preguntar "$(tr_ m3.menu.partition 'Número de partición (vacío cancela)')" '') || return 0
      [ -n "$particion" ] || return 0
      args+=(--particion "$particion")
      case "$modo" in
        formatear)
          formato=$(preguntar "$(tr_ m3.menu.format_type 'Formato: fat32, ext2 o ext4')" ext4) || return 0
          args+=(--formato "$formato");;
        importar)
          salida=$(preguntar "$(tr_ m1.menu.path 'Ruta explícita (vacío cancela)')" '') || return 0
          [ -n "$salida" ] || return 0
          args+=("$salida");;
      esac;;
    medir) modulo=extras_capacidad.py;;
    recortar)
      modulo=extras_capacidad.py
      informe=$(preguntar "$(tr_ capacity.report 'Informe JSON de medida verificada (vacío cancela)')" '') || return 0
      [ -n "$informe" ] || return 0
      margen=$(preguntar "$(tr_ capacity.margin 'Margen en MiB')" 1) || return 0
      args+=(--informe "$informe" --margen-mib "$margen" --dry-run);;
    clonar|fat32)
      modulo=extras_rescate.py
      salida=$(preguntar "$(tr_ m1.menu.output 'Salida nueva (vacío cancela)')" '') || return 0
      [ -n "$salida" ] || return 0
      args+=(--salida "$salida")
      if [ "$modo" = clonar ]; then
        mapa=$(preguntar "$(tr_ m1.menu.map 'Mapa persistente (vacío cancela)')" '') || return 0
        [ -n "$mapa" ] || return 0
        args+=(--mapa "$mapa")
      fi;;
  esac
  ejecutar_hoja "$modulo" "${args[@]}"
}

ejecutar_hoja(){
  local modulo=$1 modo=$2 ejecutar=
  shift
  local -a args=("$@")
  printf 'CLI: ./forge_media.sh --tipo %q ' "$modo"
  printf '%q ' "${args[@]:1}"
  printf '\n'
  if [ "$DRYRUN" -eq 1 ]; then args+=(--dry-run)
  else
    ejecutar=$(preguntar "$(tr_ m1.menu.execute 'Ejecutar: 1; por defecto solo plan')" 0) || return 0
    [ "$ejecutar" = 1 ] || args+=(--dry-run)
  fi
  [ "$JSON" -eq 1 ] && args+=(--json)
  python3 "$SCRIPT_DIR/$modulo" "${args[@]}"
}

preguntar(){
  # el prompt va SIEMPRE por stderr (read -p solo lo imprime con tty; con
  # stdin pipeado o hacia diálogos hay que emitirlo a mano)
  printf '%s [%s]: ' "$1" "${2:-}" >&2
  local r
  read -r r || { printf '%s' "${2:-}"; return 141; }
  printf '%s' "${r:-${2:-}}"
}

DRYRUN=0
main(){
  local -a args=()
  local modo= i
  local -a in=("$@")
  for ((i=0; i<${#in[@]}; i++)); do
    case "${in[$i]}" in
      --lang) if [ $((i+1)) -lt ${#in[@]} ]; then LANGUI_CLI=${in[$((i+1))]}; i=$((i+1)); else err "--lang sin valor"; exit 2; fi;;
      --ui) if [ $((i+1)) -lt ${#in[@]} ]; then UI=${in[$((i+1))]}; i=$((i+1)); else err "--ui sin valor"; exit 2; fi;;
      --json) JSON=1;;
      --dry-run) DRYRUN=1;;
      --version) printf 'forge-media %s\n' "$VERSION"; exit 0;;
      --help|-h)
        case "$modo" in
          instalar|menus|iso) args+=(--help);;
          *) resolver_lang; uso; exit 0;;
        esac;;
      --tipo) if [ $((i+1)) -lt ${#in[@]} ]; then modo=${in[$((i+1))]}; i=$((i+1)); else err "--tipo sin valor"; exit 2; fi;;
      *) args+=("${in[$i]}");;
    esac
  done
  resolver_lang
  if [ "$UI" != texto ]; then
    local _t
    t _t cli.ui.fallback 'la interfaz gráfica «{ui}» llega en un hito siguiente; sigo en texto' ui "$UI"
    aviso "$_t"
    UI=texto
  fi
  if [ -n "$modo" ]; then
    local -a banderas=()
    [ "$JSON" -eq 1 ] && banderas+=(--json)
    [ "$DRYRUN" -eq 1 ] && banderas+=(--dry-run)
    despachar_extra "$modo" ${banderas[@]+"${banderas[@]}"} "${args[@]+"${args[@]}"}"
    exit $?
  fi
  menu
}

main "$@"
