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
    [ -x /usr/bin/perl ] && [ -r "$HOME/.local/libexec/dotfiles/pager_colors.py" ] &&
        [ -r "$HOME/.local/libexec/dotfiles/theme_assets.py" ] || return 1
    case $1 in
        /*) ;;
        *) return 1 ;;
    esac
    python=$(command -v python3) || return 1
    mise=$(command -v mise) || mise=
    case $python in
        */shims/*|"$HOME/.local/share/bun/bin/"*|"${BUN_INSTALL_BIN:-$HOME/.bun/bin}/"*) return 1 ;;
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
    planner_record=$1
    shift
    # System Perl supervises only the optional planner. The launcher owns the
    # final exec and the program never inherits the planner pipe or stdin.
    PERL5OPT='' PERL5LIB='' PERLLIB='' MISE_AUTO_INSTALL=false MISE_OFFLINE=true \
        exec /usr/bin/perl -f -e '
use strict;
use warnings;
use POSIX qw(setpgid _exit sigaction SA_NOCLDSTOP SIGCHLD SIGHUP SIGINT SIGTERM EPERM
             WIFEXITED WEXITSTATUS WIFSIGNALED WTERMSIG);
use Time::HiRes qw(clock_gettime sleep CLOCK_MONOTONIC);

my $deadline = clock_gettime(CLOCK_MONOTONIC) + 16;
my $limit = 8192;
my $record = shift @ARGV;
# The package directory itself may link back to a project.
my @parts = split m{/}, $ARGV[0];
my @parents;
my $hops = 0;
while (@parts) {
    my $part = shift @parts;
    next if $part eq "" || $part eq ".";
    if ($part eq "..") { pop @parents; next }
    my $next = "/" . join("/", @parents, $part);
    if (!@parts) {
        my @actual = stat("/" . join("/", @parents));
        exit 1 unless @actual;
        for my $bin ("$ENV{HOME}/.local/share/bun/bin", $ENV{BUN_INSTALL_BIN} || "$ENV{HOME}/.bun/bin") {
            my @global = stat($bin);
            exit 1 if @global && $actual[0] == $global[0] && $actual[1] == $global[1];
        }
    }
    if (lc($part) eq "node_modules") {
        my @actual = stat($next);
        my @standard = stat("/" . join("/", @parents, "node_modules"));
        exit 1 if !@actual || (@standard && $actual[0] == $standard[0] && $actual[1] == $standard[1]);
    }
    lstat($next) or exit 1;
    if (-l _) {
        exit 1 if ++$hops > 40;
        my $dest = readlink($next);
        exit 1 unless defined $dest;
        @parents = () if $dest =~ m{^/};
        unshift @parts, split m{/}, $dest;
    } else {
        push @parents, $part;
    }
}
my $interrupt = 0;
$SIG{HUP} = sub { $interrupt ||= 129 };
$SIG{INT} = sub { $interrupt ||= 130 };
$SIG{TERM} = sub { $interrupt ||= 143 };
exit 1 unless -f $record;
# Notice the leader leaving even when a descendant still holds the pipe.
# Keep the leader unreaped until the last signal to its process group.
my $exited = 0;
my $on_exit = POSIX::SigAction->new(sub { $exited = 1 }, POSIX::SigSet->new, SA_NOCLDSTOP);
$on_exit->safe(1);
sigaction(SIGCHLD, $on_exit) or exit 1;
pipe(my $reader, my $writer) or exit 1;
my $child = fork();
defined $child or exit 1;
if ($child == 0) {
    unless (defined setpgid(0, 0)) {
        my $errno = 0 + $!;
        _exit(1) unless $errno == EPERM;
        # The supervisor may already have placed us in the intended group.
        my $pgid = getpgrp();
        _exit(1) unless defined($pgid) && $pgid == $$;
    }
    close $reader;
    open(STDOUT, ">&", $writer) or _exit(1);
    close $writer;
    exec { $ARGV[0] } @ARGV or _exit(1);
}
setpgid($child, $child);
close $writer;
my ($output, $eof) = ("", 0);
my $readable = "";
vec($readable, fileno($reader), 1) = 1;
while (!$interrupt && (my $left = $deadline - clock_gettime(CLOCK_MONOTONIC)) > 0) {
    # The launcher unlinks the record to cancel without signaling a saved PID.
    last unless -f $record;
    if ($eof) {
        last if $exited;
        sleep($left < 0.002 ? $left : 0.002);
        next;
    }
    my $ready = $readable;
    my $finished = $exited;
    my $wait = $finished ? 0 : ($left < 0.05 ? $left : 0.05);
    my $selected = select($ready, undef, undef, $wait);
    last if $interrupt || ($selected == 0 && $finished);
    next if $selected < 0 && $!{EINTR};
    last if $selected < 0;
    next if $selected == 0;
    my $length = sysread($reader, my $chunk, $limit - length($output) + 1);
    next if !defined($length) && $!{EINTR};
    last if !defined($length) || length($output) + $length > $limit;
    $output .= $chunk;
    $eof = $length == 0;
}
# Only an exit observed before cleanup can report an external interruption.
my $finished = $exited;
close $reader;
if (kill("TERM", -$child)) {
    my $grace = clock_gettime(CLOCK_MONOTONIC) + 0.1;
    # Keep the PID of an unreaped leader reserved through group escalation.
    while (kill(0, -$child) && clock_gettime(CLOCK_MONOTONIC) < $grace) {
        sleep(0.005);
    }
    kill("KILL", -$child) if kill(0, -$child);
}
my $waited;
do { $waited = waitpid($child, 0) } while $waited < 0 && $!{EINTR};
my $status = $?;
my $planner_interrupt = 0;
if ($waited == $child && $finished) {
    my $signal = WIFSIGNALED($status) ? WTERMSIG($status) : 0;
    # The Python handlers report the same signals as conventional exit codes.
    $signal = WEXITSTATUS($status) - 128 if WIFEXITED($status);
    $planner_interrupt = 128 + $signal if $signal == SIGHUP || $signal == SIGINT || $signal == SIGTERM;
}
my $valid = $waited == $child && $finished && $eof && !$status &&
    $output =~ /\Adotfiles-mocha-v1\n(?:[ -~]+\n)+end\n\z/;
print $output if $valid && !$interrupt;
exit($interrupt || $planner_interrupt || ($valid ? 0 : 1));
' "$planner_record" "$python" -IBS -c '
import signal
import sys
if sys.version_info < (3, 9):
    sys.exit(1)
def terminate(signum, frame):
    raise SystemExit(128 + signum)
for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
    signal.signal(sig, terminate)
sys.path.insert(0, sys.argv[1])
from pager_colors import plan
sys.exit(plan(sys.argv[2:]))
' "$HOME/.local/libexec/dotfiles" "$@"
}

make_record()
{
    # Finish publishing the name even if the launcher is interrupted.
    trap '' HUP INT TERM
    umask 077
    case ${TMPDIR-} in
        /*)
            PERL5OPT='' PERL5LIB='' PERLLIB='' /usr/bin/perl -f -e '
use strict;
use warnings;
use Fcntl qw(S_ISDIR S_ISLNK S_ISVTX);

my ($dir) = @ARGV;
exit 1 if $dir =~ m{\A//|(?:\A|/)\.\.(?:/|\z)|[\x00-\x1f\x7f]};
my $path = "";
for my $part (grep { length && $_ ne "." } split m{/}, $dir) {
    $path .= "/$part";
    my @info = lstat($path);
    if ($^O eq "darwin" && ($path eq "/var" || $path eq "/tmp") &&
        @info && $info[4] == 0 && S_ISLNK($info[2]) &&
        (readlink($path) // "") eq "private$path") {
        $path = "/private$path";
        @info = lstat($path);
        my @private = lstat("/private");
        exit 1 unless @private && S_ISDIR($private[2]) &&
            $private[4] == 0 && !($private[2] & 0022);
    }
    exit 1 unless @info && S_ISDIR($info[2]) &&
        ($info[4] == 0 || $info[4] == $>) &&
        (!($info[2] & 0022) || ($info[4] == 0 && ($info[2] & S_ISVTX)));
}
# Use a system executable even when the caller supplies a custom PATH.
my ($mktemp) = grep { -f $_ && -x _ } ("/usr/bin/mktemp", "/bin/mktemp");
exit 1 unless defined $mktemp;
exec { $mktemp } $mktemp, "$path/dotfiles-pager.XXXXXXXX" or exit 1;
' "$TMPDIR" && return 0
            ;;
    esac
    command -p mktemp /tmp/dotfiles-pager.XXXXXXXX
}

interrupt_plan()
{
    trap '' HUP INT TERM
    interrupt=$1
    interrupt_status=$2
    if [ "$planning" = true ]; then
        command -p rm -f "$record"
    fi
}

capture_plan()
{
    planning=true
    [ -z "$interrupt" ] || return
    # Open the record before starting the job so cancellation cannot cause
    # the asynchronous redirection to recreate a removed file.
    theme_plan "$record" "$@" </dev/null >&3 3>&- 2>/dev/null &
    planner_pid=$!
    if wait "$planner_pid" 2>/dev/null; then
        [ -n "$interrupt" ] || plan=$(command -p cat "$record")
    else
        status=$?
        if [ -n "$interrupt" ]; then
            wait "$planner_pid" 2>/dev/null
        else
            case $status in
                129) interrupt_plan HUP 129 ;;
                130) interrupt_plan INT 130 ;;
                143) interrupt_plan TERM 143 ;;
            esac
        fi
    fi
}

plan=
if [ "$mode" = auto ] && target=$(command -v "$1") && planner_available "$target"; then
    interrupt='' planning=false
    trap 'interrupt_plan HUP 129' HUP
    trap 'interrupt_plan INT 130' INT
    trap 'interrupt_plan TERM 143' TERM
    if record=$(make_record 2>/dev/null); then
        capture_plan "$target" "$@" 3>"$record"
        [ ! -e "$record" ] || command -p rm -f "$record"
        planning=false
    fi
    trap - HUP INT TERM
    if [ -n "$interrupt" ]; then
        kill -s "$interrupt" "$$"
        exit "$interrupt_status"
    fi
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
