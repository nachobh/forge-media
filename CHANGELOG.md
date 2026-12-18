# Changelog

Todo los cambios notables de este proyecto se documentan aquí.
El formato sigue [Keep a Changelog](https://keepachangelog.com/es/1.1.0/) y
el proyecto adhiere a [Versionado Semántico](https://semver.org/lang/es/).

## [Sin publicar]

## [0.2.0] - 2026-12-18

### Añadido
- M1: modos `analizar`, `superficie`, `checksum`, `clonar` y `fat32`, con
  destino explícito, plan sin efectos, texto/JSON versionado y menús stdin.
- Inventario DOS/EBR/GPT/híbrido, CRC de ambas GPT, sector 512/4096,
  procedencia de sfdisk/blkid/fdisk y normalización lsblk JSON/legacy.
- Barrido RO acotado: primer EIO → 1; lectura corta/otros errores → 3;
  un resultado sano nunca certifica capacidad real.
- SHA-256 completo o por prefijo y verificación con `--esperar` (distinto → 1).
- GNU ddrescue con mapa persistente, identidad de reanudación, cobertura
  comprobada con ddrescuelog y SHA-256 del origen y del clon; mapa parcial → 3.
  Ausencia de ddrescue/ddrescuelog → 2 con sugerencia gddrescue.
- Verificación FAT32 sin montar: BPB, copia de arranque, FSInfo, ambas FAT,
  cadenas/crosslinks, directorios y LFN; extracción mtools contrastada por hash.
  FAT divergentes rechazadas antes de extraer; sin mcopy → 2 con sugerencia.
- Banco sparse de 64 MiB y dobles, casos DWIN sintéticos y corrupción; integración
  opt-in con loop propio, namespace privado, backing por inode y teardown
  verificado incluso con excepción. Vigilancia AST de los respaldos Python.
- Guías ES/EN y 15 mensajes bilingües nuevos en el mismo cambio.

### Corregido
- Detección mountinfo por major:minor en el tercer campo y uso de os.major/minor.
- Guardas de lectura: frase en TTY para bloques, rechazo de enlaces intermedios,
  comprobación de ocupación e identidad antes/después de cada fase. En bloques
  se cotejan diskseq/serie/CID/backing, no el mtime mutable del nodo.
- Los tests de seguridad de M0 ya no dependen de nodos /dev reales.

### Verificación
- Sintaxis Bash, catálogos (49 claves), py_compile y diff --check aprobados.
- Suite base ampliada: 42/42; módulos nuevos del plan: 33/33.
- Discover: 78 tests, 75 aprobados y tres integraciones omitidas sin opt-in.
- FORJA_LOOP=1 con root: clon/hash/mapa y teardown aprobados; extracción FAT real
  omitida por falta de mtools. El doble FAT y la verificación nativa sí se prueban.
- ddrescue real sobre archivos: clon y reanudación de mapa parcial con hashes
  iguales. Humo EN real aprobado. Menú raíz, prompts y --help ES idénticos a M0.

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
