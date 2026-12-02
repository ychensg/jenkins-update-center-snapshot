# Jenkins Update Center snapshot

Daily snapshots of the Jenkins Update Center metadata (`core`, `plugins`, `warnings`, `deprecations`), split into per-plugin JSON files so git diffs stay readable.

Rebuild the upstream single-line JSONP:

```bash
python tools/merge.py --repo .
```

[中文说明](README.zh-CN.md)
