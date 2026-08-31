# { "Depends": "py-genlayer:1jb45aa8ynh2a9c9xn3b7qqh8sm5q93hwfp7jqmwsfhh8jpz09h6" }
"""ValidatorWatch: an availability record that belongs to neither side.

An operator registers an endpoint and the promise it makes about it: a key in the
JSON response and the value that means healthy. The contract then checks that
promise itself. Leader and validators fetch the endpoint independently, each
derives the same normalized verdict, and the equivalence principle refuses to
write anything they do not agree on.

Why this cannot be an off chain service: the record decides money. In the next
step an SLA escrow reads `sla_met` and releases or refunds against it. A single
monitor, however honest, is one party's word about the other party's uptime.

What goes into consensus is a short verdict string, never the raw response:
bodies carry timestamps and counters that differ between two fetches a second
apart, so putting them in consensus would fail every time.
"""

from genlayer import *

from dataclasses import dataclass

import json


@allow_storage
@dataclass
class Target:
    url: str
    owner: Address
    expect_key: str
    expect_value: str
    checks_total: u32
    checks_up: u32
    streak_up: u32
    streak_down: u32
    last_verdict: str


class ValidatorWatch(gl.Contract):
    targets: TreeMap[str, Target]
    ids: DynArray[str]

    def __init__(self):
        pass

    # --- регистрация ----------------------------------------------------

    @gl.public.write
    def register(self, node_id: str, url: str, expect_key: str, expect_value: str) -> None:
        """Operator declares an endpoint and what a healthy answer looks like.

        The promise is explicit on purpose. Checking that a response merely
        parses would prove nothing: the contract has to verify the outcome the
        operator committed to.
        """
        if len(node_id) == 0 or len(node_id) > 64:
            raise gl.vm.UserError("node_id must be 1..64 characters")
        if not url.startswith("https://"):
            raise gl.vm.UserError("url must be https")
        if len(expect_key) == 0:
            raise gl.vm.UserError("expect_key must not be empty")

        existing = self.targets.get(node_id)
        if existing is not None and existing.owner != gl.message.sender_address:
            raise gl.vm.UserError("node_id already registered by another address")

        if existing is None:
            self.ids.append(node_id)
            self.targets[node_id] = Target(
                url=url,
                owner=gl.message.sender_address,
                expect_key=expect_key,
                expect_value=expect_value,
                checks_total=u32(0),
                checks_up=u32(0),
                streak_up=u32(0),
                streak_down=u32(0),
                last_verdict="",
            )
        else:
            existing.url = url
            existing.expect_key = expect_key
            existing.expect_value = expect_value

    # --- проверка -------------------------------------------------------

    @gl.public.write
    def check(self, node_id: str) -> str:
        """Fetch the endpoint and record whether the promise held.

        Anyone may call this: a watcher, the counterparty, or the operator. The
        caller cannot influence the outcome, which is the point.
        """
        target = self.targets.get(node_id)
        if target is None:
            raise gl.vm.UserError("unknown node_id")

        url = target.url
        expect_key = target.expect_key
        expect_value = target.expect_value

        def probe() -> str:
            # Возвращаем короткий вердикт, а не тело ответа: тела различаются
            # между двумя запросами (метки времени, счётчики), и строгое
            # сравнение на них не сошлось бы никогда.
            try:
                response = gl.nondet.web.request(url, method="GET")
            except Exception:
                return "down:unreachable"
            # Поле называется `status`, а не `status_code`: в документации
            # (developers/intelligent-contracts/features/web-access) написано
            # второе, но в SDK его нет, и контракт падал с AttributeError.
            if response.status != 200:
                return "down:http-" + str(response.status)
            if response.body is None:
                return "down:empty-body"
            try:
                body = json.loads(response.body.decode("utf-8"))
            except Exception:
                return "down:not-json"
            if not isinstance(body, dict):
                return "down:not-object"
            if expect_key not in body:
                return "down:missing-key"
            actual = str(body[expect_key]).strip().lower()
            if actual != expect_value.strip().lower():
                return "down:mismatch"
            return "up"

        verdict = gl.eq_principle.strict_eq(probe)

        # Запись состояния только после консенсуса, в детерминированном контексте.
        target.checks_total = u32(target.checks_total + 1)
        target.last_verdict = verdict
        if verdict == "up":
            target.checks_up = u32(target.checks_up + 1)
            target.streak_up = u32(target.streak_up + 1)
            target.streak_down = u32(0)
        else:
            target.streak_down = u32(target.streak_down + 1)
            target.streak_up = u32(0)
        return verdict

    # --- чтение ---------------------------------------------------------

    @gl.public.view
    def list_targets(self) -> list[str]:
        return [node_id for node_id in self.ids]

    @gl.public.view
    def get_target(self, node_id: str) -> dict:
        target = self.targets.get(node_id)
        if target is None:
            raise gl.vm.UserError("unknown node_id")
        return {
            "url": target.url,
            "owner": target.owner.as_hex,
            "expect_key": target.expect_key,
            "expect_value": target.expect_value,
            "checks_total": target.checks_total,
            "checks_up": target.checks_up,
            "streak_up": target.streak_up,
            "streak_down": target.streak_down,
            "last_verdict": target.last_verdict,
            "uptime_bps": self._uptime_bps(target),
        }

    @gl.public.view
    def uptime_bps(self, node_id: str) -> u32:
        """Uptime in basis points. Integers only: storage has no place for floats."""
        target = self.targets.get(node_id)
        if target is None:
            raise gl.vm.UserError("unknown node_id")
        return self._uptime_bps(target)

    @gl.public.view
    def sla_met(self, node_id: str, min_bps: u32) -> bool:
        """The single question an escrow needs answered.

        Kept deliberately small so that the payment contract does not have to
        understand any of the bookkeeping above.
        """
        target = self.targets.get(node_id)
        if target is None:
            raise gl.vm.UserError("unknown node_id")
        if target.checks_total == 0:
            return False
        return self._uptime_bps(target) >= min_bps

    def _uptime_bps(self, target: Target) -> u32:
        if target.checks_total == 0:
            return u32(0)
        return u32((target.checks_up * 10000) // target.checks_total)
