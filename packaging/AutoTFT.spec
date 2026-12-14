# PyInstaller build of AutoTFT.exe: `pyinstaller packaging/AutoTFT.spec` from the repository root.
# One file, with a console window (it shows what AutoTFT is doing; the tray icon hides it or quits).
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules
from PyInstaller.utils.win32.versioninfo import (FixedFileInfo, StringFileInfo, StringStruct, StringTable,
                                                 VarFileInfo, VarStruct, VSVersionInfo)

ROOT = Path(SPECPATH).parent
WEB = ROOT / "src" / "autotft" / "web"
VERSION = next(line.split('"')[1] for line in (ROOT / "src" / "autotft" / "__init__.py").read_text().splitlines()
               if line.startswith("__version__"))
NUMBERS = tuple(int(part) for part in (VERSION.split(".") + ["0"] * 4)[:4])

# What Windows shows in the exe's Properties > Details, and in the Task Manager.
version_info = VSVersionInfo(
    ffi=FixedFileInfo(filevers=NUMBERS, prodvers=NUMBERS),
    kids=[
        StringFileInfo([StringTable("040904B0", [
            StringStruct("ProductName", "AutoTFT"),
            StringStruct("FileDescription", "AutoTFT - personal TFT coach"),
            StringStruct("CompanyName", "AutoTFT"),
            StringStruct("FileVersion", VERSION),
            StringStruct("ProductVersion", VERSION),
            StringStruct("InternalName", "AutoTFT"),
            StringStruct("OriginalFilename", "AutoTFT.exe"),
            StringStruct("LegalCopyright", "Personal use. Not endorsed by Riot Games."),
        ])]),
        VarFileInfo([VarStruct("Translation", [0x0409, 1200])]),
    ],
)

a = Analysis(
    [str(ROOT / "packaging" / "autotft_app.py")],
    pathex=[str(ROOT / "src")],
    datas=[(str(WEB / "templates"), "autotft/web/templates"), (str(WEB / "static"), "autotft/web/static")],
    # uvicorn picks its loop and protocol modules by name at run time.
    # pystray picks its Windows backend by name at run time too.
    hiddenimports=collect_submodules("uvicorn") + collect_submodules("autotft") + collect_submodules("pystray"),
    excludes=["tkinter", "pytest"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    name="AutoTFT",
    console=True,
    upx=False,
    icon=str(ROOT / "packaging" / "AutoTFT.ico"),  # drawn by scripts/make_icon.py
    version=version_info,
)
