# forja-sd — multiboot SD/USB medium forge

[Español](README.md) · [English](README_en.md)

Forge and repair boot media (SD cards, USB sticks, images) without losing
data: diagnostics, rescue, real capacity, partitioning, BIOS/EFI boot, QEMU
dry-runs and verified writes. Built for x86-64 and ARM boards (Armbian), and
built to last: it works without NetworkManager, without root and on 80-column
serial consoles.

## Why it exists

"8 GB" cards that really hold 1.4 GB, flash drives that drop off under load,
boots that only fail on that one specific board… This project was born from
real cases and answers with evidence: every mode ends with a **verified**
goal (or honestly says it cannot tell).

## Requirements

- Linux x86-64 or ARM (Armbian boards included).
- Bash and Python 3 stdlib. Everything else is optional: the tool detects
  what is installed and degrades gracefully (`herramientas` mode).

## Install

```bash
git clone https://github.com/nachobh/forja-sd.git
cd forja-sd
./forja_sd.sh --version
```

## Quick start

```bash
./forja_sd.sh                       # guided menu
./forja_sd.sh --tipo herramientas   # what I have and what I'm missing
./forja_sd.sh --lang en             # English
./forja_sd.sh --dry-run --tipo herramientas   # a plan that touches nothing
```

## Safety first

- No explicit destination (`--imagen` or `--dispositivo`), no action: never
  "the first disk I find".
- Symlinks and non-regular files are rejected.
- A mounted or busy device is left alone (checked via major:minor).
- Destructive operations require typing an exact phrase with the action, the
  name and the size. Neither `--yes` nor root can substitute it.
- `--dry-run` prints the plan (`Plan: …`) and executes nothing.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | goal verified |
| 1 | proven negative |
| 2 | usage error or safety block |
| 3 | inconclusive (nothing can be claimed) |

## Languages

Spanish by default; English with `--lang en`, `FORJA_LANG=en` or the
preference file at `~/.config/forja-sd/idioma`. Precedence: `--lang` >
`FORJA_LANG` > preference > es. To contribute translations: locate the key in
`i18n/es.json`, keep the `{like_this}` fields, add the twin entry in
`i18n/en.json` and verify with `python3 i18n.py --comprobar` and
`python3 -m unittest test_i18n`.

## Project status

Milestone M0 (skeleton, i18n, tool inventory and safety barrier). Next
milestones: analyze/clone/measure (rescue and capacity), design and install
bootloaders (partitions and boot), QEMU matrix and verified writing. The full
plan lives in the maintainer's documentation repository.

## License

Apache License 2.0 — see [LICENSE](LICENSE) and [NOTICE](NOTICE).
