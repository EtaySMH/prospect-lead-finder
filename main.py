"""Start the Prospect Lead Finder desktop app.
If anything fails at startup, the full error is written to startup_error.txt
next to this file and shown in a Windows message box (even if Tk can't load)."""
import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))


def _report(msg):
    path = os.path.join(HERE, "startup_error.txt")
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(msg)
    except Exception:
        path = "(could not write log)"
    text = f"Prospect Lead Finder could not start.\n\n{msg[-1500:]}\n\nFull details saved to:\n{path}"
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, text, "Prospect Lead Finder", 0x10)
            return
        except Exception:
            pass
    print(text, file=sys.stderr)


if __name__ == "__main__":
    os.chdir(HERE)
    sys.path.insert(0, HERE)
    try:
        if sys.version_info < (3, 10):
            raise RuntimeError(f"Python 3.10+ is required; this is Python {sys.version.split()[0]}. Double-click tools\\install.bat to repair.")
        try:
            import tkinter  # noqa: F401
        except ImportError:
            raise RuntimeError("This Python has no Tk (the window toolkit). Reinstall Python from python.org "
                               "with the default options (tcl/tk included), then double-click tools\\install.bat.")
        missing = []
        for mod in ("phonenumbers", "requests", "bs4"):
            try:
                __import__(mod)
            except ImportError:
                missing.append(mod)
        if missing:
            raise RuntimeError("Missing packages: " + ", ".join(missing) + ". Double-click tools\\install.bat to repair "
                               "(it needs an internet connection).")
        from leadfinder.gui import main
        main()
    except SystemExit:
        raise
    except BaseException:
        _report(traceback.format_exc())
        sys.exit(1)
