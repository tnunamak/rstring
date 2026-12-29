"""Ordinary first-use presentation with fake external commands."""
import contextlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from rstring import cli, tree


class FirstUseTests(unittest.TestCase):
    def test_tree_keeps_sibling_directory_prefixes_as_siblings(self):
        with tempfile.TemporaryDirectory() as folder:
            previous = os.getcwd()
            try:
                os.chdir(folder)
                for path in ("app/main.py", "apple/notes.txt"):
                    p = Path(path)
                    p.parent.mkdir()
                    p.write_text("invented", encoding="utf-8")
                result = tree.get_tree_string(
                    ["app/main.py", "apple/notes.txt"], use_color=False)
                self.assertEqual(result.splitlines(), [
                    Path(folder).name, "├── app", "│   └── main.py",
                    "└── apple", "    └── notes.txt"])
            finally:
                os.chdir(previous)

    def test_negative_preview_refused_before_collection(self):
        err = io.StringIO()
        with patch.object(sys, "argv", ["rstring", "--preview-length=-1"]), \
             patch.object(cli, "check_rsync", return_value=True) as check, \
             patch.object(cli, "validate_rsync_args", side_effect=AssertionError("unexpected validation")), \
             patch("subprocess.run", side_effect=AssertionError("external command")), \
             contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as result:
                cli.main()
            self.assertEqual(result.exception.code, 1)
        check.assert_not_called()
        self.assertIn("nonnegative", err.getvalue())

    def test_failed_second_listing_refuses_output(self):
        out, err = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as folder:
            previous = os.getcwd()
            with patch.object(sys, "argv", ["rstring", "-C", folder, "--no-clipboard", "--no-gitignore"]), \
                 patch.object(cli, "check_rsync", return_value=True), \
                 patch.object(cli, "validate_rsync_args", return_value=True), \
                 patch.object(cli, "run_rsync", side_effect=subprocess.CalledProcessError(23, ["fixture"])), \
                 patch.object(cli, "gather_code") as gather, \
                 patch.object(cli, "copy_to_clipboard") as transfer, \
                 contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                self.assertEqual(cli.main(), 1)
            self.assertEqual(os.getcwd(), previous)
        gather.assert_not_called()
        transfer.assert_not_called()
        self.assertEqual(out.getvalue(), "")
        self.assertIn("rsync could not list", err.getvalue())
