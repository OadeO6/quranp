"""Takes from a process what reading a stranger's file doesn't need.

A decoder that a file has taken over could look around: at the storage keys in the environment of
the worker that started it, which `/proc` shows to every process of the same user, at files, at
other jobs' recordings, at the network. Linux can shut a process in (Landlock): from then on it and
everything it starts can open what is named here and nothing else, and sees no process outside.

Landlock knows only the common kind of connection, and lets a process leave the group by which we
end it. So a second means (seccomp) refuses the system calls for every kind of socket, and for
leaving the group.
"""

import ctypes
import errno
import os
import platform
import struct
import sys
from pathlib import Path

_CREATE_RULESET, _ADD_RULE, _RESTRICT_SELF = 444, 445, 446  # on every kind of processor
_ONLY_ASK_THE_VERSION = 1
_BENEATH_A_PATH = 1
_SET_NO_NEW_PRIVILEGES = 38

_OLDEST = 4
"""The version of Landlock that also closes the network, of Linux 6.7."""
_EXECUTE, _WRITE_FILE, _READ_FILE, _READ_FOLDER = 1 << 0, 1 << 1, 1 << 2, 1 << 3
_TRUNCATE = 1 << 14
_EVERYTHING = (1 << 15) - 1
_EVERY_CONNECTION = 0b11  # to open a port, and to call one
_EVERY_SIGNAL, _FROM_VERSION = 0b10, 6  # to processes outside

_SET_SECCOMP, _WITH_A_FILTER = 22, 2
_REFUSED = {  # by processor: what the kernel calls it, and the numbers of the calls
    # socket, socketpair, setsid, setpgid, and io_uring_setup, which could make sockets past us
    "x86_64": (0xC000003E, (41, 53, 112, 109, 425)),
    "aarch64": (0xC00000B7, (198, 199, 157, 154, 425)),
}
_FOREIGN = 0x40000000
"""From here on the same calls have other numbers once more, for programs of another kind."""

_LIBC = ctypes.CDLL(None, use_errno=True)


class CantShutInError(RuntimeError):
    """This machine can't do it."""


def check() -> None:
    """Raise `CantShutInError` if a process couldn't be shut in here."""
    if (version := _version()) < _OLDEST:
        message = f"decoders can't be shut in: this kernel has Landlock {version}, not {_OLDEST}"
        raise CantShutInError(message)
    if platform.machine() not in _REFUSED:
        message = f"decoders can't be shut in: no list of calls for {platform.machine()}"
        raise CantShutInError(message)


def shut_in(source: Path, folder: Path) -> None:
    """Leave this process its programs, one file to read, and one folder to work in."""
    check()
    programs = _programs()
    for place in programs:
        if folder.resolve().is_relative_to(place.resolve()):
            message = f"{place} would be open to decoders, and {folder} lies in it"
            raise CantShutInError(message)
    # A structure of three numbers: what is forbidden of files, of the network, of processes. An
    # older kernel knows only the first two.
    forbidden = [_EVERYTHING, _EVERY_CONNECTION]
    if _version() >= _FROM_VERSION:
        forbidden.append(_EVERY_SIGNAL)
    rules = _call(
        _CREATE_RULESET, struct.pack(f"={len(forbidden)}Q", *forbidden), 8 * len(forbidden), 0
    )
    try:
        for place in programs:
            _allow(rules, place, _READ_FILE | _READ_FOLDER | _EXECUTE)
        for place in (Path("/dev/zero"), Path("/dev/urandom"), source):
            _allow(rules, place, _READ_FILE)
        _allow(rules, Path("/dev/null"), _READ_FILE | _WRITE_FILE)
        _allow(rules, folder, _EVERYTHING & ~_EXECUTE)
        if _LIBC.prctl(_SET_NO_NEW_PRIVILEGES, 1, 0, 0, 0):
            raise OSError(ctypes.get_errno(), "give up privileges")
        _call(_RESTRICT_SELF, rules, 0)
    finally:
        os.close(rules)
    _refuse_calls()


def _refuse_calls() -> None:
    """Refuse some system calls, to this process and all it starts, as if they weren't allowed."""
    processor, numbers = _REFUSED[platform.machine()]
    load, equal, at_least, end = 0x20, 0x15, 0x35, 0x06
    allowed, refused = 0x7FFF0000, 0x00050000 | errno.EPERM
    # A small program for the kernel: a step is an operation, how many steps to skip if it holds and
    # if it doesn't, and a value. The last step is the refusal.
    tests = [(at_least, _FOREIGN), *((equal, number) for number in numbers)]
    steps = [(load, 0, 0, 4), (equal, 0, len(tests) + 2, processor), (load, 0, 0, 0)]
    steps += [(test, len(tests) - n, 0, value) for n, (test, value) in enumerate(tests)]
    steps += [(end, 0, 0, allowed), (end, 0, 0, refused)]
    program = ctypes.create_string_buffer(b"".join(struct.pack("=HBBI", *step) for step in steps))
    given = struct.pack("@HP", len(steps), ctypes.addressof(program))
    if _LIBC.prctl(_SET_SECCOMP, ctypes.c_ulong(_WITH_A_FILTER), given, 0, 0):
        raise OSError(ctypes.get_errno(), "refuse system calls")


def _programs() -> set[Path]:
    """Return where Python, the decoders and the libraries of both lie."""
    named = [sys.prefix, sys.base_prefix, *sys.path]
    for variable in ("PATH", "LD_LIBRARY_PATH"):
        named += os.environ.get(variable, "").split(os.pathsep)
    named += ["/usr", "/bin", "/lib", "/lib64", "/etc/ld.so.cache"]
    return {Path(name) for name in named if name and Path(name).exists()}


def _allow(rules: int, place: Path, what: int) -> None:
    if not place.is_dir():
        what &= _EXECUTE | _WRITE_FILE | _READ_FILE | _TRUNCATE
    opened = os.open(place, os.O_PATH | os.O_CLOEXEC)
    try:
        _call(_ADD_RULE, rules, _BENEATH_A_PATH, struct.pack("=Qi", what, opened), 0)
    finally:
        os.close(opened)


def _version() -> int:
    """Return which version of Landlock the kernel has; below 1 when it has none."""
    return int(_LIBC.syscall(_CREATE_RULESET, None, ctypes.c_size_t(0), _ONLY_ASK_THE_VERSION))


def _call(number: int, *arguments: object) -> int:
    given = [ctypes.c_size_t(a) if isinstance(a, int) else a for a in arguments]
    result = int(_LIBC.syscall(number, *given))
    if result < 0:
        raise OSError(ctypes.get_errno(), f"Landlock's call {number}")
    return result
