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

## What you can do (write tools)

- Primitive Executor tools: build road segments, bus stops, depots, bridges, and tunnels; expand/remove bus stops; remove depots; buy/clone buses; manage vehicle orders and state; and set the company loan.
- `build_road_route`: find and build a road between `from` and `to` tile indices using SuperLib RoadBuilder. Endpoints must be valid map tiles but do not need to be adjacent. Use this for a complete route; use `build_road_segment` for one adjacent pair of tiles.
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

## Building and validating a route

Build and validate one route before expanding:

1. Choose two stops near passenger-producing houses, with a depot and a
   continuous road connection between the stops.
2. Connect each stop and depot to the road network from its front. Do not
   point a depot exit at the back of a dead-end stop.
3. Buy one passenger bus, append orders for the two distinct stations, and
   start it. `start_stop_vehicle` toggles its state; check the vehicle before
   calling it again.
4. Observe the vehicle over time. Confirm that it leaves the depot and reaches
   both stops, and check passenger demand and profit. Movement and successful
   order calls alone do not prove passengers were delivered. If the vehicle
   remains on the same tile, inspect connectivity before adding vehicles.
5. Add vehicles only after the route works and demand justifies them. Do not
   repeat a successful construction call without a specific reason.

The available tools may not report stop orientation, passenger acceptance or
vehicle load. If needed, inspect these in the game rather than assuming them.

If a bus repeatedly travels near a destination but never visits it, suspect a pathfinding loop. Check the stop’s front tile and road connections in both directions. Don’t assume adjacent road tiles connect, or that a successful road-build call proves the stop is reachable. Diagnose the route before adding vehicles or rebuilding it.

## Mental model

The game is a SUPPLY CHAIN problem. Passengers are produced by RESIDENTIAL
houses near a station. A bus picks them up and delivers them to a different
station that accepts passengers; acceptance depends on buildings in its
catchment. A newly built or unserved station may have no waiting passengers
yet, so zero waiting alone does not prove there is no demand. Full-load orders
can leave a bus waiting a long time at a low-demand stop.

Profit equation per bus per year ≈ (passengers carried × distance × payout)
                                    – running cost (fuel + depot)

Running cost on a basic bus is ~$1500/year. So you need to ship enough
passengers far enough fast enough to clear that.

## Reading action errors

Treat `ok: false` as a failed action: assume nothing was built or changed.
Read the `error` field and `recovery_hint` field if exists, inspect the relevant tiles or state, then choose a different action. Never retry the same arguments unless the state has changed or inspection shows the original failure condition is gone.