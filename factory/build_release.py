"""Create the Windows x64 distribution with an explicit file allowlist."""
import hashlib
import tomllib
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


def build():
    factory = Path(__file__).resolve().parent
    root = factory.parent
    version = tomllib.loads((factory / "pyproject.toml").read_text("utf8"))["project"]["version"]
    name = f"PDF-Factory-{version}-Windows-x64"
    release = root / "release"
    release.mkdir(exist_ok=True)
    destination = release / f"{name}.zip"
    pending = destination.with_suffix(".pending.zip")
    files = [
        ".gitignore", "recognition.py", "graphics.py", "paper.py",
        "factory/.env.example", "factory/.python-version", "factory/DEPLOY.md",
        "factory/README.md", "factory/REBUILD.md",
        "factory/Install.cmd", "factory/Install_XeLaTeX.ps1", "factory/Start_GUI.cmd",
        "factory/local_search.py", "factory/pyproject.toml", "factory/uv.lock",
        "factory/.tools/bin/uv.exe",
    ]
    files.extend(path.relative_to(root).as_posix()
                 for path in sorted((factory / "src/pdf_factory").glob("*.py")))
    files.append("factory/src/pdf_factory/settings.toml")
    licenses = list((factory / ".tools").glob("uv-*.dist-info/licenses/LICENSE-*"))
    if not licenses:
        raise FileNotFoundError("Bundled uv licenses are required")
    with ZipFile(pending, "w", ZIP_DEFLATED, compresslevel=6) as archive:
        for filename in files:
            archive.write(root / filename, f"{name}/{filename}")
        for license_file in licenses:
            archive.write(license_file, f"{name}/licenses/uv/{license_file.name}")
        archive.write(factory / "DEPLOY.md", f"{name}/DEPLOY.md")
        archive.writestr(f"{name}/factory/input/", "")
        for script in ("Install.cmd", "Start_GUI.cmd"):
            archive.writestr(f"{name}/{script}", f'@echo off\r\ncall "%~dp0factory\\{script}" %*\r\n')
    pending.replace(destination)
    with destination.open("rb") as stream:
        checksum = hashlib.file_digest(stream, "sha256").hexdigest()
    destination.with_suffix(".zip.sha256").write_text(f"{checksum}  {destination.name}\n", encoding="ascii")
    return destination


if __name__ == "__main__":
    print(build())
