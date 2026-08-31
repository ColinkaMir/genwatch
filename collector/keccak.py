"""Keccak-256 на чистом Python.

Нужен, чтобы считать селекторы функций контракта (первые четыре байта от
keccak256 сигнатуры). Внешних зависимостей у проекта нет и заводить их ради
одной хеш-функции не хочется: `pip` на хосте отсутствует, а тянуть колесо ради
32 байт хеша означает добавить в сборку то, что придётся объяснять ревьюеру.

Это оригинальный Keccak (padding 0x01), а НЕ SHA3-256 (padding 0x06):
Ethereum использует именно его. Проверка на известном векторе есть в самом низу
файла и выполняется при прямом запуске.
"""

RC = [
    0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000,
    0x000000000000808B, 0x0000000080000001, 0x8000000080008081, 0x8000000000008009,
    0x000000000000008A, 0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
    0x000000008000808B, 0x800000000000008B, 0x8000000000008089, 0x8000000000008003,
    0x8000000000008002, 0x8000000000000080, 0x000000000000800A, 0x800000008000000A,
    0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008,
]
ROT = [
    [0, 36, 3, 41, 18],
    [1, 44, 10, 45, 2],
    [62, 6, 43, 15, 61],
    [28, 55, 25, 21, 56],
    [27, 20, 39, 8, 14],
]
M = (1 << 64) - 1


def _rotl(x, n):
    return ((x << n) | (x >> (64 - n))) & M


def _keccak_f(a):
    for rnd in range(24):
        c = [a[x][0] ^ a[x][1] ^ a[x][2] ^ a[x][3] ^ a[x][4] for x in range(5)]
        d = [c[(x - 1) % 5] ^ _rotl(c[(x + 1) % 5], 1) for x in range(5)]
        for x in range(5):
            for y in range(5):
                a[x][y] ^= d[x]
        b = [[0] * 5 for _ in range(5)]
        for x in range(5):
            for y in range(5):
                b[y][(2 * x + 3 * y) % 5] = _rotl(a[x][y], ROT[x][y])
        for x in range(5):
            for y in range(5):
                a[x][y] = b[x][y] ^ ((~b[(x + 1) % 5][y] & M) & b[(x + 2) % 5][y])
        a[0][0] ^= RC[rnd]
    return a


def keccak256(data: bytes) -> bytes:
    rate = 136  # 1088 бит для 256-битного варианта
    a = [[0] * 5 for _ in range(5)]
    pad = bytearray(data)
    pad.append(0x01)
    while len(pad) % rate != 0:
        pad.append(0x00)
    pad[-1] |= 0x80
    for off in range(0, len(pad), rate):
        block = pad[off:off + rate]
        for i in range(rate // 8):
            lane = int.from_bytes(block[i * 8:(i + 1) * 8], "little")
            a[i % 5][i // 5] ^= lane
        a = _keccak_f(a)
    out = b""
    for i in range(4):  # 4 лейна = 32 байта
        out += a[i % 5][i // 5].to_bytes(8, "little")
    return out


def selector(signature: str) -> str:
    """`activeValidatorsCount()` -> `0x...` первые четыре байта."""
    return "0x" + keccak256(signature.encode()).hex()[:8]


if __name__ == "__main__":
    vectors = {
        "": "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470",
        "abc": "4e03657aea45a94fc7d47ba826c8d667c0d1e6e33a64a036ec44f58fa12d6c45",
    }
    for msg, want in vectors.items():
        got = keccak256(msg.encode()).hex()
        print(f"keccak256({msg!r}) = {got}  {'OK' if got == want else 'НЕСОВПАДЕНИЕ, ждали ' + want}")
        assert got == want, "реализация keccak неверна"
    print("селектор transfer(address,uint256) =", selector("transfer(address,uint256)"), "(ожидается 0xa9059cbb)")
