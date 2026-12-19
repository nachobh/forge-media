# Integration plan: `guia-tarjetas-sd` → forge-media / Plan de integración: `guia-tarjetas-sd` → forge-media

Status: not implemented (this document is the spec).
Estado: sin implementar (este documento es el detalle a implementar).

## English

### What the guide is

`~/guia-tarjetas-sd/` is a hand-written, tool-agnostic Spanish guide (6 files,
~26 KB) for SD/USB operations on Linux: physical identification and backup,
ext4 resize order-of-operations, image sizing and flashing (dd / e2image /
Etcher / Flash from file), recovery of unreadable drives (ddrescue + map), and
two verified historical cases (Armbian 32 GB→4 GB, DWIN diagnostics). It
explains WHY each check exists — the layer forge-media automates but cannot
explain at runtime.

### Relationship to forge-media modes (complementary, not duplicate)

| Guide file | forge-media automation that covers the same ground |
|---|---|
| `01-identificacion-y-respaldo.md` | `analizar`, `superficie`, `checksum`, `clonar` (M1) |
| `02-redimensionar-ext4.md` | `recortar` plans (M2), `expandir` (0.7.0) |
| `03-imagenes-y-grabacion.md` | `imagen` (M3), `grabar` with report + re-read (M6) |
| `04-recuperacion-de-unidades.md` | `rescate` (ddrescue + map, M1) |
| `05-casos-verificados.md` | the test corpus and loop fixtures |

The guide stays valid when forge-media is absent (manual fallback, other
distros, Etcher-only users); forge-media stays tool-focused. Do NOT rewrite the
guide to advertise forge-media modes, and do not generate it from code.

### Implementation (phase 1 — docs only, no code)

1. Vendor the originals into `docs/guia-tarjetas-sd/es/` (byte-identical copy
   of the 6 files) and translate them into `docs/guia-tarjetas-sd/en/` with the
   SAME filenames (translated slugs, e.g. `01-identification-and-backup.md`).
2. Add a bilingual index `docs/guia-tarjetas-sd/README.md` (one table per
   language, cross-linked) mirroring the guide's "Si necesitas… / Abre" table.
3. Translation rules: commands, devices, byte counts and man7 links verbatim;
   prose only; keep tables' numeric values exact (`05-casos-verificados.md`
   values are historical evidence — never round or reword them).
4. Link from the main READMEs: a short "Documentation" section in `README.md`
   pointing at `docs/guia-tarjetas-sd/en/` and the equivalent in `README_es.md`
   pointing at `docs/guia-tarjetas-sd/es/`.
5. License: the guide is authored by the project owner; ship it under the
   project's Apache-2.0 and add one NOTICE line crediting it as vendored
   documentation.
6. `test_release.py`: add a parity check — both language trees must contain the
   same number of files and matching numeric tables are out of scope (a plain
   filename-count parity is enough).

### Implementation (phase 2 — optional UX)

- A read-only `guia` mode (`--tipo guia`) that lists the guide files for the
  active `--lang` and prints the index; touches no device, rc 0 always; menu
  entry under an informational group. i18n keys for the strings; `test_cli`
  asserts the mode is listed and `--dry-run` touches nothing.

## Español

### Qué es la guía

`~/guia-tarjetas-sd/` es una guía manual en español, agnóstica de herramientas
(6 ficheros, ~26 KB), sobre operaciones con SD/memorias USB en Linux:
identificación física y respaldo, orden de operaciones para redimensionar ext4,
tamaños de imagen y grabación (dd / e2image / Etcher / Flash from file),
recuperación de unidades ilegibles (ddrescue + mapa) y dos casos históricos
verificados (Armbian 32 GB→4 GB, diagnóstico DWIN). Explica POR QUÉ existe
cada comprobación — la capa que forge-media automatiza pero no puede explicar
en tiempo de ejecución.

### Relación con los modos de forge-media (complementaria, no duplicada)

| Fichero de la guía | Automatización de forge-media que cubre lo mismo |
|---|---|
| `01-identificacion-y-respaldo.md` | `analizar`, `superficie`, `checksum`, `clonar` (M1) |
| `02-redimensionar-ext4.md` | planes `recortar` (M2), `expandir` (0.7.0) |
| `03-imagenes-y-grabacion.md` | `imagen` (M3), `grabar` con informe + relectura (M6) |
| `04-recuperacion-de-unidades.md` | `rescate` (ddrescue + mapa, M1) |
| `05-casos-verificados.md` | el corpus de pruebas y los fixtures de loop |

La guía sigue siendo válida sin forge-media (fallback manual, otras distros,
usuarios de solo Etcher); forge-media sigue centrado en el tooling. NO reescribir
la guía para publicitar los modos de forge-media, ni generarla desde el código.

### Implementación (fase 1 — solo documentación, sin código)

1. Copiar los originales a `docs/guia-tarjetas-sd/es/` (copia idéntica byte a
   byte de los 6 ficheros) y traducirlos a `docs/guia-tarjetas-sd/en/` con los
   MISMOS nombres (slugs traducidos, p. ej. `01-identification-and-backup.md`).
2. Añadir un índice bilingüe `docs/guia-tarjetas-sd/README.md` (una tabla por
   idioma, cruzadas) calcado de la tabla «Si necesitas… / Abre» de la guía.
3. Reglas de traducción: comandos, dispositivos, conteos de bytes y enlaces a
   man7 literales; solo se traduce la prosa; los valores numéricos de las
   tablas se conservan exactos (los de `05-casos-verificados.md` son evidencia
   histórica — nunca redondearlos ni parafrasearlos).
4. Enlazar desde los README principales: una sección corta «Documentation» en
   `README.md` hacia `docs/guia-tarjetas-sd/en/` y su equivalente en
   `README_es.md` hacia `docs/guia-tarjetas-sd/es/`.
5. Licencia: la guía es autoría del dueño del proyecto; se publica bajo la
   Apache-2.0 del proyecto y se añade una línea en NOTICE como documentación
   vendida.
6. `test_release.py`: comprobación de paridad — ambos árboles de idioma deben
   contener el mismo número de ficheros (la paridad de tablas numéricas queda
   fuera de alcance; basta con contar nombres).

### Implementación (fase 2 — UX opcional)

- Un modo de solo lectura `guia` (`--tipo guia`) que lista los ficheros de la
  guía para el `--lang` activo e imprime el índice; no toca ningún dispositivo,
  rc 0 siempre; entrada de menú en un grupo informativo. Claves i18n para las
  cadenas; `test_cli` comprueba que el modo aparece y que `--dry-run` no toca
  nada.
