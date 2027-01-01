#!/usr/bin/env bash
# Rebuild the static Linux x86_64 decoder from the exact distributed sources.
# Run on Linux x86_64 with gcc, g++, GNU make, tar, xz, sha256sum, strip.
set -euo pipefail
[ "$(uname -s)" = Linux ] && [ "$(uname -m)" = x86_64 ] || {
  echo 'This build script targets Linux x86_64.' >&2; exit 1;
}
SOURCES="$(cd -- "${1:?pass source archive directory}" && pwd -P)"
OUTPUT="$(realpath -m "${2:?pass new output path}")"
[ ! -e "$OUTPUT" ] || { echo "Output already exists: $OUTPUT" >&2; exit 1; }
(
  cd "$SOURCES"
  sha256sum -c <<'HASHES'
114543336ab6cee3764e3c03202701ef79d7e5e8e4863fe64811e4d9e61884dc  xdelta3-3.1.0.tar.gz
a9a118bbe84d8764da0ea0d28b3ab3fae8477fc7e4085d90102b8596fc7c75e4  musl-1.2.5.tar.gz
753b33d20371fc0765e202763ef7771000b255fcb0b73951cf8c2baa86be47d2  xz-5.8.5.tar.xz
HASHES
)
WORK="$(mktemp -d)"
trap 'rm -rf -- "$WORK"' EXIT
cd "$WORK"
tar -xzf "$SOURCES/musl-1.2.5.tar.gz"
tar -xJf "$SOURCES/xz-5.8.5.tar.xz"
tar -xzf "$SOURCES/xdelta3-3.1.0.tar.gz"
JOBS="${JOBS:-4}"
cd musl-1.2.5
./configure --prefix="$WORK/musl-prefix" --disable-shared
make -j"$JOBS"; make install
cd "$WORK/xz-5.8.5"
CC="$WORK/musl-prefix/bin/musl-gcc" LDFLAGS='-static' ./configure \
  --prefix="$WORK/lzma-prefix" --disable-shared --enable-static --disable-xz \
  --disable-xzdec --disable-lzmadec --disable-lzmainfo --disable-scripts --disable-doc --disable-nls
make -j"$JOBS"; make install
cd "$WORK/xdelta3-3.1.0"
CC="$WORK/musl-prefix/bin/musl-gcc" CPPFLAGS="-I$WORK/lzma-prefix/include" \
  LDFLAGS="-static -L$WORK/lzma-prefix/lib" CFLAGS='-O2' CXX=g++ ./configure --with-liblzma
# libtool removes -static from the program link line; link the tested object directly.
make -j"$JOBS" xdelta3-xdelta3.o
"$WORK/musl-prefix/bin/musl-gcc" -static -o xdelta3-portable xdelta3-xdelta3.o \
  "$WORK/lzma-prefix/lib/liblzma.a" -lm -pthread
strip --strip-unneeded xdelta3-portable
./xdelta3-portable -V
mkdir -p -- "$(dirname -- "$OUTPUT")"
cp -- xdelta3-portable "$OUTPUT"
chmod +x "$OUTPUT"
sha256sum "$OUTPUT"
