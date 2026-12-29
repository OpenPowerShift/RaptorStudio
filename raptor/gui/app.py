"""RAPTOR Studio application entry point.

Creates QApplication, sets organisation metadata, constructs and shows the
main window, and enters the Qt event loop.
"""
from __future__ import annotations

from raptor.gui.ui import msgbox
import argparse
import faulthandler
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from typing import NoReturn, cast
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication
from raptor import __version__
from raptor.gui.ui.main_window import MainWindow

def _debug_log_path(create: bool = True) -> Path:
    """Fixed path for the --debug log, in the user's private state folder:
    a fixed location survives a crashed terminal, so the log can still be
    read afterwards (a fixed name in the shared temp folder could be a
    planted symlink)."""
    from raptor.gui.state_dir import state_dir
    return state_dir(create=create) / "debug.log"


#: errors.log is rotated to errors.log.1 past this size: one old copy kept.
_ERROR_LOG_MAX_BYTES = 512 * 1024


def _error_log_path(create: bool = True) -> Path:
    """Where uncaught exceptions are always recorded, debug or not."""
    from raptor.gui.state_dir import state_dir
    return state_dir(create=create) / "errors.log"


def _append_error_log(detail: str) -> Path | None:
    """Append a timestamped traceback to `errors.log`; its path, or None
    when it could not be written.  Size-capped: a log past
    `_ERROR_LOG_MAX_BYTES` is moved to `errors.log.1` first."""
    import datetime
    try:
        path = _error_log_path()
        if path.exists() and path.stat().st_size > _ERROR_LOG_MAX_BYTES:
            os.replace(path, path.with_name(path.name + ".1"))
        stamp = datetime.datetime.now().isoformat(timespec="seconds")
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"--- {stamp} uncaught exception\n{detail}\n")
        return path
    except OSError:
        return None


def _configure_debug_tracing() -> None:
    """Enable verbose load/render tracing to stderr and to a fixed log
    file, plus a native-crash backtrace (`--debug` or `RAPTOR_GUI_DEBUG`).

    A segfault happens inside Qt's C++ code and never raises a Python
    exception, so try/except cannot catch it. `faulthandler` installs a
    signal handler that prints the Python stack active at the crash,
    and the DEBUG-level trace calls along diagram.py's model-loading
    path record which element was being built.
    """
    # A windowless launch (the `raptor-studio` gui-script on Windows, pythonw)
    # has no stderr at all: `sys.stderr` is None.
    handlers: list[logging.Handler] = (
        [logging.StreamHandler(sys.stderr)] if sys.stderr is not None else [])
    log_path = _debug_log_path()
    try:
        handlers.append(logging.FileHandler(log_path, mode="w"))
    except OSError:
        pass   # stderr alone still works
    logging.basicConfig(
        level=logging.DEBUG,
        format="%(asctime)s.%(msecs)03d %(name)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
        handlers=handlers,
        force=True,
    )
    # file=None -> faulthandler's OWN fd, which survives after Python's
    # logging handlers might not get a chance to flush during a hard
    # native crash (a raw OS-level write, not routed through logging).
    fault_fd = open(log_path, "a")  # noqa: SIM115 -- faulthandler writes to it until exit
    faulthandler.enable(file=fault_fd, all_threads=True)
    log = logging.getLogger("raptor.gui")
    log.debug("debug tracing enabled -- log file: %s", log_path)


def _enable_crash_backtrace() -> None:
    """Turn on `faulthandler` for the normal (non-`--debug`) launch.

    It writes to stderr, but a windowless launch has none (`sys.stderr` is
    None) and `faulthandler.enable()` then raises "RuntimeError: sys.stderr is
    None" -- which stopped `raptor-studio.exe` from starting at all. There the
    backtrace goes to the debug log file instead, and a failure to set it up
    is never fatal: a crash backtrace is a nicety, not a reason to not start.
    """
    if faulthandler.is_enabled():
        return
    try:
        if sys.stderr is not None:
            faulthandler.enable(all_threads=True)
        else:
            fault_fd = open(_debug_log_path(), "a")  # noqa: SIM115 -- faulthandler keeps writing to it until exit
            faulthandler.enable(file=fault_fd, all_threads=True)
    except (RuntimeError, OSError, ValueError):
        logging.getLogger("raptor.gui").warning(
            "crash backtraces are not available", exc_info=True)


