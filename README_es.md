# forge-media — forjador de medios multiboot (SD, USB y discos duros)

[Español](README_es.md) · [English](README.md)

Forja y repara medios de arranque (SD, USB, imágenes) sin perder datos:
diagnóstico, rescate, capacidad real, particiones, arranque BIOS/EFI,
ensayo en QEMU y grabado verificado. Diseñado para x86-64 y placas ARM
(Armbian), y para durar: funciona sin NetworkManager, sin root y en consolas
seriales de 80 columnas.

## Por qué existe

Las tarjetas «de 8 GB» que rinden 1,4 GB, los pendrives que se desconectan
bajo carga, los arranques que sólo fallan en la placa concreta… Este proyecto
nace de casos reales y responde con evidencia: cada modo termina con un
objetivo **verificado** (o dice honestamente que no lo sabe).

## Requisitos

- Linux x86-64 o ARM (placas Armbian incluidas).
- Bash y Python 3 stdlib. Todo lo demás es opcional: la herramienta detecta
  qué hay instalado y degrada con gracia (modo `herramientas`).

## Instalación

```bash
git clone https://github.com/nachobh/forge-media.git
cd forge-media
./forge_media.sh --version
```

## Uso rápido

```bash
./forge_media.sh                       # menú guiado
./forge_media.sh --tipo herramientas   # qué tengo y qué me falta
./forge_media.sh --lang en             # English
./forge_media.sh --dry-run --tipo herramientas   # plan sin tocar nada
```

## Seguridad primero

- Sin destino explícito (`--imagen` o `--dispositivo`) no se actúa: nada de
  «el primer disco que encuentre».
- Los enlaces simbólicos y los ficheros no regulares se rechazan.
- Un dispositivo montado u ocupado no se toca (se comprueba por major:minor).
- Las operaciones destructivas exigen escribir una frase exacta con la
  acción, el nombre y el tamaño. Ni `--yes` ni ser root la sustituyen.
- `--dry-run` imprime el plan (`Plan: …`) y no ejecuta nada.

## Códigos de salida

| Código | Significado |
|---|---|
| 0 | objetivo verificado |
| 1 | negativo demostrado |
| 2 | uso incorrecto o bloqueo de seguridad |
| 3 | inconcluyente (no se puede afirmar nada) |

## Idiomas

Español por defecto; inglés con `--lang en`, `FORGE_LANG=en` o la preferencia
en `~/.config/forge-media/idioma`. Precedencia: `--lang` > `FORGE_LANG` >
preferencia > es. Para colaborar con traducciones: localiza la clave en
`i18n/es.json`, respeta los campos `{como_estos}`, añade la entrada gemela en
`i18n/en.json` y verifica con `python3 i18n.py --comprobar` y
`python3 -m unittest test_i18n`.

## Estado del proyecto

Hitos M4–M6 completados (0.9.0): cargadores, menús y perfiles ISO sobre
imágenes y archivos; el renombrado a forge-media (0.6.0, SD, USB y discos
duros); los flujos multiboot `expandir`, `agregar` y `qemu` (0.7.0); la matriz
de evidencia QEMU con capturas QMP y motor de veredictos (0.8.0); y la
publicación controlada `grabar`, que solo escribe una imagen cuyo propio
informe de arranque fue aprobado y verifica la escritura releyéndola (0.9.0).
M1–M3 siguen disponibles; `recortar` sigue produciendo
planes, sin publicar en metal.
La ayuda breve heredada se conserva para mantener la interfaz ES existente;
los modos M4 tienen su propio `--help`. Siguiente: probar en hardware x86_64 real.
Identificadores heredados que sobreviven al renombrado a propósito (son
contratos de estabilidad, no descuidos): el directorio instalado
`forja-extlinux/`, la firma de imagen `FORJAP01` y los IDs de perfil ISO siguen
valiendo para medios forjados antes del renombrado.

## Análisis y rescate (M1)

```bash
./forge_media.sh --tipo analizar --imagen original.img --json
./forge_media.sh --tipo superficie --imagen original.img
./forge_media.sh --tipo checksum --imagen original.img --bytes 1048576
./forge_media.sh --tipo checksum --imagen original.img --esperar HASH_SHA256
./forge_media.sh --tipo clonar --imagen original.img --salida copia.img --mapa rescate.map
./forge_media.sh --tipo fat32 --imagen volumen-fat.img --salida archivos
./forge_media.sh --lang en --dry-run --tipo analizar --imagen original.img
```

