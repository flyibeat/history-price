"""Offline checks: use real Git objects in a disposable repository, never push."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import release_notes as notes


class ReleaseNotesTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(temp.name)
        env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        env_patch = patch.dict(os.environ, env, clear=True)
        env_patch.start()
        self.addCleanup(env_patch.stop)
        notes.git("init", "-q")
        notes.git("config", "user.name", "Release Test")
        notes.git("config", "user.email", "ci@localhost")
        Path("pricebook").mkdir()
        Path("pricebook/__init__.py").write_text('__version__ = "1.2.3"\n', encoding="utf-8")
        notes.git("add", "pricebook/__init__.py")
        notes.git("commit", "-qm", "Do not publish the commit message")
        self.sha = notes.git("rev-parse", "HEAD")
        self.tag = "v1.2.3"

    def test_public_text_and_tag_are_passed_verbatim(self):
        items = ["切换单位时保持比价准确。", "支持退出其他设备。", "明细加载提速 20%。"]
        notes.create_tag(self.tag, items)
        with patch.dict(os.environ, GITHUB_REF_TYPE="tag", GITHUB_REF_NAME=self.tag,
                        GITHUB_SHA=self.sha, GITHUB_OUTPUT="result"):
            notes.export_notes()
        oid = notes.git("rev-parse", "refs/tags/" + self.tag)
        expected = "\n".join("- " + item for item in items)
        self.assertEqual(Path("result").read_bytes(),
                         f"tag_oid={oid}\nhighlights<<END_NOTES\n{expected}\nEND_NOTES\n".encode())

    def test_bad_input_creates_no_tag(self):
        for items in ([], [""], ["a"]*2, ["a", "b", "c", "d"], ["超"*61], ["两\n行"], ["@user"]):
            with self.subTest(items=items), self.assertRaises(ValueError):
                notes.create_tag(self.tag, items)
        with self.assertRaises(ValueError):
            notes.create_tag("v1.2.4", ["新功能"])
        self.assertEqual(notes.git("tag", "--list"), "")

    def test_no_lightweight_tags(self):
        notes.git("tag", self.tag)
        with self.assertRaises(ValueError):
            notes.read_tag(self.tag, self.sha)

    def test_ci_revalidates_unstructured_or_long_tag_bodies(self):
        for body in ("", "内部流水记录", "- " + "长"*61, "- 一\n- 二\n- 三\n- 四"):
            with self.subTest(body=body):
                notes.git("tag", "-a", self.tag, "-m", "买价簿 " + self.tag, "-m", body)
                with self.assertRaises(ValueError):
                    notes.read_tag(self.tag, self.sha)
                notes.git("tag", "-d", self.tag)

    def test_commit_and_existing_tag_must_match(self):
        notes.create_tag(self.tag, ["更新"])
        with self.assertRaises(ValueError):
            notes.create_tag(self.tag, ["不能替换"])
        self.assertEqual(notes.read_tag(self.tag, self.sha)[1], "- 更新")
        notes.git("commit", "-qm", "new HEAD", "--allow-empty")
        with self.assertRaises(ValueError):
            notes.read_tag(self.tag, notes.git("rev-parse", "HEAD"))

    def test_branch_never_exports_notes(self):
        with patch.dict(os.environ, GITHUB_REF_TYPE="branch", GITHUB_OUTPUT="result"):
            with self.assertRaises(ValueError):
                notes.export_notes()
        self.assertFalse(Path("result").exists())


if __name__ == "__main__":
    unittest.main()
