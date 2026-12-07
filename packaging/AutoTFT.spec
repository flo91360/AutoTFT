# PyInstaller build of AutoTFT.exe: `pyinstaller packaging/AutoTFT.spec` from the repository root.
# One file, with a console window (it shows what AutoTFT is doing; closing it stops the app).
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).parent
WEB = ROOT / "src" / "autotft" / "web"

a = Analysis(
    [str(ROOT / "packaging" / "autotft_app.py")],
    pathex=[str(ROOT / "src")],
    datas=[(str(WEB / "templates"), "autotft/web/templates"), (str(WEB / "static"), "autotft/web/static")],
    # uvicorn picks its loop and protocol modules by name at run time.
    hiddenimports=collect_submodules("uvicorn") + collect_submodules("autotft"),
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
)
