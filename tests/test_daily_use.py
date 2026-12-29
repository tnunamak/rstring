"""Everyday CLI behavior on invented directories, real rsync/Git, fake clipboard."""
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
ENV = {**os.environ, "PYTHONPATH": str(ROOT)}
NEEDS_RSYNC = pytest.mark.skipif(not shutil.which("rsync"), reason="rsync unavailable")
NEEDS_GIT = pytest.mark.skipif(not shutil.which("git"), reason="git unavailable")


def run(folder, *args, env=None):
    return subprocess.run([sys.executable, "-m", "rstring", *args], cwd=folder,
                          env=ENV if env is None else env, capture_output=True, text=True)


def git(folder, *args):
    subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True)


def files(folder, names):
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("invented\n")


def collected(out):
    return {line[4:-4] for line in out.splitlines() if line.startswith("--- ") and line.endswith(" ---")}


@NEEDS_RSYNC
def test_readme_examples_and_include_warning(tmp_path):
    files(tmp_path, ["n.py", "src/a.py", "src/a.js", "b.css", "c.html", "test.js", "misc.txt"])
    readme = (ROOT / "README.md").read_text()
    # Quick Start's only-Python command must actually collect only Python.
    quick = next(line.split("#", 1)[0] for line in readme.splitlines()
                 if line.startswith("rstring ") and "# Only Python files" in line)
    res = run(tmp_path, "-nc", "-ng", *shlex.split(quick)[1:])
    assert res.returncode == 0
    assert collected(res.stdout) == {"n.py", "src/a.py"}
    res = run(tmp_path, "-nc", "-ng", "--include=*.py")
    assert collected(res.stdout) == {"n.py", "src/a.py", "src/a.js", "b.css", "c.html", "test.js", "misc.txt"}
    assert "other files" in res.stderr and "--exclude" in res.stderr
    web = run(tmp_path, "-nc", "-ng", "--include=*/", "--exclude=test*", "--include=*.js",
              "--include=*.css", "--include=*.html", "--exclude=*")
    assert collected(web.stdout) == {"src/a.js", "b.css", "c.html"}
    src = run(tmp_path, "-nc", "-ng", "--include=src/***", "--exclude=*")
    assert collected(src.stdout) == {"src/a.py", "src/a.js"}


@NEEDS_RSYNC
def test_whitespace_names_are_collected_and_counted(tmp_path):
    names = ["two  spaces.py", " leading.txt", "tab\tfile.txt", "plain.txt"]
    if sys.platform == "linux":  # the rsync of macOS writes a line break in a name differently
        names.append("new\nline.txt")
    files(tmp_path, names)
    res = run(tmp_path, "-nc", "-ng", "-s")
    assert res.returncode == 0, res.stderr
    for name in names:
        assert f"--- {name} ---" in res.stdout, repr(name)
    assert f"Files: {len(names)}\n" in res.stdout


@NEEDS_RSYNC
def test_git_metadata_never_collected(tmp_path):
    files(tmp_path, ["top.txt", ".git/objects/invented", "nested/.git/config", "nested/ok.txt", "worktree/.git"])
    for args in [(), ("-ng",), ("--include=*", "-ng")]:
        res = run(tmp_path, "-nc", *args)
        assert res.returncode == 0
        assert collected(res.stdout) == {"top.txt", "nested/ok.txt"}


@NEEDS_RSYNC
@NEEDS_GIT
def test_git_chooses_tracked_and_unignored_before_rsync(tmp_path):
    git(tmp_path, "init", "-q")
    files(tmp_path, [".gitignore", "tracked.log", "keep.log", "drop.log", "build/top", "src/build/nested", "src/a.py"])
    (tmp_path / ".gitignore").write_text("*.log\n!keep.log\n/build\n")
    git(tmp_path, "add", "-f", "tracked.log")
    res = run(tmp_path, "-nc")
    assert collected(res.stdout) == {".gitignore", "tracked.log", "keep.log", "src/build/nested", "src/a.py"}
    res = run(tmp_path, "-nc", "--include=*/", "--include=*.log", "--exclude=*")
    assert collected(res.stdout) == {"tracked.log", "keep.log"}
    sub = run(tmp_path, "-nc", "-C", "src")
    assert collected(sub.stdout) == {"build/nested", "a.py"}
    assert run(tmp_path, "-nc", "-C", "build").returncode == 1


