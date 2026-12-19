# Changelog

Todo los cambios notables de este proyecto se documentan aquí.
El formato sigue [Keep a Changelog](https://keepachangelog.com/es/1.1.0/) y
el proyecto adhiere a [Versionado Semántico](https://semver.org/lang/es/).

## [Sin publicar]

## [0.9.0] - 2026-12-19
### Añadido (M6: publicación controlada)
- `grabar --imagen ARCH --informe ARCH --destino DEV`: exige un informe
  aprobado (qemu o matriz) de la MISMA imagen (SHA-256 idéntico; informe
  obsoleto o negativo = rc 2 sin escribir), escribe el tamaño exacto con
  fsync y relee comparando SHA-256 (relectura que difiere = rc 1). Rechaza
  destinos cortos, montados (comprobación justo antes de abrir, no solo al
  plan), discos cambiados (huella estable antes/después; el mtime del
  respaldo loop cambia al escribir y no cuenta) y fuentes alteradas durante
  la escritura (rc 3). En bloque exige frase `GRABAR <nombre> <bytes>` en
  TTY. Señales INT/TERM/HUP → rc 3 sin residuos (escritura directa, sin
  temporales; retardo de prueba `FORJA_GRABAR_DELAY_MS`).
- El informe de `qemu` incluye ahora `sha256` de la imagen (regla
  «informe de la misma imagen»); `sha256_de` pasa a `extras_comun`.
- Menú Probar: opción 7) grabar.
- Tests: `test_grabar` (ciclo, obsoleto, negativo, corto, montado, fuente
  alterada, relectura, mountinfo sintético), `test_interrupciones` (señales
  reales a subproceso), `test_release` (versión↔CHANGELOG, licencias,
  paridad i18n, importabilidad) y `test_loop_e2e` (opt-in `FORJA_LOOP=1` +
  root: imagen → loop → frase por pty → relectura por segundo loop).

## [0.8.0] - 2026-12-18
### Añadido (M5: QEMU y matriz de evidencia)
- `matriz --casos ARCHIVO.json [--salida DIR]`: ejecuta casos declarados
  (imagen, papel, arquitectura, firmware, título/etiquetas o marca) y emite
  `informe.json` con serial, SHA-256 de la fuente antes/después y capturas
  por caso. La fuente alterada durante la prueba convierte el caso en
  inconcluyente pase lo que pase; caso ausente o bloqueado nunca cuenta
  como verde. rc global: 1 si algún negativo, 0 solo si todos verdes, 3 en
  otro caso.
- `extras_qmp.py`: cliente QMP mínimo (handshake, `screendump`, `send-key`,
  `quit`) sobre socket unix privado; `qemu`/`matriz` añaden `-qmp` cuando el
  caso pide capturas o navegación.
- `extras_veredicto.py`: veredicto por título de menú + TODAS las etiquetas
  en el serial sin escapes ANSI; rescue/PXE/panic → 1; evidencia insuficiente
  → 3. `qemu` conserva la semántica de `--marca`.
- Menú Probar: opción 6) matriz. Tests: `test_qmp` (servidor QMP falso),
  `test_veredicto` (escapes, títulos incompletos, negativos), `test_matriz`
  (agregación, fuente alterada, QMP ausente, ids duplicados) y `MatrizReal`
  opt-in con `FORGE_QEMU=1` (Alpine armv7 real hasta GRUB vía matriz).

## [0.7.1] - 2026-12-18
### Añadido (herramientas ARM/lz4/xorriso/mtools ya instaladas en el host)
- `qemu --arch arm|aarch64`: `-machine virt` + UEFI AAVMF (VARS copiado a
  directorio privado; /usr/share intacto) y CD/disco por virtio-scsi.
  Arranque real verificado: Alpine standard armv7 hasta GRUB y `Booting`.
