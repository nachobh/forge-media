# forge-media — multiboot media forge (SD cards, USB drives and hard disks)

[Español](README_es.md) · [English](README.md)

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
git clone https://github.com/nachobh/forge-media.git
cd forge-media
./forge_media.sh --version
```

## Quick start

```bash
./forge_media.sh                       # guided menu
./forge_media.sh --tipo herramientas   # what I have and what I'm missing
./forge_media.sh --lang en             # English
./forge_media.sh --dry-run --tipo herramientas   # a plan that touches nothing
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

Spanish by default; English with `--lang en`, `FORGE_LANG=en` or the
preference file at `~/.config/forge-media/idioma`. Precedence: `--lang` >
`FORGE_LANG` > preference > es. To contribute translations: locate the key in
`i18n/es.json`, keep the `{like_this}` fields, add the twin entry in
`i18n/en.json` and verify with `python3 i18n.py --comprobar` and
`python3 -m unittest test_i18n`.

## Project status

Milestones M4–M6 are complete (0.9.0): boot loaders, menus and ISO profiles on
images and files; the forge-media rename (0.6.0, SD, USB and hard disks); the
multiboot flows `expandir`, `agregar` and `qemu` (0.7.0); the QEMU evidence
matrix with QMP captures and a verdict engine (0.8.0); and controlled
publishing `grabar`, which only writes an image whose own boot report was
approved and verifies the write by re-reading it (0.9.0). M1–M3 remain
available; `recortar` still produces plans without publishing to
physical media. The inherited short help preserves the existing Spanish UI;
M4 modes provide their own `--help`. Next: testing on real x86_64 hardware.
Legacy identifiers survive the rename on purpose and are stability contracts,
not oversights: the installed `forja-extlinux/` directory, the `FORJAP01` image
signature and ISO profile IDs keep working for media forged before the rename.

## Analysis and rescue (M1)

