"""
A real window for the stand-in RECORDER on Windows (tests/fake_recorder/rec_usgh.py, "windowed" in its configuration's
name), on screen as RECORDER's: campy finds it, minimizes it and asks it to close with WM_CLOSE, as RECORDER's own close
button does (avisoft.Windows, Minimize, AskToClose). Asked reads the messages that have come, and says whether one of
them was WM_CLOSE. Windows only.
"""

import ctypes
from ctypes import wintypes

WM_CLOSE, PM_REMOVE = 0x0010, 1
OVERLAPPED_WINDOW, VISIBLE = 0x00CF0000, 0x10000000


class Window:
	def __init__(self, title):
		self.user32 = ctypes.WinDLL("user32", use_last_error=True)
		kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
		kernel32.GetModuleHandleW.restype, kernel32.GetModuleHandleW.argtypes = wintypes.HMODULE, [wintypes.LPCWSTR]
		self.user32.CreateWindowExW.restype = wintypes.HWND
		self.user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
			ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE,
			wintypes.LPVOID]
		message = ctypes.POINTER(wintypes.MSG)
		self.user32.PeekMessageW.argtypes = [message, wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
		self.user32.DispatchMessageW.argtypes = [message]
		self.hwnd = self.user32.CreateWindowExW(0, "Static", title, OVERLAPPED_WINDOW | VISIBLE, 0, 0, 300, 120, None, None,
			kernel32.GetModuleHandleW(None), None)
		if not self.hwnd:
			raise ctypes.WinError(ctypes.get_last_error())

	def Asked(self):
		message = wintypes.MSG()
		while self.user32.PeekMessageW(ctypes.byref(message), None, 0, 0, PM_REMOVE):
			if message.message == WM_CLOSE:
				return True
			self.user32.DispatchMessageW(ctypes.byref(message))
		return False
