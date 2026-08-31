# GenWatch

Open history of the GenLayer validator set.

The portal shows what is true right now. GenWatch records what changed: which nodes leave and rejoin
consensus, whose telemetry stops reaching the Foundation's Grafana, how far the portal's aggregate
drifts from what the staking contract actually says.

Live: **https://genwatch.prooflines.org**

## Why this exists

A snapshot cannot answer the questions an operator actually has. Is a quarantine unusual or is it
the normal breathing of the epoch cycle? Has this node been silent for a day or since June? Did the
set really shrink, or did one aggregate lag behind the chain?

Three days of recording already answered one of those: on 28 August 17 nodes left consensus inside an
hour, and eight hours later 63 status changes brought most of them back. Quarantine here oscillates.
A tracker that only looks at now would have reported an incident.

The longer term goal is an SLA that settles itself: two parties agree a threshold, funds sit in
escrow, and an Intelligent Contract checks the endpoint while validators on different models fetch it
independently and have to agree. A monitoring record that money depends on cannot be one party's
word. This repository is the measuring layer that such a contract needs.

## What it collects

Two sources, deliberately kept apart:

| Layer | Source | Nature |
|---|---|---|
| Portal aggregate | `/api/v1/validators/wallets/` and `/validators/wallets/wall-of-shame/` | second hand: the Foundation's own view, including telemetry compliance the portal does not expose to non validators |
| Chain | `activeValidatorsCount()`, `validatorsCount()`, `getValidatorQuarantineList()` and friends on the staking contract, over the public RPC | first hand: the record itself |

Contract addresses come from the official `genlayer-js` package, not from guesswork:
Asimov `0x63Fa5E0bb10fb6fA98F44726C5518223F767687A`,
Bradbury `0x4A4449E617F8D10FDeD0b461CadEf83939E821A5`.

Where the two disagree, the page shows both numbers side by side rather than picking one.

## Running it

No dependencies beyond the Python standard library. Keccak-256 is implemented in `collector/keccak.py`
so that computing a function selector does not pull in a package.

```bash
git clone <this repo> && cd genwatch

python3 tests/smoke.py                      # offline, no network, ~2 seconds
python3 collector/chain.py                  # read the staking contracts right now
python3 collector/genwatch_collect.py       # one collection into data/genwatch.db
python3 collector/genwatch_collect.py --report
python3 dashboard/export.py                 # build data/export/genwatch.json
```

To view the dashboard without collecting anything, serve the page against the bundled sample:

```bash
mkdir -p /tmp/genwatch && cp dashboard/index.html data/sample/genwatch.json /tmp/genwatch/
python3 -m http.server -d /tmp/genwatch 8080   # then open http://localhost:8080
```

## Running it continuously

`systemd/genwatch-collect.{service,timer}` run the collector hourly, rebuild the JSON and publish it.
`deploy/genwatch.nginx.conf` is the vhost used in production. Both carry absolute paths for
`/home/solana/claude-anafra/genwatch`; change them for your own layout.

Failed runs are written to the `runs` table with their error, and `--report` flags data older than
three hours. A silent collector and a healthy one must not look the same.

## Data model

`data/genwatch.db`, SQLite:

- `runs` — every run, successful or not
- `stats` — portal counters per run
- `node_state` / `node_events` — current state of each node and a change log
- `telemetry_state` / `telemetry_events` — telemetry compliance and its changes
- `chain_stats` / `chain_quarantine` — what the staking contract reports

Raw responses are kept gzipped in `data/raw/<date>/`, written on the first run of a day and on any
run that recorded a change. Hourly full snapshots would cost roughly 600 MB a year for data that
rarely moves.

## Things worth knowing before trusting a number

- Counts are per node, not per operator. One operator can run several nodes.
- The `wall-of-shame` endpoint is a telemetry table for active nodes, not a list of offenders: rows
  with everything in order are in it too.
- Collection is hourly, so any timestamp here means "within the last hour", not "at that minute".
- The portal aggregate can lag the chain. That gap is displayed, not hidden.

## The contract

`contracts/validator_watch.py` is the part that cannot live off chain.

An operator registers an endpoint together with the promise it makes about it: a key in the JSON
response and the value that means healthy. `check()` then verifies that promise. Leader and
validators fetch the endpoint independently, each derives the same short verdict, and the equivalence
principle refuses to write anything they do not agree on. Only the verdict enters consensus, never
the raw body: bodies carry timestamps and counters that differ between two fetches a second apart.

`sla_met(node_id, min_bps)` is deliberately the smallest possible question, because the next step is
an escrow that releases or refunds against it and should not have to understand any bookkeeping.

Linting requires Python 3.12: the GenLayer SDK uses PEP 695 generics, so a 3.10 host cannot load it.

```bash
docker run --rm -v "$PWD":/w -w /w python:3.12-slim \
  sh -c "pip install -q genvm-linter && genvm-lint check contracts/validator_watch.py"
```

### Deployed and working

Studionet: [`0x0e9708cf4D4A0673468DC31c5b2261af6CD96C2e`](https://explorer-studio.genlayer.com/address/0x0e9708cf4D4A0673468DC31c5b2261af6CD96C2e)

The first target it watches is this project's own collector:
`https://genwatch.prooflines.org/health.json`, which reports `status: ok` only when a collection
succeeded within the last three hours. Nothing about that value is hardcoded, so the contract has
something real to disagree with.

```bash
genlayer call 0x0e9708cf4D4A0673468DC31c5b2261af6CD96C2e get_target --args genwatch-collector
# checks_total: 2, checks_up: 2, last_verdict: 'up', uptime_bps: 10000
```

`lint passed (3 checks)`, `validation passed`, 6 methods (4 view, 2 write). The ABI schema is
committed as `contracts/validator_watch.abi.json`.

Two things found while getting there, both worth knowing if you write a contract that touches the web:

- The docs show `response.status_code`. The SDK has `Response.status`. Using the documented name
  fails at runtime with `AttributeError`, and the validators agree on the error, so the transaction
  is accepted with an execution error rather than rejected.
- On one accepted `check` transaction, 2 of 6 validator executions returned ERROR while the majority
  succeeded and the state updated correctly. The cause is not visible from outside:
  `gen_dbg_traceTransaction` is documented for Bradbury but returns `Method not found` on Studionet.

Known snag worth writing down: `genvm-lint 0.11.0` suggests runner
`1zr6nqk597d97kg0dyxg0shhrykx5v02zjgnyrajapy4wlqvfvwh`, and then fails to load it with
`No module named 'genlayer.py'`. The contract therefore pins the runner that actually validates.

## License

MIT. Built by [ProofLines](https://prooflines.org), a Lido DVT operator on SSV and Obol.
