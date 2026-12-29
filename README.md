# Rstring: Rsync-Powered Code Stringification

[![PyPI version](https://badge.fury.io/py/rstring.svg)](https://badge.fury.io/py/rstring)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

Rstring is a developer tool that uses [Rsync](https://linux.die.net/man/1/rsync) to efficiently gather and stringify code from your projects. It's designed to streamline the process of preparing code context for AI programming assistants, making it easy to get intelligent insights about your codebase.

<div align="center">
  <img alt="Rstring demo" src="https://github.com/user-attachments/assets/c85106e3-2b02-42ff-b585-4234a58e8b9a" width="600">
  <p><i>Quickly prompt an LLM with your whole project!</i></p>
</div>

## Installation

Rstring requires Python 3.8+ and the rsync system command. Install rsync for your operating system and check that `rsync --version` works before running Rstring. We recommend using `pipx` for installation, as it installs Rstring in an isolated environment, preventing conflicts with other packages.

### Using pipx (recommended)

1. Install pipx if you haven't already. Follow the [official pipx installation guide](https://pipx.pypa.io/stable/installation/) for your operating system.

2. Install Rstring:
   ```bash
   pipx install rstring
   ```

### Using pip

If you prefer to use pip, you can install Rstring with:

```bash
pip install rstring
```

### Updating Rstring

To update Rstring to the latest version:

With pipx:
```bash
pipx upgrade rstring
```

With pip:
```bash
pip install --upgrade rstring
```

For more detailed information about pipx and its usage, refer to the [pipx documentation](https://pipx.pypa.io/stable/).

## Quick Start

Basic usage:
```bash
rstring  # All files (filtered by .gitignore)
```

Work with different directories:
```bash
rstring /path/to/project  # Analyze a specific directory
rstring -C /path/to/project  # Change directory before processing
```

Custom filtering:
```bash
rstring --include='*/' --include='*.py' --exclude='*'  # Only Python files
rstring --exclude='test*' --include='*/' --include='*.js' --exclude='*'  # JavaScript except tests
```

Get help:
```bash
rstring --help
```

Get a tree view of selected files:
```bash
rstring --summary
```

## Advanced Usage

### Custom Filtering

Rstring uses rsync's powerful include/exclude patterns. An include alone does not exclude other files. Rules are checked in order; include directories first so rsync can descend into them, except for explicitly excluded directories. Use one include per extension, and finish with `--exclude='*'` to select only matching files.

```bash
# Include only Python files
rstring --include='*/' --include='*.py' --exclude='*'

# Include web development files, exclude tests
rstring --exclude='test*' --include='*/' --include='*.js' --include='*.css' --include='*.html' --exclude='*'

# Include documentation
rstring --include='*/' --include='*.md' --include='*.rst' --exclude='*'
```

### Another state of a Git repository

Collect the files of a commit, branch or tag without checking it out, or only the files that changed:

```bash
rstring --ref v1.2.0                          # Files at a commit, branch or tag
rstring --changed-since main                  # Files changed since this branch left main
rstring --ref v1.2.0 --changed-since v1.1.0   # Files changed from an older tag to a newer one
```

You get whole files as they are at `--ref` (default: `HEAD`), not a diff. Work that is not committed is left out, and so are deleted files, symbolic links and submodules. Your working folder, index and branch stay as they are, and nothing is fetched: a shallow clone may lack the commit you name.

`-C`, `--include`, `--exclude` and the output options work as usual, and `--min-size` and `--max-size` limit the size of the files. Other rsync options and `--interactive` don't work here. A file that Git stores through a filter, such as Git LFS, comes out as Git stores it.

### Creating Custom Shortcuts

For frequently used patterns, create shell aliases in your `.bashrc` or `.zshrc`:

```bash
# Python source files only
alias rstring-py="rstring --exclude='test*' --include='*/' --include='*.py' --exclude='*'"

# Web development files
alias rstring-web="rstring --exclude='node_modules/' --include='*/' --include='*.js' --include='*.ts' --include='*.css' --include='*.html' --exclude='*'"

# Documentation files
alias rstring-docs="rstring --include='*/' --include='*.md' --include='*.rst' --include='*.txt' --exclude='*'"

# All source code (no tests, docs, or config)
alias rstring-src="rstring --include='src/***' --include='lib/***' --exclude='*'"
```

Usage:
```bash
rstring-py                    # Python files in current directory
rstring-web -C /path/to/app   # Web files in different directory
rstring-docs --summary        # Documentation with tree view
```

### File Preview

Limit output to first N lines of each file:
```bash
rstring --preview-length=10
```

### Gitignore Integration

Inside a Git repository, Rstring collects files Git tracks or says are not ignored, then applies your rsync filters. Tracked files remain eligible even if a later ignore pattern matches them. Git handles negations, nested ignore files and anchored patterns. A submodule or a repository inside the repository follows its own rules. Outside a Git repository, only simple exclusions from the selected folder's `.gitignore` are applied as rsync rules; Git negations and nested ignore files are not interpreted. In revision mode all selected files are tracked.

To ignore .gitignore:
```bash
rstring --no-gitignore
```

Rstring always leaves out `.git` files and directories at every depth, including with `--no-gitignore`. In ordinary mode symbolic links are left out, as in revision mode.

### Interactive mode

Enter interactive mode to continuously preview and select matched files:
```bash
rstring -i
```

## Understanding Rstring

1. **Under the Hood**: Rstring efficiently selects files based on filters by running `rsync --archive --itemize-changes --dry-run --list-only <your filters>`. This means you can use Rsync's powerful include/exclude patterns to customize file selection.

2. **Default Behavior**: When run without specific patterns, rstring includes all files and directories, filtered by Git's tracked/unignored file list (or simple standalone exclusions outside Git).

3. **Output Format**:
   ```
   --- path/to/file1.py ---
   [File contents]

   --- path/to/file2.js ---
   [File contents]
   ```

4. **Binary Files**: Content of binary files is represented as a hexdump preview.

5. **Clipboard Integration**: Output is automatically copied to clipboard unless disabled with `--no-clipboard`. On Linux it uses `wl-copy` when Wayland is active and that tool is installed; otherwise `xclip`.

6. **Git Integration**: By default, Rstring respects .gitignore patterns. Use `--no-gitignore` to ignore them.

## Pro Tips

1. **Start simple**: `rstring` with no arguments gives you everything in your project (filtered by .gitignore).

2. **Refer to Rsync documentation**: Rstring uses Rsync for file selection. Refer to the [Filter Rules](https://linux.die.net/man/1/rsync) section of the rsync man page to understand how include/exclude patterns work.

3. **Create project-specific aliases**: Set up shell aliases for your common file selection patterns.

4. **Use with AI tools**: Rstring is great for preparing code context for AI programming assistants.

5. **Large projects may produce substantial output**: Use `--preview-length` or specific patterns for better manageability.

## Common Patterns

Here are some useful rsync patterns for different scenarios:

```bash
# Python projects
rstring --exclude='__pycache__/' --exclude='test*' --include='*/' --include='*.py' --exclude='*'

# JavaScript/Node.js projects
rstring --exclude='node_modules/' --exclude='test*' --include='*/' --include='*.js' --include='*.ts' --include='*.jsx' --include='*.tsx' --exclude='*'

# Web projects (frontend)
rstring --exclude='dist/' --exclude='build/' --include='*/' --include='*.js' --include='*.ts' --include='*.css' --include='*.html' --include='*.vue' --include='*.svelte' --exclude='*'

# Documentation only
rstring --include='*/' --include='*.md' --include='*.rst' --include='*.txt' --exclude='*'

# Configuration files
rstring --include='*/' --include='*.json' --include='*.yaml' --include='*.yml' --include='*.toml' --include='*.ini' --exclude='*'

# Source code only (exclude tests, docs, config)
rstring --include='src/***' --include='lib/***' --exclude='*'
```

## Exit codes for scripts

Starting in 0.5.0, a failed clipboard transfer, missing directory or invalid option returns exit code 1 rather than success. An empty collection now also returns exit code 1 and leaves the clipboard untouched. A `--changed-since` comparison with genuinely no changes is still successful (exit code 0); changes consisting only of deleted files or links have no files to copy and return 1.

## Support and Contributing

- **Issues and feature requests**: [GitHub Issues](https://github.com/tnunamak/rstring/issues)
- **Contributing**: See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup and guidelines
- **Pull requests welcome!**

## License

Rstring is released under the MIT License. See the [LICENSE](LICENSE) file for details.
