"""Offline credential setup and binary discovery for OnlyYou (Python 3.10+)."""
from __future__ import annotations

import ctypes as C
import getpass
import os
from pathlib import Path
import sys
import tempfile
import warnings

_ROOT = Path(__file__).resolve().parents[1]
_ENV = "KIE_API_KEY"
_LAUNCHER = "Key.cmd" if sys.platform == "win32" else "Key.command"
_MISSING = f"Ключ KIE не настроен. Откройте {_LAUNCHER}." if sys.platform in ("win32", "darwin") else "Настройте KIE_API_KEY через менеджер секретов."
_STORAGE_ERROR = "Не удалось открыть хранилище ключей. Проверьте права текущего пользователя."
_INVALID = "Вставьте только сам ключ KIE, без пробелов, заголовка и кавычек."
_SAVED = "Ключ сохранён на этом компьютере."
_UNSUPPORTED = "Здесь доступен только KIE_API_KEY через менеджер секретов."


def _validate(value: str) -> str:
    value = value.strip()
    if not value or not value.isascii() or not value.isprintable() or " " in value or any(c in value for c in ("'", '"')):
        raise RuntimeError(_INVALID)
    return value


def _win_path() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    if not base.is_absolute():
        raise RuntimeError(_STORAGE_ERROR)
    path = base / "OnlyYou" / "kie.dpapi"
    if path.resolve().is_relative_to(_ROOT):
        raise RuntimeError(_STORAGE_ERROR)
    return path


def _dpapi(data: bytes, decrypt: bool) -> bytes:
    """Bind the ciphertext to the current Windows user. No machine-wide flag."""
    from ctypes import wintypes as W

    class Blob(C.Structure):
        _fields_ = [("length", W.DWORD), ("data", C.c_void_p)]

    crypt = C.WinDLL("crypt32", use_last_error=True)
    kernel = C.WinDLL("kernel32", use_last_error=True)
    operation = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    operation.argtypes = [C.POINTER(Blob), C.c_void_p, C.c_void_p, C.c_void_p,
                          C.c_void_p, W.DWORD, C.POINTER(Blob)]
    operation.restype = W.BOOL
    kernel.LocalFree.argtypes = [C.c_void_p]
    kernel.LocalFree.restype = C.c_void_p
    buf = C.create_string_buffer(data)
    source, result = Blob(len(data), C.addressof(buf)), Blob()
    try:
        # CRYPTPROTECT_UI_FORBIDDEN. No secret goes through a subprocess.
        if not operation(C.byref(source), None, None, None, None, 1, C.byref(result)):
            raise RuntimeError(_STORAGE_ERROR)
        return C.string_at(result.data, result.length)
    finally:
        C.memset(buf, 0, len(buf))
        if result.data:
            C.memset(result.data, 0, result.length)
            kernel.LocalFree(result.data)


def _windows(action: str, secret: bytes = b"") -> bytes:
    path = _win_path()
    if action == "read":
        if not path.is_file():
            raise RuntimeError(_MISSING)
        return _dpapi(path.read_bytes(), decrypt=True)
    if action == "forget":
        path.unlink(missing_ok=True)
        return b""
    encrypted = _dpapi(secret, decrypt=False)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Write only ciphertext, then atomically replace any previous key.
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as output:
        tmp = Path(output.name)
        try:
            output.write(encrypted)
            output.close()
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)
    return b""


