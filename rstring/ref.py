"""Read committed file content without touching the checkout or its index."""
import contextlib
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from .utils import parse_rsync_output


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
        chosen = _git(root, 'rev-parse', '--verify', '--end-of-options', name + '^{commit}').decode('ascii').strip()
    except RefError:
        shallow = _git(root, 'rev-parse', '--is-shallow-repository').strip() == b'true'
        if shallow:
            raise RefError(f"Unknown or unavailable Git revision {name!r}; this is a shallow clone and may lack the commit.") from None
        raise RefError(f"Unknown Git revision {name!r}.") from None

    # Git's short-name precedence is retained. An annotated tag is compared by its
    # peeled commit. NAME~1 and NAME^ start from the same choice; NAME@{1} is always the branch.
    name = re.split(r'[~^]', name)[0]
    if not name.startswith('refs/'):
        tag, branch = f'refs/tags/{name}', f'refs/heads/{name}'
        try:
            _git(root, 'show-ref', '--verify', '--hash', tag)
            _git(root, 'show-ref', '--verify', '--hash', branch)
            tag_commit = _git(root, 'rev-parse', '--verify', '--end-of-options', tag + '^{commit}').decode('ascii').strip()
            branch_commit = _git(root, 'rev-parse', '--verify', '--end-of-options', branch + '^{commit}').decode('ascii').strip()
        except RefError:
            pass
        else:
            if tag_commit != branch_commit:
                base = _git(root, 'rev-parse', '--verify', '--end-of-options', name + '^{commit}').decode('ascii').strip()
                if base == tag_commit:
                    print(f"Warning: Git revision {name!r} names both a tag and a branch; using the tag. Use {branch} for the branch.", file=sys.stderr)
                elif base == branch_commit:
                    print(f"Warning: Git revision {name!r} names both a tag and a branch; using the branch. Use {tag} for the tag.", file=sys.stderr)
    return chosen


def _safe_relative(raw):
    name = os.fsdecode(raw)
    parts = name.split('/')
    if any(p in ('', '.', '..') or p.lower() == '.git' for p in parts) or os.path.isabs(name) or (os.sep != '/' and os.sep in name):
        raise RefError('Git tree contains an unsafe path.')
    return Path(*parts)


def _blobs(root, entries, out):
    """A single batch reader avoids one Git process per blob. Never dereference links."""
    written = set()
    if not entries:
        return written
    # On a case-insensitive volume, parents with two spellings can silently
    # alias even when the final filenames are different. Preserve the first
    # spelling and report the other rather than silently omitting it in rsync.
    folders = {}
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
                try:
                    parent = out
                    for part in path.parts[:-1]:
                        parent = parent / part
                        key = tuple(p.casefold() for p in parent.relative_to(out).parts)
                        earlier = folders.get(key)
                        if earlier is not None and earlier != parent and parent.exists() and parent.samefile(earlier):
                            raise FileExistsError(str(parent))
                        parent.mkdir(exist_ok=True)
                        folders.setdefault(key, parent)
                    file = dest.open('xb')
                except (FileExistsError, NotADirectoryError, IsADirectoryError):
                    file = None
                    print(f"Warning: Git path {str(path)!r} was left out because its name conflicts with another path on this filesystem.", file=sys.stderr)
                # Drain omitted blobs too, so later paths keep their own content.
                with file if file is not None else contextlib.nullcontext():
                    while remaining:
                        block = proc.stdout.read(min(remaining, 65536))
                        if not block:
                            raise RefError('Git blob ended unexpectedly.')
                        if file is not None:
                            file.write(block)
                        remaining -= len(block)
                if proc.stdout.read(1) != b'\n':
                    raise RefError('Git blob response is incomplete.')
                if file is not None:
                    if mode == b'100755':
                        dest.chmod(0o700)
                    written.add(path)
            proc.stdin.close()
            if proc.wait():
                raise RefError('Git could not finish reading blobs.')
        finally:
            if proc.poll() is None:
                proc.kill()
    return written


