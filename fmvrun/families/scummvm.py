import shutil
from pathlib import Path

from fmvrun.families import Launch
from fmvrun.paths import runtime_program
from fmvrun.prepare import Prepared


def command(p: Prepared, res: Path) -> Launch:
    ini, saves = p.state / "scummvm.ini", p.state / "saves"

    def create_settings():
        saves.mkdir(parents=True, exist_ok=True)
        if not ini.exists():
            part = p.state / "scummvm.ini.tmp"
            shutil.copyfile(res / "fixes" / "scummvm.ini", part)
            part.replace(ini)

    return Launch(
        argv=[str(runtime_program(res, "scummvm")), f"--config={ini}", f"--savepath={saves}", "--no-fullscreen",
              "-p", str(p.work), p.game.family_config["target"]],
        env={}, cwd=p.state, before=[create_settings], after=[])
