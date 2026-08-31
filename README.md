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

## License

MIT. Built by [ProofLines](https://prooflines.org), a Lido DVT operator on SSV and Obol.
