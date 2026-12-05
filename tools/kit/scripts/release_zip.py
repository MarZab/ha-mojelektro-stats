"""Zip custom_components/<domain>/ (with its built panel) for a GitHub release; HACS installs it
when hacs.json says zip_release. The files are at the zip's root; caches are left out. The zip
must have manifest.json and, with a frontend (package.json: a panel or cards), the built files
(frontend/*.js): otherwise it fails, rather than release an integration without its frontend.

Usage: release_zip.py <domain> [zip path]   (default <domain>.zip)
"""

from __future__ import annotations

from pathlib import Path
import sys
import zipfile


def build(domain: str, target: Path) -> list[str]:
    source = Path("custom_components") / domain
    names = []
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(source.rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                name = path.relative_to(source).as_posix()
                archive.write(path, name)
                names.append(name)
    return names


def missing(names: list[str], panel: bool) -> list[str]:
    """What a release zip must have and this one lacks."""
    wanted = {"manifest.json": "manifest.json" in names, "__init__.py": "__init__.py" in names}
    if panel:
        wanted["frontend/*.js (the built frontend)"] = any(
            n.startswith("frontend/") and n.endswith(".js") for n in names
        )
    return [name for name, present in wanted.items() if not present]


if __name__ == "__main__":
    domain = sys.argv[1]
    target = Path(sys.argv[2] if len(sys.argv) > 2 else f"{domain}.zip")
    names = build(domain, target)
    if lacking := missing(names, Path("package.json").is_file()):
        target.unlink()
        sys.exit(f"{target} lacks {', '.join(lacking)}: not released")
    print(f"{target}: {len(names)} files")