class _ErrorDialog(QObject):
    """Shows the "Unexpected Error" box, always on the GUI thread and only
    one at a time. A failure that repeats (a paint event raises again as
    soon as the box over it closes) would otherwise stack boxes, or bring
    one back for ever, and the model could not be saved. What is not shown
    is still in the error log."""

    #: The same failure is not shown again for this long, in seconds.
    REPEAT_S = 60.0

    _wanted = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self._lock = threading.Lock()
        self._busy = False                  # a box is open or on its way
        self._last: dict[tuple, float] = {}
        self._wanted.connect(self._show, Qt.ConnectionType.QueuedConnection)

    def report(self, exc_type: type[BaseException], exc_value: object,
               where: tuple, log_path: Path | None) -> None:
        """Show the failure, from any thread; `where` identifies it."""
        app = QApplication.instance()
        if app is None or QApplication.closingDown():
            return
        with self._lock:
            last = self._last.get(where)
            if self._busy or (last is not None and
                              time.monotonic() - last < self.REPEAT_S):
                return
            self._busy = True
        request = (where, f"({exc_type.__name__}: {exc_value})", log_path)
        if (threading.current_thread() is threading.main_thread()
                and app.thread().loopLevel() == 0):
            # Before the event loop runs, or after it: nothing would
            # deliver a queued request.
            self._show(request)
        else:
            self._wanted.emit(request)

    def _show(self, request: tuple) -> None:
        where, details, log_path = request
        from raptor.gui import i18n
        try:
            if log_path is not None:
                template = i18n.tr(
                    "RAPTOR Studio hit an unexpected error {details}. "
                    "Your model may not be saved. The details have been "
                    "written to {log}; consider saving to a new file.")
            else:
                template = i18n.tr(
                    "RAPTOR Studio hit an unexpected error {details}. "
                    "Your model may not be saved; consider saving to "
                    "a new file.")
            msgbox.critical(
                None, i18n.tr("Unexpected Error"),
                template.format(details=details, log=log_path))
        finally:
            with self._lock:
                self._last[where] = time.monotonic()
                self._busy = False


def _install_excepthook() -> None:
    """Surface uncaught exceptions instead of silently crossing the Qt
    slot boundary. Without this a failure in any slot (e.g. a PDF export
    or a deferred callback) printed only to a possibly-invisible stderr
    and PySide6 could abort the process, taking the unsaved model with
    it. Covers worker threads too: they log here, and the dialog opens on
    the GUI thread."""
    original = sys.excepthook
    original_threading = threading.excepthook
    dialog = _ErrorDialog()

    def _report(exc_type, exc_value, exc_tb):
        if sys.is_finalizing():
            return
        try:
            import traceback
            detail = "".join(
                traceback.format_exception(exc_type, exc_value, exc_tb))
            logging.getLogger("raptor.gui").error(
                "uncaught exception:\n%s", detail)
            log_path = _append_error_log(detail)
            frames = traceback.extract_tb(exc_tb)
            where = (exc_type.__name__,
                     *((frames[-1].filename, frames[-1].lineno)
                       if frames else ()))
            dialog.report(exc_type, exc_value, where, log_path)
        except Exception:
            # Never let the handler itself raise -- that would recurse
            # through the excepthook.
            pass

    def _hook(exc_type, exc_value, exc_tb):
        original(exc_type, exc_value, exc_tb)
        if not issubclass(exc_type, KeyboardInterrupt):
            _report(exc_type, exc_value, exc_tb)

    def _threading_hook(args):
        original_threading(args)
        if not issubclass(args.exc_type, SystemExit):
            _report(args.exc_type, args.exc_value, args.exc_traceback)

    sys.excepthook = _hook
    threading.excepthook = _threading_hook