def _keychain(action: str, secret: bytes = b"") -> bytes:
    """Generic password in the user's default Keychain via Security.framework."""
    sec = C.CDLL("/System/Library/Frameworks/Security.framework/Security")
    cf = C.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    ptr, uint, chars = C.c_void_p, C.c_uint32, C.c_char_p
    ident = [ptr, uint, chars, uint, chars]
    find = sec.SecKeychainFindGenericPassword
    find.argtypes = ident + [C.POINTER(uint), C.POINTER(ptr), C.POINTER(ptr)]
    add = sec.SecKeychainAddGenericPassword
    add.argtypes = ident + [uint, chars, C.POINTER(ptr)]
    update = sec.SecKeychainItemModifyAttributesAndData
    update.argtypes = [ptr, ptr, uint, chars]
    delete = sec.SecKeychainItemDelete
    delete.argtypes = [ptr]
    free = sec.SecKeychainItemFreeContent
    free.argtypes = [ptr, ptr]
    cf.CFRelease.argtypes = [ptr]
    cf.CFRelease.restype = None
    service, account = b"OnlyYou", b"KIE_API_KEY"
    pair = (None, len(service), service, len(account), account)
    item, data, length = ptr(), ptr(), uint()
    try:
        read = action == "read"
        status = find(*pair, C.byref(length) if read else None,
                      C.byref(data) if read else None, C.byref(item))
        if status == -25300:  # errSecItemNotFound
            if read:
                raise RuntimeError(_MISSING)
            if action == "forget":
                return b""
            status = add(*pair, len(secret), secret, None)
        elif status == 0:
            if read:
                return C.string_at(data, length.value)
            status = delete(item) if action == "forget" else update(item, None, len(secret), secret)
        if status:
            raise RuntimeError(_STORAGE_ERROR)
        return b""
    finally:
        if data:
            free(None, data)
        if item:
            cf.CFRelease(item)


def _store(action: str, secret: str = "") -> str:
    if action not in ("read", "save", "forget"):
        raise ValueError("Unknown operation")
    if sys.platform not in ("win32", "darwin"):
        raise RuntimeError(_UNSUPPORTED)
    if action == "save":
        secret = _validate(secret)
    backend = _windows if sys.platform == "win32" else _keychain
    try:
        result = backend(action, secret.encode("ascii"))
        return _validate(result.decode("ascii")) if action == "read" else ""
    except RuntimeError:
        raise
    except Exception:
        raise RuntimeError(_STORAGE_ERROR) from None


def get_key() -> str:
    """Read the credential without ever prompting, writing, or printing it."""
    value = os.environ.get(_ENV, "").strip()
    if value:
        return _validate(value)
    if sys.platform not in ("win32", "darwin"):
        raise RuntimeError(_MISSING)
    return _store("read")


