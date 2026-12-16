"""Tests for `shtab`."""
import logging
import os
import re
import select
import shutil
import signal
import subprocess
import time
from argparse import SUPPRESS, Action, ArgumentParser
from enum import Enum

import pytest

import shtab
from shtab.main import get_main_parser, main

fix_shell = pytest.mark.parametrize('shell', shtab.SUPPORTED_SHELLS)

MAIN_EXPECTED = {
    'bash': "complete -o bashdefault -F _shtab_shtab shtab", 'zsh': "_shtab_shtab_commands()",
    'tcsh': "complete shtab", 'fish': "complete -c shtab",
    'powershell': "Register-ArgumentCompleter -Native -CommandName shtab"}

CUSTOM_COMPLETE = {
    'bash': '_shtab_test_some_func', 'fish': "(_shtab_test_some_func)", 'preamble': {
        'bash': "_shtab_test_some_func() { compgen -W 'one two' -- $1 ;}",
        'fish': "function _shtab_test_some_func\n  printf '%s\\n' one two\nend"}}


def complete(parser, shell, **kwargs):
    """convenience function to print for debugging in case of failure"""
    completion = shtab.complete(parser, shell, **kwargs)
    print(completion)
    return completion


def glob_parser(*patterns):
    parser = ArgumentParser(prog='globprog', add_help=False)
    parser.add_argument('--config').complete = shtab.glob(*patterns)
    return parser


class Bash:
    def __init__(self, init_script=""):
        self.init = init_script

    def test(self, cmd="1", failure_message=""):
        """Equivalent to `bash -c '{init}; [[ {cmd} ]]'`."""
        init = self.init + "\n" if self.init else ""
        proc = subprocess.Popen(['bash', '-o', 'pipefail', '-euc', f"{init}[[ {cmd} ]]"],
                                text=True)
        stdout, stderr = proc.communicate()
        assert (0 == proc.wait() and not stdout and not stderr), f"""\
{failure_message}
{cmd}
=== stdout ===
{stdout or ""}=== stderr ===
{stderr or ""}"""

    def compgen(self, compgen_cmd, word, expected_completions, failure_message=""):
        self.test(
            f'"$(echo $(compgen {compgen_cmd} -- "{word}"))" = "{expected_completions}"',
            failure_message,
        )


@pytest.mark.parametrize('init,test', [("export FOO=1", '"$FOO" -eq 1'), ("", '-z "${FOO-}"')])
def test_bash(init, test):
    shell = Bash(init)
    shell.test(test)


def test_bash_compgen():
    shell = Bash()
    shell.compgen('-W "foo bar foobar"', 'f', "foo foobar")


def test_choices():
    assert 'x' in shtab.Optional.FILE
    assert '' in shtab.Optional.FILE
    assert 'x' in shtab.Required.FILE
    assert '' not in shtab.Required.FILE


@pytest.fixture(autouse=True)
def no_log_info(caplog):
    with caplog.at_level(logging.INFO, logger='shtab'):
        yield
    assert not caplog.get_records('call')


@fix_shell
def test_main(shell):
    main(['-us', shell, 'shtab.main.get_main_parser'])


@fix_shell
def test_main_self_completion(shell, capsys):
    with pytest.raises(SystemExit) as exc:
        main(['--print-own-completion', shell])
    assert exc.type is SystemExit and exc.value.code == 0
    captured = capsys.readouterr()
    assert not captured.err
    assert MAIN_EXPECTED[shell] in captured.out


@pytest.mark.parametrize('output', ['-', 'stdout', 'test.txt'])
@fix_shell
def test_main_output_path(shell, capsys, change_dir, output):
    assert not capsys.readouterr().out
    main(['-s', shell, 'shtab.main.get_main_parser', '-o', output])
    captured = capsys.readouterr()
    assert not captured.err
    if output in ('-', 'stdout'):
        assert MAIN_EXPECTED[shell] in captured.out
    else:
        assert not captured.out
        assert MAIN_EXPECTED[shell] in (change_dir / output).read_text()


@fix_shell
def test_prog_override(shell, capsys):
    main(['-s', shell, '--prog', 'foo', 'shtab.main.get_main_parser'])
    captured = capsys.readouterr()
    assert not captured.err
    if shell == 'bash':
        assert "complete -o bashdefault -F _shtab_shtab foo" in captured.out
    else:
        pytest.skip("WiP")


@fix_shell
def test_prog_scripts(shell, capsys):
    main(['-s', shell, '--prog', 'script.py', 'shtab.main.get_main_parser'])

    captured = capsys.readouterr()
    assert not captured.err
    script_py = [i.strip() for i in captured.out.splitlines() if 'script.py' in i and i[0] != '#']
    if shell == 'bash':
        assert script_py == ["complete -o bashdefault -F _shtab_shtab script.py"]
    elif shell == 'zsh':
        assert captured.out.startswith("#compdef script.py")
        assert script_py == [
            "_describe 'script.py commands' _commands",
            'local context state line curcontext="$curcontext" '
            "one_or_more='(*)' remainder='(-)*:' default='*::: :->script.py'",
            "_shtab_shtab_options+=(': :_shtab_shtab_commands' '*::: :->script.py')", "script.py)",
            "compdef _shtab_shtab -N script.py"]
    elif shell == 'tcsh':
        assert script_py == ["complete script.py \\"]
    elif shell == 'fish':
        start = "complete -c script.py -n _shtab_shtab_using"
        assert script_py == [
            "complete -c script.py -e", "complete -c script.py -f",
            f"{start} -s h -l help -d 'show this help message and exit'",
            f"{start} -l version -d 'show program'\"'\"'s version number and exit'",
            f'{start} -s s -l shell -xka "bash zsh tcsh fish powershell" -d shell',
            f"{start} -s o -l output -x -d 'output file (- for stdout)'",
            f"{start} -l prefix -x -d 'prepended to generated functions to avoid clashes'",
            f"{start} -l preamble -x -d 'prepended to generated script'",
            f"{start} -l prog -x -d 'custom program name (overrides `parser.prog`)'",
            f"{start} -s u -l error-unimportable -d"
            " 'raise errors if `parser` is not found in $PYTHONPATH'",
            f"{start} -l verbose -d 'Log debug information'",
            f'{start} -l print-own-completion -xka "bash zsh tcsh fish powershell" -d'
            " 'print shtab'\"'\"'s own completion'"]
    elif shell == 'powershell':
        assert script_py == [
            "Register-ArgumentCompleter -Native -CommandName script.py -ScriptBlock {"]
    else:
        raise NotImplementedError(shell)


@fix_shell
def test_prefix_override(shell, capsys):
    main(['-s', shell, '--prefix', 'foo', 'shtab.main.get_main_parser'])
    captured = capsys.readouterr()
    assert not captured.err
    if shell == 'bash':
        shell = Bash(captured.out)
        shell.compgen('-W "${_shtab_foo_option_strings[*]}"', '--h', '--help')
    else:
        pytest.skip("WiP")


@fix_shell
def test_complete(shell):
    parser = get_main_parser()
    completion = complete(parser, shell)
    if shell == 'bash':
        shell = Bash(completion)
        shell.compgen('-W "${_shtab_shtab_option_strings[*]}"', '--h', '--help')
    else:
        pytest.skip("WiP")


