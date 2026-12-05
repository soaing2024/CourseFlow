"""Zero-dependency COM plumbing used by the WebView2 bindings.

Everything here is built directly on ``ctypes``: no pythonnet, no comtypes, no
pywin32.  Three primitives cover what Lumo needs:

* :func:`method` -- fetch a vtable entry and call it with an explicit signature.
* :class:`ComCallback` -- expose a Python object as a real COM implementation
  (WebView2 is asynchronous: it hands results back through COM callbacks).
* GUID helpers -- parse the IIDs that ``tools/gen_vtables.py`` extracted from
  Microsoft's own IDL, so no identifier is ever typed by hand.
"""

from __future__ import annotations

import ctypes
import traceback
from ctypes import (
    POINTER,
    WINFUNCTYPE,
    byref,
    c_int,
    c_long,
    c_ssize_t,
    c_uint,
    c_ulong,
    c_void_p,
    c_wchar,
    c_wchar_p,
    cast,
    sizeof,
)
from typing import Any, Callable

from ._vtables import IIDS, VTABLES

HRESULT = c_long
LRESULT = c_ssize_t

S_OK = 0
S_FALSE = 1
E_NOTIMPL = 0x80004001 - 0x100000000
E_NOINTERFACE = 0x80004002 - 0x100000000
E_POINTER = 0x80004003 - 0x100000000
E_FAIL = 0x80004005 - 0x100000000
E_INVALIDARG = 0x80070057 - 0x100000000
E_ABORT = 0x80004004 - 0x100000000
E_OUTOFMEMORY = 0x8007000E - 0x100000000

ole32 = ctypes.WinDLL("ole32", use_last_error=True)
ole32.CoTaskMemAlloc.restype = c_void_p
ole32.CoTaskMemAlloc.argtypes = [ctypes.c_size_t]
ole32.CoTaskMemFree.restype = None
ole32.CoTaskMemFree.argtypes = [c_void_p]
ole32.CoInitializeEx.restype = HRESULT
ole32.CoInitializeEx.argtypes = [c_void_p, c_ulong]
ole32.CoUninitialize.restype = None
ole32.CoUninitialize.argtypes = []
ole32.CoCreateInstance.restype = HRESULT


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"GUID({self.to_guid_string()})"

    def to_guid_string(self) -> str:
        d4 = "".join(f"{b:02x}" for b in self.Data4)
        return (
            f"{self.Data1:08x}-{self.Data2:04x}-{self.Data3:04x}-"
            f"{d4[:4]}-{d4[4:]}"
        )


def guid(text: str) -> GUID:
    """Build a :class:`GUID` from the canonical dashed string form."""
    text = text.strip().strip("{}")
    p1, p2, p3, p4, p5 = text.split("-")
    g = GUID()
    g.Data1 = int(p1, 16)
    g.Data2 = int(p2, 16)
    g.Data3 = int(p3, 16)
    tail = bytes.fromhex(p4 + p5)
    for i, b in enumerate(tail):
        g.Data4[i] = b
    return g


IID_IUNKNOWN = guid("00000000-0000-0000-c000-000000000046")
_S_IFACE = sizeof(GUID)


def iid(name: str) -> GUID:
    """GUID of a WebView2 interface, straight from the generated table."""
    try:
        return guid(IIDS[name])
    except KeyError as exc:  # pragma: no cover - only if the runtime is older
        raise KeyError(f"unknown WebView2 interface {name!r}") from exc


# IUnknown is not declared in WebView2.idl, so its three slots live here.
_UNKNOWN_SLOTS = {"QueryInterface": 0, "AddRef": 1, "Release": 2}


def slot_of(iface: str, name: str, occurrence: int = 0) -> int:
    """Absolute vtable slot for ``iface.name``.

    ``occurrence`` disambiguates property pairs, which share one name in the
    IDL (slot order is getter first, then setter -- i.e. 0=get, 1=put).
    """
    if iface == "IUnknown":
        return _UNKNOWN_SLOTS[name]
    names = VTABLES[iface]
    seen = -1
    for index, candidate in enumerate(names):
        if candidate == name:
            seen += 1
            if seen == occurrence:
                return index + 3
    raise KeyError(f"{iface} has no method {name!r} (occurrence {occurrence})")


