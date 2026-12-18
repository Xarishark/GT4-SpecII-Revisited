"""The directory's best laps: the cookie, the website's answers passed on, and the limits."""

import http.server
import json
import struct
import threading
import unittest

import gt4r_directory as d

ADDR = ("192.0.2.1", 5000)


class Sock:
    def __init__(self):
        self.sent = []

    def sendto(self, data, addr):
        self.sent.append(data)


class Website(http.server.BaseHTTPRequestHandler):
    answer, got = (200, {"saved": True, "rank": 3}), []

    def do_POST(self):
        Website.got.append((self.headers["X-SpecII-Key"], json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
        body = json.dumps(Website.answer[1]).encode()
        self.send_response(Website.answer[0])
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def lap(ms=61234):
    text = d._string
    return (text("ab" * 16) + text("Racer") + text("gt4:1") + text("tsukuba") + text("car") + struct.pack("<I", ms) + text("0.9.9") +
            text("1.2.3") + bytes((2,)) + struct.pack("<II", ms + 900, ms) + text("cd" * 32) + bytes((3,)))


class BestLaps(unittest.TestCase):
    def setUp(self):
        self.web = http.server.HTTPServer(("127.0.0.1", 0), Website)
        threading.Thread(target=self.web.serve_forever, daemon=True).start()
        d.SCORES_URL, d.SCORES_KEY = f"http://127.0.0.1:{self.web.server_port}/", "k"
        Website.answer, Website.got = (200, {"saved": True, "rank": 3}), []
        self.directory, self.sock = d.Directory(), Sock()

    def tearDown(self):
        self.web.shutdown()
        self.web.server_close()

    def ask(self, body, cookie=None):
        if cookie is None:
            cookie = self.directory._cookie(ADDR, int(d.time.time() // 30))
        self.directory.rate.clear()
        self.directory.handle(self.sock, d.Directory._packet(d.SUBMIT_TIME, cookie, body).ljust(1200, b"\0"), ADDR)
        return self.sock.sent[-1]

    def result(self, packet):
        self.assertEqual(packet[5], d.TIME_RESULT)
        status, rank = struct.unpack("<BH", packet[14:17])
        return status, rank, packet[18:].decode()

    def test_needs_the_cookie(self):
        self.assertEqual(self.ask(lap(), cookie=1)[5], d.CHALLENGE)
        self.assertEqual(Website.got, [])

    def test_passes_the_answers_on(self):
        self.assertEqual(self.result(self.ask(lap())), (d.TIME_SAVED, 3, ""))
        key, entry = Website.got[0]
        self.assertEqual((key, entry["course"], entry["time_ms"], entry["name"]), ("k", "tsukuba", 61234, "Racer"))
        self.assertEqual((entry["ticket"], entry["laps"], entry["signature"], entry["tune"]), ("1.2.3", [62134, 61234], "cd" * 32, 3))
        Website.answer = (200, {"saved": False, "held": True, "rank": 0})
        self.assertEqual(self.result(self.ask(lap())), (d.TIME_HELD, 0, ""))
        Website.answer = (200, {"saved": False, "rank": 2})
        self.assertEqual(self.result(self.ask(lap())), (d.TIME_SLOWER, 2, ""))
        Website.answer = (422, {"error": "no such track"})
        self.assertEqual(self.result(self.ask(lap())), (d.TIME_REFUSED, 0, "no such track"))
        Website.answer = (500, {})
        self.assertEqual(self.result(self.ask(lap()))[0], d.TIME_UNAVAILABLE)

    def test_without_a_key_or_whole_packet(self):
        d.SCORES_KEY = ""
        self.assertEqual(self.result(self.ask(lap()))[0], d.TIME_UNAVAILABLE)
        self.directory.handle(self.sock, d.Directory._packet(d.SUBMIT_TIME, self.directory._cookie(ADDR, int(d.time.time() // 30)), b"\x20ab"), ADDR)
        self.assertEqual(self.sock.sent[-1][5], d.ERROR)
        self.assertEqual(Website.got, [])

    def test_limits_one_address(self):
        kinds = [self.result(self.ask(lap()))[0] for _ in range(d.TIMES_PER_MINUTE + 1)]
        self.assertEqual(kinds, [d.TIME_SAVED] * d.TIMES_PER_MINUTE + [d.TIME_UNAVAILABLE])

    def test_tickets(self):
        cookie = self.directory._cookie(ADDR, int(d.time.time() // 30))
        body = d._string("ab" * 16) + d._string("tsukuba") + d._string("car")
        self.directory.handle(self.sock, d.Directory._packet(d.TICKET_REQUEST, cookie, body).ljust(1200, b"\0"), ADDR)
        packet = self.sock.sent[-1]
        self.assertEqual((packet[5], packet[14]), (d.TICKET, d.TIME_SAVED))
        ms, nonce, mac = packet[16:16 + packet[15]].decode().split(".")
        message = "\n".join(("specii-ticket", ms, nonce, "ab" * 16, "tsukuba", "car")).encode()
        self.assertEqual(mac, d.hmac.new(b"k", message, d.hashlib.sha256).digest()[:16].hex())
        self.assertLess(abs(int(ms) / 1000 - d.time.time()), 5)
        self.assertNotEqual(d.make_ticket("a", "b", "c", 1).split(".")[1], d.make_ticket("a", "b", "c", 1).split(".")[1])
        d.SCORES_KEY = ""
        self.directory.handle(self.sock, d.Directory._packet(d.TICKET_REQUEST, cookie, body).ljust(1200, b"\0"), ADDR)
        self.assertEqual(self.sock.sent[-1][14], d.TIME_UNAVAILABLE)

    def test_board(self):
        cookie = self.directory._cookie(ADDR, int(d.time.time() // 30))
        asked = []
        rows = [{"course": "tsukuba", "course_name": "Tsukuba Circuit", "player": f"Racer{i}", "car_name": "Nissan CALSONIC SKYLINE (JGTC) '00",
                 "time_ms": 60000 + i, "tune": i % 2} for i in range(30)]
        fetch, d.fetch_board = d.fetch_board, lambda course, tune: asked.append((course, tune)) or rows
        try:
            def ask(course, tune, offset):
                body = d._string(course) + bytes((tune,)) + d.struct.pack("<H", offset)
                self.directory.handle(self.sock, d.Directory._packet(d.BOARD_REQUEST, cookie, body), ADDR)
                packet = self.sock.sent[-1]
                self.assertEqual(packet[5], d.BOARD)
                self.assertLessEqual(len(packet), d.BOARD_REPLY_LIMIT)
                status, total, at, count = d.struct.unpack("<BHHB", packet[14:20])
                r, out = d.Reader(packet[20:]), []
                for _ in range(count):
                    out.append((r.string(), r.string(), r.string(), r.string(), r.u32(), r.u8()))
                self.assertEqual(r.pos, len(r.body))
                return status, total, at, out
            status, total, at, first = ask("tsukuba", 2, 0)
            self.assertEqual((status, total, at), (d.TIME_SAVED, 30, 0))
            self.assertEqual(first[0], ("tsukuba", "Tsukuba Circuit", "Racer0", "Nissan CALSONIC SKYLINE (JGTC) '00", 60000, 0))
            self.assertLess(len(first), 30)  # (one reply does not hold them all: the game asks on)
            _, _, at, rest = ask("tsukuba", 2, len(first))
            self.assertEqual((at, rest[0][2]), (len(first), f"Racer{len(first)}"))
            self.assertEqual(asked, [("tsukuba", "tuned")])  # (the second answer came from the cache)
            d.fetch_board = lambda course, tune: None
            self.assertEqual(ask("suzuka", 0, 0)[0], d.TIME_UNAVAILABLE)
        finally:
            d.fetch_board = fetch


if __name__ == "__main__":
    unittest.main()


def lobby(code, game=None, relay="gtmods.site", disc="gt4-specii"):
    text = d._string
    body = (text(relay) + text(code) + text("Host " + code) + text(disc) + text("tsukuba") + text("Tsukuba") +
            bytes((1,)) + text("Host") + bytes((0, 0)) + bytes((6, 0)))
    return body + (text(game) if game is not None else b"")


class Lobbies(unittest.TestCase):
    def setUp(self):
        self.directory, self.sock = d.Directory(), Sock()

    def send(self, kind, body):
        cookie = self.directory._cookie(ADDR, int(d.time.time() // 30))
        self.directory.rate.clear()
        self.directory.handle(self.sock, d.Directory._packet(kind, cookie, body).ljust(1200, b"\0"), ADDR)
        return self.sock.sent[-1]

    def test_games(self):
        self.assertEqual(self.send(d.PUBLISH, lobby("SPEC2AAA"))[5], d.ACK)  # an older SpecII: no game, zero padding
        self.assertEqual(self.send(d.PUBLISH, lobby("GT3RAAAA", "gt3r", "146.71.78.43", "gt3"))[5], d.ACK)
        self.assertEqual(self.send(d.PUBLISH, lobby("GT4RAAAA", "gt4r", disc="gt4"))[5], d.ACK)
        self.assertEqual(self.send(d.PUBLISH, lobby("NOPEAAAA", "gt5r"))[5], d.ERROR)
        rows = {row["code"]: row for row in self.directory.snapshot({})["lobbies"]}
        self.assertEqual(set(rows), {"SPEC2AAA", "GT3RAAAA", "GT4RAAAA"})
        self.assertEqual(rows["SPEC2AAA"]["game"], "GT4 SpecII Revisited")
        self.assertEqual(rows["SPEC2AAA"]["join_link"], "gt4specii://join/SPEC2AAA?server=gtmods.site")
        self.assertEqual(rows["GT3RAAAA"]["game"], "GT3-Revisited")
        self.assertEqual(rows["GT3RAAAA"]["join_link"], "gt3r://join/GT3RAAAA?server=146.71.78.43")
        self.assertEqual((rows["GT4RAAAA"]["game"], rows["GT4RAAAA"]["game_id"]), ("GT4-Revisited", "gt4r"))
        self.assertEqual(self.directory.snapshot({"game": ["gt3r"]})["lobby_count"], 1)
        self.assertEqual(self.directory.snapshot({"game": ["gt9"]})["lobby_count"], 0)

    def test_one_relay_however_written(self):
        # 1.0.0-rc1 sends the relay as the player typed it, later builds without the default port: each finds the other's.
        self.send(d.PUBLISH, lobby("NEWHOSTA", relay="relay.gtmods.site"))
        self.send(d.PUBLISH, lobby("OLDHOSTA", relay="Relay.GTMods.site:47631"))
        self.send(d.PUBLISH, lobby("OTHERPRT", relay="relay.gtmods.site:5000"))
        text = d._string
        for asked in ("relay.gtmods.site:47631", "relay.gtmods.site", " RELAY.gtmods.site "):
            reply = self.send(d.BROWSE, text(asked) + text("") + struct.pack("<H", 0))
            self.assertEqual(reply[5], d.LISTINGS)
            self.assertEqual(struct.unpack("<H", reply[14:16])[0], 2)
            self.assertIn(b"NEWHOSTA", reply)
            self.assertIn(b"OLDHOSTA", reply)
            self.assertNotIn(b"OTHERPRT", reply)
        self.assertEqual(self.directory.snapshot({"relay": ["relay.gtmods.site:47631"]})["lobby_count"], 2)
        rows = {row["code"]: row for row in self.directory.snapshot({})["lobbies"]}
        self.assertEqual(rows["OLDHOSTA"]["join_link"], "gt4specii://join/OLDHOSTA?server=relay.gtmods.site")
        self.assertEqual(d.relay_name("[::1]:47631"), "[::1]:47631")
        # A host's withdraw finds its lobby however it writes the relay.
        self.send(d.WITHDRAW, text("relay.gtmods.site:47631") + text("NEWHOSTA"))
        self.assertNotIn("NEWHOSTA", {row["code"] for row in self.directory.snapshot({})["lobbies"]})

    def test_browse_lists_only_the_same_game(self):
        self.send(d.PUBLISH, lobby("SPEC2AAA"))
        self.send(d.PUBLISH, lobby("GT4RAAAA", "gt4r", disc="gt4-specii"))  # (even one with the same disc id)
        text = d._string
        for game, code in ((None, b"SPEC2AAA"), ("gt4r", b"GT4RAAAA")):
            reply = self.send(d.BROWSE, text("") + text("") + struct.pack("<H", 0) + (text(game) if game else b""))
            self.assertEqual(reply[5], d.LISTINGS)
            self.assertEqual(struct.unpack("<HHB", reply[14:19]), (1, 0, 1))
            self.assertIn(code, reply)