def _tool_dir_candidates():
    yield _ROOT / "tools" / "ffmpeg" / "bin"
    yield _ROOT / "tools" / "ffmpeg"
    yield _ROOT / "tools"
    for entry in os.get_exec_path():
        path = Path(entry.strip('"'))
        if path.is_absolute():
            yield path
    if sys.platform == "win32":
        for var, suffix in (("LOCALAPPDATA", "Microsoft/WinGet/Links"), ("ProgramFiles", "ffmpeg/bin")):
            if os.environ.get(var):
                yield Path(os.environ[var]) / suffix
        yield Path.home() / "scoop" / "shims"
    else:
        yield from map(Path, ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"))


def ffpaths() -> tuple[str, str]:
    """Absolute executable paths. No downloads, shell commands or PATH changes."""
    ext = ".exe" if sys.platform == "win32" else ""
    names = ("ffmpeg" + ext, "ffprobe" + ext)
    configured = []
    for env, name in zip(("FFMPEG_PATH", "FFPROBE_PATH"), names):
        value = os.environ.get(env, "").strip().strip('"')
        path = Path(value).expanduser() if value else None
        if path is not None and path.is_dir():
            path = path / name
        configured.append(path)
    if any(configured):
        parent = next(p for p in configured if p is not None).parent
        pairs = [tuple(p or parent / n for p, n in zip(configured, names))]
    else:
        pairs = ((folder / names[0], folder / names[1]) for folder in _tool_dir_candidates())
    for ffmpeg, ffprobe in pairs:
        if all(p.is_absolute() and p.is_file() and os.access(p, os.X_OK) for p in (ffmpeg, ffprobe)):
            return str(ffmpeg), str(ffprobe)
    raise RuntimeError("Нужны FFmpeg и FFprobe. Проверьте PATH или FFMPEG_PATH и FFPROBE_PATH. См. modules/SETUP.md.")


def _saved_text() -> str:
    if os.environ.get(_ENV, "").strip():
        return _SAVED + "\nСейчас приоритет у KIE_API_KEY из окружения."
    return _SAVED


def _terminal() -> int:
    if not sys.stdin or not sys.stdin.isatty():
        raise RuntimeError(f"Для скрытого ввода откройте {_LAUNCHER} на компьютере.")
    with warnings.catch_warnings():
        # getpass can fall back to echoing input. Never allow that behavior.
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            value = getpass.getpass("Вставьте ключ KIE (символы скрыты) и нажмите Enter: ")
        except (getpass.GetPassWarning, OSError, EOFError):
            raise RuntimeError("Скрытый ввод недоступен. Откройте обычное окно терминала.") from None
    if not value.strip():
        return 1
    _store("save", value)
    print(_saved_text())
    return 0


def _form() -> int:
    if sys.platform not in ("win32", "darwin"):
        raise RuntimeError(_UNSUPPORTED)
    try:
        import tkinter as tk
        from tkinter import messagebox, ttk
    except ImportError:
        return _terminal()
    try:
        root = tk.Tk()
    except (RuntimeError, tk.TclError):
        return _terminal()
    result = 1
    title = "OnlyYou · Ключ KIE"
    root.title(title)
    root.resizable(False, False)
    pane = ttk.Frame(root, padding=22)
    pane.grid()
    ttk.Label(pane, text="Ключ KIE", font="TkHeadingFont").grid(row=0, column=0, sticky="w")
    ttk.Label(pane, text="Символы скрыты. Ключ останется на этом компьютере.").grid(
        row=1, column=0, columnspan=2, sticky="w", pady=(5, 14))
    entry = ttk.Entry(pane, show="●", width=39, exportselection=False)
    entry.grid(row=2, column=0, sticky="ew", padx=(0, 7))

    def paste():
        try:
            value = root.clipboard_get()
        except tk.TclError:
            messagebox.showwarning(title, "Скопируйте ключ и повторите.", parent=root)
            return
        entry.delete(0, "end")
        entry.insert(0, value)
        entry.focus_set()

    def cancel(event=None):
        entry.delete(0, "end")
        root.destroy()

    def save(event=None):
        nonlocal result
        try:
            _store("save", entry.get())
        except RuntimeError as err:
            messagebox.showerror(title, str(err), parent=root)
            entry.focus_set()
            return
        entry.delete(0, "end")
        result = 0
        messagebox.showinfo(title, _saved_text(), parent=root)
        root.destroy()

    ttk.Button(pane, text="Вставить", command=paste).grid(row=2, column=1)
    actions = ttk.Frame(pane)
    actions.grid(row=3, column=0, columnspan=2, sticky="e", pady=(20, 0))
    ttk.Button(actions, text="Отмена", command=cancel).pack(side="left", padx=(0, 8))
    ttk.Button(actions, text="Сохранить", command=save).pack(side="left")
    root.bind("<Return>", save)
    root.bind("<Escape>", cancel)
    root.protocol("WM_DELETE_WINDOW", cancel)
    root.report_callback_exception = lambda *_: messagebox.showerror(title, _STORAGE_ERROR, parent=root)
    entry.focus_set()
    root.mainloop()
    return result


def main(args: list[str]) -> int:
    try:
        if not args or args == ["key"]:
            return _form()
        if args == ["status"]:
            get_key()
            print("Ключ доступен локально. Проверка в KIE не выполнялась.")
            return 0
        if args == ["forget"]:
            _store("forget")
            print("Локальная запись удалена. Переменная окружения и ключ в KIE не менялись.")
            return 0
        print("Использование: python studio/runtime.py [key|status|forget]", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 1
    except RuntimeError as err:
        print(str(err), file=sys.stderr)
        return 1
    except Exception:
        print(_STORAGE_ERROR, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