No se monta ni repara el original. `fat32` sin `--salida` verifica y enumera
hashes; `--offset BYTES` selecciona un volumen dentro de una imagen. Comprueba
BPB, arranque de respaldo, FSInfo, ambas FAT, cadenas, directorios y LFN.
La extracción requiere `mcopy` (paquete mtools); FAT divergentes se rechazan.
Los directorios de salida deben ser nuevos. Los nombres peligrosos se rechazan;
no se intentan recuperar cadenas rotas ni se aplica una reparación DWIN genérica.

`clonar` requiere GNU ddrescue y ddrescuelog (gddrescue). Crea una imagen, mapa y
`MAPA.identity.json` privados; conserva los tres para reanudar con los mismos
argumentos. Un mapa parcial nunca certifica el clon, aunque su tamaño coincida.
Hace una pasada sin raspado y, si falta cobertura, otra con `-r3`; solo acepta
cobertura completa y SHA-256 idéntico. Si no puede releer el origen devuelve 3,
no inventa un hash. No importa mapas externos sin identidad del trabajo.

La superficie se lee por tramos de hasta 1 MiB y se detiene al primer fallo:
EIO es negativo demostrado (1), lectura corta u otro error es inconcluyente (3).
Un barrido sano no demuestra capacidad real ni durabilidad.

El JSON lleva `schema: 1` y claves técnicas independientes del idioma.
`analizar` incluye tamaño/sector lógico, DOS/EBR/GPT/híbrido, CRC primario y
secundario, firmas, procedencia, salidas externas y discrepancias. Las imágenes
usan sector lógico 512 por defecto; `--sector 4096` permite geometría 4Kn.
Sin utilidades opcionales sigue el parser stdlib; lsblk solo se consulta para
el destino de bloque explícito, con JSON moderno o fallback legacy `-P`.
Para leer bloques reales se exige frase exacta en TTY, identidad estable y
comprobación de ocupación antes y después de cada fase. No se escribe en metal.
Los códigos y razones JSON no se traducen; las interfaces sí.

## Capacidad real y recorte seguro (M2)

```bash
# Solo metadatos/plan; sustituye RUTA por el bloque entero elegido explícitamente.
./forge_media.sh --tipo medir --dispositivo RUTA --dry-run
# Destructivo: en TTY, frase MEDIR nombre bytes y VACIO o RESPALDO.
./forge_media.sh --tipo medir --dispositivo RUTA --json > medida.json
# Como usuario sin privilegios, volumen desechable ya montado por ti:
./forge_media.sh --tipo medir --volumen /media/usuario/PRUEBA --json
./forge_media.sh --tipo recortar --dispositivo RUTA --informe medida.json --margen-mib 1 --tabla mbr --dry-run
```

Nunca pruebes escribiendo sobre el único original: rescata antes. `f3probe
--destructive` se ejecuta con descriptor exclusivo e identidad revalidada.
Su tamaño se interpreta por bloques exactos y unidad, no por el rc externo
ni por decimales redondeados. F3 8/9 etiqueta potencias de 1024 como MB/GB.
Después se corrobora con patrón por sector (nonce, LBA y hash), pasada completa
antes de leer, fsync, vaciado de caché y reapertura; nueva semilla para verificar
el prefijo y sus bordes. Esto puede tardar mucho más que f3probe solo.
Descarte estable o alias módulo N → falso/1; sano → 0; EIO disperso, salida F3
desconocida, caché no verificable o desacuerdo → inconcluyente/3 sin prefijo.

`--volumen` no formatea ni sobrescribe archivos existentes: `f3write` llena
el espacio libre en un directorio privado nuevo y después `f3read` verifica.
El medio falso sí puede aliasar sobre datos previos: exige también declaración
VACIO/RESPALDO. No monta ni desmonta nada, rechaza volúmenes del sistema, exige
usuario sin privilegios y conserva los archivos de prueba (ruta en el informe).
Solo prueba espacio libre; ni su éxito ni sus errores determinan un prefijo
contiguo del dispositivo y no permiten recorte. `medir --imagen` solo admite
plan: f3probe real exige un bloque entero desmontado.

