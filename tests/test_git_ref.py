import contextlib
import io
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch
import shutil

import pytest

from rstring import cli
from rstring.ref import snapshot, list_snapshot, RefError


def git(repo, *args):
    return subprocess.check_output(['git', '-C', str(repo), *args], stderr=subprocess.DEVNULL).decode().strip()


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / 'repo with space'; root.mkdir()
    git(root, 'init', '-q', '-b', 'main')
    git(root, 'config', 'user.name', 'Fixture')
    git(root, 'config', 'user.email', 'fixture@example.invalid')
    (root / 'src').mkdir()
    (root / 'src' / 'a  ب.txt').write_text('first\nsecond\n')
    (root / 'src' / 'bin').write_bytes(b'\0abc')
    (root / 'src' / '.gitignore').write_text('*.ignore\n')
    (root / 'gone').write_text('deleted')
    (root / 'link').symlink_to('/etc/passwd')
    git(root, 'add', '.'); git(root, 'commit', '-qm', 'one'); git(root, 'update-index', '--add', '--cacheinfo', '160000,' + git(root, 'rev-parse', 'HEAD') + ',module'); git(root, 'commit', '-qm', 'gitlink'); git(root, 'tag', 'v1')
    git(root, 'checkout', '-qb', 'topic')
    (root / 'gone').unlink(); (root / 'src' / 'a  ب.txt').write_text('changed\n')
    (root / 'new.txt').write_text('new'); git(root, 'add', '-A'); git(root, 'commit', '-qm', 'two')
    (root / 'src' / 'a  ب.txt').write_text('working only'); (root / 'staged.txt').write_text('staged'); git(root, 'add', 'staged.txt')
    return root


def test_revision_and_unchanged_checkout(repo):
    before = git(repo, 'status', '--porcelain=v1', '-z')
    with snapshot(repo, 'v1') as (out, chosen, compare):
        assert not compare and 'gone' in chosen and 'link' not in chosen and 'module' not in chosen
        assert (out / 'src' / 'a  ب.txt').read_text() == 'first\nsecond\n'
        assert (out / 'src' / 'bin').read_bytes() == b'\0abc'
        assert not (out / 'link').exists()
    assert not out.exists()
    assert git(repo, 'status', '--porcelain=v1', '-z') == before
    assert git(repo, 'branch', '--show-current') == 'topic'


def test_changed_since_and_subdir(repo):
    with snapshot(repo, 'topic', since='main') as (out, chosen, compare):
        assert compare and chosen == {'src/a  ب.txt', 'new.txt'}
        assert (out / 'src' / 'a  ب.txt').read_text() == 'changed\n'
    with snapshot(repo / 'src', 'topic', since='main') as (out, chosen, compare):
        assert chosen == {'a  ب.txt'}
        assert (out / '.gitignore').read_text() == '*.ignore\n'
    with snapshot(repo, 'topic', since='topic') as (_, chosen, _):
        assert not chosen
    # main moves on: what changed there is not what this branch changed.
    tree = git(repo, 'rev-parse', 'topic^{tree}')
    commit = git(repo, 'commit-tree', tree, '-p', 'main', '-m', 'same tree on main')
    git(repo, 'update-ref', 'refs/heads/main', commit)
    with snapshot(repo, 'topic', since='main') as (_, chosen, _):
        assert chosen == {'src/a  ب.txt', 'new.txt'}
    with pytest.raises(RefError, match='Unknown Git revision'):
        with snapshot(repo, 'topic', since='not-real'): pass
    lone = git(repo, 'commit-tree', tree, '-m', 'no parent')
    with pytest.raises(RefError, match='no common history'):
        with snapshot(repo, 'topic', since=lone): pass


def test_nonrepo_unknown_and_shallow(repo, tmp_path, monkeypatch):
    monkeypatch.setenv('GIT_CEILING_DIRECTORIES', str(tmp_path.parent))
    with pytest.raises(RefError, match='Not a Git repository'):
        with snapshot(tmp_path): pass
    with pytest.raises(RefError, match='Unknown Git revision'):
        with snapshot(repo, 'not-real'): pass
    shallow = tmp_path / 'shallow'; git(tmp_path, 'clone', '-q', '--depth=1', repo.as_uri(), str(shallow))
    with pytest.raises(RefError, match='shallow clone'):
        with snapshot(shallow, 'v1'): pass


