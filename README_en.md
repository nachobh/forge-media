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

Milestone M1: `analizar`, `superficie`, `checksum`, `clonar`, and `fat32`, plus
tool inventory, i18n and the safety barrier. New leaves live under Diagnostics
(analyze/surface/checksum) and Rescue (clone/FAT32), as specified by the plan;
Capacity remains pending. The short M0 help is preserved unchanged.
Next milestones: real capacity, partitions, bootloaders, QEMU and verified writes.

## Analysis and rescue (M1)

```bash
./forja_sd.sh --tipo analizar --imagen original.img --json
./forja_sd.sh --tipo superficie --imagen original.img
./forja_sd.sh --tipo checksum --imagen original.img --bytes 1048576
./forja_sd.sh --tipo checksum --imagen original.img --esperar SHA256_HASH
./forja_sd.sh --tipo clonar --imagen original.img --salida clone.img --mapa rescue.map
./forja_sd.sh --tipo fat32 --imagen fat-volume.img --salida files
./forja_sd.sh --lang en --dry-run --tipo analizar --imagen original.img
```

The original is never mounted or repaired. Without `--salida`, `fat32` verifies
and lists file hashes; `--offset BYTES` selects a volume inside an image. It
checks BPB, backup boot sector, FSInfo, both FATs, allocation chains, directories
and long filenames. Extraction requires `mcopy` (mtools); divergent FAT copies
are rejected. Output directories must be new. Unsafe names are rejected;
broken chains are not recovered and no generic DWIN repair is attempted.

`clonar` requires GNU ddrescue and ddrescuelog (gddrescue). It creates a private
image, map and `MAP.identity.json`; keep all three and reuse the same arguments
to resume. A partial map never certifies a clone, even if its size is correct.
It runs a no-scrape pass and, if coverage remains incomplete, a second pass with
`-r3`; acceptance requires complete coverage and matching SHA-256 hashes. If the
source cannot be reread, the result is 3, not an invented hash. External maps
without the job identity are not imported.

Surface reads use chunks of up to 1 MiB and stop at the first failure: EIO is a
proven negative (1); short reads or other errors are inconclusive (3). A healthy
scan does not prove real capacity or durability.

JSON carries `schema: 1` and language-independent technical keys. `analizar`
includes size/logical sector, DOS/EBR/GPT/hybrid tables, primary/backup CRCs,
signatures, provenance, external output and discrepancies. Images default to
512-byte logical sectors; use `--sector 4096` for 4Kn. Without optional utilities,
the stdlib parser still works; lsblk only queries the explicit block target,
using modern JSON or legacy `-P`. Reading real block devices requires the exact
phrase in a TTY, a stable identity and occupancy checks before and after each
phase. Nothing writes to physical media. JSON codes and reasons are not
translated; interfaces are.

## Isolated tests

```bash
bash -n forja_sd.sh
python3 i18n.py --comprobar
python3 -m unittest discover -v
sudo env FORJA_LOOP=1 python3 -m unittest -v test_loop_rescate
```

Normal tests use 64 MiB sparse files, isolated HOME/XDG and command doubles,
never global inventory or real devices. Opt-in integration requires root, a
private mount namespace, util-linux and gddrescue; real extraction also requires
mtools. It only creates new loops backed by its own images, verifies backing
inodes and releases its resources even on exceptions. A skipped integration is
not a passed verification.

## License

Apache License 2.0 — see [LICENSE](LICENSE) and [NOTICE](NOTICE).
