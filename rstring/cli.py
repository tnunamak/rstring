import argparse
import logging
import os
import subprocess
import sys

from .utils import (
    check_rsync, run_rsync, validate_rsync_args,
    gather_code, interactive_mode, get_tree_string, copy_to_clipboard,
    parse_gitignore
)

from .git import filter_ignored_files, ignored_paths
from .ref import RefError, snapshot, list_snapshot, snapshot_options

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


# rsync options whose value may be a separate word. Keep their order and
# values; only a standalone operand names rstring's one source directory.
RSYNC_VALUES = {
    '--include', '--exclude', '--filter', '-f', '--include-from', '--exclude-from',
    '--files-from', '--min-size', '--max-size', '--modify-window', '--bwlimit',
    '--timeout', '--contimeout', '--chmod', '--chown', '--usermap', '--groupmap',
    '--out-format', '--log-format', '--log-file', '--log-file-format',
    '--backup-dir', '--suffix', '--partial-dir', '--temp-dir', '-T',
    '--compare-dest', '--copy-dest', '--link-dest', '--rsync-path', '--rsh', '-e',
    '--address', '--port', '--sockopts', '--password-file',
    '--block-size', '-B', '--compress-level', '--skip-compress',
    '--checksum-choice', '--compress-choice', '--max-delete', '--stop-at',
    '--stop-after', '--remote-option', '-M', '--info', '--debug', '--iconv',
    '--write-batch', '--only-write-batch', '--read-batch', '--max-alloc', '--checksum-seed',
    '--outbuf', '--early-input', '--protocol', '--stderr', '--copy-as', '--cc', '--zc', '--zl', '-@',
}
RSYNC_SHORT_VALUES = 'feTBM@'


def takes_next_word(arg):
    """True for an rsync option whose value is the next word, also at the end of a group such as -avf."""
    if arg in RSYNC_VALUES:
        return True
    if arg.startswith('--') or not arg.startswith('-'):
        return False
    first = next((i for i, letter in enumerate(arg) if letter in RSYNC_SHORT_VALUES), None)
    return first == len(arg) - 1


def parse_target_directory(args, directory=None):
    target_dir, remaining_args, i = directory, [], 0
    while i < len(args):
        arg = args[i]
        if arg in ('-C', '--directory'):
            if i + 1 >= len(args):
                raise ValueError("-C/--directory requires a directory argument")
            if target_dir is not None:
                raise ValueError("Specify only one directory.")
            target_dir, i = args[i + 1], i + 2
        elif arg.startswith('--directory='):
            if target_dir is not None:
                raise ValueError("Specify only one directory.")
            target_dir, i = arg.split('=', 1)[1], i + 1
        elif takes_next_word(arg):
            if i + 1 >= len(args):
                raise ValueError(f"{arg} requires a value.")
            remaining_args.extend(args[i:i + 2])
            i += 2
        elif arg.startswith('-'):
            remaining_args.append(arg)
            i += 1
        else:
            if target_dir is not None:
                raise ValueError("Specify only one directory.")
            target_dir, i = arg, i + 1
    return os.path.abspath(target_dir if target_dir is not None else '.'), remaining_args


def warn_includes(patterns):
    has = lambda option: any(x == option or x.startswith(option + '=') for x in patterns)
    if has('--include') and not has('--exclude'):
        print("Warning: --include alone still includes other files; add --include='*/' before your includes and --exclude='*' last to select only those files.", file=sys.stderr)


def get_default_patterns():
    """Conservative default: include everything, let gitignore filter."""
    return ['--include=*/']


class ArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(1, f"Error: {message}\n")


