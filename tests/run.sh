#!/usr/bin/env bash
set -euo pipefail

mode=all
verbosity=()
while (( $# )); do
    case $1 in
        --help)
            printf '%s\n' 'Usage: tests/run.sh [--quick | --native | --ci] [--verbose]' \
                'Run the full suite, portable tests (--quick), native tests (--native), or enforce CI coverage (--ci).'
            exit 0 ;;
        --quick|--native|--ci)
            if [[ $mode != all && $mode != "${1#--}" ]]; then
                printf '%s\n' 'Choose at most one of --quick, --native, or --ci.' >&2
                exit 2
            fi
            mode=${1#--} ;;
        --verbose) verbosity=(-v) ;;
        *) printf 'Unknown test option: %s\n' "$1" >&2; exit 2 ;;
    esac
    shift
done

cd -- "$(dirname -- "$0")"
exec python3 -B run_suite.py "$mode" ${verbosity[@]+"${verbosity[@]}"}