def _start_interrupt_pump() -> QTimer:
    """Let Ctrl+C reach Python. Qt's C++ event loop never lets the
    interpreter run while blocked in `app.exec()`, so Python's usual SIGINT
    check never happens; a periodic no-op timer returns control to it often
    enough. Until there is a window to close (`_close_on_interrupt`),
    Ctrl+C ends the process."""
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    pump = QTimer()
    pump.timeout.connect(lambda: None)
    pump.start(200)
    return pump


def _close_on_interrupt(window: MainWindow) -> None:
    """Ctrl+C in the terminal closes the program as File ▸ Exit does, with
    its questions about unsaved work. A second one ends the process."""
    def _interrupted(_signum, _frame):
        signal.signal(signal.SIGINT, signal.SIG_DFL)
        # Not from here: the handler runs between any two instructions.
        QTimer.singleShot(0, window._quit_all)

    signal.signal(signal.SIGINT, _interrupted)


#: From the window's first appearance to the offer of a crash's leftover copies:
#: time for it to be drawn.
RECOVERY_CHECK_MS = 300


def _splash_delay(app, args, given: int | None) -> int | None:
    """A file to open does not wait for the splash's usual time on screen."""
    if given is None and (args.model or args.new
                          or getattr(app, "_pending", None)):
        return 0
    return given


def _store_theme_option(args) -> None:
    """`--theme`: kept as the setting, before the window is shown."""
    if args.theme:
        try:
            from raptor.gui.ui import settings as _settings
            _settings.set_value("appearance/dark_mode", args.theme == "dark")
        except Exception:                       # noqa: BLE001
            logging.getLogger("raptor.gui").warning(
                "could not apply --theme %s", args.theme)


def _schedule_startup_actions(window, args) -> None:
    """Open the model / new model named on the command line, once the event
    loop is running and the window is on screen (so any dialog it raises
    has a window to belong to)."""
    if args.model:
        path = os.path.abspath(args.model)
        QTimer.singleShot(0, lambda: window._open_path(path))
    elif args.new:
        QTimer.singleShot(0, window._new_file)


class RaptorApplication(QApplication):
    """The app object. macOS delivers a Finder double-click as a
    QFileOpenEvent sent to the application itself, not argv; paths that
    arrive before the window exists are held until `attach`.

    Handled in `event()`, which sees only events addressed to the app,
    NOT with `installEventFilter` on the app: an application-wide Python
    filter receives every event in the process, including QtWebEngine's
    internal Quick items, and PySide segfaults resolving a wrapper for
    those (#142). Keep it that way: no Python filter on the QApplication."""

    def __init__(self, argv: list[str]) -> None:
        super().__init__(argv)
        self._window = None
        self._pending: list[str] = []

    def attach(self, window) -> None:
        self._window = window
        for path in self._pending:
            QTimer.singleShot(0, lambda p=path: window._open_path(p))
        self._pending.clear()

    def event(self, event) -> bool:                 # noqa: N802 - Qt's name
        if event.type() == QEvent.Type.FileOpen:
            path = event.file()
            if path:
                if self._window is None:
                    self._pending.append(path)
                else:
                    self._window._open_path(path)
            return True
        return super().event(event)


def _attach_parent_console() -> None:
    """A windowed Windows build has no std streams. Attach to the terminal
    that launched it so `--version` is visible when run by hand. A frozen
    GUI launched from Explorer has no parent console; the version file is
    the fallback there (and the reliable channel in CI)."""
    if sys.platform != "win32" or sys.stdout is not None:
        return
    import ctypes
    try:
        if not ctypes.windll.kernel32.AttachConsole(-1):
            return
        # These handles must live for the rest of the process, not a block.
        sys.stdout = open("CONOUT$", "w", encoding="utf-8",  # noqa: SIM115
                          buffering=1)
        sys.stderr = open("CONOUT$", "w", encoding="utf-8",  # noqa: SIM115
                          buffering=1)
    except (AttributeError, OSError):
        return


