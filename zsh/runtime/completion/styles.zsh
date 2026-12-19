# borrowed from https://github.com/Valodim/zshrc
setopt no_menu_complete
setopt auto_menu complete_in_word always_to_end

# completion stuff
zstyle ':completion::complete:*' use-cache on
zstyle ':completion::complete:*' cache-path "$ZSHDATADIR"

zstyle ':completion:*' list-prompt '%SAt %p: Hit TAB for more, or the character to insert%s'
zstyle ':completion:*' menu select=1 _complete _ignored _approximate
zstyle ':completion:*' select-prompt '%SScrolling active: current selection at %p%s'

# Completion Styles

# list of completers to use
zstyle ':completion:*::::' completer _expand _complete _ignored _approximate

# allow one error for every three characters typed in approximate completer
zstyle ':completion:*:approximate:*' max-errors 3

# insert all expansions for expand completer
zstyle ':completion:*:expand:*' tag-order all-expansions

# formatting and messages
zstyle ':completion:*' verbose yes
zstyle ':completion:*:matches' group yes
zstyle ':completion:*:options' description yes
zstyle ':completion:*:descriptions' format $'\e[01;33m -- %d --\e[0m'
zstyle ':completion:*:messages' format $'\e[01;35m -- %d --\e[0m'
zstyle ':completion:*:warnings' format $'\e[01;31m -- No Matches Found --\e[0m'
zstyle ':completion:*:corrections' format '%B%d (errors: %e)%b'
zstyle ':completion:*' group-name ''
zstyle ':completion:*:options' auto-description '%d'

# match uppercase from lowercase, and left-side substrings
#zstyle ':completion:*' matcher-list 'm:{a-z}={A-Z}' '+l:|=*'

#case-insensitive -> partial-word (cs) -> substring completion:
#zstyle ':completion:*' matcher-list 'r:|[._-]=* r:|=*' 'l:|=* r:|=*'

# matcher-list
zstyle ':completion:*' matcher-list     \
	'm:{A-Zöäüa-zÖÄÜ}={a-zÖÄÜA-Zöäü}'   \
	'r:|[._-]=* r:|=*' 'l:|=* r:|=*'

 # command completion: highlight matching part of command, and
zstyle -e ':completion:*:-command-:*:commands' list-colors 'reply=( '\''=(#b)('\''$words[CURRENT]'\''|)*-- #(*)=0=38;5;45=38;5;136'\'' '\''=(#b)('\''$words[CURRENT]'\''|)*=0=38;5;45'\'' )'

# This is needed to workaround a bug in _setup:12, causing almost 2 seconds delay for bigger LS_COLORS
# UPDATE: not sure if this is required anymore, with the -command- style above.. keeping it here just to be sure
zstyle ':completion:*:*:-command-:*' list-colors ''

# use LS_COLORS for file coloring
zstyle ':completion:*' list-colors ${(s.:.)LS_COLORS}

# generic, highlight matched part
# WACKY behavior with zstyle precedence, not using this for now!
# zstyle -e ':completion:*' list-colors '[[ -z $words[CURRENT] ]] && return 1; reply=( '\''=(#b)('\''$words[CURRENT]'\'')*=0=38;5;45'\'' )'

# offer indexes before parameters in subscripts
zstyle ':completion:*:*:-subscript-:*' tag-order indexes parameters

# show command short descriptions, too
zstyle ':completion:*' extra-verbose yes

# make them a little less short, after all (mostly adds -l option to the whatis calll)
zstyle ':completion:*:command-descriptions' command '_call_whatis -l -s 1 -r .\*; _call_whatis -l -s 6 -r .\* 2>/dev/null'

# X11 colors, where the file exists. Otherwise Zsh searches its own list.
[[ ! -r /etc/X11/rgb.txt ]] || zstyle ':completion:*:colors' path /etc/X11/rgb.txt

# Process IDs and names use Zsh's own ps commands, which work with BSD,
# procps and restricted ps implementations.
## add colors to processes for kill completion
zstyle ':completion:*:*:kill:*:processes' list-colors '=(#b) #([0-9]#)*=0=01;31'

# ignore completion functions (until the _ignored completer)
zstyle ':completion:*:functions' ignored-patterns '_*'
zstyle ':completion:*:*:*:users' ignored-patterns \
	adm apache bin daemon games gdm halt ident junkbust lp mail mailnull \
	named news nfsnobody nobody nscd ntp operator pcap postgres radvd \
	rpc rpcuser rpm shutdown squid sshd sync uucp vcsa xfs avahi-autoipd\
	avahi backup messagebus beagleindex debian-tor dhcp dnsmasq fetchmail\
	firebird gnats haldaemon hplip irc klog list man cupsys postfix\
	proxy syslog www-data mldonkey sys snort

zstyle ':completion:*:*:cs:*' file-patterns \
	'*(-/):directories'

zstyle ':completion:*:*:evince(syn|):*' file-patterns \
	'*.(pdf|PDF):pdf\ files *(-/):directories'

zstyle ':completion:*:*:vi(m|):*:*files' ignored-patterns \
	'*?.(aux|dvi|ps|pdf|bbl|toc|lot|lof|o|cm|class?)'

if ! zle -C complete-history complete-word _generic; then
	print -ru2 -- 'dotfiles: could not register the history completion widget. Check the startup errors and start a new Zsh session.'
	_dotfiles_startup_error=1
fi
zstyle ':completion:complete-history:*' completer _history

# not really a good idea after all :|
# zstyle ':complete-recent-args' use-histbang yes

# Commands without a completion of their own complete file names. Dotfiles
# does not map them to _gnu_generic, which needs GNU --help output.

return 0