@NEEDS_RSYNC
@NEEDS_GIT
def test_files_of_a_submodule_or_nested_repository_are_collected(tmp_path):
    library, app = tmp_path / "library", tmp_path / "app"
    for folder, names in ((library, ["lib.py"]), (app, ["a.py", "kept/drop.log", "kept/forced.log"]), (app / "own", ["n.py"])):
        files(folder, names)
        git(folder, "init", "-q")
    (app / ".gitignore").write_text("*.log\nkept/\n")
    commit = ("-c", "user.name=Fixture", "-c", "user.email=fixture@example.test", "commit", "-qm", "first")
    git(library, "add", ".")
    git(library, *commit)
    git(app, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(library), "vendor")
    git(app, "add", "-f", "kept/forced.log")
    res = run(app, "-nc")
    assert collected(res.stdout) == {".gitignore", ".gitmodules", "a.py", "kept/forced.log", "own/n.py", "vendor/lib.py"}
    # Each repository follows its own rules.
    files(app, ["own/debug.txt", "vendor/debug.txt"])
    (app / "own" / ".gitignore").write_text("debug.txt\n")
    (app / "vendor" / ".gitignore").write_text("debug.txt\n")
    res = run(app, "-nc")
    assert not {"own/debug.txt", "vendor/debug.txt"} & collected(res.stdout)
    assert {"own/n.py", "vendor/lib.py", "own/.gitignore"} <= collected(res.stdout)
    res = run(app, "-nc", "-id")
    assert "vendor" in collected(res.stdout) and "kept/drop.log" not in collected(res.stdout)


@pytest.fixture
def clipboard(tmp_path):
    tools = tmp_path / "tools"
    tools.mkdir()
    target = tmp_path / "board"
    target.write_text("untouched")
    for tool in ("wl-copy", "xclip"):
        script = tools / tool
        script.write_text('#!/bin/sh\nprintf "%s:" "$(basename "$0")" > "$FAKE_BOARD"\ncat >> "$FAKE_BOARD"\n')
        script.chmod(0o755)
    return target, {**ENV, "PATH": str(tools) + os.pathsep + ENV["PATH"], "FAKE_BOARD": str(target)}


