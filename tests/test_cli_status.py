import contextlib
import io
import os
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from rstring import cli, utils


class CliStatusTests(unittest.TestCase):
    def run_collection(self, text, transferred=True, stdout_only=False):
        output = io.StringIO()
        errors = io.StringIO()
        before_transfer = []

        def transfer(value):
            before_transfer.append(output.getvalue())
            self.assertEqual(value, text)
            return transferred

        with tempfile.TemporaryDirectory() as folder:
            args = ["rstring", "-C", folder, "--no-gitignore"]
            if stdout_only:
                args.append("--no-clipboard")
            with contextlib.ExitStack() as stack:
                stack.enter_context(contextlib.redirect_stdout(output))
                stack.enter_context(contextlib.redirect_stderr(errors))
                stack.enter_context(patch.object(sys, "argv", args))
                stack.enter_context(patch.dict(os.environ))
                os.environ.pop("RSTRING_TESTING", None)
                stack.enter_context(patch.object(cli, "check_rsync", return_value=True))
                stack.enter_context(patch.object(cli, "validate_rsync_args", return_value=True))
                stack.enter_context(patch.object(cli, "run_rsync", return_value=["invented.txt"]))
                stack.enter_context(patch.object(cli, "gather_code", return_value=text))
                stack.enter_context(patch.object(cli, "get_tree_string", return_value="invented.txt"))
                mock_copy = stack.enter_context(patch.object(cli, "copy_to_clipboard", side_effect=transfer))
                stack.enter_context(patch("subprocess.run", side_effect=AssertionError("external command")))
                status = cli.main()
                calls = mock_copy.call_count
        return status, output.getvalue(), errors.getvalue(), before_transfer, calls

    def test_transfer_success_reports_size_first_and_success_after(self):
        status, out, err, seen, calls = self.run_collection("12345678")
        self.assertEqual(calls, 1)
        self.assertIn("8 chars", seen[0])
        self.assertIn("~2 tokens", seen[0])
        self.assertNotIn("Copied", seen[0])
        self.assertIn("Copied", out)
        self.assertFalse(status)

    def test_transfer_failure_is_not_reported_as_success(self):
        status, out, err, seen, calls = self.run_collection("invented", transferred=False)
        self.assertEqual(calls, 1)
        self.assertEqual(status, 1)
        self.assertNotIn("Copied", out)
        self.assertIn("Nothing was copied", err)
        self.assertIn("rstring --no-clipboard", err)

    def test_large_warning_precedes_transfer_without_preventing_copy(self):
        status, out, err, seen, calls = self.run_collection("x" * 1000001)
        self.assertEqual(calls, 1)
        self.assertFalse(status)
        self.assertIn("1,000,001 chars", seen[0])
        self.assertIn("~250,000 tokens", seen[0])
        for term in ("--summary", "--preview-length", "--exclude"):
            self.assertIn(term, seen[0])

    def test_threshold_is_strictly_above_one_million(self):
        status, out, err, seen, calls = self.run_collection("x" * 1000000)
        self.assertEqual(calls, 1)
        self.assertNotIn("--preview-length", seen[0])

    def test_stdout_only_remains_content_without_transfer_or_warning(self):
        status, out, err, seen, calls = self.run_collection("invented", stdout_only=True)
        self.assertEqual(calls, 0)
        self.assertEqual(out, "\ninvented\n")
        self.assertEqual(err, "")

    def test_help_does_not_check_rsync(self):
        output = io.StringIO()
        with patch.object(sys, "argv", ["rstring", "--help"]), \
             patch.object(cli, "check_rsync", return_value=False) as check, \
             contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as result:
                cli.main()
        self.assertEqual(result.exception.code, 0)
        self.assertIn("usage:", output.getvalue())
        check.assert_not_called()

    def test_missing_rsync_returns_nonzero(self):
        errors = io.StringIO()
        with patch.object(sys, "argv", ["rstring"]), \
             patch.object(cli, "check_rsync", return_value=False), \
             contextlib.redirect_stderr(errors):
            self.assertEqual(cli.main(), 1)
        self.assertIn("rsync is not installed", errors.getvalue())

    def test_wrong_input_returns_nonzero(self):
        with tempfile.TemporaryDirectory() as folder:
            for args, valid in ((["-C", os.path.join(folder, "missing")], True), (["-C", folder, "--no-such-flag"], False)):
                with self.subTest(args=args), patch.object(sys, "argv", ["rstring", *args]), \
                     patch.object(cli, "check_rsync", return_value=True), \
                     patch.object(cli, "validate_rsync_args", return_value=valid), \
                     contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(cli.main(), 1)

    def test_module_entry_point_propagates_status(self):
        with patch.object(cli, "main", return_value=1):
            with self.assertRaises(SystemExit) as result:
                runpy.run_module("rstring.__main__", run_name="__main__")
        self.assertEqual(result.exception.code, 1)


class FakeTransferStatusTests(unittest.TestCase):
    def test_success_returns_true(self):
        for platform in ("Linux", "Darwin", "Windows"):
            with self.subTest(platform=platform), patch("platform.system", return_value=platform), \
                 patch("subprocess.run") as run:
                self.assertIs(utils.copy_to_clipboard("invented"), True)
                run.assert_called_once()

    def test_unavailable_transfer_returns_false(self):
        with patch("platform.system", return_value="Linux"), \
             patch("subprocess.run", side_effect=FileNotFoundError), \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertIs(utils.copy_to_clipboard("invented"), False)

    def test_failed_transfer_returns_false(self):
        with patch("platform.system", return_value="Linux"), \
             patch("subprocess.run", side_effect=subprocess.CalledProcessError(1, ["invented"])), \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertIs(utils.copy_to_clipboard("invented"), False)

    def test_text_or_tool_that_cannot_be_used_returns_false(self):
        for error in (UnicodeEncodeError("ascii", "\u2713", 0, 1, "invented"), PermissionError("invented")):
            with self.subTest(error=error), patch("platform.system", return_value="Linux"), \
                 patch("subprocess.run", side_effect=error), contextlib.redirect_stdout(io.StringIO()):
                self.assertIs(utils.copy_to_clipboard("invented"), False)

    def test_unsupported_platform_returns_false(self):
        with patch("platform.system", return_value="Invented"), \
             patch("subprocess.run", side_effect=AssertionError("external command")), \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertIs(utils.copy_to_clipboard("invented"), False)