@fix_shell
def test_positional_choices(shell):
    parser = ArgumentParser(prog='test')
    parser.add_argument('posA', choices=['one', 'two'])
    parser.add_argument('posB', choices=['BAA']).complete = shtab.cmd("echo BZZ")
    completion = complete(parser, shell)
    assert 'BAA' not in completion and 'BZZ' in completion, ".complete should override choices"
    if shell == 'bash':
        shell = Bash(completion)
        shell.compgen('-W "$_shtab_test_pos_0_choices"', 'o', 'one')
    else:
        pytest.skip("WiP")


def test_zsh_optional_positionals_keep_parser_order():
    parser = ArgumentParser(prog='keyring', add_help=False)
    parser.add_argument('operation', choices=['get', 'set', 'del'], nargs='?')
    parser.add_argument('service', nargs='?')

    completion = complete(parser, 'zsh')
    operation = '":operation:(get set del)"'
    service = '":service:"'

    assert completion.count(operation) == 1
    assert completion.count(service) == 1
    assert completion.index(operation) < completion.index(service)


def test_zsh_subparser_positionals_are_not_duplicated():
    parser = ArgumentParser(prog='test', add_help=False)
    subparsers = parser.add_subparsers()
    subparser = subparsers.add_parser('run', help="run", add_help=False)
    subparser.add_argument('mode', choices=['fast', 'slow'], nargs='?')
    subparser.add_argument('path', nargs='?')

    completion = complete(parser, 'zsh')
    mode = '":mode:(fast slow)"'
    path = '":path:"'

    assert completion.count(mode) == 1
    assert completion.count(path) == 1
    assert completion.index(mode) < completion.index(path)


@fix_shell
def test_custom_complete(shell):
    parser = ArgumentParser(prog='test')
    parser.add_argument('posA').complete = dict(CUSTOM_COMPLETE)
    # with pytest.warns(DeprecationWarning):
    completion_deprecated = complete(parser, shell, preamble=CUSTOM_COMPLETE['preamble'])
    completion = complete(parser, shell)
    assert completion == completion_deprecated
    if shell == 'bash':
        shell = Bash(completion)
        shell.test('"$($_shtab_test_pos_0_COMPGEN o)" = "one"')
    elif shell == 'fish':
        assert fish_candidates(completion, "test o") == ['one']
    else:
        pytest.skip("WiP")


def zsh_specs(completion, name, tmp_path):
    """`zsh -n` the completion, then return the values zsh assigns to array `name`."""
    if not shutil.which('zsh'):
        pytest.skip("zsh not available")
    subprocess.check_call(['zsh', '-nc', completion])
    script = tmp_path / 'completion.zsh'
    script.write_text(completion)
    # `eval` so the script registers a hook rather than running `compdef` (unavailable here)
    proc = subprocess.run(
        ['zsh', '-f', '-c', f'eval "$(<{script})" && print -rl -- "${{(@){name}}}"'], text=True,
        capture_output=True)
    # `eval` before `compinit` must not fail on a missing `compdef` (#277)
    assert proc.returncode == 0 and not proc.stderr, proc.stderr
    return proc.stdout.splitlines()


def test_zsh_eval_registers_after_compinit(tmp_path):
    """`compinit` running after `eval`"""
    if not shutil.which('zsh'):
        pytest.skip("zsh not available")
    script = tmp_path / 'completion.zsh'
    script.write_text(complete(ArgumentParser(prog='test'), 'zsh'))
    dump = tmp_path / '.zcompdump'
    # `zsh -c` never reaches a prompt, so run prompt hooks the way zsh's prompt loop does
    values = subprocess.check_output([
        'zsh', '-f', '-c', f"""\
eval "$(<{script})"
autoload -Uz compinit
compinit -u -d {dump}
for hook in $precmd_functions; do "$hook"; done
print -r -- "${{_comps[test]}}"
print -r -- "${{precmd_functions}}"
"""], text=True)
    assert values.splitlines() == ['_shtab_test', '']


@pytest.mark.parametrize('help_text', [
    "plain help", "don't do this", "e.g. '>size_added,path'", 'a "quoted" value',
    "cost: $5 (100%%) `tick`"])
def test_zsh_help_quoting(help_text, tmp_path):
    """Help must not gain stray quotes (#224)"""
    parser = ArgumentParser(prog='test', add_help=False)
    parser.add_argument('--opt', help=help_text)
    completion = complete(parser, 'zsh')
    assert "'\"'\"'" not in completion, ("`shlex.quote`'s `'\"'\"'` idiom is invalid"
                                         " inside the double-quoted specs")
    specs = zsh_specs(completion, '_shtab_test_options', tmp_path)
    assert len(specs) == 1, f"quoting split the spec into {len(specs)} words: {specs}"
    # `_arguments` strips the backslashes; what must not appear is *extra* quotes
    assert specs[0].count("'") == help_text.count("'")
    assert specs[0].count('"') == help_text.count('"')


@fix_shell
def test_non_sequence_choices(shell, tmp_path):
    parser = ArgumentParser(prog='myprog', add_help=False)
    parser.add_argument('--mapping', choices={'one': 1, 'two': 2})
    parser.add_argument('posA', choices={'three'})
    completion = complete(parser, shell)
    if shell == 'bash':
        shell = Bash(completion)
        shell.compgen('-W "${_shtab_myprog_pos_0_choices[*]}"', 't', 'three')
    elif shell == 'zsh':
        specs = zsh_specs(completion, '_shtab_myprog_options', tmp_path)
        assert specs == ["--mapping[mapping]:mapping:(one two)", ":posA:(three)"]
    elif shell == 'fish':
        assert fish_candidates(completion, "myprog t") == ['three']
        assert fish_candidates(completion, "myprog --mapping t") == ['two']
    else:
        pytest.skip("WiP")


@fix_shell
def test_unorderable_choices(shell):
    class Color(Enum):
        RED = 1
        GREEN = 2

        def __str__(self):
            return self.name

    parser = ArgumentParser(prog='myprog', add_help=False)
    parser.add_argument('color', type=Color.__getitem__, choices=list(Color))
    completion = complete(parser, shell)
    if shell == 'bash':
        shell = Bash(completion)
        shell.compgen('-W "${_shtab_myprog_pos_0_choices[*]}"', 'R', 'RED')
    else:
        assert 'GREEN' in completion


def test_zsh_remainder_custom_complete_has_optional_message_colon():
    parser = ArgumentParser(prog='test')
    parser.add_argument('command', nargs=1).complete = {'zsh': "{_command_names -e}"}
    parser.add_argument('args', nargs='...').complete = {'zsh': '_normal'}
    completion = complete(parser, 'zsh')
    assert '"(-)*::args:_normal"' in completion
    assert '"(-)*:args:_normal"' not in completion


def test_zsh_custom_action_nargs_zero_takes_no_argument():
    class CustomFlagAction(Action):
        def __call__(self, parser, namespace, values, option_string=None):
            pass

    parser = ArgumentParser(prog='test', add_help=False)
    parser.add_argument('--help', '-h', action=CustomFlagAction, help="Helpy", nargs=0,
                        default=SUPPRESS)
    completion = complete(parser, 'zsh')
    assert '{--help,-h}"[Helpy]"' in completion
    assert '{--help,-h}"[Helpy]:help:"' not in completion


