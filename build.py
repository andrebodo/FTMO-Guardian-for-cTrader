"""Joins src into the single file cTrader needs: dist/FTMOGuardian_main.py."""

from hashlib import sha1
from pathlib import Path

ROOT = Path(__file__).parent
LOCAL_IMPORTS = ("from ftmo_rules import ", "from panel_logic import ",
                 "from guard_logic import ",
                 "from break_logic import ",
                 "from news_logic import ")
HEADER = '''# FTMO Guardian for cTrader. Built by build.py from src - do not edit here.
import clr

clr.AddReference("cAlgo.API")

from cAlgo.API import *
from System import TimeSpan

'''


def build():
    parts = []
    for name in ("ftmo_rules", "panel_logic", "guard_logic", "break_logic",
                 "news_logic", "guard_plugin", "panel_plugin"):
        lines = (ROOT / "src" / (name + ".py")).read_text(encoding="utf-8").splitlines()
        parts.append("# ---- %s ----\n" % name)
        parts.append("\n".join(line for line in lines
                               if not line.startswith(LOCAL_IMPORTS)) + "\n\n")
    body = "".join(parts)
    # The plugin logs this, so the log shows which code cTrader is running.
    stamp = sha1(body.encode("utf-8")).hexdigest()[:6]
    return HEADER + 'BUILD = "%s"\n\n' % stamp + body


if __name__ == "__main__":
    target = ROOT / "dist" / "FTMOGuardian_main.py"
    target.parent.mkdir(exist_ok=True)
    target.write_text(build(), encoding="utf-8", newline="\n")
    print(target)
