"""Windows' own folder and file pickers for the installer window: the page runs in a browser window, which can't hand a
folder's or file's path to us, so the window's server opens these, owned by the mod's window so they show on top of
it. Plain Windows API through ctypes: nothing to install, nothing bundled. Moved from REmix's tools/release/dialogs.py
(REmix main 8dc7f3cf); the window's title is the product's name instead of REmix's."""
import ctypes
import os

if os.name == "nt":
    from ctypes import wintypes

TITLE = "nsm"           # the window's title (the page's <title>, the product's name): the pickers' owner; set by main


def owner():
    """The mod's window's handle (a visible top-level Edge window, class Chrome_WidgetWin_1, titled TITLE), or None.
    Explorer showing a folder of the same name is titled "<name> - File Explorer" and never matches."""
    if os.name != "nt":
        return None
    user32, found = ctypes.windll.user32, []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        n = user32.GetWindowTextLengthW(hwnd)
        if n and user32.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            kind = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(hwnd, kind, 64)
            if buf.value == TITLE and kind.value == "Chrome_WidgetWin_1":
                found.append(hwnd)
                return False
        return True
    user32.EnumWindows(each, 0)
    return found[0] if found else None


def bring_to_front():
    """The mod's window restored (if minimized) and brought to the front; False when there is none."""
    hwnd = owner()
    if not hwnd:
        return False
    user32 = ctypes.windll.user32
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)          # SW_RESTORE
    user32.SetForegroundWindow(hwnd)
    return True


if os.name == "nt":
    class BROWSEINFOW(ctypes.Structure):
        _fields_ = [("hwndOwner", wintypes.HWND), ("pidlRoot", ctypes.c_void_p), ("pszDisplayName", wintypes.LPWSTR),
                    ("lpszTitle", wintypes.LPCWSTR), ("ulFlags", wintypes.UINT), ("lpfn", ctypes.c_void_p),
                    ("lParam", wintypes.LPARAM), ("iImage", ctypes.c_int)]

    class OPENFILENAMEW(ctypes.Structure):
        _fields_ = [("lStructSize", wintypes.DWORD), ("hwndOwner", wintypes.HWND), ("hInstance", wintypes.HINSTANCE),
                    ("lpstrFilter", wintypes.LPCWSTR), ("lpstrCustomFilter", wintypes.LPWSTR),
                    ("nMaxCustFilter", wintypes.DWORD), ("nFilterIndex", wintypes.DWORD),
                    ("lpstrFile", wintypes.LPWSTR), ("nMaxFile", wintypes.DWORD), ("lpstrFileTitle", wintypes.LPWSTR),
                    ("nMaxFileTitle", wintypes.DWORD), ("lpstrInitialDir", wintypes.LPCWSTR),
                    ("lpstrTitle", wintypes.LPCWSTR), ("Flags", wintypes.DWORD), ("nFileOffset", wintypes.WORD),
                    ("nFileExtension", wintypes.WORD), ("lpstrDefExt", wintypes.LPCWSTR), ("lCustData", wintypes.LPARAM),
                    ("lpfnHook", ctypes.c_void_p), ("lpTemplateName", wintypes.LPCWSTR),
                    ("pvReserved", ctypes.c_void_p), ("dwReserved", wintypes.DWORD), ("FlagsEx", wintypes.DWORD)]


def pick_folder(title):
    """A folder the player picks, or None (cancelled)."""
    shell32, ole32 = ctypes.windll.shell32, ctypes.windll.ole32
    ole32.CoInitializeEx(None, 2)           # COINIT_APARTMENTTHREADED: the dialog needs it on this thread
    try:
        name = ctypes.create_unicode_buffer(260)
        # BIF_RETURNONLYFSDIRS | BIF_EDITBOX | BIF_NEWDIALOGSTYLE: real folders, a path box, a resizable dialog
        info = BROWSEINFOW(owner(), None, ctypes.cast(name, wintypes.LPWSTR), title, 0x1 | 0x10 | 0x40, None, 0, 0)
        shell32.SHBrowseForFolderW.restype = ctypes.c_void_p
        pidl = shell32.SHBrowseForFolderW(ctypes.byref(info))
        if not pidl:
            return None
        path = ctypes.create_unicode_buffer(1024)
        ok = shell32.SHGetPathFromIDListW(ctypes.c_void_p(pidl), path)
        ole32.CoTaskMemFree(ctypes.c_void_p(pidl))
        return path.value if ok and path.value else None
    finally:
        ole32.CoUninitialize()


def pick_file(title, kinds, start=None):
    """A file the player picks, or None. kinds: [(label, "*.zip;*.dll")]; start: the folder it opens in."""
    buf = ctypes.create_unicode_buffer(1024)
    filt = "".join(f"{label}\0{pattern}\0" for label, pattern in kinds) + "\0"
    ofn = OPENFILENAMEW()
    ofn.lStructSize = ctypes.sizeof(ofn)
    ofn.hwndOwner = owner()
    ofn.lpstrFilter = filt
    ofn.nFilterIndex = 1
    ofn.lpstrFile = ctypes.cast(buf, wintypes.LPWSTR)
    ofn.nMaxFile = len(buf)
    ofn.lpstrInitialDir = str(start) if start else None
    ofn.lpstrTitle = title
    ofn.Flags = 0x00080000 | 0x00001000 | 0x00000800 | 0x00000008    # explorer, file and path must exist, keep cwd
    return buf.value if ctypes.windll.comdlg32.GetOpenFileNameW(ctypes.byref(ofn)) else None
