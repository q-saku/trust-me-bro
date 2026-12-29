#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# POSIX interface. Node handles JSON, checksums and atomic file replacement.
set -eu

usage() {
    printf '%s\n' \
        'Usage: sh install.sh {pi|opencode} provider/model [--han] [--requested-command] [--no-map] [--verbose] [--apply]' \
        '       sh install.sh {pi|opencode} --remove [--verbose] [--apply]' \
        'Preview only unless --apply is present. Requires Node.js. No downloads.' \
        '  --han       Check writes for Han characters' \
        '  --requested-command  Bind a single explicit command' \
        '  --no-map    Omit project paths from the prompt' \
        '  --verbose   Show individual managed files'
}

fail() { printf '%s\n' "$1" >&2; exit 2; }

client= target= han=0 requested=0 map=1 verbose=0 mode=preview remove=0
for arg do
    case "$arg" in
        -h|--help) usage; exit 0 ;;
        --requested-command) requested=1 ;;
        --han) han=1 ;;
        --no-map) map=0 ;;
        --verbose) verbose=1 ;;
        --remove) remove=1 ;;
        --apply) mode=apply ;;
        -*|'') fail 'Invalid option. Run sh install.sh --help.' ;;
        *) if [ -z "$client" ]; then client=$arg
           elif [ -z "$target" ]; then target=$arg
           else fail 'Use one client and one provider/model pair.'
           fi ;;
    esac
done
case "$client" in
    pi|opencode) ;;
    *) usage >&2; exit 2 ;;
esac
if [ "$remove" = 1 ]; then
    [ -z "$target" ] && [ "$han" = 0 ] && [ "$requested" = 0 ] && [ "$map" = 1 ] ||
        fail 'Removal accepts only the client, --verbose and --apply.'
else
    case "$target" in
        ?*/?*) ;;
        *) fail 'Specify provider/model.' ;;
    esac
fi

command -v node >/dev/null 2>&1 ||
    fail 'Node.js is required. Alternatively use python3 install.py with the same arguments.'
case "$0" in
    */*) root=${0%/*}; root=${root:-/} ;;
    *) root=. ;;
esac
exec node -- "$root/scripts/install.mjs" "$client" "$target" "$han" "$map" "$verbose" "$mode" "$remove" "$requested"