def fish_candidates(completion, cmdline):
    """Source `completion` in fish, then return the completion candidates for `cmdline`."""
    if not shutil.which('fish'):
        pytest.skip("fish not available")
    quoted = "'" + cmdline.replace("\\", "\\\\").replace("'", "\\'") + "'"
    proc = subprocess.check_output(['fish', '-c', f"{completion}\ncomplete -C{quoted}"], text=True)
    # each output line is "candidate<TAB>description" (or just "candidate")
    return [line.split("\t")[0] for line in proc.splitlines() if line.strip()]


@pytest.mark.parametrize('case', ['relative', 'absolute', 'prefix', 'no_match', 'nested'])
def test_fish_glob_filters_paths(case, change_dir):
    """Glob completion filters the whole path but retains directories (#261)."""
    for name in ('a.yaml', 'b.json', 'config.yml', 'settings.toml', 'notes.txt', 'a.yaml.bak',
                 'with space.yaml'):
        (change_dir / name).touch()
    for name in ('subdir', 'space dir', 'space dir/deeper folder'):
        (change_dir / name).mkdir()
    (change_dir / 'space dir/nested.yaml').touch()
    (change_dir / 'space dir/no.txt').touch()
    completion = complete(glob_parser('*.toml', '*.yml', '*.yaml', '*.json'), 'fish')
    expected = {
        'a.yaml', 'b.json', 'config.yml', 'settings.toml', 'with space.yaml', 'subdir/',
        'space dir/'}
    prefix = ''
    if case == 'absolute':
        prefix = str(change_dir) + '/'
        expected = {prefix + name for name in expected}
    elif case == 'prefix':
        prefix, expected = 'a', {'a.yaml'}
    elif case == 'no_match':
        prefix, expected = 'notes', set()
    elif case == 'nested':
        prefix = 'space\\ dir/'
        expected = {'space dir/nested.yaml', 'space dir/deeper folder/'}
    assert set(fish_candidates(completion, f"globprog --config {prefix}")) == expected


def test_fish_glob_matches_paths_not_descriptions():
    """Description text is preserved but cannot make a nonmatching path match."""
    if not shutil.which('fish'):
        pytest.skip("fish not available")
    completion = complete(glob_parser('*.yaml'), 'fish')
    script = completion + """
function __fish_complete_path
  printf '%s\\n' 'a.yaml\tYAML document\t' 'notes.txt\tlooks.yaml\t' 'subdir/\tDirectory\t'
end
complete -C 'globprog --config '
"""
    output = subprocess.check_output(['fish', '-c', script], text=True)
    assert "a.yaml\tYAML document" in output
    assert 'subdir/\tDirectory' in output
    assert 'notes.txt' not in output


def test_zsh_glob_spec(tmp_path):
    """glob patterns must be passed to `_files -g` as filename patterns, not a qualifier."""
    completion = complete(glob_parser('*.toml', '*.yml'), 'zsh')
    specs = zsh_specs(completion, '_shtab_globprog_options', tmp_path)
    assert specs == ["--config[config]:config:_files -g '*.toml *.yml'"]


@pytest.mark.parametrize("patterns, expected", [
    (('*.toml',), ['a.toml']),
    (('*.toml', '*.yml', '*.json'), ['a.toml', 'b.yml', 'c.json']),])
def test_zsh_glob_completion(change_dir, patterns, expected):
    """Glob completion in zsh must actually complete matching files (single pattern too)."""
    for name in ('a.toml', 'b.yml', 'c.json', 'd.txt'):
        (change_dir / name).touch()
    completion = complete(glob_parser(*patterns), 'zsh')
    assert sorted(zsh_candidates(completion, "globprog --config ", change_dir,
                                 'globprog')) == sorted(expected)


def powershell_candidates(completion, cmdline):
    """Source `completion` in PowerShell, then return the completion candidates for `cmdline`."""
    if not shutil.which('pwsh'):
        pytest.skip("pwsh not available")
    proc = subprocess.check_output([
        'pwsh', '-NoProfile', '-NonInteractive', '-Command', f"""
{completion}
$line = '{cmdline}'
$results = TabExpansion2 -inputScript $line -cursorColumn $line.Length
$results.CompletionMatches |
  Where-Object {{ $_.ResultType -eq 'ParameterValue' }} |
  ForEach-Object {{ $_.CompletionText }}
"""], text=True)
    return [line for line in proc.splitlines() if line.strip()]


def ps_cands(change_dir, parser):
    """Create `target_dir` and return a `candidates(cmdline)` helper for `parser` (PowerShell)."""
    (change_dir / 'target_dir').mkdir()
    completion = complete(parser, 'powershell')
    return lambda cmdline: powershell_candidates(completion, cmdline)


def clean_ansi(chunk):
    return re.sub(r"\x1b\[[0-9;?]*[A-Za-z]|[\a\r\b]", "", chunk.decode('utf-8', 'replace'))


class PtyShell:
    """
    Fork `shell` in a pty under `cwd`, and drive interactive completion.
    """
    shell: str | None = None
    args: tuple[str, ...] = ()
    term: str = 'dumb'

    def __init__(self, cwd):
        self.cwd = cwd
        self.output = ""

    def __enter__(self):
        pty = pytest.importorskip('pty')
        if not shutil.which(self.shell):
            pytest.skip(f"{self.shell} not available")
        self.pid, self.fd = pty.fork()
        if self.pid == 0:  # child
            os.chdir(self.cwd)
            os.environ['TERM'] = self.term
            os.environ['COLUMNS'] = '999'
            os.execvp(self.shell, [self.shell, *self.args])
        return self

    def __exit__(self, *exc):
        os.close(self.fd)
        os.kill(self.pid, signal.SIGKILL)
        os.waitpid(self.pid, 0)

    def write(self, data):
        os.write(self.fd, data.encode() if isinstance(data, str) else data)

    def _read(self):
        try:
            chunk = os.read(self.fd, 1 << 16)
        except OSError:
            return None
        return chunk or None

    def read_until(self, condition, timeout=10.0, drain=0.2):
        """read until `condition()` or `timeout`, then drain remaining output"""
        deadline = time.time() + timeout
        while not condition() and time.time() < deadline:
            if select.select([self.fd], [], [], 0.1)[0]:
                if (chunk := self._read()) is None:
                    break
                self.output += clean_ansi(chunk)
        # a command just finished, give shell time to enable its line editor again
        while select.select([self.fd], [], [], drain)[0]:
            if (chunk := self._read()) is None:
                break
            self.output += clean_ansi(chunk)
        return self.output

    def read_idle(self, idle=0.6, timeout=10.0):
        """read until output is quiet for `idle` seconds, or `timeout`"""
        last = time.time()
        deadline = time.time() + timeout
        while time.time() < deadline:
            if select.select([self.fd], [], [], 0.1)[0]:
                if (chunk := self._read()) is None:
                    break
                self.output += clean_ansi(chunk)
                last = time.time()
            elif time.time() - last > idle:
                break
        return self.output