Sin F3, ejecución → 2 con paquete `f3` sugerido. No se instala nada ni se cambia
a otro motor silenciosamente. Degradación explícita: `--tipo superficie` con
el mismo destino para lectura RO; no demuestra capacidad real. El motor Python
corrobora F3, pero no se ofrece como fallback autónomo en M2.

`recortar` exige `--dry-run` e informe JSON original vinculado a ruta, identidad,
sector y tamaño actuales. Solo lee ese informe acotado, no el contenido del
medio. Extremo exclusivo = prefijo verificado menos `--margen-mib` (entero,
defecto 1), redondeado hacia abajo a MiB. No cambia firmware, no borra firmas,
no hace discard y nunca propone escrituras en la cola falsa. La tabla propuesta
es nueva, no una reducción in situ del FS existente: rescatar/recrear viene antes.
GPT se rechaza sobre falsos y siempre que cabeceras/arrays primario o secundario
colisionen con el límite. Solo se admite GPT sana de tamaño exacto y margen 0,
con ambas reservas; MBR también respeta su límite de direccionamiento.
Medios fraudulentos nunca son recomendables para datos únicos.

JSON estable `schema: 1`: `verdict` (`healthy`, `counterfeit`, `inconclusive`),
`rc`, `scope` (`device`, `free_space`), `advertised_bytes`, `measured_bytes`,
`verified_prefix_bytes`, `mechanism` (`discard`, `alias`, null). El plan incluye
`safe_end_bytes`, extremos de partición exclusivos, `plan_only: true` y `writes: []`.
Un plan válido devuelve 0, no certifica ejecución. `--json --dry-run` emite JSON
sin prefijo textual; sin JSON el plan se traduce.

## Tablas, formatos e imágenes (M3)

```bash
./forge_media.sh --tipo disenar --imagen trabajo.img
./forge_media.sh --tipo disenar --imagen trabajo.img --json
./forge_media.sh --tipo disenar --imagen disco-4kn.img --sector 4096 --json
./forge_media.sh --tipo formatear --imagen trabajo.img --particion 1 --formato fat32 --dry-run
./forge_media.sh --tipo formatear --imagen trabajo.img --desde 1048576 --bytes 67108864 --formato ext4
./forge_media.sh --tipo imagen --imagen trabajo.img --extraer 1 --salida particion.img
./forge_media.sh --tipo imagen --imagen trabajo.img --importar 1 particion.img
./forge_media.sh --tipo imagen --imagen trabajo.img --importar 1 origen.img --origen-particion 2
./forge_media.sh --tipo vbr leer --imagen trabajo.img --particion 1 --json
./forge_media.sh --tipo vbr leer --imagen trabajo.img --particion 1 --salida vbr.bin
./forge_media.sh --tipo vbr escribir --imagen trabajo.img --particion 1 --preimagen SHA256_VBR --ocultos 63 --totales 32768 --perfil win311
```

Particiones del menú ofrece diseñar, formatear, importar y lectura VBR; propone
plan por defecto. Toda lectura M3 de contenido exige frase en TTY; formatear,
importar y VBR escrito añaden VACIO/RESPALDO. La frase de formateo es exactamente
`FORMATEAR nombre bytes` (tamaño completo de la imagen). No hay bypass por JSON,
pipes ni root. Origen y destino de importación se autorizan por separado.

`disenar` lee DOS con EBR/lógicas numeradas desde 5, GPT con ambas cabeceras/arrays
y CRC, o híbrido con comparación de espejos. Emite guion sfdisk declarativo para
DOS/GPT válidos; JSON `schema: 1` incluye rangos concretos de solapes y culpables.
Tabla inconsistente → 1; I/O/lectura corta → 3. No aplica tablas. Híbridos son
experimentales y solo de inspección: no se emite un guion que pierda sus espejos.
Para imágenes el sector físico es desconocido (`null`); `--sector-fisico 4096`
puede declarar geometría 512e, sin cambiar la unidad LBA lógica. Para bloque
explícito, `disenar --dispositivo RUTA` usa geometría sysfs y la barrera M1.