def main():
    parser = ArgumentParser(
        description="Stringify code with rsync filtering.",
        epilog="""
Examples:
  rstring                           # All files (gitignore filtered)
  rstring --include='*/' --include='*.py' --exclude='*'  # Only Python files
  rstring -C /path/to/project       # Different directory
  rstring --ref v1.0 -nc             # Files at a commit, branch or tag
  rstring --changed-since main -nc   # Files changed since main, as committed
  rstring --exclude='test*' --include='*/' --include='*.js' --exclude='*'  # JavaScript except tests

For frequently used patterns, create shell aliases:
  alias rstring-py="rstring --exclude='test*' --include='*/' --include='*.py' --exclude='*'"
  alias rstring-web="rstring --include='*/' --include='*.js' --include='*.css' --include='*.html' --exclude='*'"
        """,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False
    )

    parser.add_argument("-C", "--directory", action="append", help="Change to directory before processing")
    parser.add_argument("-i", "--interactive", action="store_true", help="Enter interactive mode")
    parser.add_argument("-nc", "--no-clipboard", action="store_true", help="Don't copy output to clipboard")
    parser.add_argument("-pl", "--preview-length", type=int, metavar="N",
                        help="Show only the first N lines of each file")
    parser.add_argument("-s", "--summary", action="store_true", help="Print a summary including a tree of files")
    parser.add_argument("-id", "--include-dirs", action="store_true",
                        help="Include empty directories in output and summary")
    parser.add_argument("-ng", "--no-gitignore", action="store_false", dest="use_gitignore",
                        help="Don't use .gitignore patterns")

    parser.add_argument("--ref", metavar="REF", help="Collect the files as they are at a commit, branch or tag, without checking it out")
    parser.add_argument("--changed-since", metavar="REF", help="Only files that changed since REF, as they are at --ref (default: HEAD). For a branch that has moved on, since the point where yours split off")

    args, unknown_args = parser.parse_known_args()
    if args.preview_length is not None and args.preview_length < 0:
        parser.error("--preview-length requires a nonnegative integer")
    git_mode = args.ref is not None or args.changed_since is not None

    if not git_mode and not check_rsync():
        print("Error: rsync is not installed on this system. Please install rsync and try again.", file=sys.stderr)
        return 1

    # Parse target directory from -C flag or positional args
    try:
        if args.directory and len(args.directory) > 1:
            raise ValueError("Specify only one directory.")
        target_dir, rsync_args_base = parse_target_directory(unknown_args, args.directory[0] if args.directory else None)
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    # Validate target directory exists
    if not git_mode and not os.path.isdir(target_dir):
        print(f"Error: Directory '{target_dir}' does not exist.", file=sys.stderr)
        return 1

    warn_includes(rsync_args_base)
    if git_mode:
        if args.interactive:
            print("Error: interactive filtering is not available with Git revision options.", file=sys.stderr)
            return 1
        original_cwd = os.getcwd()
        try:
            snapshot_options(rsync_args_base or get_default_patterns())
            with snapshot(target_dir, 'HEAD' if args.ref is None else args.ref, args.changed_since) as (directory, selected, comparison):
                if not selected:
                    if args.changed_since is not None and not comparison:
                        print("No changed files.", file=sys.stderr)
                        return 0
                    print("No files matched.", file=sys.stderr)
                    return 1
                os.chdir(directory)
                try:
                    patterns = rsync_args_base or get_default_patterns()
                    file_list = [f for f in list_snapshot(patterns)
                                 if f in selected or (os.path.isdir(f) and any(p.startswith(f + os.sep) for p in selected))]
                    collected = []
                    result = gather_code(file_list, args.preview_length, args.include_dirs, collected)
                    tree = get_tree_string(collected, include_dirs=args.include_dirs, use_color=False)
                    colored_tree = get_tree_string(collected, include_dirs=args.include_dirs)
                    num_files = sum(os.path.isfile(f) for f in collected)
                finally:
                    os.chdir(original_cwd)
        except RefError as e:
            print(f"Error: {e}", file=sys.stderr)
            return 1
    else:
        # Use provided patterns or conservative default
        if rsync_args_base:
            rsync_args = rsync_args_base
        else:
            rsync_args = get_default_patterns()

        # In repositories Git decides what is ignored. The standalone
        # .gitignore approximation is only for folders Git does not manage.
        try:
            ignored = ignored_paths(target_dir) if args.use_gitignore else None
        except ValueError as e:
            print(f"Error: {e}", file=sys.stderr)
            return 1
        if args.use_gitignore and ignored is None:
            gitignore_path = os.path.join(target_dir, '.gitignore')
            if os.path.isfile(gitignore_path):
                rsync_args = parse_gitignore(gitignore_path) + rsync_args
            else:
                print(f"Warning: No .gitignore file found in {target_dir}. Use --no-gitignore to ignore .gitignore patterns", file=sys.stderr)

        rsync_args.append('.')

        # Change to target directory for rsync execution
        original_cwd = os.getcwd()
        try:
            os.chdir(target_dir)

            try:
                if not validate_rsync_args(rsync_args):
                    print("Error: Invalid rsync arguments. Please check and try again.", file=sys.stderr)
                    return 1

                if args.interactive:
                    rsync_args = interactive_mode(rsync_args, args.include_dirs)

                file_list = run_rsync(rsync_args)
            except (subprocess.CalledProcessError, OSError):
                print("Error: rsync could not list the requested files; nothing was collected.", file=sys.stderr)
                return 1

            if args.use_gitignore:
                try:
                    file_list = filter_ignored_files(target_dir, file_list, ignored)
                except ValueError as e:
                    print(f"Error: {e}", file=sys.stderr)
                    return 1

            collected = []
            result = gather_code(file_list, args.preview_length, args.include_dirs, collected)
            tree = get_tree_string(collected, include_dirs=args.include_dirs, use_color=False)
            colored_tree = get_tree_string(collected, include_dirs=args.include_dirs)
            num_files = sum(os.path.isfile(f) for f in collected)

        finally:
            os.chdir(original_cwd)

    if not result:
        print("No files matched.", file=sys.stderr)
        return 1

    if args.summary:
        from datetime import datetime
        lines = len(result.splitlines())
        chars = len(result)
        tokens = chars // 4  # Rough estimate: 1 token ≈ 4 characters
        result_with_summary = ["### COLLECTION SUMMARY ###", "",
                               "The following files have been collected using the rstring command.",
                               "Binary files are truncated to the first 32 bytes.", "", f"Files: {num_files}",
                               f"Lines: {lines}",
                               f"Characters: {chars:,}",
                               f"Tokens (est.): ~{tokens:,}",
                               f"Collected at: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}", "", tree, "",
                               "### FILE CONTENTS ###", result]

        result = "\n".join(result_with_summary)

    if args.no_clipboard:
        try:
            print()
            print(result, flush=True)
        except BrokenPipeError:
            # Suppress a second error during Python's own stdout flush.
            with open(os.devnull, 'w') as sink:
                os.dup2(sink.fileno(), sys.stdout.fileno())
            return 0
    else:
        print(colored_tree) if len(colored_tree) > 0 else None
        chars = len(result)
        tokens = chars // 4  # Rough estimate: 1 token ≈ 4 characters
        print(f"Preparing to copy {chars:,} chars (~{tokens:,} tokens).", flush=True)
        if chars > 1_000_000:
            print("Large output: use --summary --no-clipboard to inspect the collection, or --preview-length and --exclude to limit it.", flush=True)
        if not copy_to_clipboard(result):
            print("Nothing was copied. Run rstring --no-clipboard to print the result instead.", file=sys.stderr)
            return 1

        lines = len(result.splitlines())
        action = f"Copied {lines} lines ({chars:,} chars, ~{tokens:,} tokens) from {num_files} files to clipboard"
        target_info = f" from {target_dir}" if target_dir != original_cwd else ""
        if 'RSTRING_TESTING' not in os.environ:
            print(f"{action}{target_info}")


if __name__ == "__main__":
    raise SystemExit(main())
