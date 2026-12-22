# One-file build: pyinstaller packaging/ophanim.spec
# Never add .env here. The app asks for keys and stores them in the user's home folder.
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

root = Path(SPECPATH).parent
folders = ["config", "assets/fonts", "data/curated", "src/terminal_ui", "snapshots"]
datas = [(str(root / f), f) for f in folders] + collect_data_files("tzdata")

a = Analysis([str(root / "packaging" / "launch.py")], pathex=[str(root)], datas=datas, hiddenimports=["tzdata", "websocket", "certifi"],
             excludes=["tkinter", "numpy", "pandas", "matplotlib", "IPython"])
exe = EXE(PYZ(a.pure), a.scripts, a.binaries, a.datas, [], name="OphanimTerminal", console=True, upx=False)