```bash
./forge_media.sh --tipo analizar --imagen original.img --json
./forge_media.sh --tipo superficie --imagen original.img
./forge_media.sh --tipo checksum --imagen original.img --bytes 1048576
./forge_media.sh --tipo checksum --imagen original.img --esperar SHA256_HASH
./forge_media.sh --tipo clonar --imagen original.img --salida clone.img --mapa rescue.map
./forge_media.sh --tipo fat32 --imagen fat-volume.img --salida files
./forge_media.sh --lang en --dry-run --tipo analizar --imagen original.img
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
./forge_media.sh --tipo medir --dispositivo PATH --dry-run
# Destructive: TTY, MEDIR name bytes phrase, then VACIO or RESPALDO.
./forge_media.sh --tipo medir --dispositivo PATH --json > measurement.json
# As an unprivileged user, disposable volume already mounted by you:
./forge_media.sh --tipo medir --volumen /media/user/TEST --json
./forge_media.sh --tipo recortar --dispositivo PATH --informe measurement.json --margen-mib 1 --tabla mbr --dry-run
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

## Tables, filesystems and images (M3)

```bash
./forge_media.sh --tipo disenar --imagen work.img
./forge_media.sh --tipo disenar --imagen work.img --json
./forge_media.sh --tipo disenar --imagen disk-4kn.img --sector 4096 --json
./forge_media.sh --tipo formatear --imagen work.img --particion 1 --formato fat32 --dry-run
./forge_media.sh --tipo formatear --imagen work.img --desde 1048576 --bytes 67108864 --formato ext4
./forge_media.sh --tipo imagen --imagen work.img --extraer 1 --salida partition.img
./forge_media.sh --tipo imagen --imagen work.img --importar 1 partition.img
./forge_media.sh --tipo imagen --imagen work.img --importar 1 source.img --origen-particion 2
./forge_media.sh --tipo vbr leer --imagen work.img --particion 1 --json
./forge_media.sh --tipo vbr leer --imagen work.img --particion 1 --salida vbr.bin
./forge_media.sh --tipo vbr escribir --imagen work.img --particion 1 --preimagen VBR_SHA256 --ocultos 63 --totales 32768 --perfil win311
```

The Partitions menu offers design, format, import and VBR reading, defaulting to
a plan. All M3 content reads require a TTY phrase; formatting, importing and VBR
writes additionally require VACIO/RESPALDO. Formatting requires exactly
`FORMATEAR name bytes` (whole image size). JSON, pipes and root cannot bypass
consent. Import source and destination require separate authorization.

`disenar` reads DOS with EBR/logical indices starting at 5, GPT with both headers,
arrays and CRCs, or hybrid tables with mirror comparisons. Valid DOS/GPT tables
produce declarative sfdisk scripts; `schema: 1` JSON reports concrete overlapping
ranges and responsible entries. Inconsistent tables → 1; I/O/short reads → 3.
It does not apply tables. Hybrids are experimental and inspection-only: no script
is emitted that would silently lose mirrors. An image has unknown physical sector
size (`null`); `--sector-fisico 4096` can declare 512e geometry without changing
logical LBA units. For explicit block targets, `disenar --dispositivo PATH` uses
sysfs geometry and the M1 safety barrier.

M3 mutations only accept regular images without symlinks, hardlinks or attached
loops. They never format, import or patch VBRs on physical media. The selected
range is prepared in a private 0700 workspace using mkfs.fat or mkfs.ext4
(`-t ext2` for EXT2), read-only fsck and blkid, then reinserted through a pinned
descriptor. Before/after SHA-256 protects the exterior prefix (table) and suffix
and verifies written bytes. Interruption during reinsertion offers no rollback
or power-loss atomicity: always retain an external backup. FAT32 needs enough
space for actual FAT32, not merely a BPB label; hidden sectors must match start.

Extraction uses bounded dd with size/hash verification. Import rejects sources
larger than the partition; smaller sources preserve the partition tail.
`--origen-particion N` reads source start/length from its table, supporting both
LBA 63 and 1 MiB alignment: it never guesses `skip=63`. Incompatible FAT BPB/hidden
sectors are blocked. To relocate LBA 63 to 2048, explicitly add `--ajustar-bpb
--preimagen SOURCE_VBR_SHA256`: only hidden sectors change in the private copy;
the source stays intact and FAT32 backup is checked too. No silent adjustment.

VBR requires an existing valid jump, coherent BPB and 55 AA signature.
`--preimagen` is the logical-sector SHA-256, not the partition hash. Allowed
differences are limited to OEM [3,11), totals [19,21)/[32,36) and hidden sectors
[28,32); matching FAT32 backups are updated too. win311/win95 profiles set OEM
to MSDOS5.0/MSWIN4.0; they do NOT install DOS boot code or prove bootability.
Missing jumps/signatures are never invented; historical shared `sudo -S` input
and automatic fsck repairs are not inherited.

## Boot, menus and ISOs (M4)

```bash
./forge_media.sh --tipo instalar --imagen own.raw --particion 1 --cargador grub-bios --dry-run
./forge_media.sh --tipo instalar --imagen dual.raw --particion 3 --esp 2 --cargador grub-dual --dry-run
./forge_media.sh --tipo menus --archivo grub.cfg --listar --imagen own.raw --json
./forge_media.sh --tipo menus --archivo grub.cfg --id rescue --etiqueta 'Rescue' \
  --kernel '(hd0,msdos1)/vmlinuz' --initrd /initrd.img --append 'quiet' --dry-run