class _VersionAction(argparse.Action):
    """`--version` that also works in the windowed Windows build, where
    argparse's stock version action would write to a None stdout and exit
    silently."""

    def __init__(self, option_strings: list[str], **kwargs: object) -> None:
        super().__init__(option_strings, nargs=0, **kwargs)  # type: ignore[arg-type]

    def __call__(self, parser: argparse.ArgumentParser,
                 namespace: argparse.Namespace, values: object,
                 option_string: str | None = None) -> None:
        text = f"RAPTOR Studio {__version__}"
        # Write the file first: a broken console/pipe must not deny CI the
        # one channel a windowed Windows build can use.
        target = os.environ.get("RAPTOR_VERSION_FILE")
        if target:
            try:
                Path(target).write_text(text + "\n", encoding="utf-8")
            except OSError:
                pass
        _attach_parent_console()
        if sys.stdout is not None:
            print(text)
        parser.exit()


def _open_manual() -> int:
    """Open the bundled PDF manual in the desktop viewer."""
    from raptor.bundled import manual_pdf
    path = manual_pdf()
    if path is None:
        print("The PDF manual is not installed with this copy of "
              "RAPTOR Studio. Download it from the documentation site.",
              file=sys.stderr)
        return 1
    try:
        if sys.platform == "win32":
            os.startfile(str(path))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.run(["open", str(path)], check=False)
        else:
            subprocess.run(["xdg-open", str(path)], check=False)
    except OSError as exc:
        print(f"Could not open {path}: {exc}", file=sys.stderr)
        return 1
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="raptor.gui.app", add_help=False)
    parser.add_argument("--version", action=_VersionAction)
    parser.add_argument(
        "--debug", action="store_true",
        help="verbose model-load/render tracing + a native-crash "
             f"backtrace on segfault, written to stderr and to "
             f"{_debug_log_path(create=False)} (also settable via RAPTOR_GUI_DEBUG=1)")
    parser.add_argument(
        "--mcp", action="store_true", default=False,
        help="Start the MCP server instead of the GUI (no Qt required).")
    parser.add_argument(
        "--manual", action="store_true", default=False,
        help="Open the bundled PDF manual and exit.")
    parser.add_argument(
        "model", nargs="?", default=None,
        help="a .rbd or .rbds model to open at start-up")
    parser.add_argument(
        "--new", action="store_true", default=False,
        help="start with a new blank model")
    parser.add_argument(
        "--theme", choices=("light", "dark"), default=None,
        help="set the theme (saved, like the View menu choice)")
    return parser


def leave(code: int) -> NoReturn:
    """End the process now, with everything that has to happen on the way out
    but without freeing its memory object by object.

    A long batch's results are millions of objects. Freeing them only for the
    system to take the memory back a moment later took seconds, and minutes
    once part of it had been swapped out: every page was read back first.
    """
    import atexit

    from PySide6.QtCore import QSettings
    try:
        QSettings().sync()
        # What the interpreter does before it frees anything: wait for the
        # working threads (a file being written), then the exit functions
        # (temporary files, worker processes).
        threading._shutdown()                           # type: ignore[attr-defined]
        atexit._run_exitfuncs()
        for stream in (sys.stdout, sys.stderr):
            if stream is not None:
                stream.flush()
    except Exception:  # noqa: BLE001 - said, and the process still ends
        import traceback
        traceback.print_exc()
        code = code or 1
    finally:
        os._exit(code)


def _run(app: QApplication) -> int:
    """The program, until its last window closes."""
    try:
        return app.exec()
    except KeyboardInterrupt:
        return 0
    finally:
        # From here Ctrl+C ends the process: there is no window to close.
        signal.signal(signal.SIGINT, signal.SIG_DFL)
        from raptor.gui.ui.help_service import close_help_viewer
        from raptor.gui.ui.window_support import end_jobs
        close_help_viewer()
        end_jobs()