Las mutaciones M3 solo admiten imágenes regulares sin enlaces ni hardlinks y no
asociadas a loops. Nunca mkfs/importación/parche VBR sobre metal. Se prepara el
rango en copia privada 0700, se ejecutan mkfs.fat o mkfs.ext4 (`-t ext2` para EXT2),
fsck en lectura y blkid; se reinsertan bytes por descriptor fijado. SHA-256 antes
y después protege prefijo exterior (tabla) y sufijo, y verifica el rango escrito.
Una interrupción durante reinserción no promete rollback ni atomicidad eléctrica:
conserva siempre respaldo externo. FAT32 necesita tamaño suficiente para FAT32
real, no solo etiqueta BPB; los sectores ocultos deben concordar con el inicio.

La extracción usa dd acotado y comprueba tamaño/hash. La importación rechaza
fuentes mayores que la partición; si es menor conserva la cola de la partición.
`--origen-particion N` obtiene inicio y longitud de la tabla origen, tanto LBA 63
como alineación 1 MiB: jamás supone `skip=63`. FAT con BPB/ocultos incompatibles
se bloquea. Para reubicar de LBA 63 a 2048, añadir explícitamente `--ajustar-bpb
--preimagen SHA256_VBR_ORIGEN`: cambia solo los ocultos en la copia privada,
conserva el origen y valida también el respaldo FAT32; nunca ajusta en silencio.

VBR requiere salto existente válido, BPB coherente y 55 AA. `--preimagen` es el
SHA-256 del sector lógico, no de toda la partición. Solo permite diferencias en
OEM [3,11), totales [19,21)/[32,36) y ocultos [28,32); actualiza respaldo FAT32
si es idéntico. Los perfiles win311/win95 cambian OEM a MSDOS5.0/MSWIN4.0, NO
instalan código DOS ni prueban arranque. No inventa salto ni firma ausentes, no
hereda `sudo -S` ni reparación fsck automática de scripts históricos.

## Arranque, menús e ISO (M4)

```bash
./forge_media.sh --tipo instalar --imagen propio.raw --particion 1 --cargador grub-bios --dry-run
./forge_media.sh --tipo instalar --imagen dual.raw --particion 3 --esp 2 --cargador grub-dual --dry-run
./forge_media.sh --tipo menus --archivo grub.cfg --listar --imagen propio.raw --json
./forge_media.sh --tipo menus --archivo grub.cfg --id rescate --etiqueta 'Rescate' \
  --kernel '(hd0,msdos1)/vmlinuz' --initrd /initrd.img --append 'quiet' --dry-run
./forge_media.sh --tipo iso --arbol arbol --salida mini.iso
./forge_media.sh --tipo iso --inspeccionar mini.iso
./forge_media.sh --tipo iso --extraer mini.iso --salida extraida
./forge_media.sh --tipo iso --autoentrada ./iso --json
```

Arranque ofrece `instalar` y `menus`; Probar agrupa las operaciones ISO. Las
hojas proponen un plan por defecto. `instalar` solo acepta imágenes de confianza
con sectores lógicos de 512 bytes, sin loops asociados. La ejecución requiere
root, un namespace de montaje privado y la frase exacta `INSTALAR nombre bytes`
más `VACIO` o `RESPALDO`. Escribe primero en una copia de tamaño completo, monta
solo particiones del loop propio y verifica archivos y rangos ajenos antes de
reinsertar por descriptor. La reinserción no es atómica ante pérdida de energía.
No se instala sobre metal ni se modifica la NVRAM.

GRUB BIOS necesita 1 MiB hasta la primera partición DOS o una partición BIOS Boot
GPT de al menos 1 MiB. `grub-dual` añade una ESP FAT independiente y escribe
`EFI/BOOT/BOOTX64.EFI` en modo extraíble, sin Secure Boot certificado. En FAT usa
`--cargador syslinux` (requiere también `mtools`); en EXT, `--cargador extlinux`
(graba el cargador en `forja-extlinux/`). Ambos conservan el MBR por defecto para
encadenar desde otro cargador. `--mbr` solo puede ocupar un MBR DOS vacío con una
única primaria activa, preservando firma y tabla. `--modulo` acepta únicamente
copias idénticas a módulos BIOS del `syslinux-common` de la misma versión. Es una
instalación nueva: no sobrescribe directorios de cargador existentes ni crea
configuraciones de SO.