class TcshShell(PtyShell):
    """tcsh has no `complete -C` equivalent, so drive it with `autolist`."""
    shell, args, term = 'tcsh', ('-f', '-i'), 'xterm'

    def run(self, completion, cmdlines):
        script = self.cwd / 'completion.tcsh'
        script.write_text(completion)
        prompt = "|candidates|"
        # tcsh echoes what is typed, so the command setting the prompt must not contain it verbatim
        self.write(f'set autolist\nsource {script}\nset prompt="{prompt[:1]}""{prompt[1:]}"\n')
        self.read_until(lambda: self.output.count(prompt) >= 1)
        candidates = []
        for cmdline in cmdlines:
            seen, prompts = len(self.output), self.output.count(prompt)
            # `autolist` lists the candidates, ^U then discards the line, \n asks for a new prompt
            self.write(cmdline + "\t\x15\n")
            chunk = self.read_until(
                lambda prompts=prompts: self.output.count(prompt) > prompts)[seen:]
            # drop the echoed command line & the re-drawn prompt, leaving the listed candidates
            candidates.append([
                word for line in chunk.replace(prompt, "\n").splitlines()
                if line.strip() and cmdline.strip() not in line for word in line.split()])
        return candidates


class ZshShell(PtyShell):
    """zsh needs interactive ZLE, so drive it with `compadd` wrapped to record candidates."""
    shell, args = 'zsh', ('-f', '-i')

    def run(self, completion, cmdline, prog):
        script = self.cwd / 'completion.zsh'
        script.write_text(completion)
        candidate_file = self.cwd / 'zsh_candidates.txt'
        setup = self.cwd / 'zsh_setup.zsh'
        setup.write_text("setopt zle\n"
                         "bindkey -e\n"
                         "autoload -Uz compinit\n"
                         "compinit -u -d {cwd}/.zcompdump\n"
                         "compadd() {{\n"
                         "  local -a _cap\n"
                         '  builtin compadd -O _cap "$@"\n'
                         "  local _c\n"
                         '  for _c in "$_cap[@]"; do print -r -- "$_c" >> {candidate_file}; done\n'
                         '  builtin compadd "$@"\n'
                         "}}\n"
                         'eval "$(<{script})"\n'
                         "{prog}() {{ :; }}\n".format(cwd=self.cwd, candidate_file=candidate_file,
                                                      script=script, prog=prog))
        prompt = "|READY|"
        self.write(f'PROMPT="{prompt}"\n')
        self.write(f'. "{setup}"\n')
        self.read_until(lambda: prompt in self.output)
        # reset candidates, trigger completion on argument, clear line
        candidate_file.write_text("")
        self.write(cmdline + "\t")
        self.read_idle()
        self.write("\x15\n")
        self.read_idle(idle=0.2)
        return candidate_file.read_text().splitlines() if candidate_file.exists() else []


class BashShell(PtyShell):
    """
    readline's post-processing (e.g. `-o filenames` appending `/` to dirs)
    happens after `COMPREPLY` (invisible to `compgen`), so drive bash in a pty.
    """
    shell, args = 'bash', ('--norc', '--noprofile', '-i')

    def run(self, completion, cmdlines):
        script = self.cwd / 'completion.bash'
        script.write_text(completion)
        prompt = "|candidates|"
        self.write(f"source {script}; PS1='{prompt}'\n")
        self.read_until(lambda: self.output.count(prompt) >= 1, drain=0.3)
        candidates = []
        for cmdline in cmdlines:
            seen = len(self.output)
            self.write(cmdline + "\t")
            # typed line (echoed back) + readline's insertion
            self.read_until(lambda cmdline=cmdline, seen=seen: cmdline in self.output[seen:],
                            drain=0.3)
            candidates.append(self.output[seen:])
        self.write("\x15exit\n")  # discard the line & quit
        self.read_until(lambda: True)
        return candidates


def tcsh_candidates(completion, cmdlines, cwd):
    """Return pty-driven completion candidates for each of `cmdlines`."""
    with TcshShell(cwd) as shell:
        return shell.run(completion, cmdlines)


def zsh_candidates(completion, cmdline, cwd, prog):
    """
    Drive an interactive zsh and return the candidates it offers for `cmdline`.

    `completion` is sourced into a fresh zsh, whose `compadd` is wrapped to record
    the candidate strings the completion functions hand to it.
    """
    with ZshShell(cwd) as shell:
        return shell.run(completion, cmdline, prog)


@pytest.fixture(scope='module')
def test_parser():
    # NOTE: `prog="test"` fails on fish<4 due to autoloading of builtin `complete -c test -e`
    parser = ArgumentParser(prog='myprog', description="%(prog)s (root) description")
    parser.add_argument('--repo', '-r', help="repository to use")
    parser.add_argument('--hidden-opt', help=SUPPRESS)
    subparsers = parser.add_subparsers(dest='cmd')
    create = subparsers.add_parser('create', help="create something")
    create.add_argument('--exclude-from', help="exclude patterns file",
                        metavar='excl').complete = shtab.FILE
    create.add_argument('name', choices=['alpha', 'beta'], help="name of the thing to create")
    create.add_argument('paths', nargs='*', help="paths to add").complete = shtab.FILE
    delete = subparsers.add_parser('delete', help="delete something", description="%(prog)s desc")
    delete.add_argument('--force', action='store_true', help="force deletion")
    delete.add_argument('name', help="name of the thing to delete")
    subparsers.add_parser('list', help='%(prog)s')
    # forward-compat with python/cpython#67037
    hidden = subparsers.add_parser('hidden', help=SUPPRESS)
    hidden.add_argument('--hidden', help="should be hidden")
    return parser


@fix_shell
def test_file_completion(shell, change_dir, test_parser):
    (change_dir / 'test_file.txt').touch()
    completion = complete(test_parser, shell)
    if shell == 'bash':
        shell = Bash(completion)
        shell.test('"$($_shtab_myprog_create_pos_1_COMPGEN test_)" = test_file.txt')
    elif shell == 'zsh':
        specs = zsh_specs(completion, '_shtab_myprog_create_options', change_dir)
        assert "(*)::paths to add:_files" in specs
    elif shell == 'tcsh':
        command_lines = ["myprog create --exclude-from ", "myprog --repo test_"]
        candidates = tcsh_candidates(completion, command_lines, change_dir)
        assert candidates == [['completion.tcsh', 'test_file.txt'], []]
    elif shell == 'fish':
        assert fish_candidates(completion, "myprog create alpha test_") == ['test_file.txt']
        assert fish_candidates(completion, "myprog create --exclude-from ") == ['test_file.txt']
        assert not fish_candidates(completion, "myprog delete test_")
        assert not fish_candidates(completion, "myprog --repo test_")
        (change_dir / 'subdir').mkdir()
        (change_dir / 'subdir' / 'nested.txt').touch()
        assert fish_candidates(completion,
                               "myprog create alpha subdir/nes") == ['subdir/nested.txt']
        absolute = change_dir / 'subdir' / 'nes'
        candidates = fish_candidates(completion, f"myprog create --exclude-from {absolute}")
        assert candidates[0].endswith('subdir/nested.txt')
        assert len(candidates) == 1
    elif shell == 'powershell':
        assert powershell_candidates(completion, "myprog create alpha test_") == ['test_file.txt']
        assert powershell_candidates(completion,
                                     "myprog create --exclude-from ") == ['test_file.txt']
        assert not powershell_candidates(completion, "myprog delete test_")
        assert not powershell_candidates(completion, "myprog --repo test_")
        (change_dir / 'subdir').mkdir()
        (change_dir / 'subdir' / 'nested.txt').touch()
        assert powershell_candidates(completion,
                                     "myprog create alpha subdir/nes") == ['subdir/nested.txt']
        assert powershell_candidates(completion,
                                     "myprog create alpha subdir/") == ['subdir/nested.txt']
        absolute = change_dir / 'subdir' / 'nes'
        candidates = powershell_candidates(completion, f"myprog create --exclude-from {absolute}")
        assert candidates[0].endswith(f"subdir{os.sep}nested.txt")
        assert len(candidates) == 1
    else:
        raise NotImplementedError(completion)


