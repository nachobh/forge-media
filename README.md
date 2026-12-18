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

Hito M0 (esqueleto, i18n, inventario de herramientas y barrera de seguridad).
Siguientes hitos: analizar/clonar/medir (rescate y capacidad), diseñar e
instalar cargadores (particiones y arranque), matriz QEMU y grabado
verificado. El plan completo vive en el repositorio de documentación del
mantenedor.

## Licencia

Apache License 2.0 — ver [LICENSE](LICENSE) y [NOTICE](NOTICE).
