# Jenkins 更新中心快照

每天保存 Jenkins 更新中心的元数据（`core`、`plugins`、`warnings`、`deprecations`），按插件拆成独立 JSON 文件，方便查看 git diff。

只有上游内容真正变化时才产生提交；内容未变时不会写入任何文件。

合并回上游的单行 JSONP：

```bash
python tools/merge.py --repo .
```

[English](README.md)