_prototypes: dict[Any, Any] = {}


def _prototype(restype, argtypes):
    key = (restype, argtypes)
    proto = _prototypes.get(key)
    if proto is None:
        proto = WINFUNCTYPE(restype, c_void_p, *argtypes)
        _prototypes[key] = proto
    return proto


def vtable_entry(addr: int, slot: int) -> int:
    """Read the raw function pointer at ``addr``'s vtable ``slot``."""
    table = cast(c_void_p(addr), POINTER(POINTER(c_void_p)))[0]
    return table[slot]


def method(
    addr: int,
    iface: str,
    name: str,
    *args: Any,
    occurrence: int = 0,
    argtypes: tuple | None = None,
    restype: Any = HRESULT,
) -> Any:
    """Call ``iface.name`` on the COM object at ``addr``.

    Any argument not already a ctypes instance is passed as a native pointer
    sized integer, which is correct for every WebView2 parameter except
    ``double`` -- pass ``argtypes`` explicitly for those.
    """
    slot = slot_of(iface, name, occurrence)
    converted = [_coerce(a) for a in args]
    if argtypes is None:
        # Derive the signature from the values themselves: everything is
        # pointer sized except strings, which must go through c_wchar_p.
        argtypes = tuple(
            type(value) if isinstance(value, ctypes._SimpleCData) else c_void_p
            for value in converted
        )
    fn = _prototype(restype, tuple(argtypes))(vtable_entry(addr, slot))
    return fn(addr, *converted)


def _coerce(value: Any) -> Any:
    """Map Python values onto something ctypes can pass through a vtable."""
    if isinstance(value, bool):
        return c_void_p(int(value))
    if isinstance(value, int):
        return c_void_p(value)
    if value is None:
        return c_void_p(None)
    if isinstance(value, str):
        return c_wchar_p(value)
    return value  # already ctypes: instance, byref(), POINTER, array...


def call(addr: int, iface: str, name: str, *args: Any, **kwargs: Any) -> Any:
    """Like :func:`method` but raises on a failing HRESULT."""
    hr = method(addr, iface, name, *args, **kwargs)
    check(hr)
    return hr


def check(hr: int, what: str = "") -> int:
    # HRESULTs arrive as either signed or unsigned depending on the caller.
    signed = hr - 0x100000000 if hr > 0x7FFFFFFF else hr
    if signed < 0:
        raise OSError(f"COM call failed: 0x{hr & 0xFFFFFFFF:08X} {what}".strip())
    return hr


def add_ref(addr: int) -> int:
    return method(addr, "IUnknown", "AddRef", argtypes=(), restype=c_ulong)


def release(addr: int) -> int:
    """Release a COM pointer.  Safe to call with ``None``/0."""
    if not addr:
        return 0
    try:
        return method(addr, "IUnknown", "Release", argtypes=(), restype=c_ulong)
    except Exception:  # pragma: no cover - never let teardown raise
        return 0


def read_cotask_string(addr: int) -> str:
    """Read a CoTaskMem-allocated wide string and free it."""
    if not addr:
        return ""
    try:
        return ctypes.wstring_at(addr)
    finally:
        ole32.CoTaskMemFree(c_void_p(addr))


def co_string(text: str) -> int:
    """Allocate a CoTaskMem wide string (caller/webview frees it)."""
    if text is None:
        return 0
    size = (len(text) + 1) * sizeof(c_wchar)
    addr = ole32.CoTaskMemAlloc(size)
    if not addr:
        raise MemoryError("CoTaskMemAlloc failed")
    ctypes.memmove(c_void_p(addr), cast(c_wchar_p(text), c_void_p), size)
    return addr


_DEFAULT_ARGS = (c_void_p,) * 8