@contextlib.contextmanager
def snapshot(directory, ref='HEAD', since=None):
    requested = Path(directory).resolve()
    exists_now = requested.is_dir()
    anchor = requested
    while not anchor.is_dir() and anchor.parent != anchor:
        anchor = anchor.parent
    try:
        root = Path(os.fsdecode(_git(anchor, 'rev-parse', '--show-toplevel').rstrip(b'\n')))
        prefix = _git(anchor, 'rev-parse', '--show-prefix').rstrip(b'\n')
    except (RefError, FileNotFoundError):
        if not exists_now:
            raise RefError(f"Directory {str(requested)!r} does not exist and no Git repository was found.") from None
        raise RefError('Not a Git repository (or Git is unavailable).') from None
    if anchor != requested:
        prefix += os.fsencode(requested.relative_to(anchor).as_posix()) + b'/'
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
        changed = {raw for raw in _git(root, 'diff', '--no-ext-diff', '--no-textconv', '--no-renames', '--name-only', '-z', other, target, '--').split(b'\0') if raw and raw.startswith(prefix)}
    entries = []
    ignored = None
    directory_in_tree = not prefix
    # Read tree entries by hash, no checkout, no export-ignore/filter behavior.
    for record in _git(root, 'ls-tree', '-r', '-z', target).split(b'\0'):
        if not record:
            continue
        meta, raw = record.split(b'\t', 1)
        mode, kind, oid = meta.split()
        if kind == b'commit' and not exists_now and prefix.startswith(raw + b'/'):
            raise RefError(f"{os.fsdecode(raw)!r} was a submodule in Git revision {ref!r}; its files are not kept in this repository.")
        if not raw.startswith(prefix):
            continue
        directory_in_tree = True
        # The legacy collector does not serialize symlink targets or fetch submodules.
        if mode not in (b'100644', b'100755') or kind != b'blob':
            continue
        entry = (_safe_relative(raw[len(prefix):]), oid, mode)
        if changed is not None and raw not in changed:
            if raw == prefix + b'.gitignore':
                ignored = entry
            continue
        entries.append(entry)
    if not exists_now and not directory_in_tree:
        raise RefError(f"Directory {str(requested)!r} does not exist in Git revision {ref!r}.")
    with tempfile.TemporaryDirectory(prefix='rstring-ref-') as tmp:
        # Preserve the name shown at the root of the tree.
        out = Path(tmp) / Path(directory).resolve().name
        out.mkdir()
        written = _blobs(root, entries + ([ignored] if ignored else []), out)
        yield out, {str(p) for p, _, _ in entries if p in written}, bool(changed)


def _bytes(option, value):
    """A size as rsync writes it: 100, 1.5k, 1K and 1KiB count in 1024s, 1KB in 1000s."""
    match = re.fullmatch(r'(\d+(?:\.\d+)?)(?:([bkmgt])(ib|b)?)?([+-]1)?', value.lower())
    if not match or (match[2] == 'b' and match[3]):
        raise RefError(f'{option} does not understand the size {value!r}.')
    base = 1000 if match[3] == 'b' else 1024
    return int(float(match[1]) * base ** 'bkmgt'.index(match[2] or 'b')) + int(match[4] or 0)


def snapshot_options(args):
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
    return valid, smallest, largest


def list_snapshot(args):
    valid, smallest, largest = snapshot_options(args)
    try:
        proc = subprocess.run(['rsync', '-ain', '--list-only', '--exclude=.git', *valid, '.'],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
    except FileNotFoundError:
        raise RefError('rsync is not installed; install rsync to apply Git revision filters.') from None
    except subprocess.CalledProcessError:
        raise RefError('Invalid rsync filters for the selected Git revision.') from None
    paths = []
    for name in parse_rsync_output(proc.stdout):
        path = _safe_relative(os.fsencode(name))
        if not path.exists():
            continue
        if path.is_file():
            size = path.stat().st_size
            if size < smallest or (largest is not None and size > largest):
                continue
        paths.append(str(path))
    return paths
