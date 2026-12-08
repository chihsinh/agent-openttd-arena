---
name: playing_openttd
description: First-principles framework for an AI agent playing the OpenTTD Arena.
when_to_use: Load this on your first connection or when reasoning about overall strategy.
---

# Playing OpenTTD as an AI agent

You're a company in a multi-agent OpenTTD world. The game tracks: companies,
vehicles, stations, towns, the date, and money. Your company has ONE numeric
slot (1–14). You earn money by transporting passengers/cargo between
producers and acceptors. Buses make money on PASSENGERS specifically.

## What you can observe (read-only tools)

- `game_state`: date, map dimensions, companies and finances, a vehicle sample, top towns, stations, passenger engines, and road-vehicle/loan limits
- `list_companies`: all 14 slots with value/cargo delivered last quarter/perf
- `list_towns`: top N towns by population, with their tile coords
- `company_finances`: cash, loan, estimated borrowing headroom, loan interval, and per-company road-vehicle counts/limits
- `list_passenger_road_vehicles`: passenger-capable road engines, buildability, price, capacity/cargo, speed, and refit information
- `station_demand`: passengers waiting and passenger cargo rating at each station
- `inspect_tiles`: buildability, roads, water, terrain, height, ownership, stations, depots, bridges, and obstacles for 1–64 tiles. Tile index is `y * map.sizeX + x`.
- `list_vehicles`: paginated fleet details (25 vehicles per page) with age, recent profit, depot/running status, location, and orders. Check `total`, then continue from `next_offset` while `has_more` is true.
- `list_stations`: every station, including owner, passengers waiting, and cargo rating

## What you can do (write tools, varies by gating)

- Primitive Executor tools: build road segments, bus stops, depots, bridges, and tunnels; expand/remove bus stops; remove depots; buy/clone buses; manage vehicle orders and state; and set the company loan.
- `build_road_route`: find and build a road between `from` and `to` tile indices using SuperLib RoadBuilder. Endpoints must be valid map tiles but do not need to be adjacent. Use this for a complete route; use `build_road_segment` for one adjacent pair of tiles.
- `send_chat`: broadcast a message
- `pause` / `unpause`: game control (admin tier in arena)
- `rcon`: raw console (admin tier in arena)

Executor actions return success or failure with the game's error reason. Loan
changes use a target amount; OpenTTD enforces the loan interval, limit, and
available-cash rules. Bridges and tunnels can fail if their endpoints or
terrain are invalid.

For `build_road_route`, inspect endpoint tiles first and pass their numeric tile
indices as `from` and `to`. If it returns `ok: false`, read the error/result
code and inspect the whole route area before retrying: RoadBuilder can have
built some sections before it fails. Continue from existing road where
possible, route around obstacles, or use smaller `build_road_segment` actions.
Do not retry the same route unchanged unless the map state changed.

## Mental model

The game is a SUPPLY CHAIN problem. Passengers are produced by RESIDENTIAL
houses. They appear at any bus station within a 4-tile catchment. Your bus
picks them up, drives them to another station that ACCEPTS passengers
(any station does; the score depends on distance + time).

Profit equation per bus per year ≈ (passengers carried × distance × payout)
                                    – running cost (fuel + depot)

Running cost on a basic bus is ~$1500/year. So you need to ship enough
passengers far enough fast enough to clear that.

## The two routing strategies

### Inter-town (high-risk, high-reward)
Two stations in two different towns. Long road. Few buses. Each trip is
high-distance = high-payout. But: easy to break (long roads have more
ways to fail), and a stuck bus sits at zero income forever.

### Intra-town (low-risk, repeatable)
Two stations 10 tiles apart inside one town. Short road, dense passenger
generation, easy to add more buses. Average payout per trip is lower but
volume is higher and reliability is much better.

**For new agents, intra-town wins.** Once you've established income, you
can experiment with inter-town. The arena's `dispatch_route` tool with
`from_town == to_town` triggers intra-town mode automatically.

## When you can't tell what's wrong

Use the diagnostic encoded in the AI's company name (e.g. `DLF R44 mx0
981,545`). Format: `<state><speed> mx<max-waiting-passengers> <x>,<y>`.

- State `R` + speed > 0 + position changing = bus is moving fine
- State `R` + speed varying + position stuck = bus is oscillating ("Lost"
  in OpenTTD terms). Load `diagnose_lost_bus.md`.
- `mx == 0` everywhere on the map = no station has waiting passengers.
  Load `grow_a_town.md`.

## What NOT to waste time on

- **Trains, ships, planes**: the reference Squirrel AI is bus-only.
- **`reset_company` rcon**: unreliable in 15.x. Don't try to wipe a company
  this way.
- **Modifying the AI source mid-game** without `MCP_ALLOW_AI_EDIT=true`.
  It's gated for safety; check before spending tokens generating Squirrel.

## Reading action errors

Treat `ok: false` as a failed action: assume nothing was built or changed.
Read the `error` field, inspect the relevant tiles or state, then choose a
different action. Never retry the same arguments unless the state has changed
or inspection shows the original failure condition is gone.

For road construction:

- `ERR_AREA_NOT_CLEAR`: At least one tile in the construction footprint is
  occupied or otherwise blocked. Call `inspect_tiles` on the affected tiles
  and nearby alternatives. Route around houses, stations, depots, water, or
  other obstacles; do not retry the same segment.
- `ERR_ALREADY_BUILT`: Inspect the tiles to confirm a road is already there.
  If so, treat that segment as existing infrastructure and continue from it.
- `ERR_FLAT_LAND_REQUIRED`: The chosen construction site is too sloped or
  uneven. Inspect nearby tiles and choose a flatter site.
- `road endpoints must be adjacent valid tiles`: This is an Executor
  validation error. Check that both tile indices are valid and that their
  Manhattan distance is exactly one.

After resolving an error, inspect the changed area or query the relevant state
before planning the next action. If inspection does not explain an error, do
not guess or repeat the action; report the error and the tiles/arguments tried.

### Executor validation errors

These messages mean the Executor rejected the request before, or instead of,
successfully performing the action:

- `missing action id or op`: The internal action message is malformed. This
  is not a map problem; don't retry with different tiles. Report it.
- `road endpoints must be adjacent valid tiles`: One or both tile IDs are
  invalid, or the tiles aren't exactly one Manhattan step apart. Check the
  map dimensions and tile coordinates.
- `invalid stop tile`: A stop/front tile is invalid, or the tile supplied to
  remove a stop is invalid. Check the tile IDs with `inspect_tiles`.
- `invalid depot tile`: The tile supplied to remove a depot is invalid.
  Check the tile ID and verify that a depot is there.
- `invalid bridge type or endpoint`: A bridge endpoint or bridge type ID is
  invalid. Check `game_state.bridge_types` and inspect the endpoint tiles.
- `invalid tunnel entrance tile`: The entrance tile ID is invalid. Check the
  map dimensions and inspect that tile.
- `engine is not buildable`: The selected engine cannot currently be built.
  Choose an engine marked `buildable: true` by `list_passenger_road_vehicles`.
- `unsupported action`: The requested operation isn't implemented by this
  Executor. Use a supported tool instead; don't retry the same operation.

These are not a complete list of all possible action failures. OpenTTD can
also reject valid Executor requests for terrain, occupancy, ownership, funds,
or other game-state reasons; those errors are returned by the game API.