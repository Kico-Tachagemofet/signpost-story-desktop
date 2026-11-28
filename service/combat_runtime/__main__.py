"""Discover the isolated execution boundary and exact physical installation."""
import argparse
import json
import unittest

from .common import RuntimeRule
from .installation import build_installation, load_installation


def main(argv=None):
    parser = argparse.ArgumentParser(description="Actual isolated combat execution. No Host/model/live save. Development packaging is not approval. An external content pin is required for restore.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("build-pack", help="Package an immutable candidate from approved base+BQ and actual closed resolver code")
    check = sub.add_parser("check", help="Verify actual code/data/source bytes against the selected installation")
    check.add_argument("--pack", required=True)
    check.add_argument("--content-pin", required=True)
    sub.add_parser("selftest", help="Run isolated runtime tests only, no production state or live bridge")
    sub.add_parser("extensions", help="Describe the actual closed reusable effect-family recipe interface")
    args = parser.parse_args(argv)
    try:
        if args.command == "extensions":
            from .families import extension_interface
            print(json.dumps(extension_interface(), ensure_ascii=False, indent=2)); return 0
        if args.command == "selftest":
            suite = unittest.defaultTestLoader.discover("service/combat_runtime/tests", pattern="test_*.py", top_level_dir=".")
            return 0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1
        pack = build_installation() if args.command == "build-pack" else load_installation(args.pack, expected_content_fingerprint=args.content_pin)
        print(json.dumps({"status": "verified_candidate_not_independent_approval", "pack": str(pack.directory), "rules": pack.pin,
            "definitions": len(pack.definitions), "executable_definitions": sum(d["status"]["entry"] == "available" for d in pack.definitions.values())}, ensure_ascii=False, indent=2))
        return 0
    except (RuntimeRule, ValueError) as e:
        print(json.dumps({"ok": False, "code": getattr(e, "code", "INSTALLATION_INVALID"), "message": str(e)}, ensure_ascii=False))
        return 2


if __name__ == "__main__": raise SystemExit(main())
