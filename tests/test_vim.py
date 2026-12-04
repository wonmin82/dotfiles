import re

from support import IsolatedTest, ROOT


class VimRegression(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.vim = self.require_command('vim')
        self.run_installer('vim', '--force')
        self.local = self.home / '.vimrc.local'
        self.local.write_text("let g:local_profile_seen = 'local'\nlet g:dotvim_auto_install_plugins = 0\n")

    def run_vim(self, commands, *, vimrc=None):
        fixture = self.fixtures / 'assertions.vim'
        fixture.write_text(commands + '''
if !empty(v:errors)
  call writefile(v:errors, $ASSERTIONS)
  cquit
endif
qall!
''')
        error_file = self.fixtures / 'errors'
        trace = self.fixtures / 'vim-log'
        self.env['ASSERTIONS'] = str(error_file)
        try:
            self.run_command([
                self.vim, '-N', '-es', '-i', 'NONE', '-n', '-U', 'NONE',
                '-u', str(vimrc or self.home / '.vimrc'), f'-V1{trace}', '-S', str(fixture),
            ])
        except AssertionError as error:
            diagnostics = '\n'.join(path.read_text() for path in (error_file, trace) if path.exists())
            self.fail(f'{error}\n{diagnostics}')

    def test_local_files_and_missing_coc_after_force(self):
        coc = self.home / '.vim/coc-settings.json'
        coc.write_text('{"owned_by_me":true}\n')
        self.run_installer('vim', '--force')
        self.assertEqual(coc.read_text(), '{"owned_by_me":true}\n')
        self.run_vim('''
call assert_equal('local', g:local_profile_seen)
call assert_equal(expand('~/.vim/dotvim'), g:dotvim_root)
call assert_equal(0, g:dotvim_coc_enabled)
call assert_equal(2, exists(':ClangFormat'))
call assert_equal(expand('~/.vim_data/session'), $SESSIONPATH)
''')

    def test_checkout_vimrc_loads_the_checkout_runtime(self):
        loader = self.work / 'checkout vimrc'
        loader.symlink_to(ROOT / 'vim/.vimrc')
        self.env['EXPECTED_RUNTIME'] = str(ROOT / 'vim/runtime')
        self.run_vim('''
call assert_equal($EXPECTED_RUNTIME, g:dotvim_root)
call assert_equal('local', g:local_profile_seen)
call assert_equal(2, exists(':ClangFormat'))
call assert_equal('g@', dotvim#format#start_operator())
''', vimrc=loader)

    def test_available_plugin_manager_loads_without_fetching_plugins(self):
        autoload = self.home / '.vim_data/bundle/dein.vim/autoload'
        autoload.mkdir(parents=True)
        (autoload / 'dein.vim').write_text('''
function! dein#begin(path, files)
  let g:fixture_bundles = []
  return 0
endfunction
function! dein#add(repo, options)
  call add(g:fixture_bundles, a:repo)
endfunction
function! dein#end()
  let g:fixture_dein_loaded = 1
endfunction
''')
        self.run_vim('''
call assert_equal(1, g:fixture_dein_loaded)
call assert_true(index(g:fixture_bundles, 'xolox/vim-session') >= 0)
call assert_true(index(g:fixture_bundles, 'neoclide/coc.nvim') < 0)
call assert_equal(2, exists(':DotVimInstall'))
''')

    def test_formatter_selects_profile_and_project_config_and_survives_failure(self):
        self.mock_command('clang-format', '''
if [[ $1 == --version ]]; then
    printf 'clang-format version 21.1.0\\n'
    exit
fi
printf '%s\\n' "$@" > "$HOME/format-args"
cat >/dev/null
if [[ -f "$HOME/formatter-fails" ]]; then
    printf 'formatter failure\\n' >&2
    exit 7
fi
printf 'int main() { return 0; }\\n'
''')
        self.run_vim('''
execute 'edit ' . fnameescape(getcwd() . '/demo file.cpp')
call setline(1, 'int main(){return 0;}')
ClangFormat
call assert_equal('int main() { return 0; }', getline(1))
let arguments = readfile(expand('~/format-args'))
call assert_match('^-style={', arguments[0])
call assert_match('demo file.cpp$', arguments[1])
call assert_true(has_key(g:clang_format_configs, 'v21.0'))
call writefile(['BasedOnStyle: LLVM'], getcwd() . '/.clang-format')
ClangFormat
call assert_equal('-style=file', readfile(expand('~/format-args'))[0])
call writefile([], expand('~/formatter-fails'))
call setline(1, 'externally edited')
try
  ClangFormat
  call assert_report('expected formatter exit 7')
catch /clang-format: exit 7/
  call assert_equal('externally edited', getline(1))
endtry
''')

    def test_session_restores_its_buffer_and_directory(self):
        fixture = self.work / 'session input'
        fixture.write_text('session contents\n')
        self.run_vim('''
let current = getcwd()
execute 'edit ' . fnameescape(current . '/session input')
execute 'mksession! ' . fnameescape($SESSIONPATH . '/restore.vim')
enew
cd ~
let session = $SESSIONPATH . '/restore.vim'
if readfile(session)[0] =~# '^vim9script'
  call dotvim#session#source(readfile(session), session)
else
  execute 'source ' . fnameescape(session)
endif
call assert_equal(current . '/session input', expand('%:p'))
call assert_equal(current, getcwd())
call assert_equal('session contents', getline(1))
call assert_equal(session, v:this_session)
''')

    def test_vim9_session_errors_restore_caller_state(self):
        version = self.run_command([self.vim, '--version']).stdout.splitlines()[0]
        major = re.search(r'Vi IMproved (\d+)\.', version)
        if not major or int(major[1]) < 9:
            self.skipTest('Vim9 session fixtures require Vim 9')
        self.run_vim('''
let original = $SESSIONPATH . '/original.vim'
let v:this_session = original
let g:SessionLoad = 17
let attempted = $SESSIONPATH . '/attempt.vim'
let body = ['vim9script', 'v:this_session = expand("<sfile>:p")',
      \\ 'g:SessionLoad = 1', 'throw "fixture stop"']
try
  call dotvim#session#source(body, attempted)
  call assert_report('expected the session fixture exception')
catch /fixture stop/
endtry
call assert_equal(original, v:this_session)
call assert_equal(17, g:SessionLoad)
call assert_false(filereadable(attempted))
''')