./forge_media.sh --tipo iso --arbol tree --salida mini.iso
./forge_media.sh --tipo iso --inspeccionar mini.iso
./forge_media.sh --tipo iso --extraer mini.iso --salida extracted
./forge_media.sh --tipo iso --autoentrada ./iso --json
```

Boot offers `instalar` and `menus`; Test groups the ISO operations. The guided
options default to planning. `instalar` only accepts trusted images with
512-byte logical sectors and no associated loops. Execution requires root, a
private mount namespace, the exact phrase `INSTALAR name bytes`, and `VACIO` or
`RESPALDO`. It writes a full-size copy first, mounts only partitions of its own
loop, and verifies artifacts and untouched ranges before writing back through
the checked descriptor. Write-back is not atomic across power loss. Physical
media and NVRAM are not written.

BIOS GRUB needs a 1 MiB gap before the first DOS partition or a GPT BIOS Boot
partition of at least 1 MiB. `grub-dual` adds a separate FAT ESP and installs
`EFI/BOOT/BOOTX64.EFI` in removable mode; Secure Boot is not certified. Use
`--cargador syslinux` on FAT (also requires `mtools`) or `--cargador extlinux`
on ext (loader files go in `forja-extlinux/`). Both leave the MBR alone by
default for chainloading. `--mbr` only takes ownership of an empty DOS MBR with
one active primary partition and preserves the disk signature and table.
`--modulo` accepts only byte-identical copies of BIOS modules from the matching
`syslinux-common` version. This is a fresh installation; it neither overwrites
existing loader directories nor creates OS configurations.

`menus` supports a strict subset of GRUB and Syslinux/Extlinux. Editing requires
an existing file, parsing, a diff, the phrase `MENUS name bytes`, a previous
copy and an atomic rename; repeating the same edit does not write again. GRUB
edits require `grub-script-check`. `--imagen` is advisory for references to the
image's disk; warnings include the literal broken reference. Complex syntax
outside the supported subset is refused rather than rewritten.

`iso --arbol` requires `boot/grub/grub.cfg`, BIOS/EFI GRUB modules,
`grub-mkrescue` and `xorriso`. Both catalog entries are checked before
publication. `--extraer` reads ISO9660/Rock Ridge or ZIP by content, rejects
links and unsafe paths, and limits extraction to 16 GiB overall and 4 GiB minus
one byte per file. Outputs must be new paths. `--autoentrada` generates a GRUB
block only for the synthetic `forja-grub-demo-v1` profile (the exact
`PROFILE_CONFIG` from `extras_iso.py`), with the ISO stored under `/iso` at boot.
An unknown ISO is inventoried and returns 3. El Torito is not proof of Linux
booting from a file. No distribution profiles are certified.

## Multiboot flows (0.7.0)

Three user-facing flows built on the M1–M4 machinery:

- `expandir --origen ARCHIVO --salida ARCHIVO [--miembro NOMBRE]`: streaming
  decompression of `.gz`/`.xz`/`.zip` images (magic-detected, never by
  extension), temp + fsync + rename, refuses existing outputs, verifies the
  magic of the result (ISO9660/MBR/GPT/uImage) and prints its SHA-256. A zip
  with several bootable members requires `--miembro`. Exit 1 means
  "decompressed but not a recognized bootable image" (the file is kept).
- `agregar --imagen MEDIO --iso ORIGEN [--id ID] [--titulo T]`: the YUMi-style
  flow. Copies the ISO (auto-decompressing compressed sources) to `/ISO/<id>.iso`
  on the media's boot partition and registers an idempotent GRUB loopback
  entry (`iso-scan/filename`), with the kernel auto-detected from the ISO and
  overridable via `--linux/--initrd/--cmdline`. Requires root and the exact
  authorization phrase; the entry block is marked with
  `# forge-media:id=<id>` and re-running replaces it in place.
- `qemu --imagen ARCHIVO [--como auto|cd|disco|kernel] [--segundos N]
  [--marca REGEX]`: boots the image under QEMU and returns a verdict from the
  captured serial console: 0 boot verified (marker seen), 1 demonstrated boot
  failure, 3 no evidence within the deadline. `cd`/`disco` never write the
  source (`-cdrom` / `snapshot=on`). `kernel` extracts the ISO's kernel and
  initrd (the initrd is read from its own isolinux/syslinux config, not
  guessed) and boots with `console=ttyS0`, which is the only way to get real
  serial evidence from ISOs that do not put a console on the serial line.
