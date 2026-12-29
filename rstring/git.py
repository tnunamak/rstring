import os
import subprocess

_UNREAD = object()


def ignored_paths(target_dir):
    """What Git ignores below target_dir, whole folders with a final slash; None outside Git."""
    try:
        result = subprocess.run(['git', 'ls-files', '-oi', '--exclude-standard', '--directory', '-z', '--'],
                                cwd=target_dir, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                env={**os.environ, 'GIT_OPTIONAL_LOCKS': '0', 'LC_ALL': 'C'})
    except FileNotFoundError:
        return None
    if result.returncode:
        if b'not a git repository' in result.stderr:
            return None
        reason = os.fsdecode(result.stderr).strip().split('\n')[0]
        raise ValueError("Git could not say which files are ignored. Repair that, or use --no-gitignore "
                         f"to collect every file. Git's answer: {reason}")
    return {os.fsdecode(raw) for raw in result.stdout.split(b'\0') if raw}


def filter_ignored_files(target_dir, file_list, ignored=_UNREAD):
    """Drop what Git ignores; a submodule or nested repository follows its own rules."""
    if ignored is _UNREAD:
        ignored = ignored_paths(target_dir)
    if ignored is None:
        return file_list
    ignored = set(ignored)

    def is_ignored(path):
        parts = path.split('/')
        return path in ignored or any('/'.join(parts[:n]) + '/' in ignored for n in range(1, len(parts) + 1))

    folders = set()
    for path in file_list:
        parts = path.split('/')[:-1]
        folders.update('/'.join(parts[:n]) for n in range(1, len(parts) + 1))
    # Outer folders first: what they ignore is not asked again.
    for folder in sorted(folders, key=lambda path: path.count('/')):
        inner = os.path.join(target_dir, folder)
        if not is_ignored(folder) and os.path.exists(os.path.join(inner, '.git')):
            try:
                nested = ignored_paths(inner)
            except ValueError as error:
                raise ValueError(f"{folder}: {error}") from None
            ignored.update(f'{folder}/{path}' for path in nested or ())
    if './' in ignored:  # target_dir itself is ignored
        return []

    return [f for f in file_list if not is_ignored(f)]
