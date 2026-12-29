import binascii
import logging
import os
import platform
import re
import shutil
import shlex
import subprocess
import sys

logger = logging.getLogger(__name__)

from .tree import get_tree_string


def parse_gitignore(gitignore_path):
    if not os.path.exists(gitignore_path):
        return []

    with open(gitignore_path, 'r') as f:
        lines = f.readlines()

    gitignore_patterns = []
    for line in lines:
        line = line.strip()
        if line and not line.startswith(('#', '!')):
            if line.endswith('/'):
                gitignore_patterns.append(f"--exclude={line}*")
            else:
                gitignore_patterns.append(f"--exclude={line}")

    return gitignore_patterns


def check_rsync():
    try:
        subprocess.run(["rsync", "--version"], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return True
    except (subprocess.CalledProcessError, FileNotFoundError):
        return False


def run_rsync(args):
    cmd = ["rsync", "-ain", "--list-only", "--exclude=.git"] + args
    logger.debug(f"Rsync command: {' '.join(cmd)}")

    try:
        result = subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        logger.debug(f"Rsync stdout: {result.stdout}")
        logger.debug(f"Rsync stderr: {result.stderr}")
        return parse_rsync_output(result.stdout)
    except subprocess.CalledProcessError as e:
        logger.error(f"Rsync command failed: {e}")
        logger.error(f"Stdout: {e.stdout}")
        logger.error(f"Stderr: {e.stderr}")
        raise


def validate_rsync_args(args):
    try:
        run_rsync(args)
        return True
    except subprocess.CalledProcessError:
        return False


def parse_rsync_output(output):
    """Read rsync list-only records without changing whitespace in filenames."""
    if isinstance(output, str):
        output = os.fsencode(output)
    file_list = []
    for line in output.split(b'\n'):
        match = re.match(rb'^([-d])\S*\s+\S+\s+\S+\s+\S+ (.*)$', line)
        if not match:
            continue
        raw = re.sub(rb'\\#([0-7]{3})', lambda m: bytes([int(m[1], 8)]), match[2])
        name = os.fsdecode(raw.rstrip(b'/'))
        if not name or any(part in ('', '.', '..') or part.lower() == '.git'
                           for part in name.split('/')) or os.path.isabs(name):
            continue
        file_list.append(name)
    return file_list


def is_binary(file_path):
    try:
        with open(file_path, 'rb') as file:
            return b'\0' in file.read(1024)
    except IOError:
        return False


def gather_code(file_list, preview_length=None, include_dirs=False, collected=None):
    template = "--- {} ---\n{}\n\n"
    result = ""
    for file_path in file_list:
        full_path = file_path
        # Even an explicit rsync option must not turn a link into collected text.
        raw_path = os.path.abspath(full_path)
        if raw_path != os.path.realpath(raw_path):
            continue
        if os.path.isfile(full_path):
            try:
                with open(full_path, 'rb') as file_content:
                    if is_binary(full_path):
                        if preview_length is None or preview_length > 0:
                            file_data = f"[Binary file, first 32 bytes: {binascii.hexlify(file_content.read(32)).decode()}]"
                    else:
                        file_data = file_content.read().decode('utf-8', errors='ignore')
                        file_data = '\n'.join(file_data.splitlines()[:preview_length])
                    if preview_length is None or preview_length > 0:
                        # result += f"--- {file_path} ---\n{file_data}\n\n"
                        result += template.format(file_path, file_data)
                    else:
                        # result += f"--- {file_path} ---\n\n"
                        result += template.format(file_path, "")
                    if collected is not None:
                        collected.append(file_path)
            except Exception as e:
                logger.error(f"Error reading {file_path}: {e}")
        elif include_dirs and os.path.isdir(full_path):
            # result += f"--- {file_path} ---\n[Directory]\n\n"
            result += template.format(file_path, "[Directory]")
            if collected is not None:
                collected.append(file_path)
    return result[:-2]


def interactive_mode(initial_args, include_dirs=False, stdout=sys.stdout):
    args = initial_args.copy()
    while True:
        print(args, file=stdout)
        if not validate_rsync_args(args):
            print("Error: Invalid rsync arguments. Please try again.", file=sys.stderr)
            continue

        file_list = run_rsync(args)
        print("\nCurrent file list:", file=stdout)
        print(get_tree_string(file_list, include_dirs=include_dirs), file=stdout)
        print(f"\nCurrent rsync arguments: {' '.join(args)}", file=stdout)

        action = input("\nEnter an action (a)dd/(r)emove/(e)dit/(d)one: ").lower()
        if action in ['done', 'd']:
            break
        elif action in ['add', 'a']:
            pattern = input("Enter a pattern: ")
            args.extend(['--include', pattern])
        elif action in ['remove', 'r']:
            pattern = input("Enter a pattern: ")
            args.extend(['--exclude', pattern])
        elif action in ['edit', 'e']:
            args_str = input("Enter the new rsync arguments: ")
            new_args = shlex.split(args_str)
            if not any(arg for arg in new_args if not arg.startswith('--')):
                new_args.append('.')
            if validate_rsync_args(new_args):
                args = new_args
            else:
                print("Error: Invalid rsync arguments. Please try again.", file=sys.stderr)
        else:
            print("Invalid action. Please enter 'a', 'r', 'e', or 'd'.", file=stdout)

    return args


def copy_to_clipboard(text):
    system = platform.system()
    try:
        if system == "Darwin":  # macOS
            subprocess.run(["pbcopy"], input=text, text=True, check=True)
        elif system == "Linux":
            command = ["wl-copy"] if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-copy") else ["xclip", "-selection", "clipboard"]
            subprocess.run(command, input=text, text=True, check=True)
        elif system == "Windows":
            subprocess.run(["clip"], input=text, text=True, check=True)
        else:
            print(f"Unsupported platform: {system}")
            return False
        return True
    except subprocess.CalledProcessError as e:
        print(f"Failed to copy to clipboard: {e}")
        return False
    except FileNotFoundError:
        if system == "Linux":
            print("Clipboard tool not found. Install wl-copy (Wayland) or xclip (X11).")
        else:
            print("Clipboard functionality not available.")
        return False
    except (OSError, UnicodeError) as e:  # the tool cannot start, or cannot take a character of the text
        print(f"Failed to copy to clipboard: {e}")
        return False
