"""Prepare short public highlights from one annotated tag. Never use commit logs."""
import argparse
import os
import re
import subprocess
import sys
from pathlib import Path


def git(*args):
    result = subprocess.run(["git", *args], capture_output=True, timeout=20)
    if result.returncode:
        raise ValueError(f"Git {args[0]} 失败，请核对工作目录和版本标签。")
    return result.stdout.decode("utf-8").rstrip("\r\n")


def verify_version(tag):
    if not re.fullmatch(r"v[0-9]+[.][0-9]+[.][0-9]+", tag):
        raise ValueError("版本标签应为 v主版本.次版本.修订号。")
    source = git("show", "HEAD:pricebook/__init__.py")
    if f'__version__ = "{tag[1:]}"' not in source.splitlines():
        raise ValueError("版本标签与当前提交的程序版本不一致。")


def validate(items):
    if not 1 <= len(items) <= 3 or len(set(items)) != len(items):
        raise ValueError("请提供 1～3 条不重复的简要更新。")
    for text in items:
        if not (1 <= len(text) <= 60 and text == text.strip() and text.isprintable()
                and any(c.isalnum() for c in text) and "://" not in text
                and not any(c in text for c in "@<>[]`#$")):
            raise ValueError("每条更新限 1～60 字，使用单行纯文本，不加链接或提及。")


def create_tag(tag, items):
    verify_version(tag)
    validate(items)
    if git("status", "--porcelain"):
        raise ValueError("工作区尚有未提交内容，请先核实待发布的提交。")
    bullets = "\n".join("- " + item for item in items)
    git("tag", "-a", tag, "-m", "买价簿 " + tag, "-m", bullets, "HEAD")


def read_tag(tag, commit):
    verify_version(tag)
    ref = "refs/tags/" + tag
    if not commit or git("rev-parse", "HEAD") != commit or git("rev-parse", ref + "^{commit}") != commit:
        raise ValueError("当前提交与发版目标不一致。")
    raw = git("for-each-ref", "--format=%(objecttype)%00%(objectname)%00%(contents:subject)%00%(contents:body)", ref)
    kind, oid, title, body = raw.split("\0", 3)
    if kind != "tag" or title != "买价簿 " + tag:
        raise ValueError("请使用带版本标题和简述的附注标签。")
    lines = body.splitlines()
    if any(not line.startswith("- ") for line in lines):
        raise ValueError("标签正文应每行一条，以短横线和空格开始。")
    validate([line[2:] for line in lines])
    return oid, "\n".join(lines)


def export_notes():
    if os.environ.get("GITHUB_REF_TYPE") != "tag":
        raise ValueError("只为版本标签生成发行说明。")
    oid, text = read_tag(os.environ["GITHUB_REF_NAME"], os.environ["GITHUB_SHA"])
    # All body lines begin with a bullet, so none can equal the output delimiter.
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8", newline="\n") as out:
        out.write(f"tag_oid={oid}\nhighlights<<END_NOTES\n{text}\nEND_NOTES\n")


def main():
    parser = argparse.ArgumentParser(description="创建或检查本地附注标签，不推送。")
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("tag")
    create.add_argument("version")
    create.add_argument("items", nargs="+")
    commands.add_parser("check").add_argument("version")
    commands.add_parser("ci")
    args = parser.parse_args()
    if args.command == "ci":
        export_notes()
        return
    if args.command == "tag":
        create_tag(args.version, args.items)
    _, text = read_tag(args.version, git("rev-parse", "HEAD"))
    print("## 本次更新\n\n" + text)


if __name__ == "__main__":
    # Redirected Windows streams may otherwise use the local ANSI encoding.
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and not stream.isatty():
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        main()
    except (ValueError, KeyError, subprocess.TimeoutExpired) as exc:
        sys.exit(str(exc))
