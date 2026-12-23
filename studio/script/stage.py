"""Stage an offline, relocatable macOS bundle with an isolated CPython interpreter."""

from __future__ import annotations

import ast
import plistlib
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

studio = Path(__file__).resolve().parents[1]
app = Path(sys.argv[1]).resolve()
qa = "--qa" in sys.argv
base = Path(sys.base_prefix)
dest = app / "Contents"
resources = dest / "Resources"
bridge = resources / "bridge"
programs = dest / "MacOS"
lib = dest / "lib"
for path in (programs, lib / "python3.13/lib-dynload", bridge / "crossmail"):
    path.mkdir(exist_ok=True, parents=True)

if sys.version_info[:2] != (3, 13) or sys.platform != "darwin":
    raise SystemExit("Build with a standalone CPython 3.13 on macOS.")
python = base / "bin/python3.13"
stdlib = base / "lib/python3.13"
links = subprocess.check_output(["otool", "-L", str(python)], text=True).splitlines()[1:]
if not all(link.strip().startswith(("/System/Library/", "/usr/lib/")) for link in links):
    raise SystemExit("This interpreter needs external dylibs. Use a standalone uv Python build.")
shutil.copyfile(python, programs / "StudioPython")
(programs / "StudioPython").chmod(0o755)
shutil.copyfile(studio / ".build/web/desktop.html", resources / "desktop.html")
shutil.copyfile(studio / ".build/Studio.icns", resources / "Studio.icns")
shutil.copyfile(studio.parent / "LICENSE", resources / "Crossmail-LICENSE.txt")
shutil.copyfile(stdlib / "LICENSE.txt", resources / "Python-LICENSE.txt")
# Keep CPython's platform-prefix landmark, including when the app is copied as an archive.
(lib / "python3.13/lib-dynload/builtins.txt").write_text("Required modules are built into StudioPython.\n")
for source in sorted((studio / "bridge").glob("*.py")):
    shutil.copyfile(source, bridge / source.name)
for file in ("__init__", "cards", "cli", "herdr", "lanes", "policy", "store", "talks", "wake"):
    source = studio.parent / f"src/crossmail/{file}.py"
    shutil.copyfile(source, bridge / "crossmail" / source.name)

# The uv standalone interpreter includes its C modules statically. No site packages,
# user configuration, local virtualenv, dynamic plugin loader or GUI toolkit.
omit = {
    "__pycache__",
    "site-packages",
    "lib-dynload",
    "test",
    "tests",
    "turtledemo",
    "idlelib",
    "ensurepip",
    "tkinter",
    "venv",
    "unittest",
    "pydoc_data",
    "wsgiref",
    "xmlrpc",
}


def relocatable_config(file: Path) -> str:
    """uv expands paths for the build machine. Resolve them at runtime inside the app instead."""
    assignments = [
        node
        for node in ast.parse(file.read_bytes()).body
        if isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "build_time_vars" for t in node.targets)
    ]
    if len(assignments) != 1:
        raise SystemExit("Unexpected Python build configuration. Check the standalone interpreter.")
    variables = ast.literal_eval(assignments[0].value)
    original = variables["prefix"]
    if not original or Path(original).resolve() != base.resolve():
        raise SystemExit("The standalone Python configuration does not match its installation.")
    lines = ["import sys", "build_time_vars = {"]
    for key, value in variables.items():
        expression = repr(value)
        if isinstance(value, str) and original in value:
            expression = f"sys.base_prefix.join({value.split(original)!r})"
        lines.append(f"    {key!r}: {expression},")
    return "\n".join([*lines, "}", ""])


local_paths = {str(p).encode() for p in (base, base.resolve(), Path.home(), studio) if len(p.parts) > 1}
with zipfile.ZipFile(lib / "python313.zip", "w", compression=zipfile.ZIP_DEFLATED) as archive:
    for file in sorted(stdlib.rglob("*.py")):
        rel = file.relative_to(stdlib)
        if omit.intersection(rel.parts):
            continue
        source = relocatable_config(file).encode() if file.match("_sysconfigdata_*.py") else file.read_bytes()
        if any(path in source for path in local_paths):
            raise SystemExit(f"Local build path in the bundled Python library: {rel}")
        archive.writestr(str(rel), source)

name = "Crossmail" if not qa else "Crossmail Local Check"
identifier = "local.crossmail.studio" if not qa else "local.crossmail.studio.check"
info = {
    "CFBundleDisplayName": name,
    "CFBundleName": name,
    "CFBundleIdentifier": identifier,
    "CFBundleExecutable": "CrossmailStudio",
    "CFBundlePackageType": "APPL",
    "CFBundleIconFile": "Studio.icns",
    "CFBundleShortVersionString": "0.1.4",
    "CFBundleVersion": "5",
    "NSPrincipalClass": "NSApplication",
    "NSHighResolutionCapable": True,
    "LSMinimumSystemVersion": "14.0",
    "NSRemovableVolumesUsageDescription": "Open the Crossmail mailbox in the project you selected on this drive.",
    "NSDocumentsFolderUsageDescription": "Open the Crossmail mailbox in the project you selected in Documents.",
    "NSDesktopFolderUsageDescription": "Open the Crossmail mailbox in the project you selected on the Desktop.",
    "NSDownloadsFolderUsageDescription": "Open the Crossmail mailbox in the project you selected in Downloads.",
    "CFBundleDevelopmentRegion": "en",
    "NSHumanReadableCopyright": "© 2026 Óscar López",
    "NSAppTransportSecurity": {"NSAllowsArbitraryLoads": False},
}
(dest / "Info.plist").write_bytes(plistlib.dumps(info))