def test_snapshot_rsync_parser_and_guard(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path('a  ب.txt').write_text('x'); Path(' leading').write_text('y')
    output = '-rw-r--r-- 1 2026/12/28 12:00:00 a  ب.txt\n-rw-r--r-- 1 2026/12/28 12:00:00  leading\n'.encode()
    with patch('rstring.ref.subprocess.run') as run:
        run.return_value.stdout = output
        assert list_snapshot(['--include=*.txt', '--exclude', '*.ignore']) == ['a  ب.txt', ' leading']
        assert run.call_args.args[0][-1] == '.'
        with pytest.raises(RefError, match='does not accept'):
            list_snapshot(['../../outside'])
        assert run.call_count == 1


def test_git_cli_uses_snapshot_data_and_preserves_legacy(repo):
    args = ['rstring', '-C', str(repo / 'src'), '--ref', 'v1', '-nc', '-pl', '1']
    with patch.object(sys, 'argv', args), patch.object(cli, 'list_snapshot', return_value=['a  ب.txt', 'bin']), contextlib.redirect_stdout(io.StringIO()) as out:
        assert cli.main() is None
    assert out.getvalue() == '\n--- a  ب.txt ---\nfirst\n\n--- bin ---\n[Binary file, first 32 bytes: 00616263]\n'
    with patch.object(sys, 'argv', ['rstring', '-C', str(repo), '--ref', 'topic', '--changed-since', 'topic', '-nc']), contextlib.redirect_stderr(io.StringIO()) as err:
        assert cli.main() == 0 and 'No changed files.' in err.getvalue()
    with patch.object(sys, 'argv', ['rstring', '-C', str(repo), '-nc']), patch.object(cli, 'check_rsync', return_value=True), patch.object(cli, 'validate_rsync_args', return_value=True), patch.object(cli, 'run_rsync', return_value=['new.txt']), patch.object(cli, 'snapshot', side_effect=AssertionError('Legacy should not open a snapshot')), contextlib.redirect_stdout(io.StringIO()) as out:
        assert cli.main() is None
    assert out.getvalue() == '\n--- new.txt ---\nnew\n'


@pytest.mark.skipif(not shutil.which('rsync'), reason='rsync system binary unavailable')
def test_real_rsync_filtered_revision(repo):
    args = ['rstring', '-C', str(repo), '--ref', 'topic', '-nc', '--exclude=*.txt']
    with patch.object(sys, 'argv', args), contextlib.redirect_stdout(io.StringIO()) as out:
        assert cli.main() is None
    assert 'a  ب.txt' not in out.getvalue() and 'new.txt' not in out.getvalue() and 'bin' in out.getvalue()


@pytest.mark.skipif(not shutil.which('rsync'), reason='rsync system binary unavailable')
def test_size_limits(repo):
    (repo / 'big').write_bytes(b'x' * 1500); git(repo, 'add', 'big'); git(repo, 'commit', '-qm', 'big')
    with snapshot(repo, 'HEAD') as (out, _, _):
        here = os.getcwd(); os.chdir(out)
        try:
            files = lambda *args: {f for f in list_snapshot(list(args)) if os.path.isfile(f)}
            assert 'big' not in files('--max-size=1k') and 'new.txt' in files('--max-size=1k')
            assert files('--min-size', '1.4KB') == {'big'} and 'big' in files('--max-size=1.5KB')
            with pytest.raises(RefError, match='size'):
                files('--max-size=many')
        finally:
            os.chdir(here)


def test_empty_revision_is_not_head(repo):
    with patch.object(sys, 'argv', ['rstring', '-C', str(repo), '--ref', '', '-nc']), contextlib.redirect_stderr(io.StringIO()) as err:
        assert cli.main() == 1
    assert 'Unknown Git revision' in err.getvalue()
