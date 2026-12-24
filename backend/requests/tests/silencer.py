"""A line between a program and a server that can go dead without a word."""

import contextlib
import socket
import threading
import time


class Silencer:
    """Passes everything on, until it is told to be silent. Then it closes nothing."""

    def __init__(self, target: tuple[str, int]) -> None:
        self._target = target
        self._dead: set[socket.socket] = set()
        self._lines: list[tuple[socket.socket, socket.socket]] = []
        self._all_silent = False
        self.connections = 0
        self._listener = socket.create_server(("127.0.0.1", 0))
        self.port: int = self._listener.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def silence_open_lines(self) -> None:
        """Let the connections of now go dead; new ones work."""
        self._dead.update(side for line in self._lines for side in line)

    def silence_all(self) -> None:
        """Let every connection go dead, new ones too."""
        self._all_silent = True

    def close(self) -> None:
        """Cut everything off."""
        self._listener.close()
        for line in self._lines:
            for side in line:
                with contextlib.suppress(OSError):
                    side.shutdown(socket.SHUT_RDWR)
                side.close()

    def _accept(self) -> None:
        while True:
            try:
                near, _ = self._listener.accept()
            except OSError:
                return
            self.connections += 1
            far = socket.create_connection(self._target)
            self._lines.append((near, far))
            for ends in ((near, far), (far, near)):
                threading.Thread(target=self._pass_on, args=ends, daemon=True).start()

    def _pass_on(self, source: socket.socket, target: socket.socket) -> None:
        with contextlib.suppress(OSError):
            while data := source.recv(65536):
                while self._all_silent or source in self._dead:
                    time.sleep(0.05)
                    if source.fileno() < 0:
                        return
                target.sendall(data)
            target.close()