def bash_candidates(completion, cmdlines, cwd):
    """Return pty-driven completion candidates for each of `cmdlines`."""
    with BashShell(cwd) as shell:
        return shell.run(completion, cmdlines)


def test_bash_dir_collision(change_dir, test_parser):
    """Subcommands matching a dir name must not gain a trailing slash"""
    try:
        subprocess.check_call(['bash', '-c', "type compopt"])
    except subprocess.CalledProcessError:
        pytest.skip("bash without compopt")
    (change_dir / 'create').mkdir()
    (change_dir / 'subdir').mkdir()
    completion = complete(test_parser, 'bash')
    assert "complete -o bashdefault -F _shtab_myprog myprog" in completion, \
        "`-o filenames` must not apply readline filename post-processing globally"
    lines = bash_candidates(completion, ["myprog cre", "myprog create alpha sub"], change_dir)
    assert lines == [
        "myprog create ",  # choices should take priority over dirs
        "myprog create alpha subdir/",  # dirs should still have trailing `/`
    ]


@pytest.mark.parametrize(
    'action', ['store_true', 'store_false', 'count', 'store_const', 'append_const', 'custom'])
def test_powershell_flag_before_positional(action, change_dir):
    class CustomFlagAction(Action):
        def __init__(self, option_strings, dest, **kwargs):
            super().__init__(option_strings, dest, nargs=0, **kwargs)

        def __call__(self, parser, namespace, values, option_string=None):
            setattr(namespace, self.dest, True)

    parser = ArgumentParser(prog='myprog')
    if action == 'custom':
        parser.add_argument('--flag', action=CustomFlagAction)
    elif action in ('store_const', 'append_const'):
        parser.add_argument('--flag', action=action, const=True)
    else:
        parser.add_argument('--flag', action=action)
    parser.add_argument('dest').complete = shtab.DIRECTORY
    cands = ps_cands(change_dir, parser)
    assert cands("myprog --flag target_") == [f"target_dir{os.sep}"]


def test_powershell_flags_preserve_positional_progress(change_dir):
    parser = ArgumentParser(prog='myprog')
    parser.add_argument('--force', action='store_true')
    parser.add_argument('-v', action='count')
    parser.add_argument('mode', choices=['fast', 'slow'])
    parser.add_argument('dest').complete = shtab.DIRECTORY
    cands = ps_cands(change_dir, parser)
    assert cands("myprog --force -v -v f") == ['fast']
    assert cands("myprog fast --force -v target_") == [f"target_dir{os.sep}"]


def test_powershell_flag_before_subcommand(change_dir):
    parser = ArgumentParser(prog='myprog')
    parser.add_argument('--force', action='store_true')
    child = parser.add_subparsers(dest='command').add_parser('create', help="create a destination")
    child.add_argument('--force', action='store_true')
    child.add_argument('dest').complete = shtab.DIRECTORY
    cands = ps_cands(change_dir, parser)
    assert cands("myprog --force cr") == ['create']
    assert cands("myprog --force create --force target_") == [f"target_dir{os.sep}"]


def test_powershell_value_option_still_consumes_its_argument(change_dir):
    parser = ArgumentParser(prog='myprog')
    parser.add_argument('--force', action='store_true')
    parser.add_argument('--format', choices=['json', 'yaml'])
    parser.add_argument('dest').complete = shtab.DIRECTORY
    cands = ps_cands(change_dir, parser)
    assert cands("myprog --format j") == ['json']
    assert cands("myprog --force --format j") == ['json']
    assert cands("myprog --format json target_") == [f"target_dir{os.sep}"]
    assert cands("myprog --format json --force target_") == [f"target_dir{os.sep}"]


@pytest.mark.parametrize('cmdline,expected',
                         [("myprog --repo create ", ['create', 'delete', 'list']),
                          ("myprog -r list create ", ['alpha', 'beta']),
                          ("myprog create ", ['alpha', 'beta'])])
def test_powershell_option_value_equal_to_command_name(test_parser, change_dir, cmdline, expected):
    """Option values matching command names must not select the command."""
    completion = complete(test_parser, 'powershell')
    assert powershell_candidates(completion, cmdline) == expected


@pytest.mark.parametrize('cmdline,expected',
                         [("myprog create ", ['create', 'list']),
                          ("myprog --mode create src ", ['create', 'list']),
                          ("myprog --mode create src create ", ['alpha', 'beta'])])
def test_powershell_positional_value_equal_to_command_name(change_dir, cmdline, expected):
    """Values of other actions matching command names must not select the command."""
    parser = ArgumentParser(prog='myprog')
    parser.add_argument('--mode', choices=['create', 'list'])
    parser.add_argument('src')
    sub = parser.add_subparsers()
    sub.add_parser('create').add_argument('name', choices=['alpha', 'beta'])
    sub.add_parser('list')
    assert powershell_candidates(complete(parser, 'powershell'), cmdline) == expected


@pytest.mark.parametrize('cmdline,expected', [("myprog create ", ['alpha', 'beta']),
                                              ("myprog x create ", ['alpha', 'beta']),
                                              ("myprog x ", ['create', 'list'])])
def test_powershell_optional_positional_equal_to_command_name(change_dir, cmdline, expected):
    """An nargs='?' positional must yield a subcommand name to the subcommand."""
    parser = ArgumentParser(prog='myprog')
    parser.add_argument('src', nargs='?')
    sub = parser.add_subparsers()
    sub.add_parser('create').add_argument('name', choices=['alpha', 'beta'])
    sub.add_parser('list')
    assert powershell_candidates(complete(parser, 'powershell'), cmdline) == expected


def test_powershell_single_token(test_parser, change_dir):
    completion = complete(test_parser, 'powershell')
    assert powershell_candidates(completion, "myprog --") == ['--help', '--repo']
    assert powershell_candidates(completion, "myprog c") == ['create']


def test_powershell_hidden(change_dir):
    parser = ArgumentParser(prog='myprog')
    parser.add_argument('--hidden-opt', choices=['opt_secret'], help=SUPPRESS)
    parser.add_argument('hidden', choices=['secret'], help=SUPPRESS)
    parser.add_argument('mode', choices=['fast', 'slow'])
    parser.add_subparsers(help=SUPPRESS).add_parser('create')
    completion = complete(parser, 'powershell')
    assert 'opt_secret' not in completion
    assert powershell_candidates(completion, "myprog s") == []
    assert powershell_candidates(completion, "myprog x s") == ['slow']
    assert powershell_candidates(completion, "myprog x fast c") == []


