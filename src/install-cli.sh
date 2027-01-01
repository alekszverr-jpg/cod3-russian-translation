#!/usr/bin/env bash
# Portable interactive launcher. All paths are passed as separate arguments.
set -euo pipefail
HERE="$(cd -- "$(dirname -- "$0")" && pwd -P)"
PYTHON="${PYTHON:-python3}"
if ! command -v "$PYTHON" >/dev/null 2>&1; then
  printf '%s\n' 'Нужен Python 3.9 или новее. На macOS можно установить Python через python.org или Homebrew.' >&2
  exit 1
fi
"$PYTHON" -c 'import sys; sys.exit(0 if sys.version_info >= (3,9) else 1)' || {
  echo 'Нужен Python 3.9 или новее.' >&2; exit 1;
}
CLI="$HERE/cod3_ru_installer.py"
if [ "$#" -gt 0 ]; then
  exec "$PYTHON" "$CLI" "$@"
fi
printf '\nCall of Duty 3 — русский перевод Savkin · Portable CLI\n\n'
if [ -f "$HERE/manifest.json" ]; then
  package="$HERE"
else
  printf 'Путь к распакованному комплекту v1.0 (папке с manifest.json): '
  IFS= read -r package
fi
if [ ! -f "$package/manifest.json" ]; then
  echo 'В выбранной папке нет manifest.json.' >&2; exit 1
fi
"$PYTHON" "$CLI" --package "$package" --list-platforms
printf '\nПлатформа (PS2 / PS3 / Xbox360): '
IFS= read -r platform
printf '1. Установить перевод\n2. Проверить исходник\n3. Проверить результат\nДействие (1/2/3): '
IFS= read -r action
printf 'Путь к ISO или папке игры: '
IFS= read -r source
case "$action" in
  1)
    printf 'Новый путь результата (родительская папка должна существовать): '
    IFS= read -r output
    exec "$PYTHON" "$CLI" --package "$package" --platform "$platform" --source "$source" --output "$output"
    ;;
  2) exec "$PYTHON" "$CLI" --package "$package" --platform "$platform" --source "$source" --check ;;
  3) exec "$PYTHON" "$CLI" --package "$package" --platform "$platform" --source "$source" --verify-result ;;
  *) echo 'Неизвестное действие.' >&2; exit 2 ;;
esac
