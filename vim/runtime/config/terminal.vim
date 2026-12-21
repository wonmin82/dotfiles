" Set a terminal default before the user's local Vim settings.
function! s:probe_output(result, _channel, text) abort
    if strlen(a:result.text) + strlen(a:text) <= 32768
        let a:result.text .= a:text
    else
        let a:result.overflow = 1
    endif
endfunction

function! s:probe_closed(result, _channel) abort
    let a:result.closed = 1
endfunction

function! s:probe(arguments) abort
    if !has('job') || !has('channel') || !executable(a:arguments[0])
        return ''
    endif
    let result = {'text': '', 'closed': 0, 'overflow': 0}
    let job = job_start(a:arguments, {'in_io': 'null', 'err_io': 'null', 'out_mode': 'raw',
                \ 'out_cb': function('s:probe_output', [result]),
                \ 'close_cb': function('s:probe_closed', [result])})
    let start = reltime()
    while reltimefloat(reltime(start)) < 0.35 && !result.overflow
        let status = job_status(job)
        if status ==# 'fail'
            return ''
        endif
        if result.closed && status ==# 'dead'
            return get(job_info(job), 'exitval', 1) == 0 ? result.text : ''
        endif
        sleep 1m
    endwhile
    if job_status(job) ==# 'run'
        call job_stop(job, 'kill')
    endif
    return ''
endfunction

function! s:tmux_rgb() abort
    let fields = matchlist($TMUX, '^\(/[^,[:cntrl:]]\+\),\([1-9][0-9]*\),\([0-9]\+\)$')
    if empty(fields) || $TMUX_PANE !~# '^%[0-9]\+$'
        return 0
    endif
    let session = '$' . fields[3]
    let command = ['tmux', '-N', '-S', fields[1]]
    let lines = split(s:probe(command + ['display-message', '-p', '-t', $TMUX_PANE,
                \ '#{pid}|#{session_id}|#{pane_id}|#{window_linked}|#{pane_tty}',
                \ ';', 'list-clients', '-t', session, '-F',
                \ '#{session_id}|#{client_termname}|#{client_termfeatures}']), "\n")
    let prefix = fields[2] . '|' . session . '|' . $TMUX_PANE . '|0|'
    if len(lines) < 2 || stridx(lines[0], prefix . '/dev/') != 0
        return 0
    endif
    " Match the controlling tty, since a pane ID can be inherited or spoofed.
    let tty = split(s:probe(['ps', '-p', string(getpid()), '-o', 'tty=']))
    if len(tty) != 1 || '/dev/' . tty[0] !=# strpart(lines[0], strlen(prefix))
        return 0
    endif
    for client in lines[1:]
        let info = split(client, '|', 1)
        if len(info) != 3 || info[0] !=# session ||
                    \ info[1] !~# '^[a-zA-Z0-9][a-zA-Z0-9._+-]*$' ||
                    \ info[1] =~# '^\%(tmux\|screen\|dumb\|linux\|unknown\)' ||
                    \ index(split(info[2], ','), 'RGB') < 0
            return 0
        endif
    endfor
    return 1
endfunction

function! s:terminal_rgb() abort
    if !has('ttyin') || !has('ttyout') || &term !=# $TERM ||
                \ $TERM !~# '^[a-zA-Z0-9][a-zA-Z0-9._+-]*$' ||
                \ $TERM =~# '^\%(dumb\|linux\|unknown\)' || !empty($STY)
        return 0
    endif
    let remote = !empty($SSH_CONNECTION . $SSH_CLIENT . $SSH_TTY)
    if !empty($TMUX . $TMUX_PANE) || $TERM =~# '^\%(tmux\|screen\)'
        return !remote && $TERM =~# '^\%(tmux\|screen\)' && s:tmux_rgb()
    endif
    if exists('*terminalprops') && get(terminalprops(), 'rgb', '') ==# 'y'
        return 1
    endif
    if remote
        return 0
    endif
    if &t_Co >= 256 && ((has('macunix') && $TERM_PROGRAM ==# 'iTerm.app' &&
                \ $ITERM_SESSION_ID =~# '^w[0-9]\+t[0-9]\+p[0-9]\+:') ||
                \ ($TERM =~# '^xterm' && $VTE_VERSION =~# '^\d\{4,}$' &&
                \ $VTE_VERSION >= 3600 && $COLORTERM =~? '^\%(truecolor\|24bit\)$'))
        return 1
    endif
    " A direct-color name only justifies consulting the actual terminfo entry.
    if &t_Co >= 16777216 || $TERM =~# '-\%(direct\|truecolor\)\%(-.*\)\=$'
        let capabilities = s:probe(['infocmp', '-1', '-x', $TERM])
        return capabilities =~# '\n\s*colors#\%(0x1000000\|16777216\),' &&
                    \ capabilities =~# '\n\s*setaf=' && capabilities =~# '\n\s*setab='
    endif
    return 0
endfunction

if exists('+termguicolors') && !&termguicolors && !has('gui_running') && s:terminal_rgb()
    set termguicolors
endif