@NEEDS_RSYNC
@NEEDS_GIT
def test_empty_match_leaves_clipboard_and_revision_empty_is_error(tmp_path, clipboard):
    board, env = clipboard
    repo = tmp_path / "repo"
    files(repo, ["one.txt"])
    git(repo, "init", "-q")
    git(repo, "add", "one.txt")
    git(repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test", "commit", "-qm", "first")
    for extra in [(), ("--ref", "HEAD")]:
        res = run(repo, "--exclude=*", *extra, env=env)
        assert res.returncode == 1 and "No files matched." in res.stderr
        assert board.read_text() == "untouched"
    res = run(repo, "--changed-since", "HEAD", env=env)
    assert res.returncode == 0 and "No changed files." in res.stderr
    assert board.read_text() == "untouched"


@NEEDS_RSYNC
def test_directory_after_options_and_two_directories(tmp_path):
    files(tmp_path, ["here.txt", "proj/x.py", "proj/y.txt", "elsewhere/z.py"])
    res = run(tmp_path, "-nc", "-ng", "--include=*.py", "proj")
    assert res.returncode == 0
    assert collected(res.stdout) == {"x.py", "y.txt"}
    res = run(tmp_path, "-nc", "-ng", "--include", "*.py", "proj", "elsewhere")
    assert res.returncode == 1 and "one directory" in res.stderr.lower()


@NEEDS_RSYNC
def test_links_are_not_followed_and_documented(tmp_path):
    files(tmp_path, ["inside/one.txt", "outside/two.txt"])
    (tmp_path / "inside" / "link").symlink_to(tmp_path / "outside" / "two.txt")
    res = run(tmp_path / "inside", "-nc", "-ng")
    assert collected(res.stdout) == {"one.txt"}
    assert "ordinary mode" in (ROOT / "README.md").read_text().lower() and "symbolic links" in (ROOT / "README.md").read_text().lower()


@NEEDS_RSYNC
def test_closed_stdout_is_quiet(tmp_path):
    (tmp_path / "huge.txt").write_text("invented\n" * 200000)
    proc = subprocess.Popen([sys.executable, "-m", "rstring", "-nc", "-ng"], cwd=tmp_path, env=ENV,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    proc.stdout.readline()
    proc.stdout.close()
    err = proc.stderr.read().decode()
    proc.wait(timeout=20)
    assert "Traceback" not in err and "BrokenPipeError" not in err


@pytest.mark.skipif(sys.platform != "linux", reason="Wayland is on Linux only")
@NEEDS_RSYNC
@NEEDS_GIT
def test_wayland_clipboard_and_deletion_only(tmp_path, clipboard):
    board, env = clipboard
    repo = tmp_path / "repo"
    files(repo, ["gone.txt"])
    git(repo, "init", "-q")
    git(repo, "add", "gone.txt")
    git(repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test", "commit", "-qm", "first")
    env = {**env, "WAYLAND_DISPLAY": "fake-display"}
    res = run(repo, env=env)
    assert res.returncode == 0 and board.read_text().startswith("wl-copy:")
    if not shutil.which("wl-copy"):  # a real one would take over
        Path(env["PATH"].split(os.pathsep)[0], "wl-copy").unlink()
        res = run(repo, env=env)
        assert res.returncode == 0 and board.read_text().startswith("xclip:")
    before = board.read_text()
    git(repo, "rm", "gone.txt")
    (repo / "link").symlink_to("fake-target")
    git(repo, "add", "link")
    git(repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test", "commit", "-qm", "changed")
    res = run(repo, "--changed-since", "HEAD~1", env=env)
    assert res.returncode == 1 and "No files matched." in res.stderr and "No changed files." not in res.stderr
    assert board.read_text() == before


def test_package_and_exit_code_docs():
    setup = (ROOT / "setup.py").read_text()
    readme = (ROOT / "README.md").read_text()
    assert 'python_requires=">=3.8"' in setup
    assert "tests" in setup and "exclude" in setup
    assert "0.5.0" in readme and "exit code 1" in readme.lower()

@NEEDS_RSYNC
def test_every_documented_include_example(tmp_path):
    names = {"a.py", "src/a.py", "test.py", "__pycache__/a.py", "src/a.js", "test.js",
             "node_modules/a.js", "lib/a.ts", "b.jsx", "b.tsx", "b.css", "c.html",
             "dist/a.css", "build/a.ts", "x.vue", "x.svelte", "README.md", "doc.rst",
             "note.txt", "lib/config.json", "d.yaml", "d.yml", "e.toml", "f.ini"}
    files(tmp_path, names)
    # Expected contents of Quick Start, Advanced, aliases and Common Patterns
    # in README order. Run the actual published commands, not edited copies.
    expected = [
        {"a.py","src/a.py","test.py","__pycache__/a.py"},
        {"src/a.js","node_modules/a.js"},
        {"a.py","src/a.py","test.py","__pycache__/a.py"},
        {"src/a.js","node_modules/a.js","b.css","c.html","dist/a.css"},
        {"README.md","doc.rst"},
        {"a.py","src/a.py","__pycache__/a.py"},
        {"src/a.js","test.js","lib/a.ts","b.css","c.html","dist/a.css","build/a.ts"},
        {"README.md","doc.rst","note.txt"},
        {"src/a.py","src/a.js","lib/a.ts","lib/config.json"},
        {"a.py","src/a.py"},
        {"src/a.js","lib/a.ts","build/a.ts","b.jsx","b.tsx"},
        {"src/a.js","test.js","node_modules/a.js","lib/a.ts","b.css","c.html","x.vue","x.svelte"},
        {"README.md","doc.rst","note.txt"},
        {"lib/config.json","d.yaml","d.yml","e.toml","f.ini"},
        {"src/a.py","src/a.js","lib/a.ts","lib/config.json"},
    ]
    def commands(text):
        out = []
        for line in text.splitlines():
            line = line.strip()
            if "--include" not in line:
                continue
            if line.startswith("alias rstring-"):
                line = line.split('"', 2)[1]
            if line.startswith("rstring "):
                out.append(shlex.split(line, comments=True)[1:])
        return out
    docs = commands((ROOT / "README.md").read_text())
    assert len(docs) == len(expected)
    for options, wanted in zip(docs, expected):
        res = run(tmp_path, "-nc", "-ng", *options)
        assert res.returncode == 0 and collected(res.stdout) == wanted, options
    help_text = run(tmp_path, "--help").stdout
    help_expected = [expected[0], expected[1], expected[5],
                     {"src/a.js","test.js","node_modules/a.js","b.css","c.html","dist/a.css"}]
    help_commands = commands(help_text)
    assert len(help_commands) == len(help_expected)
    for options, wanted in zip(help_commands, help_expected):
        res = run(tmp_path, "-nc", "-ng", *options)
        assert res.returncode == 0 and collected(res.stdout) == wanted, options


@NEEDS_RSYNC
@NEEDS_GIT
def test_revision_keeps_tracked_ignored_file_and_bad_flags_fail(tmp_path):
    files(tmp_path, [".gitignore", "tracked.log"])
    (tmp_path / ".gitignore").write_text("*.log\n")
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", "-f", ".gitignore", "tracked.log")
    git(tmp_path, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test", "commit", "-qm", "first")
    res = run(tmp_path, "--ref", "HEAD", "-nc")
    assert collected(res.stdout) == {".gitignore", "tracked.log"}
    assert run(tmp_path, "--changed-since", "HEAD", "--invalid", "-nc").returncode == 1
    assert run(tmp_path, "--preview-length", "bad", "-nc").returncode == 1
    assert run(tmp_path, "-C", ".", "-C", ".", "-nc").returncode == 1


@NEEDS_RSYNC
@pytest.mark.parametrize("options", [
    ("--write-batch", "BATCH"), ("--max-alloc", "1G"), ("--checksum-seed", "7"),
    ("-avf", "- *.log"), ("-ave", "ssh"),
])
def test_value_of_an_rsync_option_is_not_the_folder(options):
    from rstring.cli import parse_target_directory
    target, rest = parse_target_directory([*options, "proj"])
    assert target == str(Path("proj").resolve()) and rest == list(options)


@NEEDS_RSYNC
@NEEDS_GIT
def test_broken_git_is_named_and_nothing_is_collected(tmp_path):
    git(tmp_path, "init", "-q")
    files(tmp_path, ["a.txt"])
    (tmp_path / ".git" / "index").write_text("broken")
    res = run(tmp_path, "-nc")
    assert res.returncode == 1 and "--- a.txt" not in res.stdout
    assert "--no-gitignore" in res.stderr and "index" in res.stderr


@NEEDS_RSYNC
@NEEDS_GIT
def test_broken_nested_repository_is_named_unless_ignored(tmp_path):
    files(tmp_path, ["a.txt", "mid/m.txt", "mid/build/inner/i.txt"])
    for folder in (tmp_path, tmp_path / "mid", tmp_path / "mid/build/inner"):
        git(folder, "init", "-q")
    (tmp_path / "mid/build/inner/.git/index").write_text("broken")
    res = run(tmp_path, "-nc")
    assert res.returncode == 1 and "--- a.txt" not in res.stdout
    assert "--no-gitignore" in res.stderr and "Traceback" not in res.stderr
    (tmp_path / "mid/.gitignore").write_text("build/\n")
    for seed in "012345":
        res = run(tmp_path, "-nc", env={**ENV, "PYTHONHASHSEED": seed})
        assert collected(res.stdout) == {"a.txt", "mid/.gitignore", "mid/m.txt"}, res.stderr