def test_powershell_case_sensitive_keys():
    """Names differing only in case must not clash (#267)"""
    parser = ArgumentParser(prog='myprog')
    parser.add_argument('-c', action='store_true', help="lower case")
    parser.add_argument('-C', help="upper case")
    subparsers = parser.add_subparsers()
    subparsers.add_parser('a', help="lower a")
    subparsers.add_parser('A', help="upper A")
    completion = complete(parser, 'powershell')
    assert powershell_candidates(completion, "myprog -") == ['-h', '--help', '-c', '-C']
    assert powershell_candidates(completion, "myprog ") == ['a', 'A']


def test_fish_global_option_value(test_parser):
    """Subcommands complete after `--global-opt value` (#228)"""
    completion = complete(test_parser, 'fish')
    candidates = fish_candidates(completion, "myprog --repo x ")
    assert {'create', 'delete', 'list'} <= set(candidates)


def test_fish_value_equal_to_command_name(test_parser):
    """Values matching command names must not confuse (#229)"""
    completion = complete(test_parser, 'fish')
    # `list` is the value of `delete`'s `name` positional, not the `list` subcommand
    candidates = fish_candidates(completion, "myprog delete list --")
    assert '--force' in candidates
    assert '--short' not in candidates


def test_fish_positional_order(test_parser):
    """Positionals are completed at the right slot (#230)"""
    completion = complete(test_parser, 'fish')
    # first slot offers the `name` choices
    assert {'alpha', 'beta'} <= set(fish_candidates(completion, "myprog create "))
    # later slots (the `paths` positional) must not re-offer them
    assert 'alpha' not in fish_candidates(completion, "myprog create alpha alp")


@fix_shell
def test_placeholder_help_expansion(shell):
    if shell in ('bash', 'tcsh'):
        pytest.skip("WiP")
    parser = ArgumentParser(prog='test')
    parser.add_argument('--retries', type=int, default=3, help="retries (default %(default)s)")
    parser.add_argument('posA', choices=['one', 'two'], help="also %(prog)s thing")
    completion = complete(parser, shell)
    assert "retries (default 3)" in completion
    assert "also test thing" in completion


@pytest.mark.parametrize('hidden', [False, True])
@pytest.mark.parametrize('parser_kwargs', [{}, {'help': "validate model"}])
def test_zsh_subcommand_after_positional(change_dir, parser_kwargs, hidden):
    parser = ArgumentParser(prog='demo')
    parser.add_argument('--config')
    if hidden:
        parser.add_argument('hidden', help=SUPPRESS)
    parser.add_argument('model')
    subparsers = parser.add_subparsers(dest='command')
    validate = subparsers.add_parser('validate', **parser_kwargs)
    validate.add_argument('instance', choices=['input'])
    validate.add_argument('--scope', choices=['syntax', 'semantics'])
    completion = complete(parser, 'zsh')
    if hidden:
        # hidden positional before subcommand
        candidates = zsh_candidates(completion, "demo --config cfg h m validate input --scope s",
                                    change_dir, 'demo')
        assert sorted(candidates) == ['semantics', 'syntax']
        # hidden positional before subparser
        assert 'validate' in zsh_candidates(completion, "demo h m v", change_dir, 'demo')
        assert zsh_candidates(completion, "demo h m validate i", change_dir, 'demo') == ['input']
        assert zsh_candidates(completion, "demo h", change_dir, 'demo') == []
    else:
        assert zsh_candidates(completion, "demo model validate i", change_dir, 'demo') == ['input']
        candidates = zsh_candidates(completion, "demo --config cfg model validate input --scope s",
                                    change_dir, 'demo')
        assert sorted(candidates) == ['semantics', 'syntax']


def test_fish_subcommand_description():
    """add_parser(help=...) is used when there is no description (#231)"""
    parser = ArgumentParser(prog='test')
    subparsers = parser.add_subparsers()
    subparsers.add_parser('subA', help="help message")
    subparsers.add_parser('subB', description="description wins\nsecond line", help="unused")
    completion = complete(parser, 'fish')
    assert "-a subA -d 'help message'" in completion
    assert "-a subB -d 'description wins second line'" in completion


def test_fish_choice_flags():
    parser = ArgumentParser(prog='test')
    parser.add_argument('--cust', help="custom").complete = {'bash': '_some_func'}
    parser.add_argument('--fmt', choices=['json', 'csv'], help="format")
    parser.add_argument('posB', choices=['one', 'two'], help="a word")
    completion = complete(parser, 'fish')
    assert "-l cust -x -d custom" in completion
    assert '-l fmt -xka "json csv" -d format' in completion
    assert '-ka "one two" -d \'a word\'' in completion


@pytest.fixture
def tcsh_pattern_parser():
    """Two subcommands sharing positional slot 2, one of them `.complete`-ing a pattern."""
    parser = ArgumentParser(prog='myprog')
    parser.add_argument('--conf', help="config file")
    subparsers = parser.add_subparsers()
    build = subparsers.add_parser('build', help="build")
    build.add_argument('cfg', help="config").complete = shtab.glob('*.yml', '*.yaml')
    build.add_argument('stage', choices=['dev', 'prod'], help="stage")
    run = subparsers.add_parser('run', help="run")
    run.add_argument('mode', choices=['fast', 'slow'], help="mode")
    run.add_argument('target', choices=['all', 'one'], help="target")
    return parser


def test_tcsh_slot_after_subcommand(tcsh_pattern_parser):
    """A slot directly following a (sub)command is keyed off that word (#236)"""
    completion = complete(tcsh_pattern_parser, 'tcsh')
    assert "'n/build/f:{*.yml,*.yaml}/'" in completion
    assert "f:{*.yml,*.yaml}`" not in completion and ") f:" not in completion
    assert "'n/run/(fast slow)/'" in completion
    # a slot further away from its (sub)command can only be keyed off its index
    assert '("$cmd[2]" == "run") ) echo all one' in completion
    assert '("$cmd[2]" == "build") ) echo dev prod' in completion


def test_tcsh_pattern_completion(tcsh_pattern_parser, change_dir):
    """The generated pattern rule works in tcsh itself (#236)"""
    for name in ('app.yml', 'conf.yaml', 'notes.md'):
        (change_dir / name).touch()
    completion = complete(tcsh_pattern_parser, 'tcsh')
    cmdlines = [
        "myprog build ", "myprog run ", "myprog ", "myprog --conf c.yml build ",
        "myprog --conf c.yml run "]
    yml, fast_slow = ['app.yml', 'conf.yaml'], ['fast', 'slow']
    assert tcsh_candidates(completion, cmdlines,
                           change_dir) == [yml, fast_slow, ['build', 'run'], yml, fast_slow]


