# forja-sd — forjador de tarjetas SD/USB multiboot

[Español](README.md) · [English](README_en.md)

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
git clone https://github.com/nachobh/forja-sd.git
cd forja-sd
./forja_sd.sh --version
```

## Uso rápido

```bash
./forja_sd.sh                       # menú guiado
./forja_sd.sh --tipo herramientas   # qué tengo y qué me falta
./forja_sd.sh --lang en             # English
./forja_sd.sh --dry-run --tipo herramientas   # plan sin tocar nada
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

Español por defecto; inglés con `--lang en`, `FORJA_LANG=en` o la preferencia
en `~/.config/forja-sd/idioma`. Precedencia: `--lang` > `FORJA_LANG` >
preferencia > es. Para colaborar con traducciones: localiza la clave en
`i18n/es.json`, respeta los campos `{como_estos}`, añade la entrada gemela en
`i18n/en.json` y verifica con `python3 i18n.py --comprobar` y
`python3 -m unittest test_i18n`.

## Estado del proyecto

Hito M1: `analizar`, `superficie`, `checksum`, `clonar` y `fat32`, además de
herramientas, i18n y barrera de seguridad. Las hojas se encuentran en
Diagnóstico (analizar/superficie/checksum) y Rescate (clonar/FAT32), según el
plan; Capacidad sigue pendiente. La ayuda breve de M0 se conserva sin cambios.
Siguientes hitos: medir capacidad real, particiones, cargadores, QEMU y grabado.

## Análisis y rescate (M1)

```bash
./forja_sd.sh --tipo analizar --imagen original.img --json
./forja_sd.sh --tipo superficie --imagen original.img
./forja_sd.sh --tipo checksum --imagen original.img --bytes 1048576
./forja_sd.sh --tipo checksum --imagen original.img --esperar HASH_SHA256
./forja_sd.sh --tipo clonar --imagen original.img --salida copia.img --mapa rescate.map
./forja_sd.sh --tipo fat32 --imagen volumen-fat.img --salida archivos
./forja_sd.sh --lang en --dry-run --tipo analizar --imagen original.img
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

## Pruebas aisladas

```bash
bash -n forja_sd.sh
python3 i18n.py --comprobar
python3 -m unittest discover -v
sudo env FORJA_LOOP=1 python3 -m unittest -v test_loop_rescate
```

Las pruebas normales usan sparse de 64 MiB, HOME/XDG aislados y dobles, nunca
inventario global ni dispositivos reales. La integración opt-in exige root,
namespace privado de montaje, util-linux y gddrescue; la extracción real exige
además mtools. Solo crea loops nuevos sobre imágenes propias, comprueba backing
por inode y libera sus recursos incluso con excepción. Una integración omitida
no equivale a una verificación aprobada.

## Licencia

Apache License 2.0 — ver [LICENSE](LICENSE) y [NOTICE](NOTICE).