`menus` admite un subconjunto estricto de GRUB y Syslinux/Extlinux. Una edición
requiere un fichero existente, parseo, diff, frase `MENUS nombre bytes`, copia
anterior y renombrado atómico; repetir la misma edición no vuelve a escribir.
Para GRUB exige `grub-script-check`. `--imagen` es consultivo para las referencias
al disco de la imagen; las rotas se avisan con la referencia literal. Las
configuraciones complejas fuera del subconjunto se rechazan, no se reescriben.

`iso --arbol` exige `boot/grub/grub.cfg`, módulos GRUB BIOS/EFI, `grub-mkrescue`
y `xorriso`; se comprueban las dos entradas del catálogo antes de publicar.
`--extraer` lee ISO9660/Rock Ridge o ZIP por contenido, rechaza enlaces y rutas
inseguras y limita la extracción a 16 GiB en total y 4 GiB menos un byte por
fichero. Las salidas siempre son nuevas. `--autoentrada` solo genera un bloque
GRUB para el perfil sintético `forja-grub-demo-v1` (configuración exacta de
`PROFILE_CONFIG` en `extras_iso.py`), con la ISO colocada en `/iso` al arrancar.
Una ISO desconocida se inventaría y devuelve 3; no se confunde El Torito con el
arranque de Linux desde un fichero. No hay perfiles certificados de distribuciones.

## Flujos multiboot (0.7.0)

Tres flujos de usuario construidos sobre la maquinaria M1–M4:

- `expandir --origen ARCHIVO --salida ARCHIVO [--miembro NOMBRE]`:
  descompresión en streaming de imágenes `.gz`/`.xz`/`.zip` (detectadas por
  mágicos, nunca por extensión), temporal + fsync + rename, rechaza salidas
  existentes, verifica los mágicos del resultado (ISO9660/MBR/GPT/uImage) e
  imprime su SHA-256. Un zip con varios miembros arrancables exige
  `--miembro`. El código 1 significa «descomprimido pero no reconocible como
  imagen arrancable» (el fichero se conserva).
- `agregar --imagen MEDIO --iso ORIGEN [--id ID] [--titulo T]`: el flujo tipo
  YUMi. Copia la ISO (descomprimiendo orígenes comprimidos automáticamente) a
  `/ISO/<id>.iso` en la partición de arranque del medio y registra una entrada
  GRUB loopback idempotente (`iso-scan/filename`), con el kernel detectado
  dentro de la ISO y override por `--linux/--initrd/--cmdline`. Requiere root
  y la frase exacta de autorización; el bloque de entrada se marca con
  `# forge-media:id=<id>` y repetir el comando lo reemplaza en su sitio.
- `qemu --imagen ARCHIVO [--como auto|cd|disco|kernel] [--segundos N]
  [--marca REGEX]`: arranca la imagen en QEMU y emite veredicto desde el
  serial capturado: 0 arranque verificado (marca vista), 1 fallo de arranque
  demostrado, 3 sin evidencia en el plazo. `cd`/`disco` nunca escriben la
  fuente (`-cdrom` / `snapshot=on`). `kernel` extrae kernel e initrd de la ISO
  (el initrd lo dicta su propio isolinux/syslinux, no se adivina) y arranca
  con `console=ttyS0`: la única forma de obtener evidencia serial real con
  ISOs que no sacan consola al serial.
- `--arch arm|aarch64` arranca imágenes ARM: `-machine virt` con firmware UEFI
  (AAVMF; el VARS escribible es una copia privada, `/usr/share` nunca se
  toca) y el CD/disco conectado por virtio-scsi, la vía que los invitados ARM
  y sus initrd ven de verdad. Verificado contra una Alpine armv7 real hasta
  GRUB y arranque del kernel. Se arregló además `--uefi` en x86 (sintaxis
  pflash inválida; se sondea el nombre Debian `OVMF_CODE_4M.fd`).
- `expandir` también descomprime marcos lz4 (mágico `04 22 4D 18`) con el
  binario `lz4` cuando existe. Nota: las extensiones mienten — la
  `dsl-2024.rc7.lz4.iso` del corpus es en realidad una ISO cruda, y la
  detección por mágicos lo resuelve no haciendo nada.

