# Portable installer third-party notices

The Python CLI and launcher are based on the MIT-licensed installer interface
and manifest of Savkin's release 1.0. See LICENSE-INSTALLER.txt.

The bundled Linux x86-64 executable is xdelta3 3.1.0, Copyright (C) Joshua
MacDonald, distributed as a separate GNU GPL version 2 program. It is built
from unmodified xdelta3 release sources with LZMA secondary compression;
statically linked against musl 1.2.5 and liblzma 5.8.5. The installer invokes
it as a separate process and does not incorporate its code.

Corresponding source archives (including original licenses):
- xdelta3-3.1.0.tar.gz: https://github.com/jmacd/xdelta-gpl/releases/tag/v3.1.0
- musl-1.2.5.tar.gz: https://musl.libc.org/releases/
- xz-5.8.5.tar.xz (Debian upstream source archive): https://deb.debian.org/debian/pool/main/x/xz-utils/xz-utils_5.8.5.orig.tar.xz

Exact source hashes are in build-portable-xdelta.sh. Full archives are
included in third_party/source/; separate copies of the license notices are
in third_party/licenses/. The Linux executable is built by the included
build-portable-xdelta.sh (compile xdelta3 object using musl-gcc and link
with -static and liblzma.a). Rebuilding with a different compiler may
produce different binary bytes; SHA256SUMS covers the supplied binary.

On macOS no binary is redistributed. A native xdelta3 supplied by the user
or installed via Homebrew is run as a separate tool. It must support the
secondary compression used by the patch; if necessary, use the included
unmodified 3.1.0 source and compile natively with liblzma.

No full game, original game files, patch package, BIOS, keys or emulators
are included.
