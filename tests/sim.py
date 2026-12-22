"""Symulowany Sterbox (HTTP): logowanie, odczyt @gca/@gcd, zapis @sca/@scd, awarie."""
import asyncio
from urllib.parse import unquote


class Sim:
    """mode: "ok" | "hang" (nie odpowiada) | "reset" (zrywa połączenie)."""

    def __init__(self, values: dict, password: str = "tajne&1") -> None:
        self.values = dict(values)
        self.password = password
        self.logged_in = False
        self.mode = "ok"
        self.write_mode = "ok"  # "drop": wykonuje i zrywa, "hang": wykonuje i milczy, "er", "html"
        self.unauth_mode = "empty"  # bez sesji: "empty" (pusta strona) | "drop" (zrywa)
        self.probe_mode = "ok"      # po poleceniu bez odpowiedzi: "ok" | "hang"
        self.write_delay = 0.0
        self.login_delay = 0.0
        self.active_writes = self.max_active_writes = 0
        self.port = 0
        self.log: list[tuple[str, str]] = []
        self.writes: list[tuple[str, str]] = []
        self._server = None
        self._clients: set = set()
        self._tasks: set = set()

    @property
    def host(self) -> str:
        return f"127.0.0.1:{self.port}"

    def count(self, kind: str) -> int:
        return sum(1 for k, _ in self.log if k == kind)

    async def start(self) -> "Sim":
        self._server = await asyncio.start_server(self._client, "127.0.0.1", self.port)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def stop(self) -> None:
        self._server.close()
        for writer in list(self._clients):
            writer.close()
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self.logged_in = False

    async def _client(self, reader, writer) -> None:
        self._clients.add(writer)
        self._tasks.add(asyncio.current_task())
        try:
            while line := await reader.readline():
                while (await reader.readline()) not in (b"\r\n", b""):
                    pass
                body = await self._handle(line.decode().split(" ")[1])
                if body is None:
                    break
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\n"
                             b"Content-Length: %d\r\n\r\n" % len(body) + body)
                await writer.drain()
        except (ConnectionError, asyncio.CancelledError):
            pass
        finally:
            self._clients.discard(writer)
            self._tasks.discard(asyncio.current_task())
            writer.close()

    async def _handle(self, path: str) -> bytes | None:
        kind = ("login" if "u7.cgi" in path else "write" if "/@s" in path
                else "read" if "/@g" in path else "root")
        self.log.append((kind, path))
        if self.mode == "hang":
            await asyncio.sleep(3600)
        if self.mode == "reset":
            return None
        if kind == "login":
            await asyncio.sleep(self.login_delay)
            self.logged_in = unquote(path.split("q0=")[1]) == self.password
            return b"ok" if self.logged_in else b""
        if kind == "root":
            return b"<html>"
        if self.password and not self.logged_in:
            return None if self.unauth_mode == "drop" else b""
        if kind == "write":
            if self.write_mode == "er":
                return b"er"
            query, value = path.split("?", 1)[1].rstrip("&").split("=")
            self.writes.append((unquote(query), value))
            self.active_writes += 1
            self.max_active_writes = max(self.max_active_writes, self.active_writes)
            try:
                await asyncio.sleep(3600 if self.write_mode == "hang" else self.write_delay)
            finally:
                self.active_writes -= 1
            if self.write_mode == "drop":
                return None
            return b"<html>serwer</html>" if self.write_mode == "html" else b"ok"
        if self.probe_mode == "hang" and self.writes:
            await asyncio.sleep(3600)
        names = [unquote(p.split("?", 1)[1]) for p in path.split("&") if "?" in p]
        return "`".join(str(self.values.get(n, "er")) for n in names).encode()