@fix_shell
def test_subparser_custom_complete(shell):
    parser = ArgumentParser(prog='test')
    subparsers = parser.add_subparsers()
    sub = subparsers.add_parser('sub', help="help message")
    sub.add_argument('posA').complete = dict(CUSTOM_COMPLETE)
    completion = complete(parser, shell)
    if shell == 'bash':
        shell = Bash(completion)
        shell.compgen('-W "${_shtab_test_subparsers[*]}"', 's', 'sub')
        shell.compgen('-W "$_shtab_test_pos_0_choices"', 's', 'sub')
        shell.test('"$($_shtab_test_sub_pos_0_COMPGEN o)" = "one"')
        shell.test('-z "${_shtab_test_COMPGEN-}"')
    elif shell == 'fish':
        assert fish_candidates(completion, "test sub o") == ['one']
    else:
        pytest.skip("WiP")


@pytest.mark.parametrize('name,aliases', [('sub:cmd', ()), ('sub/cmd', ()),
                                          ('sub', ('xsub', 'ysub'))])
@fix_shell
def test_subparser_names(shell, name, aliases):
    """Subcommand names with `:`/`/` and aliases must remain usable."""
    parser = ArgumentParser(prog='test')
    parser.add_subparsers().add_parser(name, aliases=aliases, help="help message")
    completion = complete(parser, shell)
    if shell == 'bash':
        shell = Bash(completion)
        for alias in (name, *aliases):
            shell.compgen('-W "${_shtab_test_subparsers[*]}"', alias[0], alias)
            shell.compgen('-W "${_shtab_test_pos_0_choices[*]}"', alias[0], alias)
        shell.test('-z "${_shtab_test_COMPGEN-}"')
    elif shell == 'zsh' and '/' in name:
        assert f"_shtab_test_{name}" not in completion
        assert f"_shtab_test_{name.replace('/', '_')}" in completion
    else:
        pytest.skip("WiP")


@fix_shell
def test_add_argument_to_optional(shell):
    parser = ArgumentParser(prog='test')
    shtab.add_argument_to(parser, ['-s', '--shell'])
    completion = complete(parser, shell)
    if shell == 'bash':
        shell = Bash(completion)
        shell.compgen('-W "${_shtab_test_option_strings[*]}"', '--s', '--shell')
    else:
        pytest.skip("WiP")


def test_add_argument_to_group_typing():
    parser = ArgumentParser(prog='test')
    group = parser.add_argument_group('completion')
    assert shtab.add_argument_to(group) is group, "should return same object"


@pytest.mark.parametrize('metavar', ['SHELL', '<shell>'])
@pytest.mark.parametrize('grouped', [False, True])
def parse_prints_completion(parser, args, capsys):
    """`parser.parse_args(args)` should print the bash completion script and exit 0."""
    with pytest.raises(SystemExit) as exc:
        parser.parse_args(args)
    assert exc.value.code == 0
    assert capsys.readouterr().out.rstrip() == shtab.complete(parser, 'bash').rstrip()


def parse_rejects(parser, args, capsys):
    with pytest.raises(SystemExit) as exc:
        parser.parse_args(args)
    assert exc.value.code == 2
    assert "invalid choice" in capsys.readouterr().err


@pytest.mark.parametrize('metavar', ['SHELL', '<shell>'])
@pytest.mark.parametrize('grouped', [False, True])
def test_add_argument_to_optional_metavar(metavar, grouped, capsys):
    parser = ArgumentParser(prog='test')
    target = parser.add_argument_group('completion') if grouped else parser
    assert shtab.add_argument_to(target, ['-s', '--shell'], metavar=metavar) is target
    assert f"--shell {metavar}" in parser.format_help()
    parse_prints_completion(parser, ['--shell', 'bash'], capsys)
    parse_rejects(parser, ['--shell', 'invalid-shell'], capsys)


def test_add_argument_to_positional_metavar(capsys):
    parser = ArgumentParser(prog='test')
    sub = parser.add_subparsers().add_parser('completion')
    shtab.add_argument_to(sub, 'shell', parent=parser, metavar='SHELL')
    assert '[SHELL]' in sub.format_help()
    for args in (['completion', 'bash'], ['completion']):
        parse_prints_completion(parser, args, capsys)
    parse_rejects(parser, ['completion', 'invalid-shell'], capsys)


@fix_shell
def test_add_argument_to_positional(shell, capsys):
    parser = ArgumentParser(prog='test')
    subparsers = parser.add_subparsers()
    sub = subparsers.add_parser('completion', help="help message")
    shtab.add_argument_to(sub, 'shell', parent=parser)
    from argparse import Namespace
    completion_manual = complete(parser, shell)
    assert completion_manual.rstrip() == capsys.readouterr().out.rstrip()
    with pytest.raises(SystemExit) as exc:
        sub._actions[-1](sub, Namespace(), shell)
    assert exc.type is SystemExit and exc.value.code == 0
    completion, err = capsys.readouterr()
    assert completion_manual.rstrip() == completion.rstrip()
    assert not err
    if shell == 'bash':
        shell = Bash(completion)
        shell.compgen('-W "${_shtab_test_subparsers[*]}"', 'c', 'completion')
        shell.compgen('-W "${_shtab_test_pos_0_choices[*]}"', 'c', 'completion')
        shell.compgen('-W "${_shtab_test_completion_pos_0_choices[*]}"', 'ba', 'bash')
        shell.compgen('-W "${_shtab_test_completion_pos_0_choices[*]}"', 'z', 'zsh')
    else:
        pytest.skip("WiP")


@fix_shell
def test_get_completer(shell):
    shtab.get_completer(shell)


@pytest.mark.parametrize('quote', ["'"] + list(map(chr, range(0x2018, 0x201c))))
def test_powershell_escape_quotes(quote):
    assert shtab._powershell_escape(f"a{quote}b") == f"'a{quote}{quote}b'"


def test_get_completer_invalid():
    try:
        shtab.get_completer('invalid')
    except NotImplementedError:
        pass
    else:
        raise NotImplementedError('invalid')


@pytest.fixture
def change_dir(tmp_path):
    original_cwd = os.getcwd()
    os.chdir(tmp_path)
    yield tmp_path
    os.chdir(original_cwd)


@fix_shell
def test_path_completion_after_redirection(change_dir, shell):
    if shell != 'bash':
        pytest.skip("WiP")
    parser = ArgumentParser(prog='test')
    shtab.add_argument_to(parser, ['-s', '--shell'])
    completion = complete(parser, 'bash')
    (change_dir / 'test_file.txt').touch()
    for redirection in ['>', '>>', '1>', '1>>', '2>', '2>>']:
        shell = Bash(completion +
                     f"\nCOMP_WORDS=(test '{redirection}' tes); COMP_CWORD=2; _shtab_test;")
        shell.test('"${COMPREPLY[@]}" = "test_file.txt"', f"Redirection {redirection} failed")


def test_bash_path_completion_in_middle_of_command(change_dir):
    """A path option still completes when the next option is already typed."""
    parser = ArgumentParser(prog='test')
    parser.add_argument('-d', '--directory').complete = shtab.DIRECTORY
    parser.add_argument('-w', '--wdir')
    completion = shtab.complete(parser, shell='bash')
    (change_dir / 'folder').mkdir()
    shell = Bash(completion + "\nCOMP_WORDS=(test -d -w); COMP_CWORD=2; _shtab_test;")
    shell.test('"${COMPREPLY[@]}" = "folder"')