- `expandir` soporta marcos lz4 (mágico 04 22 4D 18) vía binario `lz4`.
### Arreglado
- `--uefi` en x86 usaba `-drive if=pflash,format=ro` (sintaxis inválida) y
  no conocía el nombre Debian `OVMF_CODE_4M.fd`: ahora CODE readonly=on +
  copia privada de VARS, con candidatos por arquitectura.
- Imagen ausente devolvía rc 3 (evidencia incompleta); es rc 2 (uso).
- Tests: argv ARM (virt/pflash/scsi-cd/scsi-hd/snapshot), kernel+arm
  bloqueado, lz4 sintético con el CLI real, arranque ARM real opt-in.

## [0.7.0] - 2026-12-18
### Añadido (flujos multiboot pedidos: SD/USB/discos con ISOs reales)
- `expandir`: descompresión en streaming de `.gz`/`.xz`/`.zip` con detección
  por mágicos (nunca por extensión), temporal+fsync+rename, rechazo de salida
  existente, verificación de mágicos del resultado y SHA-256. En zips con
  varios miembros arrancables hay que nombrar `--miembro`. rc 1 = descomprimido
  pero no reconocible (el fichero se conserva). Probado contra el corpus real
  (piCore .gz → MBR verificado).
- `agregar`: flujo tipo YUMi — copia la ISO (autodescomprimiendo orígenes
  comprimidos) a `/ISO/<id>.iso` de la partición de arranque del medio y
  registra la entrada GRUB loopback idempotente (`iso-scan/filename`), con
  kernel detectado en la ISO y override `--linux/--initrd/--cmdline`. Root +
  frase exacta; bloque `# forge-media:id=<id>` reemplazable. Probado en metal:
  medio FAT32 con grub.cfg + dCore real (SHA-256 de la copia verificado,
  `grub-script-check` OK, entrada original conservada).
- `qemu`: arranque de la imagen en QEMU con veredicto desde el serial
  (0 verificado / 1 fallo demostrado / 3 sin evidencia). `cd` y `disco` nunca
  escriben la fuente (`-cdrom`, `snapshot=on`). `kernel` extrae vmlinuz+initrd
  de la ISO — el initrd lo dicta su isolinux/syslinux, no se adivina — y
  arranca con `console=ttyS0`, única evidencia serial real con ISOs sin
  consola serial. Arranque real verificado: dCore-stretch64 hasta
  `root login on tty1`.
- Menús: Rescate gana «expandir»; Arranque gana «agregar ISO al menú
  multiboot»; Probar (QEMU) gana «arrancar imagen en QEMU». `qemu` deja de ser
  modo pendiente; `--help` refleja los modos vivos reales.
- Tests: `test_multiboot.py` (15) y `test_qemu.py` (10, con integración real
  opt-in `FORGE_QEMU=1` contra el corpus). Suite 264/264 (22 skips).

## [0.6.1] - 2026-12-18
### Arreglado (revisión Codex del renombrado)
- El título interactivo del menú seguía diciendo «Forja SD» en los dos
  catálogos; pasa a «Forge Media» (literal y catálogos es/en, tests del título
  actualizados).
- READMEs: el estado del proyecto distinguía ya el hito funcional (M4/0.5.0)
  de la versión publicada (renombrado 0.6.0); añadida nota de identificadores
  heredados (`forja-extlinux/`, `FORJAP01`, IDs de perfil ISO) como contratos
  de estabilidad. NOTICE describe ahora el alcance completo (SD, USB y discos).
- `test_f3.py` documenta su limitación: el baseline M1 corre con los catálogos
  actuales, así que garantiza identidad del script, no del catálogo histórico.

## [0.6.0] - 2026-12-18
### Cambiado
- El proyecto pasa a llamarse **forge-media** (repo
  github.com/nachobh/forge-media, carpeta `~/forge-media`): trabaja igual con
  tarjetas SD que con pendrives y discos duros, y «sd» se había quedado corto.
  El script pasa de `forja_sd.sh` a `forge_media.sh` y las variables de
  entorno `FORJA_*` a `FORGE_*` (mapeo mecánico; comportamiento ES idéntico,
  verificado byte a byte contra el baseline M1). Preferencia de idioma ahora
  en `~/.config/forge-media/idioma`.
