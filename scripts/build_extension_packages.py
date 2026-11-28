"""Package explicit, content-free addon inputs after its renderer build.

Run from the release root: python scripts/build_extension_packages.py
Only the checked-in manifest, seven Python modules, two Electron entries and
the generated renderer output are inputs. Application data is never traversed.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


IDENT = "sillytavern"


def package(root, output):
    source = root / "extensions-src" / IDENT
    manifest_file = source / "extension.json"
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    if (manifest.get("id") != IDENT or manifest.get("schema") != "story-extension/1"
            or manifest.get("host_api") != 2):
        raise SystemExit("酒馆包清单无法识别。")
    expected = ["service/sillytavern_" + name + ".py" for name in
                ("import", "sqlite", "store", "memory", "runtime", "maintenance", "routes")]
    if (manifest.get("backend") or {}).get("modules") != expected:
        raise SystemExit("酒馆后台依赖顺序与实际打包合同不一致。")
    files = {name: root / name for name in expected}
    files["electron/entry.cjs"] = source / "entry.cjs"
    files["electron/sillytavern.cjs"] = root / "app" / "electron" / "sillytavern.cjs"
    ui = root / "extension-build" / IDENT / "ui"
    for required in ("index.js", "style.css"):
        if not (ui / required).is_file():
            raise SystemExit("先构建酒馆的独立界面，缺少：" + str(ui / required))
    for filename in sorted(ui.rglob("*")):
        if filename.is_file() and not filename.name.endswith(".map"):
            files["ui/" + filename.relative_to(ui).as_posix()] = filename
    files["docs/README.md"] = root / "docs" / "addons" / "sillytavern.md"
    for name, filename in files.items():
        if not filename.is_file() or filename.is_symlink() or not filename.resolve().is_relative_to(root):
            raise SystemExit("打包输入缺失或超出发行目录：" + name)
    if manifest_file.is_symlink() or not manifest_file.resolve().is_relative_to(root):
        raise SystemExit("包清单超出发行目录。")
    output.mkdir(parents=True, exist_ok=True)
    target = output / (IDENT + "-" + manifest["version"] + ".zip")
    temporary = target.with_suffix(".zip.tmp")
    with ZipFile(temporary, "w", ZIP_DEFLATED) as archive:
        archive.writestr("extension.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        for name, filename in sorted(files.items()):
            archive.write(filename, name)
    temporary.replace(target)
    return target


def main():
    parser = argparse.ArgumentParser(description="打包空内容的酒馆小剧场 addon")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    output = args.output.resolve() if args.output else root / "extension-packages"
    print(package(root, output))


if __name__ == "__main__":
    main()