def _make_special_char_paths(change_dir, dirs=False):
    for name in ('file with space.txt', 'file[1].txt', 'file-other.txt', 'file1'):
        path = change_dir / name
        (path.mkdir if dirs else path.touch)()


def _bash_path_completion(completer):
    parser = ArgumentParser(prog='test')
    parser.add_argument('--file').complete = completer
    return complete(parser, 'bash')


def _assert_path_completion(completion, prefix, expected):
    shell = Bash(completion + f"\nCOMP_WORDS=(test --file '{prefix}'); "
                 "COMP_CWORD=2; _shtab_test;")
    shell.test(f'"${{#COMPREPLY[@]}}" = 1 && "${{COMPREPLY[0]}}" = "{expected}"')


def test_bash_file_completion_special_characters(change_dir):
    _make_special_char_paths(change_dir)
    completion = _bash_path_completion(shtab.FILE)
    _assert_path_completion(completion, 'file with', 'file with space.txt')
    _assert_path_completion(completion, 'file[1]', 'file[1].txt')


def test_bash_dir_completion_special_characters(change_dir):
    _make_special_char_paths(change_dir, dirs=True)
    completion = _bash_path_completion(shtab.DIRECTORY)
    _assert_path_completion(completion, 'file with', 'file with space.txt')
    _assert_path_completion(completion, 'file[1]', 'file[1].txt')


def test_bash_glob_completion_special_characters(change_dir):
    _make_special_char_paths(change_dir)
    completion = _bash_path_completion(shtab.glob('*.txt'))
    _assert_path_completion(completion, 'file with', 'file with space.txt')
    _assert_path_completion(completion, 'file[1]', 'file[1].txt')


def test_bash_cmd_completion_special_characters(change_dir):
    (change_dir / 'file1').touch()
    completion = _bash_path_completion(shtab.cmd("printf 'file[1].txt file-other.txt file1\\n'"))
    _assert_path_completion(completion, 'file[1]', 'file[1].txt')


def test_bash_option_completion_after_positional_path():
    parser = ArgumentParser(prog='test')
    parser.add_argument('path').complete = shtab.DIRECTORY
    parser.add_argument('-w', '--wdir')
    completion = shtab.complete(parser, shell='bash')
    shell = Bash(completion + "\nCOMP_WORDS=(test . --w); COMP_CWORD=2; _shtab_test;")
    shell.test('"${COMPREPLY[*]}" = "--wdir"')


@pytest.mark.parametrize('words,expected', [
    ("myprog --repo create ''", "create delete list"),
    ("myprog -r list create ''", "alpha beta"),
    ("myprog create ''", "alpha beta"),])
def test_bash_option_value_equal_to_command_name(test_parser, words, expected):
    completion = complete(test_parser, 'bash')
    shell = Bash(completion + f"\nCOMP_WORDS=({words}); COMP_CWORD=$((${{#COMP_WORDS[@]}} - 1));"
                 " _shtab_myprog;")
    shell.test(f'"${{COMPREPLY[*]}}" = "{expected}"')


@pytest.mark.parametrize('words,expected', [
    ("myprog create ''", "alpha beta"),
    ("myprog x create ''", "alpha beta"),
    ("myprog x ''", "create list"),])
def test_bash_optional_positional_equal_to_command_name(words, expected):
    """An nargs='?' positional must yield a subcommand name to the subcommand."""
    parser = ArgumentParser(prog='myprog')
    parser.add_argument('src', nargs='?')
    sub = parser.add_subparsers()
    sub.add_parser('create').add_argument('name', choices=['alpha', 'beta'])
    sub.add_parser('list')
    completion = complete(parser, 'bash')
    shell = Bash(completion + f"\nCOMP_WORDS=({words}); COMP_CWORD=$((${{#COMP_WORDS[@]}} - 1));"
                 " _shtab_myprog;")
    shell.test(f'"${{COMPREPLY[*]}}" = "{expected}"')


@pytest.fixture
def bash_var_parser(change_dir, monkeypatch):
    """`test` parser: plain int option plus `FILE`/`DIRECTORY`-completed ones."""
    monkeypatch.setenv('INPUTRC', os.devnull)
    monkeypatch.setenv('HISTFILE', os.devnull)
    parser = ArgumentParser(prog='test')
    parser.add_argument('--pid', type=int)
    parser.add_argument('--file').complete = shtab.FILE
    parser.add_argument('--directory').complete = shtab.DIRECTORY
    return parser


@pytest.mark.parametrize('previous', ["", "--pid ", "--file ", "--directory ", "-- ", "> "])
@pytest.mark.parametrize('word,expected', [
    ('$SHTAB_TEST_VAR', "$SHTAB_TEST_VARIABLE "),
    ('${SHTAB_TEST_VAR', "${SHTAB_TEST_VARIABLE} "),
    ('"$SHTAB_TEST_VAR', '"$SHTAB_TEST_VARIABLE" '),
    ('"${SHTAB_TEST_VAR', '"${SHTAB_TEST_VARIABLE}" '),])
def test_bash_variable_completion(change_dir, bash_var_parser, previous, word, expected):
    parser = bash_var_parser
    completion = shtab.complete(parser, shell='bash', preamble="export SHTAB_TEST_VARIABLE=123")
    lines = bash_candidates(completion, [f"test {previous}{word}"], change_dir)
    assert lines == [f"test {previous}{expected}"]


def test_bash_fallback_does_not_complete_filenames(change_dir, bash_var_parser):
    parser = bash_var_parser
    (change_dir / 'test_file.txt').touch()
    completion = shtab.complete(parser, shell='bash')
    assert bash_candidates(completion, ["test --pid test_f"], change_dir) == ["test --pid test_f"]


@fix_shell
def test_fallbacks(shell, test_parser):
    completion = complete(test_parser, shell)
    assert 'hidden' not in completion
    assert "delete something" not in completion, "expected description to override help"
    if shell == 'zsh':
        assert '"--exclude-from[exclude patterns file]:excl:_files"' in completion, (
            "expected metavar: excl")
        assert "create:'create something'" in completion
        assert "delete:'myprog delete desc'" in completion
        assert "list:'myprog list'" in completion
    elif shell == 'fish':
        assert "-a create -d 'create something'" in completion
        assert "-a delete -d 'myprog delete desc'" in completion
        assert "-a list -d 'myprog list'" in completion


@fix_shell
def test_quote_prog(shell):
    parser = ArgumentParser(prog="tool; echo INJECTED")
    parser.add_argument('--flag', choices=['a', 'b'])
    completion = complete(parser, shell)
    if shell == 'bash':
        assert completion.rstrip().endswith("'tool; echo INJECTED'")
    elif shell == 'zsh':
        assert "#compdef tool; echo INJECTED" in completion
        assert "-N 'tool; echo INJECTED'" in completion
    elif shell == 'tcsh':
        assert "complete tool\\;\\ echo\\ INJECTED \\" in completion
    elif shell == 'fish':
        assert "complete -c tool\\;\\ echo\\ INJECTED -e" in completion
    elif shell == 'powershell':
        assert "CommandName 'tool; echo INJECTED'" in completion
    else:
        raise KeyError("unknown shell")
