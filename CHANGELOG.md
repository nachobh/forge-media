# Changelog

Todo los cambios notables de este proyecto se documentan aquí.
El formato sigue [Keep a Changelog](https://keepachangelog.com/es/1.1.0/) y
el proyecto adhiere a [Versionado Semántico](https://semver.org/lang/es/).

## [Sin publicar]

## [0.1.0] - 2026-12-18

### Añadido
- Primer hito (M0): esqueleto del proyecto con licencia Apache-2.0, README
  bilingüe y tests desde el primer día.
- `forja_sd.sh`: menú guiado en español (7 grupos: Diagnóstico, Rescate,
  Capacidad, Particiones, Arranque, Probar, Grabar) con navegación por
  teclado, CLI con `--tipo`, `--dry-run` que nunca escribe, `--json` en
  stdout y códigos de salida honestos (0 verificado · 1 negativo demostrado ·
  2 uso/bloqueo · 3 inconcluyente).
- i18n completo es/en sin dependencias: catálogos JSON, `--lang es|en`,
  variable `FORJA_LANG`, preferencia persistente y respaldo duro al español
  si falta Python o el catálogo.
- `--tipo herramientas`: inventario de binarios (lsblk, ddrescue, f3,
  grub, xorriso, qemu…), paquetes orientativos y degradaciones; texto o
  `--json`.
- `extras_seguridad.py`: barrera válida incluso como root — destino explícito
  (`--imagen` XOR `--dispositivo`, sin implícitos), rechazo de enlaces y
  no-regulares, detección de dispositivos ocupados vía mountinfo y
  confirmación por frase exacta (acción + nombre + tamaño).
