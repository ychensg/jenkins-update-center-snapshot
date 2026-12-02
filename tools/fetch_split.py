#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fetch the Jenkins update center payload and split it into diff-friendly files.

Usage:
    python tools/fetch_split.py --repo .
    python tools/fetch_split.py --repo . --from-file saved/update-center.json
    python tools/fetch_split.py --repo . --url https://mirror.example.com/update-center.json

Standard library only; syntax is kept compatible with Python 3.5.
"""

from __future__ import print_function

import argparse
import hashlib
import json
import os
import re
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

DEFAULT_URL = "https://updates.jenkins.io/update-center.json"
JSONP_PREFIX = "updateCenter.post("

# Jenkins plugin ids are ASCII; this guard keeps the name valid on Windows too.
SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

REQUIRED_KEYS = ("core", "deprecations", "plugins", "warnings")


def utc_now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def strip_jsonp(text):
    """Accept both `updateCenter.post({...})` and the real two-line form
    `updateCenter.post(\\n{...}\\n);`, with or without a trailing semicolon."""
    body = text.strip()
    if body.startswith("\ufeff"):
        body = body[1:].lstrip()
    if body.endswith(";"):
        body = body[:-1].rstrip()
    if body.endswith(")"):
        body = body[:-1].rstrip()
    if body.startswith(JSONP_PREFIX):
        body = body[len(JSONP_PREFIX):].lstrip()
    return body


def load_payload(text):
    payload = json.loads(strip_jsonp(text))
    if not isinstance(payload, dict):
        raise ValueError("update center payload is not a JSON object")
    for key in REQUIRED_KEYS:
        if key not in payload:
            raise ValueError("payload is missing the %r key" % key)
    return payload


# Upstream rewrites excerpt links between builds and the token order inside
# rel="..." is not stable (HashSet iteration). Sort it so a pure reorder does
# not look like a content change.
REL_RE = re.compile(r'rel="([^"]*)"')


def canonicalize_rel(html):
    def repl(match):
        tokens = sorted(set(match.group(1).split()))
        return 'rel="%s"' % " ".join(tokens)
    return REL_RE.sub(repl, html)


def normalize_payload(payload):
    for plugin in payload["plugins"].values():
        if not isinstance(plugin, dict):
            continue
        excerpt = plugin.get("excerpt")
        if isinstance(excerpt, str) and "rel=" in excerpt:
            plugin["excerpt"] = canonicalize_rel(excerpt)


def canonical_bytes(obj):
    """Deterministic serialization used for the integrity hash."""
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def sha256_hex(data):
    return hashlib.sha256(data).hexdigest()


# The four keys that carry actual content. signature / generationTimestamp are
# regenerated on every upstream rebuild and must not count as a change.
CONTENT_KEYS = ("core", "deprecations", "plugins", "warnings")


def content_hash(payload):
    subset = dict((key, payload[key]) for key in CONTENT_KEYS)
    return sha256_hex(canonical_bytes(subset))


def write_text(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.replace(tmp, path)


def write_json(path, obj, indent=2):
    text = json.dumps(obj, indent=indent, sort_keys=True, ensure_ascii=False)
    write_text(path, text + "\n")


def read_json(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def plugin_filename(plugin_id):
    if SAFE_NAME.match(plugin_id):
        return plugin_id + ".json"
    return re.sub(r"[^A-Za-z0-9._-]", "_", plugin_id) + ".json"


def split_payload(payload, data_dir):
    plugins = payload["plugins"]
    plugins_dir = os.path.join(data_dir, "plugins")
    os.makedirs(plugins_dir, exist_ok=True)

    index = {}
    used = {}
    for plugin_id in plugins:
        filename = plugin_filename(plugin_id)
        if filename in used:
            raise ValueError(
                "file name clash: %r and %r both map to %r"
                % (used[filename], plugin_id, filename)
            )
        used[filename] = plugin_id
        index[plugin_id] = filename

    for plugin_id in sorted(plugins):
        path = os.path.join(plugins_dir, index[plugin_id])
        write_json(path, plugins[plugin_id])

    # Drop snapshots of plugins that disappeared upstream.
    for filename in os.listdir(plugins_dir):
        if filename.endswith(".json") and filename not in used:
            os.remove(os.path.join(plugins_dir, filename))

    write_json(os.path.join(data_dir, "core.json"), payload["core"])
    write_json(os.path.join(data_dir, "deprecations.json"), payload["deprecations"])
    write_json(os.path.join(data_dir, "warnings.json"), payload["warnings"])

    # Everything else at the top level (id, updateCenterVersion,
    # generationTimestamp, connectionCheckUrl, signature, ...).
    root = {}
    for key in payload:
        if key not in REQUIRED_KEYS:
            root[key] = payload[key]
    write_json(os.path.join(data_dir, "root.json"), root)

    write_json(os.path.join(data_dir, "index.json"), index)
    return index


def build_meta(payload, url, fetch_info):
    core = payload["core"] or {}
    return {
        "source": url,
        # Timestamp of the last run that actually changed the snapshot, not
        # the last time the feed was polled.
        "content_changed_at": utc_now(),
        "etag": fetch_info.get("etag", ""),
        "last_modified": fetch_info.get("last_modified", ""),
        "connection_check_url": payload.get("connectionCheckUrl", ""),
        "core_version": core.get("version", ""),
        "core_build_date": core.get("buildDate", ""),
        "plugin_count": len(payload["plugins"]),
        "deprecation_count": len(payload["deprecations"]),
        "warning_count": len(payload["warnings"]),
        "content_sha256": content_hash(payload),
    }


def fetch_once(url, etag, last_modified, timeout):
    headers = {"User-Agent": "jenkins-uc-snapshot/1.0"}
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified
    request = Request(url, headers=headers)
    try:
        response = urlopen(request, timeout=timeout)
    except HTTPError as exc:
        if exc.code == 304:
            return None, {}, 304
        raise
    raw = response.read()
    info = {
        "etag": response.headers.get("ETag", ""),
        "last_modified": response.headers.get("Last-Modified", ""),
        "bytes": len(raw),
    }
    return raw.decode("utf-8"), info, 200


def fetch(url, etag, last_modified, timeout, attempts=3):
    last_error = None
    for attempt in range(attempts):
        try:
            return fetch_once(url, etag, last_modified, timeout)
        except (URLError, HTTPError, IOError) as exc:
            last_error = exc
            if attempt + 1 < attempts:
                print("fetch failed (%s), retrying in 5s" % exc, file=sys.stderr)
                time.sleep(5)
    raise last_error


def snapshot_intact(repo):
    """Cheap check that data/ still holds a complete, consistent snapshot."""
    data_dir = os.path.join(repo, "data")
    for name in ("meta.json", "core.json", "deprecations.json", "warnings.json",
                 "root.json", "index.json"):
        if not os.path.exists(os.path.join(data_dir, name)):
            return False
    try:
        index = read_json(os.path.join(data_dir, "index.json"))
    except (IOError, ValueError):
        return False
    plugins_dir = os.path.join(data_dir, "plugins")
    if not os.path.isdir(plugins_dir):
        return False
    on_disk = set(n for n in os.listdir(plugins_dir) if n.endswith(".json"))
    return on_disk == set(index.values())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", default=".", help="repository root (default: .)")
    parser.add_argument("--url", default=DEFAULT_URL, help="update center URL")
    parser.add_argument("--from-file", dest="from_file", default=None,
                        help="read a local copy instead of downloading")
    parser.add_argument("--timeout", type=int, default=60)
    parser.add_argument("--force", action="store_true",
                        help="ignore the stored ETag / Last-Modified")
    args = parser.parse_args(argv)

    repo = os.path.abspath(args.repo)
    data_dir = os.path.join(repo, "data")
    meta_path = os.path.join(data_dir, "meta.json")

    previous = {}
    if os.path.exists(meta_path):
        try:
            previous = read_json(meta_path)
        except ValueError:
            previous = {}

    if args.from_file:
        with open(args.from_file, "r", encoding="utf-8") as fh:
            text = fh.read()
        info = {"etag": "", "last_modified": ""}
    else:
        etag = None if args.force else (previous.get("etag") or None)
        last_modified = None if args.force else (previous.get("last_modified") or None)
        text, info, status = fetch(args.url, etag, last_modified, args.timeout)
        if status == 304:
            print("304 Not Modified, local snapshot is up to date")
            return 0

    payload = load_payload(text)
    normalize_payload(payload)
    new_hash = content_hash(payload)

    # No-op unless the source content actually changed (or data/ is broken).
    if previous.get("content_sha256") == new_hash and snapshot_intact(repo):
        print("content unchanged (sha256 %s), no files written" % new_hash[:16])
        return 0

    os.makedirs(data_dir, exist_ok=True)
    split_payload(payload, data_dir)
    meta = build_meta(payload, args.url, info)
    write_json(meta_path, meta)

    print("core %s | plugins %d | deprecations %d | warnings %d | sha256 %s"
          % (meta["core_version"], meta["plugin_count"],
             meta["deprecation_count"], meta["warning_count"],
             meta["content_sha256"][:16]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