- `README.md` pasa a ser la versión inglesa (la que muestra GitHub por
  defecto) y el español vive en `README_es.md`, con el conmutador
  `[Español](README_es.md) · [English](README.md)` en ambos.

## [0.5.0] - 2026-12-18

### Añadido
- M4: `instalar` (GRUB BIOS/GPT dual, Syslinux FAT, Extlinux EXT), `menus`
  y `iso`, con acceso desde Arranque y Probar, planes por defecto y guías ES/EN.
- Cargadores sobre copia privada de una imagen regular autorizada, loop
  comprobado por inode, verificación de archivos y rangos exteriores, y ESP
  extraíble sin tocar NVRAM. MBR opcional de Syslinux/Extlinux solo sobre DOS
  vacío con primaria activa; módulos BIOS contrastados con paquete de igual versión.
- Listado y edición idempotente por ID del subconjunto GRUB y Syslinux/Extlinux,
  avisos de referencias rotas, diff y copia anterior, publicación por rename
  atómico y control de cambios concurrentes.
- ISO/ZIP: extracción acotada sin enlaces o traversal; árbol a ISO BIOS+UEFI,
  tabla El Torito y autoentrada `loopback`/`configfile` para el perfil sintético
  conocido. Las ISO desconocidas solo se registran en el inventario.
- Banco de cargadores opt-in con loops propios y prueba El Torito real con
  `grub-mkrescue`, `xorriso` y renderizado de etiquetas internas en QEMU BIOS.

### Límites
- Instalación nueva sobre imágenes de confianza de 512 bytes por sector;
  sin grabación física, perfiles certificados de distribuciones ni Secure Boot.
- Menús complejos fuera del subconjunto se rechazan; el banco de ISO no
  certifica arranque de Linux. Menú raíz y ayuda breve ES sin cambios.

## [0.4.0] - 2026-12-18

### Añadido
- M3: `disenar`, `formatear`, `imagen`, alias `importar` y `vbr`; menú
  Particiones con planes por defecto y guías ES/EN. Ayuda breve y menú raíz
  españoles conservados byte a byte frente a 0.3.0.
- Exportación sfdisk DOS/GPT, EBR con lógicas desde 5, solapes concretos,
  contención y límites, CRC de ambas cabeceras/arrays GPT y reservas;
  inspección híbrida con espejos y divergencias. Geometría lógica 512/4096,
  sector físico explícito para imágenes o leído por sysfs para bloques.
- Formateo FAT32, EXT2/EXT4 en copia privada acotada; mkfs.fat con ocultos
  coherentes o mkfs.ext4 (`-t ext2`), fsck RO, blkid y validación nativa.
  Reinserción por FD estable y SHA-256 del rango, prefijo exterior y sufijo.
- Extracción dd con tamaño/hash, importación por partición raw o por tabla
  origen (LBA 63 o alineada a MiB), rechazo de desbordamiento y BPB incompatible.
  Las fuentes menores conservan la cola existente del destino. Reubicación FAT
  optativa con `--ajustar-bpb --preimagen`: solo ocultos, sin modificar origen.
- VBR FAT con preimagen SHA-256 obligatoria, BPB/salto/firma válidos,
  diff acotado a OEM/totales/ocultos y copia FAT32 coherente. Perfiles
  win311/win95 cambian OEM; no inventan salto ni instalan código DOS.
- Consentimiento TTY y VACIO/RESPALDO en destructivos, autorización separada
  de origen/destino; mutaciones solo sobre imágenes regulares sin enlaces,
  hardlinks ni loops asociados. Sin escrituras M3 a metal.
- Tests unitarios aislados y dobles mkfs/blkid/TTY; banco opt-in con loops
  nuevos en namespace privado, DOS/GPT reales de 64 MiB, FAT32+EXT2 ampliado,
  reducción/ampliación ext4 con UUID/arranque conservados y centinela exterior.