- `--arch arm|aarch64` boots ARM images: `-machine virt` with UEFI firmware
  (AAVMF; the writable VARS is a private copy, `/usr/share` is never written)
  and the CD/disk attached through virtio-scsi, which is the path ARM guests
  and their initrds actually see. Verified against a real Alpine armv7 ISO up
  to GRUB and kernel boot. `--uefi` on x86 was fixed too (invalid pflash
  syntax; Debian's `OVMF_CODE_4M.fd` naming is probed).
- `expandir` also decompresses lz4 frames (magic `04 22 4D 18`) through the
  `lz4` binary when present. Note: `file`-style extensions lie — the corpus's
  `dsl-2024.rc7.lz4.iso` is actually a raw ISO, which magic detection handles
  correctly by doing nothing.

## Evidence matrix and QMP (M5, 0.8.0)

- `matriz --casos ARCHIVO.json [--salida DIR]`: runs declared cases (image,
  role, architecture, firmware, menu title/labels or marker) and writes
  `informe.json` with the serial log, the source SHA-256 before/after and
  per-case screenshots. A source altered during its test makes that case
  inconclusive no matter what boots; a missing or blocked case never counts as
  green. Global rc: 1 if any case is negative, 0 only if all are green, 3
  otherwise.
- `extras_qmp.py`: minimal QMP client (handshake, `screendump`, `send-key`,
  `quit`) over a private unix socket; `qemu`/`matriz` add `-qmp` whenever a
  case asks for screenshots or menu navigation.
- `extras_veredicto.py`: verdict from the menu title plus ALL its labels
  matched in the serial with ANSI escapes stripped; rescue/PXE/panic screens
  mean 1; insufficient evidence means 3.

## Controlled publishing (M6, 0.9.0)

- `grabar --imagen ARCH --informe ARCH --destino DEV`: refuses to write without
  an approved `qemu`/`matriz` report of the SAME image (identical SHA-256; a
  stale or negative report is rc 2 and nothing is written). Writes the exact
  size with fsync, then re-reads and compares SHA-256 (a differing re-read is
  rc 1). Rejects destinations too short for the image, mounted destinations
  (re-checked right before opening, not just at plan time), destination disks
  swapped mid-run (stable fingerprint before/after) and sources altered during
  the write (rc 3). On a block device it demands the phrase `GRABAR <name>
  <bytes>` typed in a TTY. INT/TERM/HUP leave rc 3 and no leftovers (direct
  write, no temporaries).
- The `qemu` report now carries the image `sha256`, which is what lets
  `grabar` enforce the "report of this very image" rule.
- Menu Probar: option 6) matrix, option 7) grabar.

## Isolated tests

```bash
bash -n forge_media.sh
python3 i18n.py --comprobar
python3 -m unittest discover -v
sudo env FORGE_LOOP=1 python3 -m unittest -v test_loop_rescate
sudo env FORGE_LOOP=1 python3 -m unittest -v test_loop_falsa
python3 -m unittest -v test_particiones test_imagen test_ext4 test_vbr test_hibrido
sudo env FORGE_LOOP=1 python3 -m unittest -v test_loop_tablas test_loop_ext4 test_loop_recorte
python3 -m unittest -v test_boot test_menus test_iso test_eltorito
# In a disposable VM with the boot loaders and filesystem tools:
sudo env FORGE_LOOP=1 python3 -m unittest -v test_loop_boot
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
package without installation, `FORGE_F3_TEST_DIR=/path/to/bin` selects its binaries
in tests only; production ignores that variable. These two tests skip when their
binaries are unavailable.

## License

Apache License 2.0 — see [LICENSE](LICENSE) and [NOTICE](NOTICE).
