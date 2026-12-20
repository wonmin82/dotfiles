#!/bin/sh
# Entry point for managed Git, interactive bat, and the fzf preview child.
# This file is invoked with /bin/sh and need not be executable.
if [ "$1" = bat-preview ]; then
    shift
    if command -v bat >/dev/null 2>&1; then
        set -- bat "$@"
    else
        set -- batcat "$@"
    fi
fi

case $1 in
    delta) mode=${DOTFILES_DELTA_THEME_MODE-auto} ;;
    bat|batcat) mode=${DOTFILES_BAT_THEME_MODE-auto} ;;
    *) exit 2 ;;
esac

planner_available()
{
    [ -x /usr/bin/perl ] && [ -r "$HOME/.dotfiles/pager_colors.py" ] &&
        [ -r "$HOME/.dotfiles/theme_assets.py" ] || return 1
    case $1 in
        /*) ;;
        *) return 1 ;;
    esac
    python=$(command -v python3) || return 1
    mise=$(command -v mise) || mise=
    case $python in
        */shims/*) return 1 ;;
        /*) ;;
        *) return 1 ;;
    esac
    shims=${MISE_SHIMS_DIR:-${MISE_DATA_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/mise}/shims}
    system_shims=${MISE_SYSTEM_DATA_DIR:-/usr/local/share/mise}/shims
    [ -f "$python" ] && [ -x "$python" ] &&
        [ "${python%/*}" != "$shims" ] && [ "${python%/*}" != "$system_shims" ] &&
        { [ -z "$mise" ] || ! [ "$python" -ef "$mise" ]; }
}

theme_plan()
{
    # System Perl supervises only the optional planner. The launcher owns the
    # final exec and the program never inherits the planner pipe or stdin.
    PERL5OPT='' PERL5LIB='' PERLLIB='' MISE_AUTO_INSTALL=false MISE_OFFLINE=true \
        exec /usr/bin/perl -f -e '
use strict;
use warnings;
use POSIX qw(setpgid WNOHANG _exit);
use Time::HiRes qw(clock_gettime sleep CLOCK_MONOTONIC);

my $deadline = clock_gettime(CLOCK_MONOTONIC) + 16;
my $limit = 8192;
my $interrupt = 0;
$SIG{INT} = sub { $interrupt = 130 };
$SIG{TERM} = sub { $interrupt = 143 };
pipe(my $reader, my $writer) or exit 1;
my $child = fork();
defined $child or exit 1;
if ($child == 0) {
    defined setpgid(0, 0) or _exit(1);
    close $reader;
    open(STDOUT, ">&", $writer) or _exit(1);
    close $writer;
    exec { $ARGV[0] } @ARGV or _exit(1);
}
setpgid($child, $child);
close $writer;
my ($output, $eof, $done, $status) = ("", 0, 0, 1);
my $readable = "";
vec($readable, fileno($reader), 1) = 1;
while (!$interrupt && (my $left = $deadline - clock_gettime(CLOCK_MONOTONIC)) > 0) {
    if ($eof) {
        my $waited = waitpid($child, WNOHANG);
        if ($waited == $child) {
            ($done, $status) = (1, $?);
            last;
        }
        last if $waited < 0;
        sleep($left < 0.002 ? $left : 0.002);
        next;
    }
    my $ready = $readable;
    my $selected = select($ready, undef, undef, $left);
    last if $selected <= 0 || $interrupt;
    my $length = sysread($reader, my $chunk, $limit - length($output) + 1);
    last if !defined($length) || length($output) + $length > $limit;
    $output .= $chunk;
    $eof = $length == 0;
}
close $reader;
if (kill("TERM", -$child)) {
    my $grace = clock_gettime(CLOCK_MONOTONIC) + 0.1;
    while (kill(0, -$child) && clock_gettime(CLOCK_MONOTONIC) < $grace) {
        $done ||= waitpid($child, WNOHANG) == $child;
        sleep(0.005);
    }
    kill("KILL", -$child);
}
waitpid($child, 0) unless $done;
exit $interrupt if $interrupt;
exit 1 unless !$status && $output =~ /\Adotfiles-mocha-v1\n(?:[ -~]+\n)+end\n\z/;
print $output;
' "$python" -IBS -c '
import signal
import sys
if sys.version_info < (3, 9):
    sys.exit(1)
def terminate(signum, frame):
    raise SystemExit(128 + signum)
signal.signal(signal.SIGTERM, terminate)
sys.path.insert(0, sys.argv[1])
from pager_colors import plan
sys.exit(plan(sys.argv[2:]))
' "$HOME/.dotfiles" "$@"
}

cancel_plan()
{
    # wait on an asynchronous job lets the launcher handle direct signals too.
    trap '' INT TERM
    if [ -n "$3" ]; then
        kill -s TERM "$3" 2>/dev/null
        wait "$3" 2>/dev/null
    fi
    command -p rm -f "$record"
    trap - "$1"
    kill -s "$1" "$$"
    exit "$2"
}

plan=
if [ "$mode" = auto ] && target=$(command -v "$1") && planner_available "$target" &&
        record=$(command -p mktemp /tmp/dotfiles-pager.XXXXXXXX 2>/dev/null); then
    trap 'cancel_plan INT 130 "$!"' INT
    trap 'cancel_plan TERM 143 "$!"' TERM
    theme_plan "$target" "$@" </dev/null >"$record" 2>/dev/null &
    planner_pid=$!
    if wait "$planner_pid" 2>/dev/null; then
        plan=$(command -p cat "$record")
    else
        case $? in
            130) cancel_plan INT 130 '' ;;
            143) cancel_plan TERM 143 '' ;;
        esac
    fi
    command -p rm -f "$record"
    trap - INT TERM
fi

if [ -n "$plan" ]; then
    newline='
'
    case $plan in
        "dotfiles-mocha-v1${newline}"*"${newline}end")
            options=${plan#*"$newline"}
            options=${options%"$newline"end}
            original_ifs=$IFS
            IFS=$newline
            set -f
            valid=true
            seen=':'
            # The protocol has one argument per line. Spaces are literal.
            for option in $options; do
                key=${option%%=*}
                case $seen in
                    *":$key:"*) valid=false ;;
                esac
                seen=$seen$key:
                case $1:$option in
                    delta:--dark|delta:'--syntax-theme=Catppuccin Mocha'|\
                    bat:'--theme=Catppuccin Mocha'|batcat:'--theme=Catppuccin Mocha') ;;
                    delta:--commit-decoration-style=*|delta:--file-decoration-style=*|\
                    delta:--file-style=*|delta:--hunk-header-decoration-style=*|\
                    delta:--hunk-header-file-style=*|delta:--hunk-header-line-number-style=*|\
                    delta:--hunk-header-style=*|delta:--line-numbers-left-style=*|\
                    delta:--line-numbers-minus-style=*|delta:--line-numbers-plus-style=*|\
                    delta:--line-numbers-right-style=*|delta:--line-numbers-zero-style=*|\
                    delta:--minus-emph-style=*|delta:--minus-style=*|\
                    delta:--plus-emph-style=*|delta:--plus-style=*|\
                    delta:--map-styles=*|delta:--blame-palette=*)
                        case ${option#*=} in
                            ''|*[!-a-zA-Z0-9\ \#\,=\>]*) valid=false ;;
                        esac ;;
                    *) valid=false ;;
                esac
            done
            case $1 in
                delta)
                    for key in --dark --syntax-theme --minus-style --plus-style; do
                        case $seen in
                            *":$key:"*) ;;
                            *) valid=false ;;
                        esac
                    done ;;
                *) [ "$seen" = ':--theme:' ] || valid=false ;;
            esac
            if [ "$valid" = true ] &&
                    [ "$(command -v "$1")" = "$target" ]; then
                program=$1
                shift
                # shellcheck disable=SC2086 # Newline-delimited validated argv.
                set -- "$program" $options "$@"
            fi
            IFS=$original_ifs
            set +f
            ;;
    esac
fi

exec "$@"