- Nueve mensajes bilingües con respaldos ES idénticos y humo EN de modos/menú.

### Límites
- Híbridos solo se inspeccionan: no se emite un script que pierda sus espejos.
  Creación híbrida y publicación en metal siguen fuera del alcance seguro.
- La reinserción no es atómica ante pérdida de energía; no promete rollback.
  El redimensionado ext4 se verifica en banco, no añade un modo CLI de resize.

## [0.3.0] - 2026-12-18

### Añadido
- M2: `medir` y `recortar` por CLI y menú Capacidad, conservando el menú raíz
  y la ayuda breve ES. Planes traducidos y JSON `schema: 1` independiente del idioma.
- F3 probe destructivo con frase TTY y segunda declaración VACIO/RESPALDO,
  bloque entero desmontado, descriptor exclusivo fijado e identidad por fase.
  Normalización de unidades y bloques exactos; MB/GB de F3 son binarios.
- Corroboración secuencial de memoria acotada: nonce/LBA/hash por sector,
  pasada completa antes de lectura fría, vaciado de caché y reapertura;
  inferencia de alias y revalidación del prefijo/frontera con nueva semilla.
  Sano → 0; descarte/alias estable → 1; EIO ambiguo/desacuerdo → 3 sin prefijo.
- F3 write/read sobre volumen desechable ya montado por el usuario, sin root,
  sin formatear ni sobrescribir archivos existentes; aviso del riesgo de alias,
  doble consentimiento y directorio privado de prueba conservado. El resultado
  solo certifica espacio libre, nunca un prefijo del dispositivo.
- Sin F3 → 2 con paquete f3 sugerido y degradación explícita a superficie RO,
  que no demuestra capacidad real. No se instala nada ni se cambia de motor.
- Recorte M2 exclusivamente `--dry-run --informe`: informe regular acotado y
  vinculado a identidad, margen entero en MiB, redondeo hacia abajo y extremo
  exclusivo. Rechazo de GPT sobre falsos y de colisiones primarias/secundarias;
  reservas GPT sana exacta y límite MBR. Ninguna escritura de tabla ni en cola falsa.
- Tests de capacidad, F3 y recorte; banco opt-in con loop propio de 64 MiB,
  descarte/alias desde 16 MiB, EIO irregular, plan hasta 15 MiB y teardown;
  integración adicional F3 real y volumen ext4 sintético sin privilegios.
- Guías ES/EN y 12 mensajes bilingües con respaldo duro comprobado.

### Corregido
- Revalidación destructiva de loops: después de escribir, el mtime del backing
  cambia legítimamente; se mantienen device/inode/tamaño/diskseq y se captura
  la huella final para el informe. Antes de escribir se exige la huella completa.
- Informes de recorte: rechazo de enlaces, alias al origen, FIFO/no regulares y
  lectura limitada a 1 MiB, también frente a sustitución entre metadatos y apertura.

### Verificación
- Bash, catálogos (61 claves), py_compile y diff --check aprobados.
- Discover: 119 tests, 109 aprobados y diez integraciones omitidas sin opt-in.
- FORJA_LOOP=1 con root: siete pruebas M2 aprobadas, sin skips; F3 9.0 real desde
  paquete extraído en scratch, sin instalar. Sano/64 MiB → 0, descarte/alias de
  16 MiB → 1 y recorte de 15 MiB, EIO → 3. F3 write/read real EN aprobado.
- Regresión M1 de loops: clon y teardown aprobados; extracción FAT real sigue
  omitida por falta de mtools (dobles/verificación nativa aprobados).
- Diff automático de menú raíz/prompts y --help ES contra 548ba89 sin cambios;
  humo EN real, cancelación, ausencia de F3 y salida desconocida aprobados.
- Pospuesto por alcance M2: aplicar recorte/tabla en metal (M3), fallback Python
  autónomo sin F3 y despliegue en placas. Ningún medio físico utilizado.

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
