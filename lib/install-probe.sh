# A probe only runs if it can be bounded. Read-only probes also require the
# system macOS sandbox. It denies network, filesystem writes and IPC by default.
bounded_probe() {
    local isolation=$1 channel=stdout
    shift
    [[ -x /usr/bin/perl ]] || return 1
    if [[ $isolation == readonly* ]]; then
        if [[ $isolation == readonly-report ]]; then channel=fd3; fi
        [[ $platform == macos && -x /usr/bin/sandbox-exec ]] || return 1
        set -- /usr/bin/sandbox-exec -p \
            '(version 1) (deny default) (allow file-read* process-exec process-fork sysctl-read) (allow file-write-data (literal "/dev/null"))' \
            "$@"
    fi
    /usr/bin/perl "$repo_dir/lib/install-probe.pl" 3 "$channel" "$@"
}