def main(argv: list[str] | None = None, splash_delay_ms: int | None = None,
        splash_fade_ms: int | None = None, *,
        leave_at_end: bool = False) -> int:
    """`leave_at_end`: end the process with the window instead of returning;
    always when run as the program itself (no `argv`)."""
    leave_at_end = leave_at_end or argv is None
    argv = sys.argv if argv is None else argv
    parser = _build_parser()
    args, qt_argv = parser.parse_known_args(argv[1:])

    # --mcp: skip all Qt setup and hand off to the MCP server
    if args.mcp:
        from raptor.mcp.server import main as mcp_main
        return mcp_main([a for a in argv[1:] if a != "--mcp"])

    # --manual: open the PDF in the desktop's own viewer, no window needed.
    if args.manual:
        return _open_manual()

    if args.debug or os.environ.get("RAPTOR_GUI_DEBUG"):
        _configure_debug_tracing()

    # QApplication is a process-wide singleton -- reuse one if it
    # already exists (a test harness's own `qapp` fixture, or `main()`
    # somehow called twice) instead of Qt raising on a second
    # construction attempt.
    app = cast(QApplication,
               QApplication.instance() or RaptorApplication([argv[0], *qt_argv]))
    # Help installs its own aboutToQuit hook when its viewer is created;
    # `app.main` also closes it in the finally below so a raising
    # `app.exec()` (or an embedder with no event loop) still tears it down.
    # Force Fusion: the platform's own style paints native selected-tab
    # corner "arcs" and scroller-arrow bitmaps that ignore the stylesheet
    # and palette. The design is tuned against Fusion, so this keeps all
    # platforms consistent.
    from raptor.gui.ui.main_window import ensure_fusion
    ensure_fusion(app)
    app.setOrganizationName("OpenPowerShift")
    app.setApplicationName("RAPTOR Studio")
    from raptor.gui.taskbar import name_the_launcher
    name_the_launcher()
    from raptor.api.insight import palette as _palette
    from raptor.gui.ui import settings as _settings
    _palette.set_active(str(_settings.get("appearance/chart_palette", _palette.DEFAULT)))
    _install_excepthook()
    # A native crash (segfault) prints the Python stack of every thread
    # to the terminal, always -- not only under --debug -- so a report of
    # "core dumped" comes with where it happened.
    _enable_crash_backtrace()

    interrupt_pump = _start_interrupt_pump()  # noqa: F841 -- lives until the loop ends

    # Workers run with cyclic GC off; the GUI thread collects for them.
    from raptor.gui.ui.window_support import collect_for_workers
    gc_timer = QTimer()
    gc_timer.timeout.connect(collect_for_workers)
    gc_timer.start(1000)

    from raptor.gui.ui.splash import app_icon, show_splash, run_splash_then
    app.setWindowIcon(app_icon())
    splash = show_splash()
    if splash is not None:
        app.processEvents()   # paint the splash before MainWindow's
                              # (possibly slow) construction blocks it

    window = MainWindow()
    window.enable_layout_persistence()
    _close_on_interrupt(window)
    _store_theme_option(args)

    def show_window() -> None:
        window.show()
        # Only now may anything ask or report. The splash runs an event loop
        # of its own, so a dialog raised before this opened for a moment and
        # was then covered by the window, still waiting for its answer.
        # A pre-existing QApplication (a test harness's) has no `attach`.
        getattr(app, "attach", lambda _w: None)(window)
        _schedule_startup_actions(window, args)
        QTimer.singleShot(RECOVERY_CHECK_MS, window._check_recovery)
        # Nothing named on the command line: open on the start page (new,
        # recent, examples, help), not an empty canvas.
        if not (args.model or args.new):
            window.show_start_page()

    if splash is not None:
        # Delay the main window's first appearance until the splash has
        # fully faded and closed -- see splash.py's module docstring.
        run_splash_then(splash, show_window,
                        _splash_delay(app, args, splash_delay_ms),
                        splash_fade_ms)
    else:
        show_window()

    code = _run(app)
    if leave_at_end:
        leave(code)         # here, while `window` still holds the results
    return code


if __name__ == "__main__":
    raise SystemExit(main())
