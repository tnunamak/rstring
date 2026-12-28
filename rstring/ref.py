"""Read committed file content without touching the checkout or its index."""
import contextlib
import os
from pathlib import Path
import re
import subprocess
import tempfile


class RefError(ValueError):
    pass


def _git(cwd, *args):
    # Local objects only: no fetch, checkout, filters, submodule commands or worktrees.
    proc = subprocess.run(['git', '-C', str(cwd), *args], stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env={**os.environ, 'GIT_OPTIONAL_LOCKS': '0', 'GIT_NO_LAZY_FETCH': '1'})
    if proc.returncode:
        raise RefError('Git could not read the requested repository state.')
    return proc.stdout


def _commit(root, name):
    try:
        return _git(root, 'rev-parse', '--verify', '--end-of-options', name + '^{commit}').decode('ascii').strip()
    except RefError:
        shallow = _git(root, 'rev-parse', '--is-shallow-repository').strip() == b'true'
        if shallow:
            raise RefError(f"Unknown or unavailable Git revision {name!r}; this is a shallow clone and may lack the commit.") from None
        raise RefError(f"Unknown Git revision {name!r}.") from None


def _safe_relative(raw):
    name = os.fsdecode(raw)
    parts = name.split('/')
    if any(p in ('', '.', '..') or p.lower() == '.git' for p in parts) or os.path.isabs(name) or (os.sep != '/' and os.sep in name):
        raise RefError('Git tree contains an unsafe path.')
    return Path(*parts)


def _blobs(root, entries, out):
    """A single batch reader avoids one Git process per blob. Never dereference links."""
    if not entries:
        return
    env = {**os.environ, 'GIT_OPTIONAL_LOCKS': '0', 'GIT_NO_LAZY_FETCH': '1'}
    with subprocess.Popen(['git', '-C', str(root), 'cat-file', '--batch'], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env) as proc:
        try:
            for path, oid, mode in entries:
                proc.stdin.write(oid + b'\n'); proc.stdin.flush()
                header = proc.stdout.readline().split()
                if len(header) != 3 or header[0] != oid or header[1] != b'blob':
                    raise RefError('A requested Git blob is unavailable (possibly a shallow/partial clone).')
                remaining = int(header[2]); dest = out / path
                dest.parent.mkdir(parents=True, exist_ok=True)
                with dest.open('xb') as f:
                    while remaining:
                        block = proc.stdout.read(min(remaining, 65536))
                        if not block:
                            raise RefError('Git blob ended unexpectedly.')
                        f.write(block); remaining -= len(block)
                if proc.stdout.read(1) != b'\n':
                    raise RefError('Git blob response is incomplete.')
                if mode == b'100755':
                    dest.chmod(0o700)
            proc.stdin.close()
            if proc.wait():
                raise RefError('Git could not finish reading blobs.')
        finally:
            if proc.poll() is None:
                proc.kill()


@contextlib.contextmanager
def snapshot(directory, ref='HEAD', since=None):
    try:
        root = Path(os.fsdecode(_git(directory, 'rev-parse', '--show-toplevel').rstrip(b'\n')))
        prefix = _git(directory, 'rev-parse', '--show-prefix').rstrip(b'\n')
    except (RefError, FileNotFoundError):
        raise RefError('Not a Git repository (or Git is unavailable).') from None
    target = _commit(root, ref)
    changed = None
    if since is not None:
        # An older commit is its own common ancestor; for a branch that moved
        # on, only what changed on this side counts.
        try:
            other = _git(root, 'merge-base', _commit(root, since), target).decode('ascii').strip()
        except RefError as error:
            if str(error).startswith('Unknown'):
                raise
            raise RefError(f"{since!r} and {ref!r} have no common history here; a shallow clone may lack it.") from None
        changed = set(_git(root, 'diff', '--no-ext-diff', '--no-textconv', '--no-renames', '--name-only', '-z', other, target, '--').split(b'\0'))
    entries = []
    ignored = None
    # Read tree entries by hash, no checkout, no export-ignore/filter behavior.
    for record in _git(root, 'ls-tree', '-r', '-z', target).split(b'\0'):
        if not record:
            continue
        meta, raw = record.split(b'\t', 1)
        mode, kind, oid = meta.split()
        if not raw.startswith(prefix):
            continue
        # The legacy collector does not serialize symlink targets or fetch submodules.
        if mode not in (b'100644', b'100755') or kind != b'blob':
            continue
        entry = (_safe_relative(raw[len(prefix):]), oid, mode)
        if changed is not None and raw not in changed:
            if raw == prefix + b'.gitignore':
                ignored = entry
            continue
        entries.append(entry)
    with tempfile.TemporaryDirectory(prefix='rstring-ref-') as tmp:
        # Preserve the name shown at the root of the tree.
        out = Path(tmp) / Path(directory).resolve().name
        out.mkdir()
        _blobs(root, entries + ([ignored] if ignored else []), out)
        yield out, {str(p) for p, _, _ in entries}, changed is not None


def _bytes(option, value):
    """A size as rsync writes it: 100, 1.5k, 1K and 1KiB count in 1024s, 1KB in 1000s."""
    match = re.fullmatch(r'(\d+(?:\.\d+)?)(?:([bkmgt])(ib|b)?)?([+-]1)?', value.lower())
    if not match or (match[2] == 'b' and match[3]):
        raise RefError(f'{option} does not understand the size {value!r}.')
    base = 1000 if match[3] == 'b' else 1024
    return int(float(match[1]) * base ** 'bkmgt'.index(match[2] or 'b')) + int(match[4] or 0)


def list_snapshot(args):
    """Rsync's existing filter language, but only safe snapshot-local options."""
    allowed = ('--include', '--exclude', '--max-size', '--min-size')
    valid = []
    smallest, largest = 0, None
    i = 0
    while i < len(args):
        arg = args[i]
        if arg in allowed:
            i += 1
            if i == len(args):
                raise RefError(f'{arg} requires a value.')
            arg += '=' + args[i]
        if any(arg.startswith(a + '=') for a in allowed):
            # rsync ignores the size limits when it only lists files.
            option, value = arg.split('=', 1)
            if option == '--min-size':
                smallest = _bytes(option, value)
            elif option == '--max-size':
                largest = _bytes(option, value)
            else:
                valid.append(arg)
        elif arg != '.':
            raise RefError(f'Git revision mode does not accept {arg!r}; use -C and include/exclude or size filters.')
        i += 1
    try:
        proc = subprocess.run(['rsync', '-ain', '--list-only', *valid, '.'],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
    except FileNotFoundError:
        raise RefError('rsync is not installed; install rsync to apply Git revision filters.') from None
    except subprocess.CalledProcessError:
        raise RefError('Invalid rsync filters for the selected Git revision.') from None
    paths = []
    for line in proc.stdout.splitlines():
        match = re.match(rb'^\S+\s+\S+\s+\S+\s+\S+ (.*)$', line)
        if not match:
            continue
        raw = re.sub(rb'\\#([0-7]{3})', lambda m: bytes([int(m[1], 8)]), match[1])
        if raw == b'.':
            continue
        path = _safe_relative(raw.rstrip(b'/'))
        if not path.exists():
            continue
        if path.is_file():
            size = path.stat().st_size
            if size < smallest or (largest is not None and size > largest):
                continue
        paths.append(str(path))
    return paths
