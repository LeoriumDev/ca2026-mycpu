#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Tests of the Git hooks and scripts/chain.sh, in scratch repositories.

Each test copies the hooks into a new repository, installs them with scripts/install-git-hooks and
makes real commits, so what is tested is what a contributor gets: the rules of the commit-msg hook
(the seven rules of https://cbea.ms/git-commit/), the same rules on a stored commit, the Change-Id
that a squash leaves several of, the advice after a rewrite, the guard of post-commit during a
rebase, the file names that pre-commit refuses (also where wc pads its count, as on macOS), what
prepare-commit-msg writes, the installer, the check of the prerequisites, and the spelling check.
"""

import os
import re
import shutil
import subprocess
import tempfile
import unittest

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(SCRIPTS)
FILES = [
    "common.sh", "chain.sh", "commit-msg.hook", "commitlog.sh", "post-commit.hook", "post-rewrite.hook",
    "pre-commit.hook", "pre-push.hook", "prepare-commit-msg.hook", "install-git-hooks", "check-prereq.sh",
    "repo.sh", "aspell-pws",
]
GOOD = "Add a line to the file\n\nThe file gets one more line so that a test has a change to commit.\nThe line says what the change is for.\n"
needs_aspell = unittest.skipUnless(shutil.which("aspell") and "en" in subprocess.run(["aspell", "dump", "dicts"], capture_output=True, text=True).stdout.split(), "needs aspell-en")


class Repo:
    """A scratch repository with the hooks of this tree installed."""

    def __init__(self, install=True):
        self.dir = tempfile.mkdtemp(prefix="hooktest.")
        self.env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com", GIT_COMMITTER_NAME="t",
                        GIT_COMMITTER_EMAIL="t@example.com", GIT_CONFIG_NOSYSTEM="1", HOME=self.dir)
        self.env.pop("CHAIN_BASE", None)
        self.git("init", "-q", ".")
        self.git("config", "commit.gpgsign", "false")
        os.makedirs(os.path.join(self.dir, "scripts"))
        os.makedirs(os.path.join(self.dir, "tools"))
        for name in FILES:
            shutil.copy(os.path.join(SCRIPTS, name), os.path.join(self.dir, "scripts", name))
        shutil.copy(os.path.join(ROOT, "tools", "hashchain.c"), os.path.join(self.dir, "tools", "hashchain.c"))
        self.write("f", "base\n")
        self.git("add", "-A")
        self.git("-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", "base")
        self.base = self.git("rev-parse", "HEAD").stdout.strip()
        self.env["CHAIN_BASE"] = self.base
        if install:
            r = self.run("scripts/install-git-hooks")
            assert r.returncode == 0, r.stdout + r.stderr

    def run(self, *argv, **kw):
        # start_new_session: without a terminal, the hook refuses a message instead of asking
        return subprocess.run(argv, cwd=self.dir, env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, encoding="utf-8", errors="replace", start_new_session=True, **kw)

    def git(self, *args, **kw):
        return self.run("git", *args, **kw)

    def write(self, name, text):
        with open(os.path.join(self.dir, name), "a" if name == "f" and os.path.exists(os.path.join(self.dir, name)) else "w") as f:
            f.write(text)

    def commit(self, message, *flags, hooks=True):
        """Change the file and commit with `message` (hooks=False: with no hook at all)."""
        self.write("f", f"line {len(os.listdir(self.dir))} {self.git('rev-parse', 'HEAD').stdout[:7]}\n")
        self.git("add", "f")
        path = os.path.join(self.dir, ".msg")
        with open(path, "wb") as f:
            f.write(message if isinstance(message, bytes) else message.encode())
        off = [] if hooks else ["-c", "core.hooksPath=/dev/null"]
        return self.git(*off, "commit", "-q", *flags, "-F", path)

    def message(self, rev="HEAD"):
        return self.git("log", "-1", "--format=%B", rev).stdout

    def close(self):
        shutil.rmtree(self.dir, ignore_errors=True)


class HookTest(unittest.TestCase):
    def repo(self, **kw):
        r = Repo(**kw)
        self.addCleanup(r.close)
        return r


class MessageRulesTest(HookTest):
    def test_a_good_message_is_stamped(self):
        r = self.repo()
        c = r.commit(GOOD)
        self.assertEqual(c.returncode, 0, c.stdout + c.stderr)
        self.assertRegex(r.message(), r"\nChange-Id: I[0-9a-f]{40}\n")
        self.assertEqual(r.run("scripts/chain.sh", "verify").returncode, 0)

    def test_each_rule_refuses_its_message(self):
        subject = "Add a line to the file"
        body = "\n\nThe file gets one more line so that a test has a change to commit.\n"
        cases = [
            ("no blank line after the subject", f"{subject}\nThe file gets one more line right under it.\n", "Separate subject from body"),
            ("a subject over 50 characters", "Add a line to the file so that the test has something to commit" + body, "Limit the subject line"),
            ("a lowercase subject", "add a line to the file" + body, "Capitalize the subject line"),
            ("a period at the end", subject + "." + body, "Do not end the subject line with a period"),
            ("a body line over 72 characters", subject + "\n\n" + "The file gets one more line so that a test has a change to commit and this line is long.\n", "Wrap the body at 72"),
            ("parentheses in the subject", "Add a line (the second) to the file" + body, "parentheses"),
            ("a conventional commit subject", "feat: add a line to the file" + body, "conventional commit"),
            ("a single word", "Add" + body, "single-word"),
        ]
        for what, message, fragment in cases:
            with self.subTest(what):
                r = self.repo()
                c = r.commit(message)
                self.assertNotEqual(c.returncode, 0, what)
                self.assertIn(fragment, c.stdout + c.stderr)
                self.assertEqual(r.git("rev-parse", "HEAD").stdout.strip(), r.base, "nothing was committed")

    def test_a_latin1_byte_leaves_the_abusive_language_check_on(self):
        for body in (b"The caf\xe9 menu is damn long.\n", b"The caf\xe9 menu is short.\nThe other menu is damn long.\n"):
            with self.subTest(body):
                r = self.repo()
                r.env["LC_ALL"] = "C.UTF-8"
                c = r.commit(b"Add a line to the file\n\n" + body)
                self.assertNotEqual(c.returncode, 0)
                self.assertIn("Avoid using abusive words", c.stdout + c.stderr)

    def test_a_latin1_byte_leaves_the_backtick_check_on(self):
        r = self.repo()
        r.env["LC_ALL"] = "C.UTF-8"
        c = r.commit(b"Add a line to the file\n\nThe caf\xe9 `menu` is short.\n")
        self.assertNotEqual(c.returncode, 0)
        self.assertIn("Avoid using backticks", c.stdout + c.stderr)

    def test_a_latin1_byte_leaves_the_chinese_check_on(self):
        r = self.repo()
        # force strict decoding: Python 3.15's UTF-8 mode reads the byte anyway, and the test must fail without the hook's own PYTHONIOENCODING
        r.env.update(LC_ALL="C.UTF-8", PYTHONIOENCODING="utf-8:strict")
        c = r.commit(b"Add a line to the file\n\nPrint \"caf\xe9\" in the French version.\n" + "Show the label \"\u4e2d\u6587\" in the menu.\n".encode())
        self.assertNotEqual(c.returncode, 0)
        self.assertIn("appears to be written in Chinese", c.stdout + c.stderr)

    def test_the_stored_message_is_checked_with_the_same_rules(self):
        r = self.repo()
        self.assertEqual(r.commit(GOOD).returncode, 0)
        self.assertEqual(r.run("scripts/commit-msg.hook", "--stored", "HEAD").returncode, 0)
        # a commit that skipped the hooks, with a message that breaks rule 1
        c = r.commit("Add a line to the file\nNo blank line under the subject.\n", "--no-verify")
        self.assertEqual(c.returncode, 0)
        s = r.run("scripts/commit-msg.hook", "--stored", "HEAD")
        self.assertEqual(s.returncode, 1)
        self.assertIn("Separate subject from body", s.stdout)
        log = r.run("scripts/commitlog.sh")
        self.assertNotEqual(log.returncode, 0)
        self.assertIn("Breaks the message rules", log.stdout + log.stderr)

    def test_a_missing_commit_is_an_error(self):
        r = self.repo()
        self.assertEqual(r.run("scripts/commit-msg.hook", "--stored", "deadbeef").returncode, 2)

    def test_a_failed_aspell_is_reported(self):
        r = self.repo()
        bin_dir = tempfile.mkdtemp(prefix="hooktest.bin.")
        self.addCleanup(shutil.rmtree, bin_dir, True)
        aspell = os.path.join(bin_dir, "aspell")
        with open(aspell, "w") as f:
            f.write('#!/bin/sh\n[ "$1" = dump ] && echo en && exit\nprintf "@(#) fake\\n# tpyo 0\\n\\n"\nexit 1\n')  # lists the English dictionary, and reports a misspelling before it fails
        os.chmod(aspell, 0o755)
        r.env["PATH"] = bin_dir + os.pathsep + r.env["PATH"]
        for check in (r.commit(GOOD), r.run("scripts/commit-msg.hook", "--stored", "HEAD")):
            self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
            self.assertIn("failed: the spelling is not checked", check.stderr)


@needs_aspell
class SpellingTest(HookTest):
    def test_correct_words_pass(self):
        subject = "Add a line to the file"
        cases = [
            # aspell rejects Verilator's on every dictionary (Verilator is only
            # in aspell-pws) and the other possessives on aspell-en 2026.02.25
            ("possessives of known words", "Follow Verilator's warning in the file\n\nChisel's output and the task's tests follow the question's wording.\n"),
            ("a possessive of a file name", subject + "\n\nAll of hashchain's code is in one file.\n"),
            ("a quoted span", subject + "\n\nThe line quotes 'chnages' and \"teh\" from the task's text.\n"),
            ("typos in a comment and a trailer", subject + "\n\nThe file gets one more line.\n\n# exmaple\nCloses: exmaple\n"),
            ("two double-quoted spans", subject + "\n\nRename the \"teh\" and \"tset\" entries in the table.\n"),
            ("a quoted span in the subject", "Fix typo 'recieve' in the parser\n\nThe file gets one more line.\n"),
            ("a possessive with a typographic apostrophe", subject + "\n\nFollow Verilator\u2019s warning in the file.\n"),
            ("a possessive with a typographic apostrophe in the subject", "Follow Verilator\u2019s warning in the file\n\nThe file gets one more line.\n"),
            ("a possessive at the end of a line", subject + "\n\nThe output follows Verilator's\nrules of the file.\n"),
            ("a possessive between underscores", subject + "\n\nFollow _Verilator's_ warning in the file.\n"),
            ("a possessive after a parenthesis", subject + "\n\nSince main()'s stack doesn't fit in '.bss', move it.\n"),
            ("a quoted span at the start of a line", subject + "\n\n'teh' starts the line of the file.\n"),
            ("quoted spans that start with an s", subject + "\n\nRun f('s/teh/','s/teh/',$'s/teh/',x='s/teh/',y=['s/teh/'],{'s/teh/'}).\nPrint x+'s'+'-teh' and x+'s_teh' with sed 's/teh/the/'.\n"),
            ("a possessive inside a quoted span", subject + "\n\nThe line quotes 'the hook's tset' from the file.\n"),
            ("two quoted spans one character apart", subject + "\n\nRename the 'foo' 'teh' entries in the table.\n"),
            ("a quoted span next to em dashes", subject + "\n\nA step\u2014'teh'\u2014is quoted in the file.\n"),
            ("a quoted span before a no-break space", subject + "\n\nThe line quotes 'teh'\u00a0from the file.\n"),
            ("quoted spans next to other symbols", subject + "\n\nThe line quotes 'chnages'\u2026and 'teh'\u2192'tset',\n\U0001f389'teh' and 'tset'\uff0ctoo.\n"),
            ("two file names joined by an em dash", subject + "\n\nRename trace.vcd\u2014wave.fst in the test.\n"),
            ("a contraction inside a quoted span", subject + "\n\nThe example says 'don't chnages' in the file.\n"),
            ("a word with two apostrophes inside a quoted span", subject + "\n\nThe example says 'wouldn't've chnages' in the file.\n"),
            ("an apostrophe next to a digit inside a quoted span", subject + "\n\nThe line quotes 'alu = 4'd3' and 'the ISCA'25 tset' in the file.\n"),
            ("words glued to a double-quoted span", "Replace the\"old\"parser with the new one\n\nThe file gets one more line.\n"),
            ("sized Verilog literals", subject + "\n\nUse 8'hFF instead of 8'h00, 8'sd5, 4'b1xxz or 32'hFFFF_FFFF.\nUse 1'b0?enable:disable there.\n"),
            ("an empty quoted span", subject + "\n\n'' is printed when the '--vcd' flag is missing.\n"),
            ("quoted spans next to a URL", subject + "\n\nSee https://example.com/'s '--vcd' flag and https://example.com/?x='y' for '--vcd'.\n"),
            ("several URLs on a line", subject + "\n\nSee https://example.com/ and https://example.com/damn https://example.com/?x='y' first.\n"),
            ("URLs with an apostrophe", subject + "\n\nSee 'https://example.com/a', https://example.com/Amdahl's_law or https://example.com/Ones'_complement for '--vcd'.\n"),
            # aspell rejects deadbeef and cafebabe, so a hash left in the text
            # fails the commit
            ("two commit hashes one character apart", subject + "\n\nIt reverts commit deadbeef1/commit cafebabe2 of the file.\n"),
            ("commit hashes next to symbols outside ASCII", subject + "\n\nSee commit deadbeef1\u2014commit cafebabe2, \u201ccommit deadbeef1\u201d and\n\u2018commit cafebabe2\u2019 in the file.\n"),
            ("a commit hash at the start of a sentence", subject + "\n\nCommit deadbeef1 changed the file.\n"),
            ("commit hashes after a quoted title", subject + "\n\nIt reverts commit \"Fix teh typo\" deadbeef1 and\ncommit 'Fix teh typo' " + "cafebabe" * 5 + "\n"),
            ("a possessive after a commit hash that ends in a digit", subject + "\n\nIt reverts commit cd96c47's changes to the file.\n"),
            ("a typographic possessive after a commit hash that ends in a digit", subject + "\n\nIt reverts commit cd96c47\u2019s changes to the file.\n"),
            ("a possessive after a commit hash in the subject", "Revert commit cd96c47's changes\n\nThe file gets one more line.\n"),
        ]
        for what, message in cases:
            with self.subTest(what):
                c = self.repo().commit(message)
                self.assertEqual(c.returncode, 0, c.stdout + c.stderr)

    def test_each_misspelling_is_reported(self):
        subject = "Add a line to the file"
        cases = [
            ("a misspelled possessive in the subject", "Follow questoin's wording in the file\n\nThe file gets one more line.\n", "non-American English words: questoin"),
            ("a typo in a subject that looks like a trailer", "Closes: teh line of the file\n\nThe file gets one more line.\n", "non-American English words: teh"),
            ("a misspelled possessive in the body", subject + "\n\nThe line follows the questoin's wording.\n", "non-American English words: questoin"),
            ("a misspelled possessive after a longer word in the subject", "Check the output\n\nThe outpu's value is wrong.\n", "[line 3]"),
            ("a misspelled possessive after a longer word in the body", subject + "\n\nFollow Verilator in the first example.\nFollow Verilat's warning in the second example.\n", "[line 4]"),
            ("a typo after a longer name that aspell skips", subject + "\n\nOpen trace.vcd.gz in the viewer.\nThe vcd size is small.\n", "[line 4]"),
            ("a typo after a comment and a trailer", subject + "\n\n# exmaple\nCloses: exmaple\nThe line has a tpyo in it.\n", "[line 5]"),
            ("a typo that aspell takes for a plural", subject + "\n\nThe line names two softwares.\n", "non-American English words: softwares"),
            ("a typo after a dot at the start of a line", subject + "\n\n.gitignroe gets one more line.\n", "non-American English words: gitignroe"),
            ("a typo between two possessives", subject + "\n\nThe question's prediction and the defualt's results.\n", "non-American English words: defualt"),
            ("a typo in the words between two possessives", subject + "\n\nThe default's value chnages the question's wording.\n", "non-American English words: chnages"),
            ("a typo after a possessive with a letter outside ASCII", subject + "\n\nThe caf\u00e9's chnages affect users' files.\n", "non-American English words: chnages"),
            ("a typo after a contraction with a letter outside ASCII", subject + "\n\nThe caf\u00e9'll chnage the users' files.\n", "non-American English words: chnage"),
            ("a typo between two contractions", subject + "\n\nThe line doesn't chnage what the file isn't.\n", "non-American English words: chnage"),
            ("a typo between 's and a contraction", subject + "\n\nDrop the 's of a word and teh typo, don't keep it.\n", "non-American English words: teh"),
            ("a typo between two empty quoted spans", subject + "\n\n'' and teh '' are the same.\n", "non-American English words: teh"),
            ("a typo run on from a hash of hex letters", subject + "\n\nIt reverts commit defacedtpyo of the file.\n", "non-American English words: defacedtpyo"),
            ("a typo run on from a hash with digits", subject + "\n\nIt reverts commit 1a2b3c4tpyo of the file.\n", "non-American English words: tpyo"),
            ("a letter outside ASCII run on from a hash", subject + "\n\nIt reverts commit deadbeef\u00e9 of the file.\n", "non-American English words: deadbeef\u00e9"),
            ("a typo after a commit hash", subject + "\n\nIn commit 2fa9cfd feedbac from the hook went to the wrong file.\n", "non-American English words: feedbac"),
            ("a typo after the possessive of commit", subject + "\n\nThe commit's feedbac is clear.\n", "non-American English words: feedbac"),
            ("a typo after the typographic possessive of commit", subject + "\n\nThe commit\u2019s feedbac is clear.\n", "non-American English words: feedbac"),
            ("a typo of six hex letters after commit", subject + "\n\nThe commit addded a line to the file.\n", "non-American English words: addded"),
            ("a typo after recommit", subject + "\n\nPlease recommit feedbac today.\n", "non-American English words: feedbac"),
            ("a typo after pre_commit", subject + "\n\nCall pre_commit feedbac today.\n", "non-American English words: feedbac"),
            ("a typo after commit with a letter outside ASCII before it", subject + "\n\nFix \u00e9commit feedbac today.\n", "non-American English words: feedbac"),
            ("a typo after a quoted span and two spaces", subject + "\n\n'foo'  chnages the file.\n", "non-American English words: chnages"),
            ("a typo between two double-quoted spans", subject + "\n\nThe \"foo\" line chnages the \"bar\" line.\n", "non-American English words: chnages"),
            ("a typo in a line that starts with one space", subject + "\n\n * The line has a tpyo in it.\n", "non-American English words: tpyo"),
        ]
        for what, message, fragment in cases:
            with self.subTest(what):
                r = self.repo()
                c = r.commit(message)
                self.assertNotEqual(c.returncode, 0, what)
                # "$": the line must end after the word, so a warning that keeps
                # the 's ("questoin's") does not pass as "questoin"
                self.assertRegex(c.stdout + c.stderr, re.compile(re.escape(fragment) + "$", re.M))
                self.assertEqual(r.git("rev-parse", "HEAD").stdout.strip(), r.base, "nothing was committed")

    def test_a_typo_after_an_indented_line_is_shown_on_its_line(self):
        c = self.repo().commit("Add a line to the file\n\nThe file gets one more line:\n\n  exmaple\nThe line has a tpyo in it.\n")
        self.assertNotEqual(c.returncode, 0)
        self.assertRegex(c.stdout + c.stderr, re.compile(r"^The line has a tpyo in it\..*\[line 6\]", re.M))
        self.assertNotIn("exmaple", c.stdout + c.stderr)

    def test_a_typographic_apostrophe_is_read_in_the_c_locale(self):
        r = self.repo()
        r.env["LC_ALL"] = "C"
        c = r.commit("Add a line to the file\n\nThe line doesn\u2019t end in the file.\n")
        self.assertEqual(c.returncode, 0, c.stdout + c.stderr)

    def test_a_latin1_byte_leaves_the_body_checked(self):
        # aspell takes \xc1\xb4 for a letter and prints it, and there macOS awk needs LC_ALL=C
        for line in (b"The caf\xe9 menu is short.", b"The caf\xe9 menu lists \xc1\xb4eh."):
            with self.subTest(line):
                r = self.repo()
                r.env["LC_ALL"] = "C.UTF-8"
                c = r.commit(b"Add a line to the file\n\n" + line + b"\nThe line has a tpyo in it.\n")
                self.assertNotEqual(c.returncode, 0)
                self.assertRegex(c.stdout + c.stderr, re.compile(r"^The line has a tpyo in it\..*\[line 4\]", re.M))


class ChangeIdTest(HookTest):
    def test_a_latin1_byte_keeps_the_whole_message(self):
        r = self.repo()
        r.env["LC_ALL"] = "C.UTF-8"
        # a change to a source file needs a body, so the hook has to count these lines too
        os.makedirs(os.path.join(r.dir, "software"))
        r.write("software/x.c", "int x;\n")
        r.git("add", "software/x.c")
        c = r.commit(b"Add a line to the file\n\nPrint \"caf\xe9\" in the menu.\nKeep this line of the file.\n")
        self.assertEqual(c.returncode, 0, c.stdout + c.stderr)
        # git stores the Latin-1 byte as UTF-8
        self.assertRegex(r.message(), "\nPrint \"caf\u00e9\" in the menu.\nKeep this line of the file.\n\nChange-Id: ")
        self.assertEqual(r.commit(b"fixup! Print \"caf\xe9\" in the menu\n").returncode, 0)
        self.assertRegex(r.message(), "^fixup! Print \"caf\u00e9\" in the menu\n\nChange-Id: ")

    def test_a_failed_step_refuses_the_commit(self):
        r = self.repo()
        bin_dir = tempfile.mkdtemp(prefix="hooktest.bin.")
        self.addCleanup(shutil.rmtree, bin_dir, True)
        sed = os.path.join(bin_dir, "sed")
        with open(sed, "w") as f:
            f.write('#!/bin/sh\n"%s" "$@"\nexit 1\n' % shutil.which("sed"))  # does its work and then fails
        os.chmod(sed, 0o755)
        r.env["PATH"] = bin_dir + os.pathsep + r.env["PATH"]
        c = r.commit(GOOD)
        self.assertNotEqual(c.returncode, 0)
        self.assertIn("could not add the Change-Id", c.stderr)
        with open(os.path.join(r.dir, ".git", "COMMIT_EDITMSG")) as f:
            self.assertEqual(f.read(), GOOD, "the message is left as it is")

    def test_a_squash_message_with_several_change_ids_keeps_one(self):
        r = self.repo()
        two = GOOD + "\nChange-Id: I" + "1" * 40 + "\nChange-Id: I" + "2" * 40 + "\n"
        c = r.commit(two)
        self.assertEqual(c.returncode, 0, c.stdout + c.stderr)
        self.assertEqual(len(re.findall(r"^Change-Id:", r.message(), re.M)), 1)
        self.assertIn("consolidated", c.stderr)
        self.assertEqual(r.run("scripts/chain.sh", "verify").returncode, 0)

    def test_verify_names_a_commit_with_several_ids_and_rechain_repairs_it(self):
        r = self.repo()
        self.assertEqual(r.commit(GOOD).returncode, 0)
        two = GOOD + "\nChange-Id: I" + "1" * 40 + "\nChange-Id: I" + "2" * 40 + "\n"
        self.assertEqual(r.commit(two, hooks=False).returncode, 0)  # what a squash made without the hooks leaves
        v = r.run("scripts/chain.sh", "verify")
        self.assertNotEqual(v.returncode, 0)
        self.assertIn("2 Change-Id trailers", v.stdout + v.stderr)
        fix = r.run("scripts/chain.sh", "rechain")
        self.assertEqual(fix.returncode, 0, fix.stdout + fix.stderr)
        self.assertEqual(len(re.findall(r"^Change-Id:", r.message(), re.M)), 1)
        self.assertEqual(r.run("scripts/chain.sh", "verify").returncode, 0)
        self.assertIn("\nRechained: yes\n", r.message())

    @needs_aspell
    def test_a_rechained_commit_passes_commitlog(self):
        r = self.repo()
        self.assertEqual(r.commit(GOOD, hooks=False).returncode, 0)
        fix = r.run("scripts/chain.sh", "rechain")
        self.assertEqual(fix.returncode, 0, fix.stdout + fix.stderr)
        self.assertIn("\nRechained: yes\n", r.message())
        log = r.run("scripts/commitlog.sh")
        self.assertEqual(log.returncode, 0, log.stdout + log.stderr)

    def test_the_rechained_trailer_is_not_body_text(self):
        r = self.repo()
        os.makedirs(os.path.join(r.dir, "software"))
        r.write("software/x.c", "int x;\n")
        r.git("add", "software/x.c")
        self.assertEqual(r.commit("Add a source file\n\nRechained: yes\n", hooks=False).returncode, 0)
        s = r.run("scripts/commit-msg.hook", "--stored", "HEAD")
        self.assertNotEqual(s.returncode, 0)
        self.assertIn("oversimplified", s.stdout + s.stderr)

    def test_a_longer_rechained_line_is_still_checked(self):
        r = self.repo()
        long = GOOD + "\nRechained: " + " ".join(["yes"] * 20) + "\n"
        self.assertEqual(r.commit(long, hooks=False).returncode, 0)
        s = r.run("scripts/commit-msg.hook", "--stored", "HEAD")
        self.assertNotEqual(s.returncode, 0)
        self.assertIn("Wrap the body at 72 characters", s.stdout + s.stderr)

    def test_post_rewrite_advises_and_never_fails(self):
        r = self.repo()
        self.assertEqual(r.commit(GOOD).returncode, 0)
        quiet = r.run(".git/hooks/post-rewrite", "amend")
        self.assertEqual((quiet.returncode, quiet.stderr), (0, ""))
        self.assertEqual(r.commit(GOOD, "--no-verify").returncode, 0)  # no Change-Id: the chain breaks
        advice = r.run(".git/hooks/post-rewrite", "rebase")
        self.assertEqual(advice.returncode, 0)
        self.assertIn("scripts/chain.sh rechain", advice.stderr)

    def test_post_commit_leaves_the_chain_alone_during_a_rebase(self):
        r = self.repo()
        self.assertEqual(r.commit(GOOD).returncode, 0)
        # a commit with a Change-Id that is not the link of the chain, made with no hook at all
        wrong = GOOD + "\nChange-Id: I" + "a" * 40 + "\n"
        self.assertEqual(r.commit(wrong, hooks=False).returncode, 0)
        broken = r.git("rev-parse", "HEAD").stdout.strip()
        os.makedirs(os.path.join(r.dir, ".git", "rebase-merge"))
        self.assertEqual(r.run(".git/hooks/post-commit").returncode, 0)
        self.assertEqual(r.git("rev-parse", "HEAD").stdout.strip(), broken, "a rebase's commits are not amended")
        shutil.rmtree(os.path.join(r.dir, ".git", "rebase-merge"))
        self.assertEqual(r.run(".git/hooks/post-commit").returncode, 0)
        self.assertNotEqual(r.git("rev-parse", "HEAD").stdout.strip(), broken, "outside a rebase it repairs HEAD")
        self.assertEqual(r.run("scripts/chain.sh", "verify").returncode, 0)


class BinaryFileTest(HookTest):
    def commit_binary(self, r, name):
        os.makedirs(os.path.dirname(os.path.join(r.dir, name)) or r.dir, exist_ok=True)
        with open(os.path.join(r.dir, name), "wb") as f:
            f.write(bytes(range(256)))
        r.git("add", name)
        return r.commit(GOOD)

    def test_an_undeclared_binary_file_is_refused(self):
        r = self.repo()
        p = self.commit_binary(r, "blob.bin")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("not declared in .gitattributes", p.stdout + p.stderr)

    def test_an_empty_file_is_not_binary(self):
        r = self.repo()
        r.write("empty.bin", "")
        r.git("add", "empty.bin")
        p = r.commit(GOOD)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def test_a_binary_file_that_gitattributes_declares_is_committed(self):
        r = self.repo()
        r.write(".gitattributes", "/doc/*.png binary\n")
        r.git("add", ".gitattributes")
        p = self.commit_binary(r, "doc/a.png")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


class FilenameTest(HookTest):
    NAME = "報告.txt"  # a file name in Chinese

    def repo_with(self, padded):
        """A repository whose hooks see the count of wc padded, as the wc of macOS prints it, or not."""
        r = self.repo()
        if padded:
            bin_dir = tempfile.mkdtemp(prefix="hooktest.bin.")
            self.addCleanup(shutil.rmtree, bin_dir, True)
            wc = os.path.join(bin_dir, "wc")
            with open(wc, "w") as f:
                f.write('#!/bin/sh\nout=$("%s" "$@") || exit\nprintf "%%8s\\n" "$(echo $out)"\n' % shutil.which("wc"))
            os.chmod(wc, 0o755)
            r.env["PATH"] = bin_dir + os.pathsep + r.env["PATH"]
        return r

    def test_a_non_ascii_name_is_refused_when_added_or_renamed(self):
        for padded in (False, True):
            for how in ("added", "renamed"):
                with self.subTest(how=how, padded=padded):
                    r = self.repo_with(padded)
                    if how == "added":
                        r.write(self.NAME, "notes\n")
                        r.git("add", self.NAME)
                    else:
                        r.write("report.txt", "notes\n")
                        r.git("add", "report.txt")
                        self.assertEqual(r.commit(GOOD).returncode, 0)
                        r.git("mv", "report.txt", self.NAME)  # staged as a rename, not as an addition
                    head = r.git("rev-parse", "HEAD").stdout
                    c = r.commit(GOOD)
                    self.assertNotEqual(c.returncode, 0)
                    self.assertIn("Non-ASCII filename detected", c.stdout + c.stderr)
                    self.assertEqual(r.git("rev-parse", "HEAD").stdout, head, "nothing was committed")

    def test_ascii_names_pass_also_with_a_padded_count(self):
        for padded in (False, True):
            with self.subTest(padded=padded):
                r = self.repo_with(padded)
                r.write("report.txt", "notes\n")
                r.git("add", "report.txt")
                c = r.commit(GOOD)
                self.assertEqual(c.returncode, 0, c.stdout + c.stderr)
                r.git("mv", "report.txt", "summary.txt")
                c = r.commit(GOOD)
                self.assertEqual(c.returncode, 0, c.stdout + c.stderr)

    def test_a_tracked_non_ascii_name_can_still_be_edited(self):
        for padded in (False, True):
            with self.subTest(padded=padded):
                r = self.repo_with(padded)
                r.write(self.NAME, "notes\n")
                r.git("add", self.NAME)
                self.assertEqual(r.commit(GOOD, hooks=False).returncode, 0)  # a name already in the tree
                self.assertEqual(r.run("scripts/chain.sh", "rechain").returncode, 0)
                r.write(self.NAME, "more notes\n")
                r.git("add", self.NAME)
                c = r.commit(GOOD)
                self.assertEqual(c.returncode, 0, c.stdout + c.stderr)


class PrepareCommitMsgTest(HookTest):
    def test_only_an_empty_new_message_gets_the_rules(self):
        r = self.repo()
        path = os.path.join(r.dir, "m")
        for source, text, rules in ((None, "", True), ("message", "", False), ("squash", "", False), ("merge", "", False),
                                    (None, "Already written\n", False)):
            with open(path, "w") as f:
                f.write(text)
            argv = ["scripts/../.git/hooks/prepare-commit-msg", path] + ([source] if source else [])
            hook = r.run(*argv)
            self.assertEqual(hook.returncode, 0, hook.stderr)
            with open(path) as f:
                got = f.read()
            self.assertEqual("Seven Rules" in got, rules, (source, text))
            if not rules:
                self.assertEqual(got, text)


class InstallerTest(HookTest):
    HOOKS = ["pre-commit", "commit-msg", "post-commit", "pre-push", "prepare-commit-msg", "post-rewrite"]

    def test_install_check_uninstall(self):
        r = self.repo(install=False)
        self.assertNotEqual(r.run("scripts/install-git-hooks", "--check").returncode, 0)
        self.assertEqual(r.run("scripts/install-git-hooks").returncode, 0)
        for h in self.HOOKS:
            self.assertTrue(os.path.islink(os.path.join(r.dir, ".git", "hooks", h)), h)
        self.assertEqual(r.run("scripts/install-git-hooks").returncode, 0, "twice is the same")
        self.assertEqual(r.run("scripts/install-git-hooks", "--check").returncode, 0)
        self.assertEqual(r.run("scripts/install-git-hooks", "--uninstall").returncode, 0)
        for h in self.HOOKS:
            self.assertFalse(os.path.lexists(os.path.join(r.dir, ".git", "hooks", h)), h)

    def test_a_hook_that_is_not_ours_is_left_alone(self):
        r = self.repo(install=False)
        mine = os.path.join(r.dir, ".git", "hooks", "pre-commit")
        with open(mine, "w") as f:
            f.write("#!/bin/sh\necho mine\n")
        os.chmod(mine, 0o755)
        i = r.run("scripts/install-git-hooks")
        self.assertNotEqual(i.returncode, 0)
        self.assertIn("not ours", i.stdout)
        self.assertIn("pre-commit.local", i.stdout)
        with open(mine) as f:
            self.assertIn("echo mine", f.read())
        self.assertFalse(os.path.islink(mine))
        r.run("scripts/install-git-hooks", "--uninstall")
        self.assertTrue(os.path.exists(mine), "uninstall removes only our links")

    def test_a_hooks_path_is_reported(self):
        r = self.repo(install=False)
        r.git("config", "core.hooksPath", "elsewhere")
        i = r.run("scripts/install-git-hooks")
        self.assertNotEqual(i.returncode, 0)
        self.assertIn("core.hooksPath", i.stdout)


class PrerequisiteTest(HookTest):
    def test_the_tools_of_this_machine_pass(self):
        r = self.repo(install=False)
        p = r.run("scripts/check-prereq.sh")
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertIn("bash", p.stdout)

    def test_a_missing_compiler_is_named_with_its_fix(self):
        r = self.repo(install=False)
        r.env["CC"] = "no-such-compiler-for-the-test"
        p = r.run("scripts/check-prereq.sh")
        self.assertEqual(p.returncode, 1)
        self.assertIn("install a C compiler", p.stdout)
        # and the installer refuses to go on without it
        self.assertNotEqual(r.run("scripts/install-git-hooks").returncode, 0)


if __name__ == "__main__":
    unittest.main()