class ComCallback:
    """A Python object that *is* a COM interface implementation.

    A small block of native memory holds a vtable of thunks that dispatch back
    into Python.  Instances are intentionally never freed: WebView2 may keep a
    reference for the lifetime of the browser process, and a dangling vtable
    would be an instant crash.  These objects are created once per window, so
    the retention is a few hundred bytes -- far cheaper than a lifetime bug.
    """

    _alive: list["ComCallback"] = []

    def __init__(
        self,
        iface: str,
        impls: dict[Any, tuple[tuple, Callable[..., int]]] | None = None,
        tag: str = "",
    ) -> None:
        self.iface = iface
        self.tag = tag
        self.refs = 1
        names = VTABLES[iface]
        slots = len(names) + 3
        self._table = (c_void_p * slots)()
        self._thunks: list[Any] = []

        for index, mname in enumerate(names):
            spec = None
            if impls:
                spec = impls.get(index + 3) or impls.get(mname)
            if spec is None:
                argtypes, fn = _DEFAULT_ARGS, self._notimpl
            else:
                argtypes, fn = spec
            prototype = _prototype(HRESULT, tuple(argtypes))
            thunk = prototype(_guarded(fn, f"{iface}.{mname}"))
            self._thunks.append(thunk)
            self._table[index + 3] = cast(thunk, c_void_p).value

        self._qi_thunk = _prototype(HRESULT, (POINTER(GUID), POINTER(c_void_p)))(self._query_interface)
        self._addref_thunk = _prototype(c_ulong, ())(self._add_ref)
        self._release_thunk = _prototype(c_ulong, ())(self._release)
        self._table[0] = cast(self._qi_thunk, c_void_p).value
        self._table[1] = cast(self._addref_thunk, c_void_p).value
        self._table[2] = cast(self._release_thunk, c_void_p).value

        # ``this`` is a single pointer-sized cell that points at the vtable.
        self._this = (c_void_p * 2)()
        self._this[0] = ctypes.addressof(self._table)
        self.addr = ctypes.addressof(self._this)
        ComCallback._alive.append(self)

    # -- IUnknown -------------------------------------------------------
    def _matches(self, riid_ptr) -> bool:
        wanted = bytes(riid_ptr.contents)
        own = IIDS.get(self.iface)
        if own and wanted == bytes(guid(own)):
            return True
        return wanted == bytes(IID_IUNKNOWN)

    def _query_interface(self, this, riid, ppv):
        if not ppv:
            return E_POINTER
        if self._matches(riid):
            self.refs += 1
            ppv[0] = self.addr
            return S_OK
        ppv[0] = None
        return E_NOINTERFACE

    def _add_ref(self, this):
        self.refs += 1
        return self.refs

    def _release(self, this):
        self.refs -= 1
        return max(self.refs, 0)

    @staticmethod
    def _notimpl(this, *args):
        return E_NOTIMPL


def _guarded(fn: Callable[..., int], label: str) -> Callable[..., int]:
    """Never let a Python exception unwind into native code."""

    def wrapper(this, *args):
        try:
            return fn(this, *args)
        except Exception:  # pragma: no cover - defensive
            traceback.print_exc()
            return E_FAIL

    return wrapper


def query_interface(addr: int, iface: str) -> int | None:
    """QueryInterface ``addr`` for ``iface``; returns a new pointer or None."""
    target = guid(IIDS[iface])
    out = c_void_p()
    hr = method(
        addr,
        "IUnknown",
        "QueryInterface",
        byref(target),
        byref(out),
        argtypes=(POINTER(GUID), POINTER(c_void_p)),
    )
    if (hr & 0xFFFFFFFF) != 0:
        return None
    return out.value


__all__ = [
    "GUID",
    "guid",
    "iid",
    "IIDS",
    "VTABLES",
    "HRESULT",
    "LRESULT",
    "S_OK",
    "S_FALSE",
    "E_FAIL",
    "E_NOTIMPL",
    "E_NOINTERFACE",
    "E_POINTER",
    "method",
    "call",
    "check",
    "release",
    "add_ref",
    "query_interface",
    "read_cotask_string",
    "co_string",
    "ComCallback",
    "ole32",
]
