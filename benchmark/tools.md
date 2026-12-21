# Tools Provided to the Agent

The agent has access to 20 tools: 5 information tools that only read game state, and 15 action tools that change it.

## Information Tools

| Name | Description |
|---|---|
| `list_vehicles` | Get a page of vehicle details including age, recent profits, depot/running status, location and orders. The result includes total fleet size and next offset. |
| `company_finances` | Get company cash, loan, estimated borrowing headroom and interval, plus per-company road-vehicle limit and usage. |
| `list_passenger_road_vehicles` | List passenger-capable road engines with buildability, price, default capacity/cargo, speed in km/h and refit information. |
| `station_demand` | Get passenger waiting counts and passenger cargo ratings for all stations. |
| `inspect_tiles` | Inspect 1-64 tile indices for buildability, roads, water, terrain, height, ownership, stations, depots, bridges, houses, trees and obstacles. Tile index is `y * map.sizeX + x`. |

## Action Tools

| Name | Description |
|---|---|
| `build_road_segment` | Build exactly one road segment between adjacent map tiles. |
| `build_road_route` | Find and build a road route between two map tiles using SuperLib RoadBuilder. Endpoints do not need to be adjacent. |
| `build_road_bridge` | Build a road bridge of a listed bridge type between aligned endpoint tiles. |
| `build_road_tunnel` | Build a road tunnel from a valid entrance tile; the game determines the exit. |
| `build_bus_stop` | Build a bus stop at tile, facing the adjacent front tile. |
| `expand_bus_stop` | Add a new bus-stop tile to an existing station. |
| `remove_bus_stop` | Remove one bus-stop tile. |
| `build_depot` | Build a road vehicle depot at tile, facing the adjacent front tile. |
| `remove_depot` | Remove a road vehicle depot. |
| `buy_bus` | Buy one bus of engine ID engine at depot tile. |
| `clone_bus` | Clone vehicle into depot, keeping its orders. |
| `sell_vehicle` | Sell a vehicle while it is in a depot. |
| `add_full_load_order` | Append (do not replace) a full-load order for this station to the vehicle. To create a basic passenger route, call this for at least two distinct, road-connected stations so the vehicle can cycle between them. This only adds an order; start the vehicle separately. |
| `start_stop_vehicle` | Start or stop a vehicle. |
| `send_vehicle_to_depot` | Send a vehicle to its depot. |
| `set_loan` | Set the company loan to a target amount. OpenTTD validates loan limit, interval and available cash; 0 repays the loan. |