## Matriz de evidencia y QMP (M5, 0.8.0)

- `matriz --casos ARCHIVO.json [--salida DIR]`: ejecuta casos declarados
  (imagen, papel, arquitectura, firmware, título/etiquetas de menú o marca) y
  emite `informe.json` con el serial, el SHA-256 de la fuente antes/después y
  capturas por caso. Una fuente alterada durante su prueba convierte el caso en
  inconcluyente pase lo que arranque; un caso ausente o bloqueado nunca cuenta
  como verde. rc global: 1 si algún caso es negativo, 0 solo si todos son
  verdes, 3 en otro caso.
- `extras_qmp.py`: cliente QMP mínimo (handshake, `screendump`, `send-key`,
  `quit`) sobre un socket unix privado; `qemu`/`matriz` añaden `-qmp` cuando el
  caso pide capturas o navegación por el menú.
- `extras_veredicto.py`: veredicto por título de menú + TODAS sus etiquetas
  encontradas en el serial sin escapes ANSI; pantallas de rescue/PXE/panic → 1;
  evidencia insuficiente → 3.

## Publicación controlada (M6, 0.9.0)

- `grabar --imagen ARCH --informe ARCH --destino DEV`: se niega a escribir sin
  un informe `qemu`/`matriz` aprobado de la MISMA imagen (SHA-256 idéntico;
  informe obsoleto o negativo = rc 2 sin escribir nada). Escribe el tamaño
  exacto con fsync y relee comparando SHA-256 (relectura que difiere = rc 1).
  Rechaza destinos más cortos que la imagen, destinos montados (comprobado
  justo antes de abrir, no solo al planificar), discos de destino cambiados a
  mitad (huella estable antes/después) y fuentes alteradas durante la escritura
  (rc 3). En bloque exige la frase `GRABAR <nombre> <bytes>` escrita en un TTY.
  INT/TERM/HUP dejan rc 3 sin residuos (escritura directa, sin temporales).
- El informe de `qemu` incluye ahora el `sha256` de la imagen, que es lo que
  permite a `grabar` aplicar la regla «informe de esta misma imagen».
- Menú Probar: opción 6) matriz, opción 7) grabar.

## Pruebas aisladas

```bash
bash -n forge_media.sh
python3 i18n.py --comprobar
python3 -m unittest discover -v
sudo env FORGE_LOOP=1 python3 -m unittest -v test_loop_rescate
sudo env FORGE_LOOP=1 python3 -m unittest -v test_loop_falsa
python3 -m unittest -v test_particiones test_imagen test_ext4 test_vbr test_hibrido
sudo env FORGE_LOOP=1 python3 -m unittest -v test_loop_tablas test_loop_ext4 test_loop_recorte
python3 -m unittest -v test_boot test_menus test_iso test_eltorito
# Dentro de una VM desechable con los cargadores y herramientas de FS:
sudo env FORGE_LOOP=1 python3 -m unittest -v test_loop_boot
```

Las pruebas normales usan sparse de 64 MiB, HOME/XDG aislados y dobles, nunca
inventario global ni dispositivos reales. La integración opt-in exige root,
namespace privado de montaje, util-linux y gddrescue; la extracción real exige
además mtools. Solo crea loops nuevos sobre imágenes propias, comprueba backing
por inode y libera sus recursos incluso con excepción. Una integración omitida
no equivale a una verificación aprobada.

`test_loop_falsa` prueba sano 64 MiB, descarte/alias de 16 MiB y EIO irregular,
con adaptador de E/S solo en tests; no usa `--sizelimit` para fingir fraude.
Comprueba recorte a 15 MiB y teardown ante excepción. Con F3 disponible también
prueba f3probe real y f3write/f3read real sobre ext4 sintético montado en namespace
privado, bajando privilegios para el modo volumen. Si se usa un paquete extraído
sin instalar, `FORGE_F3_TEST_DIR=/ruta/a/bin` selecciona sus binarios solo en tests;
producción no reconoce esa variable. Estas dos pruebas se omiten sin sus binarios.

## Licencia

Apache License 2.0 — ver [LICENSE](LICENSE) y [NOTICE](NOTICE).
