# Kervlo migration

Dotfiles no longer contains the legacy `buildpkg` installers. Native source
builds belong to the separate [Kervlo](https://github.com/wonmin82/kervlo)
project. Dotfiles stays usable without Kervlo and only reads its optional
public shell interface. Dotfiles does not install, update or repair Kervlo,
and it does not read Kervlo's store, profiles or package metadata.

Kervlo integrated [Core PR #2](https://github.com/wonmin82/kervlo/pull/2)
and [Shellenv PR #4](https://github.com/wonmin82/kervlo/pull/4) before
Dotfiles integration. The public interface used here was reviewed at
[Kervlo main `a79f522`](https://github.com/wonmin82/kervlo/blob/a79f5227435bd363a955da1fa5647cf820b54153/docs/usage.md#dotfiles-integration-contract).

| Area | Owner |
| --- | --- |
| Zsh, Vim, tmux and application configuration | Dotfiles |
| Native source builds, dependencies, activation and rollback | Kervlo |
| Language SDKs | mise, rustup or another tool you choose |
| Python command-line tools | uv or another tool you choose |
| Go development tools | The Go toolchain or mise |
| System packages | Homebrew, apt or the DSM package manager |

## Migration stages

| Stage | Meaning | State |
| --- | --- | --- |
| Repository removal | The legacy sources and the automatic legacy environment are removed from Dotfiles | Done by this change |
| Environment cutover | You install the new Dotfiles configuration and confirm a fresh shell | Your action |
| Installation retirement | You inventory old installed files and retire confirmed legacy files | Separate step that needs your approval |

Dotfiles never deletes installed programs or data. Removing the sources from
the repository does not remove anything that `buildpkg` installed earlier.

## What changes in shell startup

- `.zshenv` no longer creates `~/.local` directories, runs `uname` or
  `manpath`, or filters search paths by directory existence.
- Dotfiles no longer sets `LD_LIBRARY_PATH`, `LD_RUN_PATH`, `LIBRARY_PATH`,
  `CPATH` or `PKG_CONFIG_PATH` in Zsh or in the Ubuntu `.bash_aliases`.
  Inherited values, including empty ones, stay unchanged.
- When the official `~/.local/bin/kervlo` link exists, startup runs
  `kervlo shellenv zsh` at most once per shell to add
  `~/.local/kervlo/active/bin` and `~/.local/kervlo/active/share/man`.
  This runs only on macOS and Linux. Synology DSM and other systems skip it.
- `mc` uses the wrapper installed with the selected executable.
- `~/.zshenv.path` runs once per shell, and the PATH it leaves is final,
  including an unset or empty PATH.

The [Zsh guide](../zsh/README.md#shell-environment-and-search-paths) describes
the order, precedence and platform behavior in detail.

## Replacement mapping

| Legacy installer | Replacement |
| --- | --- |
| `install-cmake.sh` | `kervlo install cmake` |
| `install-cppcheck.sh` | `kervlo install cppcheck` |
| `install-git.sh` | `kervlo install git` |
| `install-llvm.sh` | `kervlo install llvm` |
| `install-mc.sh` | `kervlo install mc` |
| `install-repo.sh` | `kervlo install repo` |
| `install-tmux.sh` | `kervlo install tmux` |
| `install-vim.sh` | `kervlo install vim` |
| `install-wget.sh` | `kervlo install wget` |
| `install-pythonpkgs.sh` | `uv tool`, virtual environments or mise |
| `install-gopkgs.sh` | `go install` or mise |
| `install-rustup.sh` | rustup's own installer or mise |
| `setup.sh` | No batch replacement |

A Kervlo recipe exists for each native package above. A recipe, a successful
build, equivalent features and runtime compatibility on your host are separate
claims. An earlier user report recorded successful builds of all 26 Kervlo
packages at an earlier revision. That report does not show that every runtime
check passes on the current revision. Check LLVM, Vim, Git, tmux, MC and Repo
on your own platform before you retire the old installation. The legacy LLVM
and Vim patches are not carried over to Dotfiles.

The legacy installers wrote into `~/.local`: programs in `~/.local/bin`,
libraries and headers under `~/.local/lib*` and `~/.local/include`, manuals in
`~/.local/share`, and the MC wrapper in `~/.local/libexec/mc`. Python user
packages went to the user site under `~/.local`, Go tools to
`~/.local/go/bin`, and Rust to `~/.rustup` and `~/.cargo`.

## Directory creation

Startup no longer creates installation directories, and the Dotfiles
installer does not create them either. Search paths keep entries for
directories that do not exist yet.

| Directory | Created by |
| --- | --- |
| `~/.local`, `~/.local/bin` | The installing tool or you |
| `~/.local/share/man`, `~/.local/share/info` | The manual or Info installer |
| `~/.local/lib*`, `~/.local/include`, `~/.local/lib/pkgconfig` | The library installer |
| `~/.local/go`, `~/.local/go/bin` | The Go toolchain or you |
| `~/.local/kervlo`, `~/.cache/kervlo` | Kervlo |
| `~/.zsh` and parents of managed files | The Dotfiles installer |
| `~/.zsh_data` | Interactive Zsh startup |

## Read-only inventory

Run these commands yourself in your current shell before you change anything.
They only read the environment.

```zsh
for tool in cmake cppcheck git clang mc repo tmux vim wget; do
    print -r -- "=== $tool ==="
    whence -a "$tool"
done
```

```zsh
typeset -p PATH MANPATH GOPATH

for name in LD_LIBRARY_PATH LD_RUN_PATH LIBRARY_PATH \
            CPATH PKG_CONFIG_PATH; do
    typeset -p "$name" 2>/dev/null
done
```

```sh
kervlo list
```

Save the output. It records which executables you use today and which
compiler and library variables your current sessions carry.

## Procedure

1. Record the executable provenance and installations with the inventory above.
2. Record `PATH`, `MANPATH` and the compiler and library variables.
3. Use Kervlo after its core and `shellenv` changes are integrated.
4. Verify and activate the builds you need, for example with
   `kervlo verify NAME` and `kervlo activate NAME BUILD-ID`.
5. Review the Dotfiles plan with `./install-zsh-config.sh --force --dry-run`
   (or `./install-mac-config.sh --force --dry-run`) and keep a copy of your
   current configuration.
6. Apply the configuration with `--force`. The installer backs up each file it
   replaces.
7. Start a fresh, independent shell. Close old terminals and tmux sessions, or
   start a new tmux server, because they keep the environment they started with.
8. Repeat the inventory and check the tools you depend on.
9. Retire confirmed legacy files only after a separate review and approval.
10. Record repository removal, environment cutover and installation retirement
    separately.

## Compiler and library variables

Shells, terminals and tmux servers that started before the cutover keep the
values that the old startup exported. Dotfiles cannot tell those values from
your own settings, so it neither removes nor rewrites them. Check them in a
fresh, independent environment. A project that needs one of these variables
should set it for that project, for example in its mise environment. Kervlo
keeps its own dependency and build isolation, and Dotfiles does not add
Kervlo library or include paths globally.

Programs from an old `buildpkg` installation can depend on the removed
library paths. They may fail to start until you rebuild them with Kervlo,
replace them with system packages, or retire them.

## Legacy executables

`~/.local/bin` stays on `PATH`. If you deactivate a Kervlo package, a legacy
executable with the same name in `~/.local/bin` can be selected again. Run
`rehash` after installation changes. Resolve conflicts by inventorying and
retiring the old files. Dotfiles has no blocklist or blocking wrapper, and it
does not remove user paths.

## Your startup override

`~/.zshenv.path` runs once per shell, after the standard paths, Cargo and
Kervlo. If it changes `PATH`, Dotfiles keeps that result as it is. Dotfiles
does not normalize it, remove duplicates or restore removed entries. The old
`__rationalize_path` and `__strip` helpers no longer exist. Remove any call to
them from your own file. Include the Kervlo, Homebrew or system directories
you need explicitly when you replace `PATH`.

## Data protection

The cutover leaves these in place:

- `~/.local/bin` and its contents, `~/.local/lib*`, `~/.local/include`,
  `~/.local/share` and `~/.local/libexec`
- Go SDKs, packages and caches, including `~/.local/go`
- Python user packages and virtual environments
- `~/.cargo` and `~/.rustup`, including toolchains, registries and credentials
- `~/.local/kervlo` and `~/.cache/kervlo`
- Your settings and files whose origin is unknown

A checkout that used `buildpkg` can contain an untracked `buildpkg/build/`
directory with downloads or build output. Without the old ignore rule, Git
lists it as untracked. Review it before you delete it, and do not commit it.
Avoid `git clean` and recursive removal of shared prefixes such as
`~/.local`.

## Rollback

| What to restore | How |
| --- | --- |
| Dotfiles sources | Check out an earlier revision and preview the installer with `--force --dry-run` before you apply it |
| Installed configuration | Restore files from `~/.dotfiles-backup/run.*/` as described in [Recovering files and locks](../README.md#recovering-files-and-locks) |
| `~/.zsh/kervlo.zsh` | An older `.zshenv` does not read it. After you restore that version, remove the file manually once you have confirmed it is no longer needed |
| Kervlo packages | `kervlo activate NAME BUILD-ID` or `kervlo rollback NAME` |
| Deleted legacy installations | Only your own earlier backups. Git history does not restore installed files |

## Platform notes

- Synology DSM keeps `/usr/local/git/bin` and its login profile, and does not
  run Kervlo automatically. Kervlo native builds on DSM are not claimed.
  Programs that an old installation built against the removed library paths
  may stop working.
- Automatic Kervlo integration is limited to macOS and Linux. This does not
  claim Kervlo native support for every Linux distribution or architecture.
- On macOS, login shells restore the startup `PATH` and `MANPATH` after
  `path_helper`, and Homebrew no longer moves ahead of project and Kervlo
  paths. Homebrew is initialized only when `PATH` selects the official `brew`
  of the chosen installation, and only if the result is checked to describe
  that installation, including a Cellar under `/usr/local/Homebrew`. With your
  own `brew` wrapper first on `PATH`, Homebrew variables stay as they are.
  Moving a Homebrew installation ahead of the other never crosses project,
  Kervlo, user or system directories. `FPATH` keeps its export state. See the
  [Zsh guide](../zsh/README.md#macos-login-and-homebrew).

## Verification status

The implementation was checked statically, and the hosted CI exercises it with
a mock Kervlo CLI and Homebrew, MC and mise fixtures on Ubuntu and macOS ARM64.
The Homebrew fixtures imitate the Apple Silicon and Intel repository layouts,
the Cellar selection and the zsh `shellenv` output of Homebrew revision
`792ffcb`, not a real installation.

Phase 4 decisions C07 and C11 use mandatory hosted regression results for
implementation closeout. [PR #48](https://github.com/wonmin82/dotfiles/pull/48)
records the exact CI revision and results and the disposition of DPR01–DPR12.
Native acceptance (DT01–DT36) was not run. Real Kervlo, native Homebrew
including dual installations, Intel macOS and Rosetta, Synology DSM, additional
Linux architectures, actual `man` lookup and startup performance still have no
acceptance results from Phase 4.
Environment cutover and retirement of confirmed legacy files remain separate
user-controlled operations.
