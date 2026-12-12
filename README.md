<p align="center">
  <img src="logo.png" alt="VoidExtract logo" width="160">
</p>

<h1 align="center">VoidExtract</h1>

<p align="center">
  Extract large archives on Windows without needing room for both the archive and its contents.
</p>

---

## Overview

Conventional extraction tools require enough free space to hold the compressed
archive and the extracted files at the same time. VoidExtract removes that
requirement. It frees the space used by the archive progressively, while the
extraction is in progress, so an archive can be unpacked even when the drive
could not hold both copies. The application has a simple graphical interface
and requires no technical knowledge to use.

## Supported formats

| Format | Status |
|---|---|
| ZIP (Deflate, Deflate64, Zstandard, LZMA, BZip2, password-protected) | Supported |
| Multi-part RAR (`.part1.rar`, `.part2.rar`, ...) | Supported; requires WinRAR |
| TAR, `.tar.gz`, `.tar.bz2`, `.tar.xz`, `.tar.zst` | Supported |
| Single `.gz`, `.bz2`, `.xz`, `.zst` files | Supported |
| Single `.rar` file | Experimental |
| 7z | Not supported |
| ISO, PPMd-compressed ZIP, legacy `.r00` RAR sets | Not supported |

All archives and destinations must reside on NTFS drives. More supported formats incoming.

## Important notice

**The original archive is permanently deleted during extraction.** If the
process is interrupted, for example by a power failure or by closing the
application, the archive may be unusable and may need to be downloaded again.
VoidExtract verifies the entire archive for damage before deleting anything,
but no recovery is possible once extraction has begun. It is recommended that
the device remain connected to power.

The software has been tested only with small files. Users should first try it on
a copy of non-critical data.

## Usage

1. Launch `VoidExtract.exe`.
2. Select the compressed file.
3. Select the destination folder (one is suggested automatically).
4. Click **Extract and free space** and wait for completion.

The window displays the archive size and the free space on the destination
drive. If the available space is insufficient, the application reports this
before making any changes.

### Context menu integration

Click **Add to right-click menu** at the bottom of the window. Supported archives
can then be opened by right-clicking them and selecting **Extract with
VoidExtract**. On Windows 11, this option appears under **Show more options**.
The executable should be kept in a permanent location, as the menu entry
refers to its path.

## Installation

Download `VoidExtract.exe` from the **Releases** page. Because the executable
is not code-signed, Windows SmartScreen may display a warning; select
**More info**, then **Run anyway**. Some antivirus products also flag
executables built with PyInstaller; the complete source code is provided in
this repository for review.

To build the executable manually:

1. Install Python 3.
2. Place `voidextract.py`, `voidextract.ico` and `build_exe.bat` in one folder.
3. Run `build_exe.bat`.

## Known limitations

- 7z archives are not supported.
- Support for single `.rar` files is experimental and may be blocked by WinRAR.
- Extraction cannot be resumed after interruption.

Issues may be reported through the repository's **Issues** tab, including the
exact error message shown.

## Is This Vibecoded??

Yes, Absolutely, im dumb af

## License

Released under the MIT License.
