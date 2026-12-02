#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Rebuild a single-line update-center.json (JSONP) from the split snapshot.

Usage:
    python tools/merge.py --repo .
    python tools/merge.py --repo . -o build/update-center.json
    python tools/merge.py --repo . --plain -o build/update-center.json
    python tools/merge.py --repo . --stdout | head -c 200

Standard library only; syntax is kept compatible with Python 3.5.
"""

from __future__ import print_function

import argparse
import hashlib
import json
import os
import sys

JSONP_PREFIX = "updateCenter.post("


def read_json(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def canonical_bytes(obj):
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def sha256_hex(data):
    return hashlib.sha256(data).hexdigest()


CONTENT_KEYS = ("core", "deprecations", "plugins", "warnings")


def content_hash(payload):
    subset = dict((key, payload[key]) for key in CONTENT_KEYS)
    return sha256_hex(canonical_bytes(subset))


def load_snapshot(repo):
    data_dir = os.path.join(repo, "data")
    meta = read_json(os.path.join(data_dir, "meta.json"))
    index = read_json(os.path.join(data_dir, "index.json"))

    plugins_dir = os.path.join(data_dir, "plugins")
    on_disk = set()
    for name in os.listdir(plugins_dir):
        if name.endswith(".json"):
            on_disk.add(name)

    expected_files = set(index.values())
    missing = sorted(expected_files - on_disk)
    stale = sorted(on_disk - expected_files)
    if missing:
        raise ValueError("index lists missing plugin files: %s" % ", ".join(missing[:5]))
    if stale:
        raise ValueError("plugins/ holds files not in the index: %s" % ", ".join(stale[:5]))

    plugins = {}
    for plugin_id in sorted(index):
        plugins[plugin_id] = read_json(os.path.join(plugins_dir, index[plugin_id]))

    payload = read_json(os.path.join(data_dir, "root.json"))
    payload["core"] = read_json(os.path.join(data_dir, "core.json"))
    payload["deprecations"] = read_json(os.path.join(data_dir, "deprecations.json"))
    payload["plugins"] = plugins
    payload["warnings"] = read_json(os.path.join(data_dir, "warnings.json"))
    return payload, meta


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", default=".", help="repository root (default: .)")
    parser.add_argument("-o", "--output", default=None,
                        help="output path (default: <repo>/build/update-center.json)")
    parser.add_argument("--stdout", action="store_true", help="write to stdout instead of a file")
    parser.add_argument("--plain", action="store_true",
                        help="emit plain JSON instead of the JSONP wrapper")
    parser.add_argument("--indent", type=int, default=0,
                        help="indent width; 0 keeps the payload on one line")
    parser.add_argument("--no-verify", action="store_true",
                        help="skip the content hash check")
    args = parser.parse_args(argv)

    repo = os.path.abspath(args.repo)
    payload, meta = load_snapshot(repo)

    if not args.no_verify:
        expected = meta.get("content_sha256")
        actual = content_hash(payload)
        if expected and expected != actual:
            sys.stderr.write(
                "integrity mismatch\n  meta:   %s\n  actual: %s\n"
                % (expected, actual)
            )
            return 2

    if args.indent:
        body = json.dumps(payload, indent=args.indent, sort_keys=True, ensure_ascii=False)
    else:
        body = json.dumps(payload, separators=(",", ":"), sort_keys=True,
                          ensure_ascii=False)

    if args.plain:
        text = body + "\n"
    else:
        # Same shape as upstream: wrapper line, one-line JSON body, `);` line.
        text = JSONP_PREFIX + "\n" + body + "\n);\n"

    if args.stdout:
        sys.stdout.write(text)
        return 0

    output = args.output or os.path.join(repo, "build", "update-center.json")
    if not os.path.isabs(output):
        output = os.path.abspath(output)
    out_dir = os.path.dirname(output)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(output, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)

    print("wrote %s (%d bytes, core %s, plugins %d)"
          % (output, len(text.encode("utf-8")),
             meta.get("core_version", "?"), len(payload["plugins"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
