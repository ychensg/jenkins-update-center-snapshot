# Jenkins Update Center snapshot

Daily snapshots of the Jenkins Update Center metadata (`core`, `plugins`, `warnings`, `deprecations`), split into per-plugin JSON files so git diffs stay readable.

A commit is created only when the upstream content actually changes; an unchanged fetch writes nothing. Link `rel` attributes in excerpts are normalized so upstream token reordering never shows up as a diff.

Rebuild the upstream single-line JSONP:

```bash
python tools/merge.py --repo .
```

[中文说明](README.zh-CN.md)
