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

Milestone M2: `medir` and `recortar` under Capacity, alongside M1 diagnostics
and rescue. Truncation only produces plans; it neither writes tables nor
publishes to physical media. The inherited short help is preserved to keep
the existing Spanish interface; new arguments are documented below.
Next milestones: partitions, bootloaders, QEMU and verified writes.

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

## Real capacity and safe truncation (M2)

```bash
# Metadata/plan only; replace PATH with the explicitly selected whole block.
./forja_sd.sh --tipo medir --dispositivo PATH --dry-run
# Destructive: TTY, MEDIR name bytes phrase, then VACIO or RESPALDO.
./forja_sd.sh --tipo medir --dispositivo PATH --json > measurement.json
# As an unprivileged user, disposable volume already mounted by you:
./forja_sd.sh --tipo medir --volumen /media/user/TEST --json
./forja_sd.sh --tipo recortar --dispositivo PATH --informe measurement.json --margen-mib 1 --tabla mbr --dry-run
```

Never write-test the only original: rescue first. `f3probe --destructive` runs
against an exclusive descriptor with revalidated identity. Sizes come from
exact block counts and units, not external exit codes or rounded decimals.
F3 8/9 label powers of 1024 as MB/GB. Results are then corroborated with a
per-sector pattern (nonce, LBA and hash), a complete write pass before reading,
fsync, cache flushing and reopening; a fresh seed verifies the prefix and its
boundaries. This may take much longer than f3probe alone. Stable discarded tails
or modulo-N aliasing → counterfeit/1; healthy → 0; scattered EIO, unknown F3
output, unverified caches or disagreement → inconclusive/3 without a prefix.

`--volumen` does not format or overwrite existing files: `f3write` fills free
space in a new private directory, then `f3read` verifies it. Fake media may still
alias onto existing data, so VACIO/RESPALDO is required here too. It neither
mounts nor unmounts anything, rejects system volumes, requires an unprivileged
user and retains test files (their directory is reported). This only tests free
space: neither success nor failure establishes a contiguous device prefix or
allows truncation. `medir --imagen` supports plans only: actual f3probe execution
requires an unmounted whole block device.

Without F3, execution returns 2 and suggests package `f3`. Nothing is installed
and no engine is silently substituted. Explicit degradation: `--tipo superficie`
with the same target for read-only inspection; this cannot prove real capacity.
The Python engine corroborates F3, but is not a standalone M2 fallback.

`recortar` requires `--dry-run` and an original JSON report bound to the current
path, identity, sector size and advertised size. It only reads that bounded
report, never the medium contents. Exclusive end = verified prefix minus
`--margen-mib` (integer, default 1), rounded down to MiB. It does not change
firmware, erase signatures or discard blocks, and never proposes writes into
the fake tail. The proposed table is new, not an in-place filesystem shrink:
rescue/recreate first. GPT is rejected on counterfeit media and whenever the
primary or secondary headers/arrays collide with the limit. GPT is allowed only
for healthy exact-size media with margin 0 and both reservations; MBR also
respects its addressing limit. Never use fraudulent media for unique data.

Stable JSON `schema: 1`: `verdict` (`healthy`, `counterfeit`, `inconclusive`),
`rc`, `scope` (`device`, `free_space`), `advertised_bytes`, `measured_bytes`,
`verified_prefix_bytes`, `mechanism` (`discard`, `alias`, null). Plans include
`safe_end_bytes`, exclusive partition ends, `plan_only: true` and `writes: []`.
A valid plan returns 0, not proof of execution. `--json --dry-run` emits JSON
without a textual prefix; otherwise the plan is translated.

## Isolated tests

```bash
bash -n forja_sd.sh
python3 i18n.py --comprobar
python3 -m unittest discover -v
sudo env FORJA_LOOP=1 python3 -m unittest -v test_loop_rescate
sudo env FORJA_LOOP=1 python3 -m unittest -v test_loop_falsa
```

Normal tests use 64 MiB sparse files, isolated HOME/XDG and command doubles,
never global inventory or real devices. Opt-in integration requires root, a
private mount namespace, util-linux and gddrescue; real extraction also requires
mtools. It only creates new loops backed by its own images, verifies backing
inodes and releases its resources even on exceptions. A skipped integration is
not a passed verification.

`test_loop_falsa` tests healthy 64 MiB, discarded/aliased 16 MiB and irregular EIO
with a test-only I/O adapter, never `--sizelimit` as counterfeit simulation.
It checks a 15 MiB truncation plan and teardown on exceptions. With F3 available,
it also exercises real f3probe and real f3write/f3read on synthetic ext4 mounted
in a private namespace, dropping privileges for volume mode. For an extracted
package without installation, `FORJA_F3_TEST_DIR=/path/to/bin` selects its binaries
in tests only; production ignores that variable. These two tests skip when their
binaries are unavailable.

## License

Apache License 2.0 — see [LICENSE](LICENSE) and [NOTICE](NOTICE).
